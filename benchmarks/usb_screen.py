#!/usr/bin/env python3
"""Option A physical USB screening driver for TurboTransfer.

Preview by default. Writes only when --execute is passed, after strict volume
identity, free-space, existing-file, and cumulative write-budget checks.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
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

from hardware import checksum, fence, fixture, volume as win_volume
from process_metrics import measure

MIB = 1024 * 1024
PAYLOAD_MIB = 256
PAYLOAD_BYTES = PAYLOAD_MIB * MIB
DEFAULT_BUDGET_BYTES = 3072 * MIB  # 3 GiB strict Option A cap
EXPECTED_E_GUID = os.environ.get("TURBO_USB_EXPECTED_GUID", "")
EXPECTED_E_ENTRIES = json.loads(os.environ.get("TURBO_USB_EXPECTED_ENTRIES", "null"))


def inspect_e(native, usb_root: Path) -> dict[str, object]:
    vol = native.detect_volume(str(usb_root))
    hvol = win_volume(usb_root)
    entries = sorted(p.name for p in usb_root.iterdir())
    return {
        "native": vol,
        "win32": hvol,
        "entries": entries,
    }


def assert_e_preflight(
    native,
    usb_root: Path,
    required_free_bytes: int,
    expected_entries: list[str] | None = None,
    allowed_bench_dir: str | None = None,
) -> dict[str, object]:
    if not EXPECTED_E_GUID or not isinstance(EXPECTED_E_ENTRIES, list):
        raise RuntimeError("Configure the preflight volume GUID and root entries before USB screening")
    info = inspect_e(native, usb_root)
    vol = info["native"]
    hvol = info["win32"]
    if vol.get("volume_id") != EXPECTED_E_GUID or hvol.get("id") != EXPECTED_E_GUID:
        raise RuntimeError(f"Unexpected E: volume GUID: {vol.get('volume_id')} / {hvol.get('id')}")
    if vol.get("filesystem") != "exFAT" or hvol.get("filesystem") != "exFAT":
        raise RuntimeError(f"Unexpected E: filesystem: {vol.get('filesystem')}")
    if vol.get("device_id") != "disk1" or vol.get("bus") != "usb" or vol.get("device_class") not in ("unknown", "usb_flash"):
        raise RuntimeError(f"Unexpected E: device metadata: {vol}")
    if not vol.get("removable_known") or not vol.get("removable"):
        raise RuntimeError(f"Unexpected E: removable metadata: {vol}")
    if vol.get("free_bytes", 0) < required_free_bytes:
        raise RuntimeError(f"Insufficient free space on E:: {vol.get('free_bytes')} < {required_free_bytes}")
    leftovers = [
        name for name in info["entries"]
        if name != allowed_bench_dir and name.startswith(("turbo-bench-", ".turbotransfer-"))
    ]
    if leftovers:
        raise RuntimeError(f"Unexpected leftover benchmark/staging files on E:: {leftovers}")
    if expected_entries is not None and info["entries"] != expected_entries:
        raise RuntimeError(f"E: root entries changed: {info['entries']} != {expected_entries}")
    return info


def build_cli_modes(bin_dir: Path) -> list[dict[str, object]]:
    turbobatch = str((bin_dir / "turbobatch.exe").resolve(strict=True))
    turbocopy = str((bin_dir / "turbocopy.exe").resolve(strict=True))
    robocopy = shutil.which("robocopy")
    if not robocopy:
        raise RuntimeError("robocopy is unavailable")
    return [
        {"mode": "buffered-1m", "tool": turbobatch, "args": ["--strategy", "buffered", "--chunk-kib", "1024"], "kind": "batch"},
        {"mode": "buffered-4m", "tool": turbobatch, "args": ["--strategy", "buffered", "--chunk-kib", "4096"], "kind": "batch"},
        {"mode": "direct-1m", "tool": turbobatch, "args": ["--strategy", "direct", "--chunk-kib", "1024", "--allow-fallback"], "kind": "batch"},
        {"mode": "async-1m", "tool": turbobatch, "args": ["--strategy", "async", "--chunk-kib", "1024", "--allow-fallback"], "kind": "batch"},
        {"mode": "pipeline-1m", "tool": turbobatch, "args": ["--strategy", "pipeline", "--chunk-kib", "1024", "--allow-fallback"], "kind": "batch"},
        {"mode": "v1", "tool": turbocopy, "args": [], "kind": "v1"},
        {"mode": "robocopy", "tool": robocopy, "args": [], "kind": "robocopy"},
        {"mode": "robocopy-j", "tool": robocopy, "args": ["/J"], "kind": "robocopy"},
    ]


def run_cli_trial(spec: dict[str, object], direction: str, src: Path, dst_dir: Path, expected_sha256: str) -> dict[str, object]:
    dst = dst_dir / src.name
    if os.path.lexists(dst):
        raise FileExistsError(dst)
    kind = spec["kind"]
    if kind == "robocopy":
        cmd = [spec["tool"], str(src.parent), str(dst_dir), src.name, "/R:0", "/W:0", "/NP", "/NFL", "/NDL", *spec["args"]]
    else:
        cmd = [spec["tool"], str(src), str(dst), *spec["args"]]

    row: dict[str, object] = {
        "phase": direction,
        "mode": spec["mode"],
        "bytes": PAYLOAD_BYTES,
        "status": "failed",
        "source_sha256": expected_sha256,
    }
    try:
        with tempfile.TemporaryFile() as log:
            start, rc, cpu, peak_rss, peak_cpu = measure(cmd, log)
            tool_end = time.perf_counter()
            row["exit_code"] = rc
            row["cpu_seconds"] = cpu
            row["peak_rss_bytes"] = peak_rss
            row["peak_rss_mib"] = peak_rss / MIB
            row["peak_cpu_pct"] = peak_cpu
            row["tool_seconds"] = tool_end - start
            expected_rc = 1 if kind == "robocopy" else 0
            if rc != expected_rc:
                log.seek(0)
                raise RuntimeError(f"{spec['mode']} exited with {rc}: {log.read().decode(errors='replace')[-1200:]}")
            fence_start = time.perf_counter()
            fence(dst)
            end = time.perf_counter()
            row["publication_fence_s"] = end - fence_start
            row["seconds"] = end - start
            row["mib_s"] = PAYLOAD_MIB / row["seconds"]
            row["avg_cpu_pct"] = 100.0 * cpu / row["seconds"]

            log.seek(0)
            out_text = log.read().decode(errors="replace").strip()
            if kind == "batch" and out_text:
                report = json.loads(out_text.splitlines()[-1])
                row["strategy_requested"] = report.get("strategy_requested", "")
                row["strategy_used"] = report.get("strategy_used", "")
                row["fallback"] = bool(report.get("strategy_fallbacks", 0))
                row["native_elapsed_s"] = report.get("elapsed_seconds")
            else:
                row["strategy_requested"] = spec["mode"]
                row["strategy_used"] = spec["mode"]
                row["fallback"] = False

            if dst.stat().st_size != PAYLOAD_BYTES:
                raise RuntimeError(f"Size mismatch for {dst}: {dst.stat().st_size} != {PAYLOAD_BYTES}")
            actual_sha256 = checksum(dst)
            row["destination_sha256"] = actual_sha256
            if actual_sha256 != expected_sha256:
                raise RuntimeError(f"SHA-256 mismatch for {spec['mode']}: {actual_sha256} != {expected_sha256}")
            row["verified_sha256"] = True
            row["status"] = "ok"
            row["e_bytes_written"] = PAYLOAD_BYTES if direction == "forward" else 0
            return row
    finally:
        for leftover in dst_dir.iterdir():
            if leftover.is_file():
                leftover.unlink(missing_ok=True)


def gui_worker(mode: str, source: Path, dest_dir: Path, expected_sha256: str, module_dir: Path) -> dict[str, object]:
    sys.path[:0] = [str(ROOT), str(module_dir)]
    import tkinter as tk
    import psutil
    import turbotransfer as native
    from ui.app import TurboTransferApp
    from ui.controller import TransferController

    proc = psutil.Process()
    state_dir = Path(tempfile.mkdtemp(prefix="usb-gui-state-"))
    root = tk.Tk()
    try:
        app = TurboTransferApp(root, TransferController(native), data_dir=state_dir)
        app.source.set(str(source))
        app.destination.set(str(dest_dir))
        app.verify.set(True)
        app.resume.set(True)

        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            root.update()
            if app._preview_future is None and app._preview_due is None and app._smart:
                break
            time.sleep(0.01)
        if not app._smart or app._smart.get("destination_class") != "usb_flash":
            raise RuntimeError(f"Smart config did not detect usb_flash before start: {app._smart}")

        smart_snapshot = dict(app._smart)
        cpu_base = proc.cpu_times()
        started = time.perf_counter()
        app._start()

        paused_requested = False
        resumed_requested = False
        cancel_requested = False
        paused_part_bytes = 0
        checkpoint_file_bytes = 0
        pause_ms = None
        resume_ms = None
        cancel_ms = None
        pause_req_at = None
        resume_req_at = None
        cancel_req_at = None
        cancel_bytes_seen = 0

        timeout = time.monotonic() + 180.0
        while time.monotonic() < timeout:
            root.update()
            now = time.perf_counter()
            snap = app.controller.snapshot

            if mode == "gui-pause-resume":
                if not paused_requested and snap.state == "copying" and snap.bytes_done >= 16 * MIB and app.pause_button.instate(["!disabled"]):
                    paused_requested = True
                    pause_req_at = now
                    app.pause_button.invoke()
                elif paused_requested and not resumed_requested and snap.state == "paused" and app.pause_button.cget("text") == "Resume":
                    pause_ms = (now - pause_req_at) * 1000.0
                    for p in dest_dir.iterdir():
                        if p.name.endswith(".part"):
                            paused_part_bytes += p.stat().st_size
                        elif p.name.endswith(".state"):
                            checkpoint_file_bytes += p.stat().st_size
                    resumed_requested = True
                    resume_req_at = now
                    app.pause_button.invoke()
                elif resumed_requested and resume_ms is None and snap.state == "copying":
                    resume_ms = (now - resume_req_at) * 1000.0
            elif mode == "gui-cancel":
                if not cancel_requested and snap.state == "copying" and snap.bytes_done >= 32 * MIB and app.cancel_button.instate(["!disabled"]):
                    cancel_requested = True
                    cancel_bytes_seen = snap.bytes_done
                    cancel_req_at = now
                    app.cancel_button.invoke()

            if not app.controller.busy and app._recorded and snap.state in ("completed", "failed", "cancelled"):
                if cancel_requested and cancel_ms is None:
                    cancel_ms = (now - cancel_req_at) * 1000.0
                break
            time.sleep(0.01)
        else:
            raise TimeoutError(f"GUI worker timed out in mode={mode}; state={app.controller.snapshot.state}")

        wall_s = time.perf_counter() - started
        cpu_now = proc.cpu_times()
        cpu_s = (cpu_now.user + cpu_now.system) - (cpu_base.user + cpu_base.system)
        peak_rss_bytes = proc.memory_info().peak_wset
        snap = app.controller.snapshot
        target = dest_dir / source.name

        row: dict[str, object] = {
            "phase": "gui",
            "mode": mode,
            "bytes": PAYLOAD_BYTES,
            "wall_s": wall_s,
            "active_s": snap.elapsed_seconds,
            "paused_s": snap.paused_seconds,
            "cpu_seconds": cpu_s,
            "peak_rss_bytes": peak_rss_bytes,
            "peak_rss_mib": peak_rss_bytes / MIB,
            "state": snap.state,
            "verification": snap.verification,
            "strategy_requested": snap.strategy_requested or smart_snapshot.get("strategy", ""),
            "strategy_used": snap.strategy_used,
            "fallback": bool(snap.fallback),
            "notes": snap.notes,
            "resumed": bool(snap.resumed),
            "resumed_from": int(snap.resumed_from),
            "smart_destination_class": smart_snapshot.get("destination_class"),
            "smart_chunk_kib": smart_snapshot.get("chunk_kib"),
            "status": "failed",
        }

        if mode == "gui-cancel":
            if snap.state != "cancelled":
                raise RuntimeError(f"Expected cancelled state, got {snap.state}: {snap.error}")
            leftover = [p.name for p in dest_dir.iterdir()]
            if leftover:
                raise RuntimeError(f"Cancel left files on E:: {leftover}")
            row["cancel_bytes_seen"] = cancel_bytes_seen
            row["cancel_ms"] = cancel_ms
            # Conservative upper bound: bytes_done reported plus at most one 4 MiB chunk in flight.
            row["e_bytes_written"] = min(PAYLOAD_BYTES, cancel_bytes_seen + 4 * MIB)
            row["verified_sha256"] = False
            row["status"] = "ok"
        else:
            if snap.state != "completed" or snap.verification != "Verified":
                raise RuntimeError(f"{mode} did not complete+verify: state={snap.state} verification={snap.verification} error={snap.error}")
            actual_sha256 = checksum(target)
            if actual_sha256 != expected_sha256:
                raise RuntimeError(f"SHA-256 mismatch on E: after {mode}: {actual_sha256} != {expected_sha256}")
            row["destination_sha256"] = actual_sha256
            row["verified_sha256"] = True
            row["mib_s"] = PAYLOAD_MIB / (snap.elapsed_seconds or wall_s)
            if mode == "gui-pause-resume":
                if not snap.resumed or not (0 < snap.resumed_from < PAYLOAD_BYTES):
                    raise RuntimeError(f"Pause/resume did not resume from mid-file checkpoint: resumed={snap.resumed} offset={snap.resumed_from}")
                row["paused_part_bytes"] = paused_part_bytes
                row["checkpoint_file_bytes"] = checkpoint_file_bytes
                row["pause_ms"] = pause_ms
                row["resume_ms"] = resume_ms
                row["e_bytes_written"] = PAYLOAD_BYTES + checkpoint_file_bytes
            else:
                row["e_bytes_written"] = PAYLOAD_BYTES
            row["status"] = "ok"
        return row
    finally:
        root.destroy()
        shutil.rmtree(state_dir, ignore_errors=True)
        for p in dest_dir.iterdir():
            if p.is_file():
                p.unlink(missing_ok=True)


def run_gui_subprocess(mode: str, source: Path, usb_root: Path, expected_sha256: str, module_dir: Path) -> dict[str, object]:
    dst_dir = usb_root / f"turbo-bench-gui-{uuid.uuid4().hex[:8]}"
    dst_dir.mkdir(parents=False, exist_ok=False)
    try:
        cmd = [
            sys.executable,
            str(Path(__file__).resolve()),
            "--gui-worker",
            mode,
            str(source),
            str(dst_dir),
            expected_sha256,
            str(module_dir),
        ]
        completed = subprocess.run(cmd, capture_output=True, text=True, timeout=240)
        if completed.returncode != 0:
            raise RuntimeError(completed.stderr or completed.stdout or f"GUI worker failed ({completed.returncode})")
        return json.loads(completed.stdout.strip().splitlines()[-1])
    finally:
        shutil.rmtree(dst_dir, ignore_errors=True)


def summarize_trials(trials: list[dict[str, object]]) -> list[dict[str, object]]:
    import statistics

    groups: dict[tuple[str, str], list[dict[str, object]]] = {}
    for row in trials:
        if row.get("status") == "ok":
            groups.setdefault((str(row["phase"]), str(row["mode"])), []).append(row)

    summary: list[dict[str, object]] = []
    for (phase, mode), rows in groups.items():
        item: dict[str, object] = {
            "phase": phase,
            "mode": mode,
            "count": len(rows),
            "all_verified": all(bool(r.get("verified_sha256")) for r in rows),
            "strategy_used": sorted({str(r.get("strategy_used", "")) for r in rows}),
            "any_fallback": any(bool(r.get("fallback")) for r in rows),
        }
        for key in ("mib_s", "seconds", "cpu_seconds", "peak_rss_mib", "publication_fence_s"):
            vals = [float(r[key]) for r in rows if key in r and r[key] is not None]
            if vals:
                item[key] = {
                    "median": statistics.median(vals),
                    "min": min(vals),
                    "max": max(vals),
                    "values": vals,
                }
        summary.append(item)
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin-dir", type=Path, default=ROOT / "build/swarm-val-win")
    parser.add_argument("--module-dir", type=Path, default=ROOT / "build/swarm-val-win/python")
    parser.add_argument("--usb", type=Path, default=Path("E:\\"))
    parser.add_argument("--matrix", choices=["option-a", "confirm-set1"], default="option-a")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--budget-bytes", type=int, default=DEFAULT_BUDGET_BYTES)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--gui-worker", nargs=5)
    args = parser.parse_args()

    if args.gui_worker:
        mode, src, dst_dir, expected, mod_dir = args.gui_worker
        print(json.dumps(gui_worker(mode, Path(src), Path(dst_dir), expected, Path(mod_dir))))
        return 0

    if args.report is None:
        args.report = ROOT / (
            "build/usb-confirm-set1/report.json" if args.matrix == "confirm-set1" else "build/usb-option-a/report.json"
        )

    module_dir = args.module_dir.resolve(strict=True)
    bin_dir = args.bin_dir.resolve(strict=True)
    sys.path.insert(0, str(module_dir))
    import turbotransfer as native

    usb_root = args.usb.resolve(strict=True)
    preflight = assert_e_preflight(native, usb_root, 512 * MIB, EXPECTED_E_ENTRIES)
    all_cli_modes = build_cli_modes(bin_dir)

    if args.matrix == "confirm-set1":
        if args.repeats < 1:
            raise ValueError("--repeats must be >= 1")
        selected = {m["mode"]: m for m in all_cli_modes}
        cli_modes = [selected[name] for name in ("buffered-1m", "buffered-4m", "direct-1m", "v1")]
        projected_total = len(cli_modes) * args.repeats * PAYLOAD_BYTES
        if projected_total > args.budget_bytes:
            raise ValueError(f"Projected write volume {projected_total} exceeds budget {args.budget_bytes}")
        plan = {
            "matrix": "confirm-set1",
            "host": platform.platform(),
            "usb_preflight": preflight,
            "payload_mib": PAYLOAD_MIB,
            "repeats": args.repeats,
            "rotating_order": True,
            "budget_bytes": args.budget_bytes,
            "projected_max_e_write_bytes": projected_total,
            "forward_modes": [m["mode"] for m in cli_modes],
            "reverse_modes": [],
            "gui_modes": [],
        }
    else:
        cli_modes = all_cli_modes
        plan = {
            "matrix": "option-a",
            "host": platform.platform(),
            "usb_preflight": preflight,
            "payload_mib": PAYLOAD_MIB,
            "budget_bytes": args.budget_bytes,
            "projected_max_e_write_bytes": (8 + 1 + 3) * PAYLOAD_BYTES,
            "forward_modes": [m["mode"] for m in cli_modes],
            "reverse_modes": [m["mode"] for m in cli_modes],
            "gui_modes": ["gui-verify", "gui-pause-resume", "gui-cancel"],
        }

    if not args.execute:
        print(json.dumps(plan, indent=2))
        return 0

    args.report.parent.mkdir(parents=True, exist_ok=True)
    report: dict[str, object] = {
        "plan": plan,
        "started_utc": datetime.now(timezone.utc).isoformat(),
        "cumulative_e_bytes_written": 0,
        "trials": [],
    }

    cumulative_e = 0

    def reserve_budget(projected_bytes: int, label: str) -> None:
        if cumulative_e + projected_bytes > args.budget_bytes:
            raise RuntimeError(
                f"Budget cap exceeded before {label}: {cumulative_e} + {projected_bytes} > {args.budget_bytes}"
            )

    local_work = Path(tempfile.mkdtemp(prefix="turbo-usb-src-"))
    try:
        local_src = local_work / "payload.bin"
        with fixture(local_src, PAYLOAD_BYTES) as expected_sha256:
            if args.matrix == "confirm-set1":
                order = list(cli_modes)
                for rep in range(args.repeats):
                    for spec in order:
                        assert_e_preflight(native, usb_root, PAYLOAD_BYTES + 64 * MIB, EXPECTED_E_ENTRIES)
                        reserve_budget(PAYLOAD_BYTES, f"rep{rep + 1}-forward-{spec['mode']}")
                        dst_dir = usb_root / f"turbo-bench-fwd-{uuid.uuid4().hex[:8]}"
                        dst_dir.mkdir(parents=False, exist_ok=False)
                        try:
                            row = run_cli_trial(spec, "forward", local_src, dst_dir, expected_sha256)
                            row["run"] = rep + 1
                        finally:
                            shutil.rmtree(dst_dir, ignore_errors=True)
                        cumulative_e += int(row["e_bytes_written"])
                        report["cumulative_e_bytes_written"] = cumulative_e
                        report["trials"].append(row)
                        print(
                            f"rep {rep + 1} forward {spec['mode']}: {row['mib_s']:.2f} MiB/s "
                            f"(cum E: {cumulative_e / MIB:.1f} MiB)",
                            flush=True,
                        )
                    order = order[1:] + order[:1]
            else:
                # 1. Forward C:\ -> E:\ (8 modes x 256 MiB = 2,048 MiB)
                for spec in cli_modes:
                    assert_e_preflight(native, usb_root, PAYLOAD_BYTES + 64 * MIB, EXPECTED_E_ENTRIES)
                    reserve_budget(PAYLOAD_BYTES, f"forward-{spec['mode']}")
                    dst_dir = usb_root / f"turbo-bench-fwd-{uuid.uuid4().hex[:8]}"
                    dst_dir.mkdir(parents=False, exist_ok=False)
                    try:
                        row = run_cli_trial(spec, "forward", local_src, dst_dir, expected_sha256)
                    finally:
                        shutil.rmtree(dst_dir, ignore_errors=True)
                    cumulative_e += int(row["e_bytes_written"])
                    report["cumulative_e_bytes_written"] = cumulative_e
                    report["trials"].append(row)
                    print(f"forward {spec['mode']}: {row['mib_s']:.2f} MiB/s (cum E: {cumulative_e / MIB:.1f} MiB)", flush=True)

                # 2. Reverse E:\ -> C:\ (1 x 256 MiB fixture on E:\, read 8 times to C:\)
                assert_e_preflight(native, usb_root, PAYLOAD_BYTES + 64 * MIB, EXPECTED_E_ENTRIES)
                reserve_budget(PAYLOAD_BYTES, "reverse-fixture")
                rev_src_dir = usb_root / f"turbo-bench-rev-{uuid.uuid4().hex[:8]}"
                rev_src_dir.mkdir(parents=False, exist_ok=False)
                try:
                    rev_src = rev_src_dir / "payload.bin"
                    with fixture(rev_src, PAYLOAD_BYTES) as rev_sha256:
                        cumulative_e += PAYLOAD_BYTES
                        report["cumulative_e_bytes_written"] = cumulative_e
                        for spec in cli_modes:
                            assert_e_preflight(
                                native,
                                usb_root,
                                64 * MIB,
                                sorted([*EXPECTED_E_ENTRIES, rev_src_dir.name]),
                                allowed_bench_dir=rev_src_dir.name,
                            )
                            dst_dir = local_work / f"rev-dst-{uuid.uuid4().hex[:8]}"
                            dst_dir.mkdir()
                            try:
                                row = run_cli_trial(spec, "reverse", rev_src, dst_dir, rev_sha256)
                            finally:
                                shutil.rmtree(dst_dir, ignore_errors=True)
                            report["trials"].append(row)
                            print(f"reverse {spec['mode']}: {row['mib_s']:.2f} MiB/s (cum E: {cumulative_e / MIB:.1f} MiB)", flush=True)
                finally:
                    shutil.rmtree(rev_src_dir, ignore_errors=True)

                # 3. GUI lifecycle on E:\ (C:\ -> E:\, 3 checks <= 768 MiB)
                for gui_mode, projected in (
                    ("gui-verify", PAYLOAD_BYTES),
                    ("gui-pause-resume", PAYLOAD_BYTES + 65536),
                    ("gui-cancel", 128 * MIB),
                ):
                    assert_e_preflight(native, usb_root, PAYLOAD_BYTES + 64 * MIB, EXPECTED_E_ENTRIES)
                    reserve_budget(projected, gui_mode)
                    row = run_gui_subprocess(gui_mode, local_src, usb_root, expected_sha256, module_dir)
                    cumulative_e += int(row["e_bytes_written"])
                    report["cumulative_e_bytes_written"] = cumulative_e
                    report["trials"].append(row)
                    rate = f"{row['mib_s']:.2f} MiB/s" if "mib_s" in row else f"cancelled@{row['cancel_bytes_seen'] / MIB:.1f}MiB"
                    print(f"{gui_mode}: {rate} (cum E: {cumulative_e / MIB:.1f} MiB)", flush=True)

        postflight = assert_e_preflight(native, usb_root, 0, EXPECTED_E_ENTRIES)
        report["summary"] = summarize_trials(report["trials"])
        report["postflight"] = postflight
        report["finished_utc"] = datetime.now(timezone.utc).isoformat()
    except BaseException as exc:
        report["error"] = str(exc) or type(exc).__name__
        report["summary"] = summarize_trials(report["trials"])
        raise
    finally:
        shutil.rmtree(local_work, ignore_errors=True)
        args.report.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print(f"Report written to {args.report} (cumulative E: {cumulative_e} bytes / {cumulative_e / MIB:.2f} MiB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
