#!/usr/bin/env python3
"""Sustained and mixed-size local benchmark runner for Wave 2 validation.

Preview by default. Writes disposable fixtures only with --execute.
"""
from __future__ import annotations

import argparse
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
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BENCH_DIR = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT), str(BENCH_DIR)]

from hardware import checksum, fence, volume
from process_metrics import measure

MIB = 1024 * 1024
GIB = 1024 * MIB
IS_WINDOWS = os.name == "nt"
DEFAULT_SCHEDULE = ((256, 3), (1024, 3), (2048, 2), (10240, 1))
RESERVE_10G_BYTES = 25 * GIB
RESERVE_SMALL_BYTES = 2 * GIB


def fast_incompressible_fixture(path: Path, size_bytes: int) -> str:
    """Create a non-sparse, non-repeating fixture and return its SHA-256."""
    digest = hashlib.sha256()
    chunk = 4 * MIB
    with path.open("xb") as stream:
        remaining = size_bytes
        while remaining:
            block = os.urandom(min(chunk, remaining))
            stream.write(block)
            digest.update(block)
            remaining -= len(block)
        stream.flush()
        os.fsync(stream.fileno())
    return digest.hexdigest()


def build_modes(bin_dir: Path, selected: list[str] | None) -> list[dict[str, object]]:
    exe_ext = ".exe" if IS_WINDOWS else ""
    turbobatch = str((bin_dir / f"turbobatch{exe_ext}").resolve(strict=True))
    turbocopy = str((bin_dir / f"turbocopy{exe_ext}").resolve(strict=True))
    specs = [
        {"mode": "v1", "tool": turbocopy, "args": [], "kind": "v1", "verify_mode": False},
        {"mode": "buffered-1m", "tool": turbobatch, "args": ["--strategy", "buffered", "--chunk-kib", "1024"], "kind": "batch", "verify_mode": False},
        {"mode": "buffered-4m", "tool": turbobatch, "args": ["--strategy", "buffered", "--chunk-kib", "4096"], "kind": "batch", "verify_mode": False},
        {"mode": "verified-1m", "tool": turbobatch, "args": ["--strategy", "buffered", "--chunk-kib", "1024", "--verify"], "kind": "batch", "verify_mode": True},
        {"mode": "verified-4m", "tool": turbobatch, "args": ["--strategy", "buffered", "--chunk-kib", "4096", "--verify"], "kind": "batch", "verify_mode": True},
    ]
    if IS_WINDOWS:
        robo = shutil.which("robocopy")
        if not robo:
            raise RuntimeError("robocopy is unavailable")
        specs.extend([
            {"mode": "robocopy", "tool": robo, "args": [], "kind": "robocopy", "verify_mode": False},
            {"mode": "robocopy-j", "tool": robo, "args": ["/J"], "kind": "robocopy", "verify_mode": False},
        ])
    else:
        cp = shutil.which("cp")
        if not cp:
            raise RuntimeError("cp is unavailable")
        specs.append({"mode": "cp", "tool": cp, "args": [], "kind": "cp", "verify_mode": False})

    if selected:
        by_name = {s["mode"]: s for s in specs}
        return [by_name[name] for name in selected]
    return specs


def run_trial(spec: dict[str, object], src: Path, dst_dir: Path, size_mib: int, expected_sha256: str, rep: int) -> dict[str, object]:
    dst = dst_dir / src.name
    size_bytes = size_mib * MIB
    kind = spec["kind"]
    if kind == "robocopy":
        cmd = [spec["tool"], str(src.parent), str(dst_dir), src.name, "/R:0", "/W:0", "/NP", "/NFL", "/NDL", *spec["args"]]
    elif kind == "cp":
        cmd = [spec["tool"], "--", str(src), str(dst)]
    else:
        cmd = [spec["tool"], str(src), str(dst), *spec["args"]]

    row: dict[str, object] = {
        "size_mib": size_mib,
        "run": rep,
        "mode": spec["mode"],
        "verify_mode": spec["verify_mode"],
        "bytes": size_bytes,
        "status": "failed",
        "source_sha256": expected_sha256,
    }
    try:
        with tempfile.TemporaryFile() as log:
            start, rc, cpu, peak_rss, peak_cpu = measure(cmd, log)
            tool_end = time.perf_counter()
            expected_rc = 1 if kind == "robocopy" else 0
            row["exit_code"] = rc
            row["cpu_seconds"] = cpu
            row["cpu_s_per_gib"] = cpu / (size_mib / 1024.0)
            row["peak_rss_bytes"] = peak_rss
            row["peak_rss_mib"] = peak_rss / MIB
            row["peak_cpu_pct"] = peak_cpu
            row["tool_seconds"] = tool_end - start
            if rc != expected_rc:
                log.seek(0)
                raise RuntimeError(f"{spec['mode']} exited {rc}: {log.read().decode(errors='replace')[-1200:]}")
            fence_start = time.perf_counter()
            fence(dst)
            end = time.perf_counter()
            row["publication_fence_s"] = end - fence_start
            row["seconds"] = end - start
            row["mib_s"] = size_mib / row["seconds"]

            log.seek(0)
            out_text = log.read().decode(errors="replace").strip()
            if kind == "batch" and out_text:
                report = json.loads(out_text.splitlines()[-1])
                row["strategy_requested"] = report.get("strategy_requested", "")
                row["strategy_used"] = report.get("strategy_used", "")
                row["fallback"] = bool(report.get("strategy_fallbacks", 0))
            else:
                row["strategy_requested"] = spec["mode"]
                row["strategy_used"] = spec["mode"]
                row["fallback"] = False

            if dst.stat().st_size != size_bytes:
                raise RuntimeError(f"Size mismatch: {dst.stat().st_size} != {size_bytes}")
            actual = checksum(dst)
            row["destination_sha256"] = actual
            if actual != expected_sha256:
                raise RuntimeError(f"SHA-256 mismatch for {spec['mode']}: {actual} != {expected_sha256}")
            row["verified_sha256"] = True
            row["status"] = "ok"
            return row
    finally:
        for item in dst_dir.iterdir():
            if item.is_file():
                item.unlink(missing_ok=True)


def summarize(trials: list[dict[str, object]]) -> list[dict[str, object]]:
    groups: dict[tuple[int, str], list[dict[str, object]]] = {}
    for row in trials:
        if row.get("status") == "ok":
            groups.setdefault((int(row["size_mib"]), str(row["mode"])), []).append(row)
    out = []
    for (size_mib, mode), rows in sorted(groups.items()):
        entry: dict[str, object] = {
            "size_mib": size_mib,
            "mode": mode,
            "verify_mode": bool(rows[0].get("verify_mode")),
            "count": len(rows),
            "all_verified": all(bool(r.get("verified_sha256")) for r in rows),
            "strategy_used": sorted({str(r.get("strategy_used", "")) for r in rows}),
            "any_fallback": any(bool(r.get("fallback")) for r in rows),
        }
        for key in ("mib_s", "seconds", "cpu_seconds", "cpu_s_per_gib", "peak_rss_mib", "publication_fence_s"):
            vals = [float(r[key]) for r in rows if key in r and r[key] is not None]
            if vals:
                entry[key] = {"median": statistics.median(vals), "min": min(vals), "max": max(vals)}
        out.append(entry)
    return out


def parse_schedule(pairs: list[str] | None) -> list[tuple[int, int]]:
    if not pairs:
        return list(DEFAULT_SCHEDULE)
    out = []
    for item in pairs:
        size_s, rep_s = item.split(":", 1)
        size_mib, repeats = int(size_s), int(rep_s)
        if size_mib < 1 or repeats < 1:
            raise ValueError(f"Invalid schedule item: {item}")
        out.append((size_mib, repeats))
    return out


def run_trees(bin_dir: Path, workspace: Path, reports_dir: Path, runs: int) -> dict[str, object]:
    exe_ext = ".exe" if IS_WINDOWS else ""
    batch = (bin_dir / f"turbobatch{exe_ext}").resolve(strict=True)
    vol = volume(workspace)
    src_dir = workspace / f"tree-src-root-{uuid.uuid4().hex[:8]}"
    dst_dir = workspace / f"tree-dst-root-{uuid.uuid4().hex[:8]}"
    rep_dir = reports_dir / f"trees-sub-{uuid.uuid4().hex[:8]}"
    src_dir.mkdir()
    dst_dir.mkdir()
    rep_dir.mkdir(parents=True)
    try:
        cmd = [
            sys.executable,
            str(BENCH_DIR / "trees.py"),
            "--batch",
            str(batch),
            "--source",
            str(src_dir),
            "--destination",
            str(dst_dir),
            "--reports",
            str(rep_dir),
            "--runs",
            str(runs),
            "--local-volume-id",
            vol["id"],
            "--execute",
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        if res.returncode != 0:
            raise RuntimeError(res.stderr or res.stdout or "trees.py failed")
        tree_reports = list(rep_dir.glob("trees-*/report.json"))
        if not tree_reports:
            raise FileNotFoundError(f"Missing trees.py report under {rep_dir}")
        return json.loads(tree_reports[0].read_text(encoding="utf-8"))
    finally:
        shutil.rmtree(src_dir, ignore_errors=True)
        shutil.rmtree(dst_dir, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin-dir", type=Path, default=ROOT / ("build/swarm-val-win" if IS_WINDOWS else "build/swarm-val-linux"))
    parser.add_argument("--workspace", type=Path, default=ROOT / "build")
    parser.add_argument("--report", type=Path, default=ROOT / ("build/sustained-local-win/report.json" if IS_WINDOWS else "build/sustained-local-linux/report.json"))
    parser.add_argument("--schedule", nargs="+", help="SIZE_MIB:REPEATS items, e.g. 256:3 1024:3 2048:2 10240:1")
    parser.add_argument("--modes", nargs="+")
    parser.add_argument("--tree-runs", type=int, default=3)
    parser.add_argument("--skip-trees", action="store_true")
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()

    bin_dir = args.bin_dir.resolve(strict=True)
    workspace = args.workspace.resolve(strict=True)
    schedule = parse_schedule(args.schedule)
    modes = build_modes(bin_dir, args.modes)
    vol = volume(workspace)

    max_mib = max(size for size, _ in schedule)
    min_required = RESERVE_10G_BYTES if max_mib >= 10240 else max(RESERVE_SMALL_BYTES, max_mib * 2 * MIB + 64 * MIB)
    if vol["free_bytes"] < min_required:
        raise RuntimeError(f"Insufficient free space at {workspace}: {vol['free_bytes']} < {min_required}")

    plan = {
        "host": platform.platform(),
        "volume": vol,
        "bin_dir": str(bin_dir),
        "schedule": [{"size_mib": s, "repeats": r} for s, r in schedule],
        "modes": [m["mode"] for m in modes],
        "tree_runs": 0 if args.skip_trees else args.tree_runs,
        "note": "same-volume local sustained screen; not a physical USB/HDD benchmark",
    }
    if not args.execute:
        print(json.dumps(plan, indent=2))
        return 0

    args.report.parent.mkdir(parents=True, exist_ok=True)
    report: dict[str, object] = {
        "plan": plan,
        "started_utc": datetime.now(timezone.utc).isoformat(),
        "free_bytes_before": vol["free_bytes"],
        "trials": [],
    }
    work_root = Path(tempfile.mkdtemp(prefix="turbo-sustained-", dir=workspace))
    try:
        for size_mib, repeats in schedule:
            req_free = RESERVE_10G_BYTES if size_mib >= 10240 else (size_mib * 2 * MIB + 64 * MIB)
            cur = volume(workspace)
            if cur["id"] != vol["id"]:
                raise RuntimeError("Workspace volume changed")
            if cur["free_bytes"] < req_free:
                raise RuntimeError(f"Insufficient free space before {size_mib} MiB: {cur['free_bytes']} < {req_free}")

            src = work_root / f"fixture-{size_mib}m.bin"
            expected = fast_incompressible_fixture(src, size_mib * MIB)
            try:
                order = list(modes)
                for rep in range(1, repeats + 1):
                    for spec in order:
                        dst_dir = work_root / f"dst-{uuid.uuid4().hex[:8]}"
                        dst_dir.mkdir()
                        try:
                            row = run_trial(spec, src, dst_dir, size_mib, expected, rep)
                        finally:
                            shutil.rmtree(dst_dir, ignore_errors=True)
                        report["trials"].append(row)
                        print(
                            f"{size_mib} MiB rep {rep}/{repeats} {spec['mode']}: "
                            f"{row['mib_s']:.2f} MiB/s ({row['seconds']:.2f}s, RSS {row['peak_rss_mib']:.2f} MiB)",
                            flush=True,
                        )
                    order = order[1:] + order[:1]
            finally:
                src.unlink(missing_ok=True)

        if not args.skip_trees:
            report["trees"] = run_trees(bin_dir, workspace, args.report.parent, args.tree_runs)

        report["summary"] = summarize(report["trials"])
        report["free_bytes_after"] = volume(workspace)["free_bytes"]
        report["finished_utc"] = datetime.now(timezone.utc).isoformat()
    except BaseException as exc:
        report["error"] = str(exc) or type(exc).__name__
        report["summary"] = summarize(report["trials"])
        raise
    finally:
        shutil.rmtree(work_root, ignore_errors=True)
        args.report.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print(f"Report written to {args.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
