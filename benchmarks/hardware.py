"""Cross-volume native file-copy benchmark, with a read-only preview by default."""
import argparse
import csv
import hashlib
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from process_metrics import measure

MIB = 1024 ** 2
RESERVE = 64 * MIB


def volume(path):
    if os.name == "nt":
        import ctypes as c
        api = c.WinDLL("kernel32", use_last_error=True)
        flags = c.c_uint32()
        mount, guid, fmt = (c.create_unicode_buffer(1024) for _ in range(3))
        if not api.GetVolumePathNameW(str(path), mount, len(mount)):
            raise c.WinError(c.get_last_error())
        if not api.GetVolumeNameForVolumeMountPointW(mount, guid, len(guid)):
            raise c.WinError(c.get_last_error())
        if not api.GetVolumeInformationW(mount, None, 0, None, None, c.byref(flags), fmt, len(fmt)):
            raise c.WinError(c.get_last_error())
        identity, filesystem = guid.value, fmt.value
        readonly = bool(flags.value & 0x80000)  # FILE_READ_ONLY_VOLUME
    else:
        identity = str(path.stat().st_dev)
        filesystem = subprocess.check_output(
            ["stat", "-f", "-c", "%T", "--", path], text=True).strip()
        readonly = bool(os.statvfs(path).f_flag & os.ST_RDONLY)
    if readonly or not os.access(path, os.W_OK):
        raise ValueError(f"Benchmark directory must be writable: {path}")
    return dict(path=str(path), id=identity, filesystem=filesystem,
                free_bytes=shutil.disk_usage(path).free)


def check_capacity(vol, size, copies):
    if vol["filesystem"].lower() in {"msdos", "vfat", "fat", "fat32", "fat16"} and size >= 2**32:
        raise ValueError(f"{vol['path']} cannot hold this file on {vol['filesystem']}")
    if vol["free_bytes"] < size * copies + RESERVE:
        raise ValueError(f"Insufficient free space on {vol['path']} for {copies} file(s) plus reserve")
    if os.name != "nt":
        import resource
        limit = resource.getrlimit(resource.RLIMIT_FSIZE)[0]
        if limit != resource.RLIM_INFINITY and size > limit:
            raise ValueError("File size exceeds the process file-size limit")


@contextmanager
def private_directory(parent):
    path = Path(tempfile.mkdtemp(prefix="turbo-bench-", dir=parent))
    try:
        yield path
    finally:
        # Unknown contents (including crash debris) are preserved for inspection.
        path.rmdir()


@contextmanager
def fixture(path, size):
    digest = hashlib.sha256()
    stream = path.open("xb")
    try:
        with stream:
            while size:
                block = os.urandom(min(MIB, size))
                stream.write(block)
                digest.update(block)
                size -= len(block)
            stream.flush()
            os.fsync(stream.fileno())
        expected = digest.hexdigest()
        if checksum(path) != expected:
            raise ValueError(f"Source SHA-256 mismatch at {path}")
        yield expected
    finally:
        path.unlink(missing_ok=True)


def checksum(path):
    with path.open("rb") as stream:
        digest = hashlib.sha256()
        for block in iter(lambda: stream.read(MIB), b""):
            digest.update(block)
    return digest.hexdigest()


def fence(path):
    with path.open("r+b", buffering=0) as f:
        os.fsync(f.fileno())
    if os.name != "nt":
        fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def command(tool, exe, src, dst):
    if tool.startswith("robocopy"):
        args = [exe, src.parent, dst.parent, src.name, "/R:0", "/W:0", "/NP", "/NFL", "/NDL"]
        return args + (["/J"] if tool == "robocopy-j" else [])
    if tool == "cp":
        return [exe, "--", src, dst]
    return [exe, src, dst]


def trial(tool, exe, src, dst, row):
    if os.path.lexists(dst):
        raise FileExistsError(dst)
    try:
        with tempfile.TemporaryFile() as log:
            args = command(tool, exe, src, dst)
            if "chunk_kib" in row:
                args.extend([str(row["chunk_kib"]), row["probe_mode"]])
            if "strategy" in row:
                args.append(row["strategy"])
            start, rc, cpu, peak, sample = measure(args, log)
            row.update(exit_code=rc, cpu_seconds=cpu, peak_rss_bytes=peak, peak_cpu_pct=sample)
            if rc != (1 if tool.startswith("robocopy") else 0):
                log.seek(max(0, log.tell() - 1500))
                raise RuntimeError(f"{tool} exit {rc}: {log.read().decode(errors='replace')}")
            fence_start = time.perf_counter()
            fence(dst)
            end = time.perf_counter()
            seconds = end - start
            row["publication_fence_s"] = end - fence_start
            if "chunk_kib" in row:
                log.seek(0)
                metrics = json.load(log)
                if metrics["bytes"] != row["size_mib"] * MIB or metrics["chunk_kib"] != row["chunk_kib"]:
                    raise ValueError("Probe reported a different byte count or chunk size")
                if "strategy" in row:
                    if metrics["strategy"] != row["strategy"] or (
                            metrics["native_bytes"] + metrics["buffered_bytes"]
                            + metrics.get("direct_bytes", 0) != metrics["bytes"]):
                        raise ValueError("Storage strategy or copy byte accounting mismatch")
                    for key in ("preallocated", "native_bytes", "buffered_bytes", "fallback_code", "native_calls"):
                        row[key] = metrics[key]
                    row["actual_path"] = row["strategy"]
                    if row["fallback_code"]:
                        row["actual_path"] = "mixed-fallback" if row["native_bytes"] else "buffered-fallback"
                    if row["probe_mode"] == "timed":
                        row.update(allocation_ns=metrics["allocation_ns"], native_ns=metrics["native_ns"])
                        if row["strategy"] == "async":
                            for key in ("completion_wait_ns", "async_completions", "peak_outstanding_bytes"):
                                row[key] = metrics[key]
                        if row["strategy"] == "pipeline":
                            row["reader_backpressure_ns"] = metrics["reader_backpressure_ns"]
                        if row["strategy"] == "direct":
                            for key in ("direct_bytes", "alignment_bytes"):
                                row[key] = metrics[key]
                if row["probe_mode"] == "timed":
                    for key in ("read_calls", "write_calls", "read_ns", "write_ns",
                                "read_max_ns", "write_max_ns", "flush_ns", "queue_starvation_ns"):
                        row[key] = metrics[key]
        row.update(seconds=seconds, mib_s=row["size_mib"] / seconds, avg_cpu_pct=100 * cpu / seconds)
        if dst.stat().st_size != row["size_mib"] * MIB:
            raise ValueError("Output length mismatch")
        row["destination_sha256"] = checksum(dst)
        if row["destination_sha256"] != row["source_sha256"]:
            raise ValueError("Output SHA-256 mismatch")
        row["status"] = "ok"
    finally:
        dst.unlink(missing_ok=True)


def summarize(rows):
    groups = {}
    for row in rows:
        if row["status"] == "ok":
            key = (row["direction"], row["size_mib"], row["tool"], row.get("actual_path"))
            groups.setdefault(key, []).append(row["mib_s"])
    return [dict(direction=d, size_mib=s, tool=t, actual_path=path, count=len(v), median_mib_s=statistics.median(v),
                 min_mib_s=min(v), max_mib_s=max(v)) for (d, s, t, path), v in groups.items()]


def write_report(folder, report):
    report["summary"] = summarize(report["trials"])
    with (folder / "report.json").open("x", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    for filename, rows in [("trials.csv", report["trials"]), ("summary.csv", report["summary"])]:
        with (folder / filename).open("x", newline="", encoding="utf-8") as f:
            keys = dict.fromkeys(k for row in rows for k in row)
            writer = csv.DictWriter(f, fieldnames=list(keys))
            writer.writeheader()
            writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("source", "destination", "reports", "engine"):
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument("--sizes-mib", type=int, nargs="+", default=[256, 1024, 2048])
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--direction", choices=["forward", "reverse", "both"], default="both")
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--probe", type=Path, help="experimental turboprobe executable")
    parser.add_argument("--chunks-kib", type=int, nargs="+", help="chunk sizes for turboprobe")
    parser.add_argument("--probe-mode", choices=["plain", "timed", "both"], default="timed")
    parser.add_argument("--strategies", nargs="+", choices=["buffered", "preallocate", "kernel", "async", "pipeline", "direct"])
    parser.add_argument("--allow-same-volume", action="store_true", help="small local smoke tests only")
    parser.add_argument("--local-volume-id", help="run a same-volume benchmark on this exact volume identity")
    args = parser.parse_args()
    a, b, reports = (p.resolve(strict=True) for p in (args.source, args.destination, args.reports))
    if not all(p.is_dir() for p in (a, b, reports)):
        raise ValueError("Source, destination and reports must be existing directories")
    engine = args.engine.resolve(strict=True)
    if not engine.is_file() or not os.access(engine, os.X_OK):
        raise ValueError("Engine must be executable")
    if min(args.sizes_mib) < 1 or args.runs < 1 or len(set(args.sizes_mib)) != len(args.sizes_mib):
        raise ValueError("Use unique positive MiB sizes and a positive run count")
    volumes = {p: volume(p) for p in (a, b)}
    same = volumes[a]["id"] == volumes[b]["id"]
    pinned_local = same and args.local_volume_id == volumes[a]["id"]
    if args.local_volume_id is not None and not pinned_local:
        raise ValueError("Both local endpoints must match --local-volume-id")
    if same and (a == b or (not pinned_local and (not args.allow_same_volume or max(args.sizes_mib) > 16))):
        raise ValueError("Endpoints on same volume: use distinct volumes or small smoke-test directories")
    for v in volumes.values():
        check_capacity(v, max(args.sizes_mib) * MIB, 2 if same else 1)
    tools = {"turbo": str(engine)}
    if os.name == "nt":
        robo = shutil.which("robocopy")
        if not robo:
            raise ValueError("Robocopy is unavailable")
        tools.update({"robocopy": robo, "robocopy-j": robo})
    elif shutil.which("cp"):
        tools["cp"] = shutil.which("cp")
    variants = {}
    if bool(args.probe) != bool(args.chunks_kib):
        raise ValueError("Use --probe and --chunks-kib together")
    if args.strategies and (not args.probe or len(set(args.strategies)) != len(args.strategies)):
        raise ValueError("Use distinct strategies with --probe and --chunks-kib")
    if args.probe:
        probe = args.probe.resolve(strict=True)
        if not probe.is_file() or not os.access(probe, os.X_OK):
            raise ValueError("Probe must be executable")
        if (len(set(args.chunks_kib)) != len(args.chunks_kib)
                or not all(1 <= kib <= 65536 for kib in args.chunks_kib)):
            raise ValueError("Use distinct chunk sizes from 1 through 65536 KiB")
        modes = ["plain", "timed"] if args.probe_mode == "both" else [args.probe_mode]
        for kib in args.chunks_kib:
            for mode in modes:
                for strategy in args.strategies or [None]:
                    label = f"probe-{kib}KiB-{mode}"
                    options = dict(chunk_kib=kib, probe_mode=mode)
                    if strategy:
                        label += "-" + strategy
                        options["strategy"] = strategy
                    tools[label] = str(probe)
                    variants[label] = options
    directions = {"forward": (a, b), "reverse": (b, a)}
    if args.direction != "both":
        directions = {args.direction: directions[args.direction]}
    plan = dict(host=platform.platform(), volumes=list(volumes.values()), tools=tools,
                directions={k: [str(x) for x in v] for k, v in directions.items()},
                sizes_mib=args.sizes_mib, repetitions=args.runs,
                copy_mib=sum(args.sizes_mib)*args.runs*len(tools)*len(directions))
    print(json.dumps(plan, indent=2), flush=True)
    if not args.execute:
        return
    folder = Path(tempfile.mkdtemp(prefix="hardware-", dir=reports))
    report = dict(plan=plan, started_utc=datetime.now(timezone.utc).isoformat(), trials=[])
    print(f"Reports: {folder}", flush=True)
    try:
        for direction, (origin, target) in directions.items():
            for size in args.sizes_mib:
                for endpoint in (origin, target):
                    current = volume(endpoint)
                    if current["id"] != volumes[endpoint]["id"]:
                        raise ValueError(f"Volume changed at {endpoint}")
                    check_capacity(current, size * MIB, 2 if same else 1)
                with private_directory(origin) as srcdir:
                    src = srcdir / "payload.bin"
                    with fixture(src, size * MIB) as expected:
                        order = list(tools)
                        for rep in range(args.runs):
                            for tool in order:
                                current = volume(target)
                                if current["id"] != volumes[target]["id"]:
                                    raise ValueError(f"Volume changed at {target}")
                                check_capacity(current, size * MIB, 1)
                                row = dict(direction=direction, size_mib=size, tool=tool, run=rep+1,
                                           source_sha256=expected, status="failed", **variants.get(tool, {}))
                                report["trials"].append(row)
                                with private_directory(target) as dstdir:
                                    trial(tool, tools[tool], src, dstdir / src.name, row)
                                print(f"{direction} {size} MiB {tool} {rep+1}: {row['mib_s']:.2f} MiB/s", flush=True)
                            order = order[1:] + order[:1]
    except BaseException as exc:
        report["error"] = str(exc) or type(exc).__name__
        raise
    finally:
        write_report(folder, report)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
