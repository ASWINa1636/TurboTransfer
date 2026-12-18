"""Deterministic mixed-size tree benchmark. Preview by default; writes only with --execute."""
import argparse
import csv
import hashlib
import json
import os
import platform
import random
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from process_metrics import measure

MIB = 1024 ** 2
RESERVE = 64 * MIB
SPEC = ((0, 40), (4096, 80), (65536, 50), (1048576, 30))


def volume(path):
    from hardware import volume as inspect
    return inspect(path)


def digest(path):
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(MIB), b""):
            value.update(block)
    return value.hexdigest()


def make_tree(root):
    rng = random.Random(20261209)
    manifest = {}
    labels = {0: "empty", 4096: "k4", 65536: "k64", 1048576: "k1m"}
    for size, count in SPEC:
        folder = root / labels[size]
        folder.mkdir(parents=True)
        for index in range(count):
            path = folder / f"f{index:03d}.bin"
            data = rng.randbytes(size)
            path.write_bytes(data)
            with path.open("r+b") as stream:
                os.fsync(stream.fileno())
            manifest[str(path.relative_to(root))] = (size, hashlib.sha256(data).hexdigest())
    (root / "empty-dir").mkdir()
    (root / "k4" / "nested").mkdir()
    (root / "k64" / "nested-empty").mkdir()
    return manifest


def tree_digest(entries):
    value = hashlib.sha256()
    for relative in sorted(entries):
        size, file_hash = entries[relative]
        value.update(f"{relative}\0{size}\0{file_hash}\n".encode())
    return value.hexdigest()


def verify(root, manifest):
    found = {}
    for path in root.rglob("*"):
        if path.is_dir() and not path.is_symlink():
            continue
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"Unexpected destination entry: {path}")
        found[str(path.relative_to(root))] = path
    if set(found) != set(manifest):
        missing = sorted(set(manifest) - set(found))
        extra = sorted(set(found) - set(manifest))
        raise ValueError(f"Tree mismatch: missing={missing[:5]} extra={extra[:5]}")
    total = 0
    actual = {}
    for relative, (size, expected) in manifest.items():
        path = found[relative]
        if path.stat().st_size != size:
            raise ValueError(f"Size mismatch: {relative}")
        file_hash = digest(path) if size else expected
        if file_hash != expected:
            raise ValueError(f"SHA-256 mismatch: {relative}")
        actual[relative] = (size, file_hash)
        total += size
    for relative in ("empty-dir", "k4/nested", "k64/nested-empty"):
        if not (root / relative).is_dir():
            raise ValueError(f"Missing directory: {relative}")
    return total, tree_digest(actual)


def fence_tree(root):
    start = time.perf_counter()
    count = 0
    for path in root.rglob("*"):
        if path.is_file():
            with path.open("r+b", buffering=0) as stream:
                os.fsync(stream.fileno())
            count += 1
    if os.name != "nt":
        fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    return count, time.perf_counter() - start


def tools(batch):
    found = {"turbobatch": [str(batch)]}
    if os.name == "nt":
        robocopy = shutil.which("robocopy")
        if not robocopy:
            raise ValueError("Robocopy is unavailable")
        found["robocopy"] = [robocopy]
    else:
        cp = shutil.which("cp")
        if not cp:
            raise ValueError("cp is unavailable")
        found["cp"] = [cp]
    return found


def command(tool, exe, source, destination):
    if tool == "robocopy":
        return exe + [str(source), str(destination), "/E", "/R:0", "/W:0",
                      "/NP", "/NFL", "/NDL"]
    if tool == "cp":
        return exe + ["-a", "--", str(source), str(destination)]
    return exe + [str(source), str(destination)]


def trial(tool, exe, source, destination, manifest, row):
    destination.parent.mkdir(parents=True, exist_ok=True)
    if os.path.lexists(destination):
        raise FileExistsError(destination)
    try:
        with tempfile.TemporaryFile() as log:
            args = command(tool, exe, source, destination)
            start, rc, cpu, peak, sample = measure(args, log)
            row.update(exit_code=rc, cpu_seconds=cpu, peak_rss_bytes=peak, peak_cpu_pct=sample)
            if rc != 0 and not (tool == "robocopy" and rc < 8):
                log.seek(max(0, log.tell() - 1500))
                raise RuntimeError(f"{tool} exit {rc}: {log.read().decode(errors='replace')}")
            count, fence_seconds = fence_tree(destination)
            end = time.perf_counter()
            if count != len(manifest):
                raise ValueError(f"{tool} produced {count} files, expected {len(manifest)}")
            total, destination_digest = verify(destination, manifest)
            if destination_digest != tree_digest(manifest):
                raise ValueError("Tree digest mismatch")
            row["publication_fence_s"] = fence_seconds
            row["seconds"] = end - start
            row["bytes"] = total
            row["files"] = len(manifest)
            row["destination_sha256"] = destination_digest
            row["mib_s"] = total / MIB / row["seconds"]
            row["files_s"] = len(manifest) / row["seconds"]
            row["avg_cpu_pct"] = 100 * cpu / row["seconds"]
            row["status"] = "ok"
    finally:
        shutil.rmtree(destination, ignore_errors=True)


def summarize(rows):
    groups = {}
    for row in rows:
        if row["status"] == "ok":
            groups.setdefault(row["tool"], []).append(row)
    summary = []
    for tool, items in groups.items():
        summary.append(dict(
            tool=tool, count=len(items),
            median_mib_s=statistics.median(r["mib_s"] for r in items),
            min_mib_s=min(r["mib_s"] for r in items),
            max_mib_s=max(r["mib_s"] for r in items),
            median_files_s=statistics.median(r["files_s"] for r in items),
            min_files_s=min(r["files_s"] for r in items),
            max_files_s=max(r["files_s"] for r in items),
        ))
    return summary


def write_report(folder, report):
    report["summary"] = summarize(report["trials"])
    with (folder / "report.json").open("x", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    for name, rows in (("trials.csv", report["trials"]), ("summary.csv", report["summary"])):
        with (folder / name).open("x", newline="", encoding="utf-8") as f:
            keys = dict.fromkeys(k for row in rows for k in row)
            writer = csv.DictWriter(f, fieldnames=list(keys))
            writer.writeheader()
            writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", type=Path, required=True)
    for key in ("source", "destination", "reports"):
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--allow-same-volume", action="store_true")
    parser.add_argument("--local-volume-id")
    args = parser.parse_args()
    source, destination, reports = (p.resolve(strict=True)
                                    for p in (args.source, args.destination, args.reports))
    if not all(p.is_dir() for p in (source, destination, reports)):
        raise ValueError("Source, destination and reports must be existing directories")
    batch = args.batch.resolve(strict=True)
    if not batch.is_file() or not os.access(batch, os.X_OK):
        raise ValueError("Batch executable is missing or not executable")
    if args.runs < 1:
        raise ValueError("Use a positive run count")

    volumes = {p: volume(p) for p in (source, destination)}
    same = volumes[source]["id"] == volumes[destination]["id"]
    pinned = same and args.local_volume_id == volumes[source]["id"]
    if args.local_volume_id is not None and not pinned:
        raise ValueError("Both local endpoints must match --local-volume-id")
    if same and (source == destination or
                 (not pinned and (not args.allow_same_volume))):
        raise ValueError("Endpoints on same volume: use distinct volumes or pin the local volume")
    total_files = sum(count for _, count in SPEC)
    total_bytes = sum(size * count for size, count in SPEC)
    for value in volumes.values():
        from hardware import check_capacity
        check_capacity(value, total_bytes, 2 if same else 1)

    available = tools(batch)
    plan = dict(
        host=platform.platform(), volumes=list(volumes.values()),
        tools={name: exe[0] for name, exe in available.items()},
        tree_files=total_files, tree_bytes=total_bytes,
        tree_spec=[dict(size=size, count=count) for size, count in SPEC],
        runs=args.runs, copy_bytes=total_bytes * args.runs * len(available),
        verification="file set, size and SHA-256 for every file; empty directories",
        semantics="turbobatch and controls copy source contents into a new destination",
    )
    print(json.dumps(plan, indent=2), flush=True)
    if not args.execute:
        return

    workspace = Path(tempfile.mkdtemp(prefix="tree-src-", dir=source))
    report = dict(plan=plan, started_utc=datetime.now(timezone.utc).isoformat(), trials=[])
    folder = None
    try:
        manifest = make_tree(workspace)
        source_digest = tree_digest(manifest)
        folder = Path(tempfile.mkdtemp(prefix="trees-", dir=reports))
        print(f"Reports: {folder}", flush=True)
        for rep in range(args.runs):
            order = list(available)
            if rep % 2:
                order.reverse()
            for tool in order:
                current = volume(destination)
                if current["id"] != volumes[destination]["id"]:
                    raise ValueError("Destination volume changed")
                from hardware import check_capacity
                check_capacity(current, total_bytes, 1)
                row = dict(tool=tool, run=rep + 1, status="failed",
                           source_sha256=source_digest, files=total_files, bytes=total_bytes)
                destination_root = destination / f"trial-{uuid.uuid4().hex}"
                report["trials"].append(row)
                trial(tool, available[tool], workspace, destination_root, manifest, row)
                print(f"run {rep + 1} {tool}: {row['files_s']:.1f} files/s, "
                      f"{row['mib_s']:.2f} MiB/s", flush=True)
    except BaseException as error:
        report["error"] = str(error) or type(error).__name__
        raise
    finally:
        if folder is not None:
            write_report(folder, report)
        shutil.rmtree(workspace, ignore_errors=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
