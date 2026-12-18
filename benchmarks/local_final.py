#!/usr/bin/env python3
"""Local Phase 7 comparison of V1, the unified engine and the GUI shell.

This is a same-volume, warm-cache functional/throughput screen on disposable
data. It is not a physical USB/HDD/SSD benchmark and does not promote strategies.

Examples:
    python benchmarks/local_final.py
    python benchmarks/local_final.py --mib 32 --repeats 2
    TURBO_PYTHON_DIR=build/phase6-py/python python benchmarks/local_final.py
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
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IS_WINDOWS = os.name == "nt"
BIN = ROOT / ("build/Release" if IS_WINDOWS else "build/phase6b-linux-fresh")
MODULE_DIR = Path(os.environ.get(
    "TURBO_PYTHON_DIR",
    str(ROOT / ("build/phase6-py/python" if IS_WINDOWS else "build/phase6b-linux-fresh/python")),
))
REPORT_DIR = ROOT / "build/phase7-local"


def digest(path: Path) -> str:
    value = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def payload(path: Path, size: int) -> str:
    block = bytes((index * 37 + 11) & 0xFF for index in range(4096))
    with open(path, "wb") as stream:
        written = 0
        while written < size:
            chunk = block[: min(len(block), size - written)]
            stream.write(chunk)
            written += len(chunk)
        stream.flush()
        os.fsync(stream.fileno())
    return digest(path)


def sample(process, state):
    try:
        state["peak_rss"] = max(state["peak_rss"], process.memory_info().rss)
        times = process.cpu_times()
        state["cpu"] = times.user + times.system
    except Exception:  # noqa: BLE001 - resource sampling is best effort
        pass


def process_run(command, target: Path, expected: str, detail=None):
    import psutil

    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               text=True)
    watched = psutil.Process(process.pid)
    state = {"peak_rss": watched.memory_info().rss, "cpu": 0.0}
    started = time.perf_counter()
    while process.poll() is None:
        sample(watched, state)
        time.sleep(.005)
    wall = time.perf_counter() - started
    stdout, stderr = process.communicate()
    report = {}
    try:
        report = json.loads(stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        pass
    ok = process.returncode == 0 and target.is_file() and digest(target) == expected
    row = {
        "wall_s": wall,
        "cpu_s": state["cpu"],
        "peak_rss_mib": state["peak_rss"] / (1024 * 1024),
        "ok": ok,
        "state": "completed" if process.returncode == 0 else f"exit {process.returncode}",
        "strategy_used": report.get("strategy_used", ""),
        "fallbacks": report.get("strategy_fallbacks", 0),
        "verified": report.get("files_verified", 0),
        "resumed": report.get("files_resumed", 0),
        "notes": report.get("strategy_note", "") or stderr.strip()[-200:],
    }
    if detail:
        row.update(detail)
    return row


def worker_native(mode: str, source: Path, folder: Path, expected: str):
    target = folder / f"{mode}-{time.time_ns()}"
    flags = []
    if mode == "verified":
        flags = ["--verify"]
    elif mode == "buffered":
        flags = []
    elif mode.startswith("strategy-"):
        flags = ["--strategy", mode.split("-", 1)[1], "--allow-fallback"]
    command = [str(BIN / ("turbobatch.exe" if IS_WINDOWS else "turbobatch")),
               str(source), str(target), *flags]
    row = process_run(command, target, expected)
    shutil.rmtree(target, ignore_errors=True)
    return row


def worker_v1(source: Path, folder: Path, expected: str):
    target = folder / f"v1-{time.time_ns()}"
    command = [str(BIN / ("turbocopy.exe" if IS_WINDOWS else "turbocopy")),
               str(source), str(target)]
    row = process_run(command, target, expected)
    shutil.rmtree(target, ignore_errors=True)
    return row


def worker_robocopy(source: Path, folder: Path, expected: str, journal: bool):
    target = folder / f"robocopy-{time.time_ns()}"
    flags = ["/NJH", "/NJS", "/NP", "/NDL", "/NFL", "/R:0", "/W:0"]
    if journal:
        flags.append("/J")
    command = ["robocopy", str(source.parent), str(target), source.name, *flags]
    row = process_run(command, target / source.name, expected)
    row["state"] = "completed"
    row["ok"] = target.joinpath(source.name).is_file() and digest(target / source.name) == expected
    shutil.rmtree(target, ignore_errors=True)
    return row


def worker_module(source: Path, folder: Path, expected: str, resume: bool):
    sys.path.insert(0, str(MODULE_DIR))
    import psutil
    import turbotransfer

    target = folder / f"module-{time.time_ns()}.bin"
    process = psutil.Process()
    state = {"peak_rss": process.memory_info().rss, "cpu": 0.0}
    base = process.cpu_times()
    started = time.perf_counter()
    if not resume:
        outcome = turbotransfer.copy(str(source), str(target), verify=True)
        wall = time.perf_counter() - started
        row = {
            "wall_s": wall, "ok": target.is_file() and digest(target) == expected,
            "state": "completed" if not outcome["cancelled"] else "cancelled",
            "strategy_used": outcome.get("strategy_used", ""),
            "fallbacks": 1 if outcome.get("fallback") else 0,
            "verified": int(bool(outcome.get("verified"))),
            "resumed": int(bool(outcome.get("resumed"))),
            "resumed_from": int(outcome.get("resumed_from", 0)),
            "checkpoint_bytes": 0,
            "first_wall_s": wall,
            "resume_wall_s": 0.0,
            "notes": outcome.get("notes", ""),
        }
    else:
        gate = {"reached": False}
        release = threading.Event()
        result = {}

        def observe(update):
            if update.get("phase") != "copying":
                return
            if not release.is_set():
                if update["bytes_done"]:
                    gate["reached"] = True
                    # Hold the native writer at the first completed chunk until
                    # the main thread asks for cancellation. The checkpoint is
                    # then guaranteed to exist and to be non-empty.
                    release.wait(10)
                else:
                    # Stretch the initial update so the time-based progress
                    # throttle cannot skip the whole copy on a fast disk.
                    time.sleep(.06)
            if release.is_set():
                # The binding throttles cancellation queries to 20 ms. Wait
                # long enough that the next native check cannot be skipped and
                # the fast local copy cannot publish before the pause lands.
                time.sleep(.03)

        def cancel():
            return release.is_set()

        def run_first():
            result["first"] = turbotransfer.copy(
                str(source), str(target), "", False, True, True, True, False, 0, 1024,
                observe, cancel, lambda: False,
            )

        worker = threading.Thread(target=run_first, name="checkpoint-first-chunk")
        worker.start()
        while worker.is_alive() and not gate["reached"]:
            time.sleep(.005)
        release.set()
        worker.join(30)
        first_wall = time.perf_counter() - started
        if worker.is_alive():
            raise RuntimeError("first chunk did not stop after the pause request")
        first = result.get("first", {})
        if not first.get("cancelled"):
            raise RuntimeError("first chunk completed before the pause request took effect")
        checkpoint = turbotransfer.inspect_checkpoint(str(source), str(target))
        checkpoint_bytes = int(checkpoint.get("offset", 0)) if checkpoint.get("usable") else 0
        second_started = time.perf_counter()
        second = turbotransfer.copy(
            str(source), str(target), "", False, True, True, True, False, 0, 1024,
            None, None, None,
        )
        resume_wall = time.perf_counter() - second_started
        row = {
            "wall_s": first_wall + resume_wall,
            "ok": target.is_file() and digest(target) == expected,
            "state": "completed" if not second["cancelled"] else "cancelled",
            "strategy_used": second.get("strategy_used", ""),
            "fallbacks": 1 if second.get("fallback") else 0,
            "verified": int(bool(second.get("verified"))),
            "resumed": int(bool(second.get("resumed"))),
            "resumed_from": int(second.get("resumed_from", 0)),
            "checkpoint_bytes": checkpoint_bytes,
            "first_wall_s": first_wall,
            "resume_wall_s": resume_wall,
            "first_cancelled": int(bool(first.get("cancelled"))),
            "notes": second.get("notes", ""),
        }
    now = process.cpu_times()
    row["cpu_s"] = (now.user + now.system) - (base.user + base.system)
    row["peak_rss_mib"] = max(state["peak_rss"], process.memory_info().rss) / (1024 * 1024)
    target.unlink(missing_ok=True)
    return row


def worker_gui(source: Path, folder: Path, expected: str, paused: bool):
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(MODULE_DIR))
    import threading
    import tkinter as tk

    import psutil
    import turbotransfer
    from ui.app import TurboTransferApp
    from ui.controller import TransferController

    release = threading.Event()
    if not paused:
        # The gate holds a writer only to let a pause request land; a plain GUI
        # run must never wait on it.
        release.set()

    class Gate:
        plan = staticmethod(turbotransfer.plan)
        smart_configure = staticmethod(turbotransfer.smart_configure)
        detect_capabilities = staticmethod(turbotransfer.detect_capabilities)
        detect_volume = staticmethod(turbotransfer.detect_volume)
        inspect_checkpoint = staticmethod(turbotransfer.inspect_checkpoint)
        discard_checkpoint = staticmethod(turbotransfer.discard_checkpoint)

        def copy(self, *args, **kwargs):
            forward = args[-3]

            def observe(update):
                forward(update)
                if update["phase"] == "copying" and not release.is_set():
                    if update["bytes_done"]:
                        release.wait(10)
                    else:
                        time.sleep(.06)

            return turbotransfer.copy(*args[:-3], observe, *args[-2:], **kwargs)

    target_folder = folder / f"gui-{time.time_ns()}"
    target_folder.mkdir()
    process = psutil.Process()
    root = tk.Tk()
    app = TurboTransferApp(root, TransferController(Gate()), data_dir=folder / "state")
    app.source.set(str(source))
    app.destination.set(str(target_folder))
    app.verify.set(True)
    app.resume.set(True)
    app.chunk_kib.set("1024")
    root.update()
    state = {"peak_rss": process.memory_info().rss, "cpu": 0.0}
    base = process.cpu_times()
    started = time.perf_counter()
    app._start()
    pause_stage = "pending" if paused else "done"
    while True:
        root.update()
        sample(process, state)
        snapshot = app.controller.snapshot
        if pause_stage == "pending" and snapshot.bytes_done > 0 and app.pause_button.instate(["!disabled"]):
            app.pause_button.invoke()
            release.set()
            pause_stage = "paused"
        elif pause_stage == "paused" and snapshot.state == "paused" and app.pause_button.cget("text") == "Resume":
            app.pause_button.invoke()
            pause_stage = "done"
        if not app.controller.busy and app._recorded and snapshot.state in (
            "completed", "failed", "cancelled"
        ):
            break
        time.sleep(.01)
    wall = time.perf_counter() - started
    now = process.cpu_times()
    snapshot = app.controller.snapshot
    target = target_folder / source.name
    row = {
        "wall_s": wall,
        "cpu_s": (now.user + now.system) - (base.user + base.system),
        "peak_rss_mib": max(state["peak_rss"], process.memory_info().rss) / (1024 * 1024),
        "ok": target.is_file() and digest(target) == expected,
        "state": snapshot.state,
        "strategy_used": snapshot.strategy_used,
        "fallbacks": int(bool(snapshot.fallback)),
        "verified": snapshot.verification,
        "resumed": int(bool(snapshot.resumed)),
        "resumed_from": snapshot.resumed_from,
        "active_s": snapshot.elapsed_seconds,
        "paused_s": snapshot.paused_seconds,
        "notes": snapshot.notes,
    }
    root.destroy()
    shutil.rmtree(target_folder, ignore_errors=True)
    return row


def worker(mode: str, source: Path, folder: Path, expected: str):
    if mode == "v1":
        return worker_v1(source, folder, expected)
    if mode in ("buffered", "verified") or mode.startswith("strategy-"):
        return worker_native(mode, source, folder, expected)
    if mode == "robocopy":
        return worker_robocopy(source, folder, expected, False)
    if mode == "robocopy-j":
        return worker_robocopy(source, folder, expected, True)
    if mode == "module-verified":
        return worker_module(source, folder, expected, False)
    if mode == "module-resume":
        return worker_module(source, folder, expected, True)
    if mode == "gui-verified":
        return worker_gui(source, folder, expected, False)
    if mode == "gui-resume":
        return worker_gui(source, folder, expected, True)
    raise ValueError(mode)


def summarize(rows, modes, size):
    result = {}
    for mode in modes:
        values = [row for row in rows if row["mode"] == mode]
        if not values:
            continue
        walls = sorted(value["wall_s"] for value in values)
        mbps = [size / (1024 * 1024) / value["wall_s"] for value in values if value["wall_s"] > 0]
        result[mode] = {
            "runs": len(values),
            "all_ok": all(value["ok"] for value in values),
            "wall_s": [round(value, 3) for value in walls],
            "median_wall_s": round(walls[len(walls) // 2], 3),
            "median_mib_s": round(sorted(mbps)[len(mbps) // 2], 2) if mbps else 0.0,
            "cpu_s": [round(value["cpu_s"], 3) for value in values],
            "peak_rss_mib": [round(value["peak_rss_mib"], 2) for value in values],
            "strategy": sorted({value.get("strategy_used", "") for value in values}),
            "fallbacks": sorted({value.get("fallbacks", 0) for value in values}),
            "verified": sorted({str(value.get("verified", "")) for value in values}),
            "resumed_from": sorted({value.get("resumed_from", 0) for value in values}),
            "checkpoint_bytes": sorted({value.get("checkpoint_bytes", 0) for value in values}),
            "first_wall_s": [round(value.get("first_wall_s", 0), 3) for value in values],
            "resume_wall_s": [round(value.get("resume_wall_s", 0), 3) for value in values],
        }
    return result


def main():
    global BIN, REPORT_DIR
    parser = argparse.ArgumentParser()
    parser.add_argument("--mib", type=int, default=64)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--bin-dir", type=Path)
    parser.add_argument("--report-dir", type=Path)
    parser.add_argument("--modes", nargs="+")
    parser.add_argument("--worker", nargs=4)
    args = parser.parse_args()
    if args.bin_dir:
        BIN = args.bin_dir.resolve()
    if args.report_dir:
        REPORT_DIR = args.report_dir.resolve()
    size = args.mib * 1024 * 1024
    if args.worker:
        mode, source, folder = args.worker[0], Path(args.worker[1]), Path(args.worker[2])
        expected = args.worker[3]
        print(json.dumps(worker(mode, source, folder, expected)))
        return 0

    modes = args.modes or ["v1", "buffered", "verified", "module-verified", "module-resume",
                           "gui-verified", "gui-resume", "strategy-preallocate", "strategy-kernel",
                           "strategy-async", "strategy-pipeline", "strategy-direct"]
    if not args.modes:
        if IS_WINDOWS:
            modes.extend(["robocopy", "robocopy-j"])
        else:
            modes.append("cp")

    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix=".turbo-phase7-"))
    rows = []
    try:
        source = folder / "phase7-fixture.bin"
        expected = payload(source, size)
        for repetition in range(args.repeats):
            for mode in modes:
                command = [sys.executable, str(Path(__file__).resolve()),
                           "--bin-dir", str(BIN), "--report-dir", str(REPORT_DIR),
                           "--worker", mode, str(source), str(folder), expected]
                if mode == "cp":
                    target = folder / f"cp-{time.time_ns()}"
                    started = time.perf_counter()
                    result = subprocess.run(["cp", str(source), str(target)])
                    wall = time.perf_counter() - started
                    row = {"wall_s": wall, "cpu_s": 0.0, "peak_rss_mib": 0.0,
                           "ok": result.returncode == 0 and target.is_file() and
                           digest(target) == expected, "state": "completed",
                           "strategy_used": "", "fallbacks": 0, "verified": 0,
                           "resumed": 0, "resumed_from": 0, "checkpoint_bytes": 0,
                           "first_wall_s": wall, "resume_wall_s": 0.0, "notes": ""}
                    target.unlink(missing_ok=True)
                else:
                    completed = subprocess.run(command, capture_output=True, text=True)
                    try:
                        row = json.loads(completed.stdout.strip().splitlines()[-1])
                    except (ValueError, IndexError):
                        row = {"wall_s": 0.0, "cpu_s": 0.0, "peak_rss_mib": 0.0,
                               "ok": False, "state": "worker error",
                               "notes": completed.stderr.strip()[-300:]}
                row["mode"] = mode
                row["repetition"] = repetition
                rows.append(row)
                print(json.dumps(row), flush=True)
        summary = {
            "generated": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "platform": platform.platform(),
            "python": platform.python_version(),
            "fixture_mib": args.mib,
            "repeats": args.repeats,
            "source_sha256": expected,
            "source_hash_after": digest(source),
            "note": ("same-volume, warm-cache local screen; not a physical device benchmark; "
                     "no strategy is promoted"),
            "modes": summarize(rows, modes, size),
            "rows": rows,
        }
        (REPORT_DIR / "report.json").write_text(json.dumps(summary, indent=2))
        print(json.dumps(summary["modes"], indent=2))
        print("report", REPORT_DIR / "report.json")
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
