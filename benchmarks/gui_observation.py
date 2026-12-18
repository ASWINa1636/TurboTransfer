"""Fresh-process Tk/controller observations on disposable local NVMe/SATA SSD data."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), os.environ.get("TURBO_PYTHON_DIR", str(ROOT / "build/phase6-py/python"))]


def observe(mode, source, folder, expected):
    started = time.perf_counter()
    import psutil
    import turbotransfer as native
    from ui.controller import TransferController

    process = psutil.Process()
    row = {}
    target = folder / source.name
    if mode == "controller":
        transfer = TransferController(native)
        cpu = time.process_time()
        begin = time.perf_counter()
        transfer.start(str(source), str(target), verify=True, resume=True, smart=True, chunk_kib=0)
        while transfer.busy:
            transfer.drain()
            time.sleep(.005)
        snapshot = transfer.snapshot
    else:
        import tkinter as tk
        from ui.app import TurboTransferApp

        class Engine:
            plan = staticmethod(native.plan)
            inspect_checkpoint = staticmethod(native.inspect_checkpoint)
            discard_checkpoint = staticmethod(native.discard_checkpoint)

            def copy(self, *args, **kwargs):
                forward = args[-3]

                def progress(update):
                    forward(update)
                    if mode == "controls" and update["phase"] == "copying":
                        time.sleep(.06)
                return native.copy(*args[:-3], progress, *args[-2:], **kwargs)

        root = tk.Tk()
        app = TurboTransferApp(root, TransferController(Engine()), data_dir=folder / "state")
        root.update()
        row["startup_ms"] = 1000 * (time.perf_counter() - started)
        idle_cpu = time.process_time()
        idle_start = time.perf_counter()
        root.after(1000, root.quit)
        root.mainloop()
        row["idle_cpu_pct_one_core"] = 100 * (time.process_time() - idle_cpu) / (time.perf_counter() - idle_start)
        for label, change in (("tab", lambda i: app.tabs.select(i % 4)),
                              ("resize", lambda i: root.geometry(f"{850 + 250 * (i % 2)}x720"))):
            times = []
            for i in range(12):
                before = time.perf_counter()
                change(i)
                root.update()
                times.append(1000 * (time.perf_counter() - before))
            row[label + "_ms"] = times
        app.tabs.select(0)
        app.source.set(str(source))
        app.destination.set(str(folder))
        if mode == "controls":
            app.smart_mode.set("Manual")
            app.strategy.set("Buffered")
            app.chunk_kib.set("256")
        actions = {}
        ticks = []
        last_tick = time.perf_counter()
        cpu = time.process_time()
        begin = time.perf_counter()
        app._start()

        def tick():
            nonlocal last_tick
            now = time.perf_counter()
            ticks.append((now - last_tick) * 1000)
            last_tick = now
            snap = app.controller.snapshot
            if snap.bytes_done and "first_native_ms" not in row:
                row["first_native_ms"] = (now - begin) * 1000
            if app.bar["value"] and "first_render_ms" not in row:
                row["first_render_ms"] = (now - begin) * 1000
            if mode == "controls":
                if "pause" not in actions and snap.bytes_done and app.pause_button.instate(["!disabled"]):
                    actions["pause"] = now
                    app.pause_button.invoke()
                elif "pause" in actions and "resume" not in actions and app.pause_button.cget("text") == "Resume":
                    row["pause_ms"] = (now - actions["pause"]) * 1000
                    actions["resume"] = now
                    app.pause_button.invoke()
                elif "resume" in actions and "cancel" not in actions and snap.state == "copying":
                    row["resume_ms"] = (now - actions["resume"]) * 1000
                    actions["cancel"] = now
                    app.cancel_button.invoke()
            if snap.state in ("completed", "cancelled", "failed") and app._recorded:
                if "cancel" in actions:
                    row["cancel_ms"] = (now - actions["cancel"]) * 1000
                root.quit()
            else:
                root.after(10, tick)
        root.after(10, tick)
        root.mainloop()
        snapshot = app.controller.snapshot
        row["tick_interval_ms"] = ticks
    row["wall_s"] = time.perf_counter() - begin
    row["cpu_s"] = time.process_time() - cpu
    memory = process.memory_info()
    row["peak_working_set_mib"] = memory.peak_wset / 2**20
    row["state"] = snapshot.state
    if mode == "controls":
        assert snapshot.state == "cancelled" and "cancel_ms" in row
        assert not target.exists() and not list(folder.glob(".turbotransfer-*"))
    else:
        assert snapshot.verification == "Verified" and snapshot.state == "completed"
        with target.open("rb") as output:
            assert hashlib.file_digest(output, "sha256").hexdigest() == expected
        row["sha256"] = expected
    if mode != "controller":
        root.destroy()
    return row


def main():
    if len(sys.argv) > 1:
        mode, source, folder, expected = sys.argv[1:]
        print(json.dumps(observe(mode, Path(source), Path(folder), expected)))
        return
    import turbotransfer as native

    base = ROOT / "build"
    volume = native.detect_volume(str(base))
    if (volume["device_class"] not in ("nvme_ssd", "sata_ssd") or volume["filesystem"] != "NTFS"
            or volume["free_bytes"] < 2**30 or not volume["device_id"] or volume["remote"]):
        raise SystemExit("Local Windows SSD preflight did not pass")
    report = Path(tempfile.mkdtemp(prefix="gui-observation-", dir=base)) / "report.json"
    rows = []
    with tempfile.TemporaryDirectory(prefix="gui-fixture-", dir=base) as name:
        workspace = Path(name)
        for size in (8, 128):
            source = workspace / f"{size}.bin"
            with source.open("xb") as fixture:
                for _ in range(size):
                    fixture.write(os.urandom(2**20))
                fixture.flush()
                os.fsync(fixture.fileno())
            with source.open("rb") as fixture:
                expected = hashlib.file_digest(fixture, "sha256").hexdigest()
            for repeat in range(3):
                modes = ["gui", "controller"]
                if repeat % 2:
                    modes.reverse()
                if size == 128 and repeat == 0:
                    modes.append("controls")
                for mode in modes:
                    with tempfile.TemporaryDirectory(dir=workspace) as output:
                        result = subprocess.run(
                            [sys.executable, __file__, mode, str(source), output, expected],
                            capture_output=True, text=True, timeout=90)
                        if result.returncode:
                            raise RuntimeError(result.stderr or result.stdout)
                        row = json.loads(result.stdout)
                        rows.append(dict(mode=mode, mib=size, repeat=repeat, **row))
                        report.write_text(json.dumps(dict(volume=volume, rows=rows), indent=2))
            with source.open("rb") as fixture:
                assert hashlib.file_digest(fixture, "sha256").hexdigest() == expected
    print(report)


if __name__ == "__main__":
    main()
