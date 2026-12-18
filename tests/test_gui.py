"""Tk widget, lifecycle and native file/folder integration checks."""
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
if os.environ.get("TURBO_PYTHON_DIR"):
    sys.path.insert(0, os.environ["TURBO_PYTHON_DIR"])
from test_controller import FakeEngine
from ui.controller import TransferController

try:
    import tkinter as tk
except ImportError:
    tk = None
else:
    from ui.app import TurboTransferApp


class DashboardGUI(unittest.TestCase):
    def setUp(self):
        if tk is None:
            self.skipTest("tkinter unavailable")
        try:
            self.root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(str(error))
        self.addCleanup(self.root.destroy)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.source = self.folder / "notes.txt"
        self.source.write_bytes(b"transfer fixture")
        self.destination = self.folder / "copies"
        self.destination.mkdir()

    def app(self, engine=None):
        return TurboTransferApp(self.root, TransferController(engine), data_dir=self.folder / "state")

    def until(self, condition):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            self.root.update()
            if condition():
                return
            time.sleep(.01)
        self.fail("timed out waiting for dashboard update")

    def test_picker_theme_and_responsive_graph(self):
        app = self.app(FakeEngine())
        with patch("ui.app.filedialog.askopenfilename", return_value=str(self.source)):
            app._pick_file()
        with patch("ui.app.filedialog.askdirectory", return_value=str(self.destination)):
            app._pick_destination()
        self.assertEqual(Path(app._inputs()[1]), self.destination / "notes.txt")
        app.custom_name.set("archive.txt")
        self.assertEqual(Path(app._inputs()[1]), self.destination / "archive.txt")
        with patch("ui.app.filedialog.askdirectory", return_value=str(self.destination)):
            app._pick_folder()
        self.assertEqual(Path(app.source.get()), self.destination)
        self.assertFalse(app.advanced.winfo_manager())
        app.advanced_toggle.invoke()
        self.assertTrue(app.advanced.winfo_manager())
        app.retries.set("9")
        app._start()
        self.assertFalse(app.controller.busy)
        self.assertIn("0–5", app.notice.cget("text"))
        self.assertEqual([app.tabs.tab(t, "text") for t in app.tabs.tabs()],
                         ["Transfer", "History", "Devices", "Settings"])
        old = app.graph.cget("background")
        app.theme.set("Light")
        self.root.update()
        self.assertNotEqual(old, app.graph.cget("background"))
        for width, height in ((1150, 740), (660, 490)):
            self.root.geometry(f"{width}x{height}")
            self.root.update()
            self.assertGreater(app.graph.winfo_width(), 220)
            self.assertLessEqual(app.graph.winfo_rootx() + app.graph.winfo_width(),
                                 self.root.winfo_rootx() + self.root.winfo_width())
            self.assertLessEqual(app.start_button.winfo_rooty() + app.start_button.winfo_height(),
                                 self.root.winfo_rooty() + self.root.winfo_height())

    def start(self, app):
        app.source.set(str(self.source))
        app.destination.set(str(self.destination))
        app._start()

    def test_pause_resume_and_cancel_are_recorded(self):
        app = self.app(FakeEngine(total=1000, step=10, delay=.02))
        self.start(app)
        self.until(lambda: app.controller.snapshot.state == "copying")
        app.pause_button.invoke()
        self.until(lambda: app.pause_button.cget("text") == "Resume" and
                   app.controller.snapshot.state == "paused")
        self.assertTrue(app.start_button.instate(["disabled"]))
        self.assertTrue(app.cancel_button.instate(["!disabled"]))
        app.pause_button.invoke()
        self.until(lambda: app.pause_button.cget("text") == "Pause" and
                   app.controller.snapshot.state == "copying")
        app.cancel_button.invoke()
        self.until(lambda: len(app.history_table.get_children()) == 2)
        self.assertEqual(app.controller.snapshot.state, "cancelled")
        self.assertIn("Cancelled", app.status.cget("text"))

    def test_rapid_pause_resume_cycles_keep_one_worker(self):
        app = self.app(FakeEngine(total=1000, step=10, delay=.02))
        self.start(app)
        for _ in range(3):
            self.until(lambda: app.controller.snapshot.state == "copying" and
                       app.pause_button.instate(["!disabled"]))
            app.pause_button.invoke()
            app.pause_button.invoke()
            self.until(lambda: app.controller.snapshot.state == "paused" and
                       app.pause_button.cget("text") == "Resume")
            app.pause_button.invoke()
            app.pause_button.invoke()
            self.until(lambda: app.controller.snapshot.state == "copying" and
                       app.pause_button.cget("text") == "Pause")
            self.assertEqual(app.pause_button.cget("text"), "Pause")
        app.cancel_button.invoke()
        self.until(lambda: app.controller.snapshot.state == "cancelled")
        self.assertFalse(app.controller.busy)

    def test_close_releases_a_paused_folder_worker(self):
        plan = dict(valid=True, bytes=1000, files=2, source_is_directory=True,
                    strategy="buffered", chunk_kib=4096, preallocate=False, allow_fallback=True)
        engine = FakeEngine(plan_result=plan, files=2, total=1000, step=10, delay=.02)
        app = self.app(engine)
        self.start(app)
        self.until(lambda: app.controller.snapshot.state == "copying")
        app.pause_button.invoke()
        self.until(lambda: app.pause_button.cget("text") == "Resume" and
                   app.controller.snapshot.state == "paused")
        self.assertTrue(app.controller.busy)
        with patch("ui.app.messagebox.askyesno", return_value=True):
            app._on_close()
        deadline = time.monotonic() + 4
        while app.controller.busy and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertFalse(app.controller.busy, "closing while paused must wake the worker")
        self.assertEqual(app.controller.snapshot.state, "cancelled")
        self.assertTrue(app._closing)

    def test_branding_assets_and_logo_load(self):
        from ui import branding
        for name in ("logo.svg", "logo.png", "icon.png", "icon.ico", "logo-32.png", "logo-48.png"):
            self.assertTrue(branding.path(name).is_file(), f"missing asset {name}")
        app = self.app(FakeEngine())
        self.assertIsNotNone(app._brand_icon)
        self.assertIsNotNone(app._brand_logo)
        self.assertIsNotNone(app._about_logo)
        self.assertIn("Version", app.about_text.master.winfo_children()[1].cget("text"))

    def test_paused_theme_switch_and_compact_controls(self):
        app = self.app(FakeEngine(total=1000, step=10, delay=.02))
        self.start(app)
        self.until(lambda: app.controller.snapshot.state == "copying")
        app.pause_button.invoke()
        self.until(lambda: app.pause_button.cget("text") == "Resume" and
                   app.controller.snapshot.state == "paused" and
                   app.pause_button.instate(["!disabled"]))
        for theme in ("Light", "Dark"):
            app.theme.set(theme)
            self.root.update()
            self.assertIsNotNone(app._brand_logo)
            self.assertEqual(app.pause_button.cget("text"), "Resume")
            self.assertTrue(app.pause_button.instate(["!disabled"]))
            self.assertTrue(app.start_button.instate(["disabled"]))
            self.assertTrue(app.cancel_button.instate(["!disabled"]))
        self.root.geometry("660x490")
        self.root.update()
        self.assertTrue(app.pause_button.winfo_ismapped())
        self.assertLessEqual(app.pause_button.winfo_rooty() + app.pause_button.winfo_height(),
                             self.root.winfo_rooty() + self.root.winfo_height())
        app.tabs.select(3)
        self.root.update()
        self.assertTrue(app.about_logo.winfo_ismapped())
        self.assertIn("Version", app.about_text.master.winfo_children()[1].cget("text"))
        app.pause_button.invoke()
        self.until(lambda: app.controller.snapshot.state == "copying" and
                   app.pause_button.cget("text") == "Pause")
        app.cancel_button.invoke()
        self.until(lambda: app.controller.snapshot.state == "cancelled")

    def test_smart_panel_automatic_manual_and_lock(self):
        plan = dict(
            valid=True, bytes=1000, files=1, strategy="buffered",
            reason="USB flash storage destination; the write path is the likely limit.",
            selection={"candidates": [], "profile_status": "missing"},
            smart_config={
                "valid": True, "source_class_label": "NVMe SSD",
                "destination_class_label": "USB flash storage",
                "source_filesystem": "NTFS", "destination_filesystem": "exFAT",
                "workload": "cross-device", "bottleneck": "destination-write",
                "destination_bus": "usb", "strategy": "buffered", "level": "supported",
                "chunk_kib": 1024, "preallocate": False, "buffered_fallback": True,
                "chunk_evidence": False, "preallocate_evidence": False,
                "profile_status": "missing",
                "reason": "USB flash storage destination; the write path is the likely limit.",
            },
            capabilities={"destination": {"free_bytes": 1 << 40}},
        )
        engine = FakeEngine(plan_result=plan, total=1000, step=10, delay=.02)
        app = self.app(engine)
        app.source.set(str(self.source))
        app.destination.set(str(self.destination))
        self.until(lambda: bool(app._smart))
        self.assertEqual(app.smart_mode.get(), "Automatic")
        self.assertIn("NVMe SSD", app.smart_fields["source"].cget("text"))
        self.assertIn("USB flash storage", app.smart_fields["destination"].cget("text"))
        self.assertIn("1024", app.smart_fields["chunk"].cget("text"))
        self.assertIn("usb", app.smart_fields["connection"].cget("text"))
        self.assertIn("write path", app.smart_reason.cget("text"))
        self.assertTrue(app.strategy_box.instate(["disabled"]))
        self.assertTrue(app.reset_smart.instate(["!disabled"]))

        app.smart_mode.set("Manual")
        app._smart_mode_changed()
        app.strategy.set("Buffered")
        app.chunk_kib.set("512")
        other = self.folder / "other"
        other.mkdir()
        app.destination.set(str(other))
        self.until(lambda: app._smart.get("destination_filesystem") == "exFAT")
        self.assertEqual(app.smart_mode.get(), "Manual")
        self.assertEqual(app.chunk_kib.get(), "512")
        self.assertEqual(app.strategy.get(), "Buffered")

        app._start()
        self.until(lambda: app.controller.busy and engine.calls)
        self.assertTrue(app.strategy_box.instate(["disabled"]))
        self.assertTrue(app.reset_smart.instate(["disabled"]))
        self.assertFalse(engine.calls[0]["smart"])
        self.assertEqual(engine.calls[0]["chunk_kib"], 512)
        app.cancel_button.invoke()
        self.until(lambda: not app.controller.busy)
        app.smart_mode.set("Automatic")
        app._reset_smart()
        self.assertEqual(app.chunk_kib.get(), "1024")

    def test_graph_reuses_items_and_bounds_history(self):
        app = self.app(FakeEngine())
        self.root.update()
        for index in range(120):
            app.graph.samples.append((index / 10, index))
        app.graph.draw()
        original = app.graph.find_all()
        for index in range(120, 320):
            app.graph.samples.append((index / 10, index))
            app.graph.draw()
        self.assertEqual(len(app.graph.samples), 120)
        self.assertEqual(original, app.graph.find_all())

    def test_path_changes_discard_an_inflight_preview(self):
        entered, release = threading.Event(), threading.Event()
        class Delayed(FakeEngine):
            def plan(self, source, destination, *args, **kwargs):
                result = super().plan(source, destination, *args, **kwargs)
                if Path(destination).name == "first":
                    entered.set()
                    release.wait(4)
                result["smart_config"]["reason"] = Path(destination).name
                return result

        engine = Delayed()
        app = self.app(engine)
        app.source.set(str(self.source))
        app.destination.set(str(self.destination))
        app.custom_name.set("first")
        self.until(entered.is_set)
        for i in range(20):
            app.custom_name.set(f"next-{i}")
        release.set()
        self.until(lambda: app.smart_reason.cget("text") == "next-19")
        self.assertEqual(len(engine.plan_calls), 2)

    def test_smart_automatic_start_forwards_effective_request(self):
        engine = FakeEngine(total=1000, step=10, delay=.02)
        app = self.app(engine)
        self.start(app)
        self.until(lambda: app.controller.busy and engine.calls)
        call = engine.calls[0]
        self.assertFalse(call["smart"])
        self.assertEqual(call["strategy"], "buffered")
        self.assertEqual(call["chunk_kib"], 4096)
        self.until(lambda: app.pause_button.instate(["!disabled"]))
        app.pause_button.invoke()
        self.until(lambda: app.pause_button.cget("text") == "Resume" and not app.controller.busy)
        engine.plan_result = dict(valid=True, strategy="direct", chunk_kib=512,
                                  preallocate=True, bytes=1000, files=1)
        app.pause_button.invoke()
        self.until(lambda: len(engine.calls) == 2)
        for key in ("strategy", "chunk_kib", "preallocate", "allow_fallback", "verify", "resume"):
            self.assertEqual(engine.calls[0][key], engine.calls[1][key], key)
        app.cancel_button.invoke()
        self.until(lambda: not app.controller.busy)

    def test_smart_locking_when_paused_and_manual_no_flicker(self):
        plan = dict(
            valid=True, bytes=1000, files=1, strategy="buffered",
            reason="NVMe SSD to USB flash",
            selection={"candidates": [], "profile_status": "missing"},
            smart_config={
                "valid": True, "source_class_label": "NVMe SSD",
                "destination_class_label": "USB flash storage",
                "source_filesystem": "NTFS", "destination_filesystem": "exFAT",
                "workload": "cross-device", "bottleneck": "destination-write",
                "source_bus": "nvme", "destination_bus": "usb",
                "strategy": "buffered", "level": "supported",
                "chunk_kib": 1024, "preallocate": False, "buffered_fallback": True,
                "chunk_evidence": False, "preallocate_evidence": False,
                "profile_status": "missing",
                "reason": "NVMe SSD to USB flash",
            },
            capabilities={
                "source": {"filesystem": "NTFS", "total_bytes": 1 << 40, "free_bytes": 1 << 39},
                "destination": {"filesystem": "exFAT", "total_bytes": 1 << 38, "free_bytes": 1 << 37},
            },
        )
        engine = FakeEngine(plan_result=plan, total=1000, step=10, delay=.02)
        app = self.app(engine)
        app.source.set(str(self.source))
        app.destination.set(str(self.destination))
        self.until(lambda: bool(app._smart))
        app.advanced_toggle.invoke()
        retries_box = [w for w, _ in app._controls if w.winfo_class() == "TSpinbox"][1]
        self.assertTrue(retries_box.instate(["!disabled"]))
        self.assertTrue(app.strategy_box.instate(["disabled"]))

        app.smart_mode.set("Manual")
        app._smart_mode_changed()
        app.chunk_kib.set("512")
        self.assertIn("NVMe SSD", app.smart_fields["source"].cget("text"))

        app._start()
        self.until(lambda: app.controller.snapshot.state == "copying" and
                   app.pause_button.instate(["!disabled"]))
        app.pause_button.invoke()
        self.until(lambda: app.controller.snapshot.state == "paused" and not app.controller.busy)
        for widget, _ in app._controls:
            self.assertTrue(widget.instate(["disabled"]), f"{widget} must lock while paused")
        app._apply_automatic_values({"chunk_kib": 4096, "preallocate": True})
        app._reset_smart()
        self.assertEqual(app.smart_mode.get(), "Manual")
        self.assertEqual(app.chunk_kib.get(), "512")
        app.cancel_button.invoke()
        self.until(lambda: app._recorded and app.controller.snapshot.state == "cancelled" and
                   not app.controller.busy)
        self.assertEqual(app.bar["value"], 0)
        self.assertEqual(app.percent.cget("text"), "0%")

    def test_manual_invalid_plan_shows_smart_error_and_devices(self):
        plan = dict(
            valid=False,
            error="direct I/O unavailable",
            capabilities={
                "source": {"filesystem": "NTFS", "total_bytes": 1 << 40, "free_bytes": 1 << 39},
                "destination": {"filesystem": "exFAT", "total_bytes": 1 << 38, "free_bytes": 1 << 37},
            },
            smart_config={
                "valid": False, "error": "direct I/O unavailable",
                "source_class_label": "NVMe SSD",
                "destination_class_label": "USB flash storage",
                "source_filesystem": "NTFS", "destination_filesystem": "exFAT",
                "workload": "cross-device", "bottleneck": "destination-write",
                "source_bus": "nvme", "destination_bus": "usb",
            },
        )
        app = self.app(FakeEngine(plan_result=plan))
        app.smart_mode.set("Manual")
        app._smart_mode_changed()
        app.source.set(str(self.source))
        app.destination.set(str(self.destination))
        self.until(lambda: "direct I/O unavailable" in app.smart_reason.cget("text"))
        self.assertIn("NVMe SSD", app.smart_fields["source"].cget("text"))
        self.assertIn("USB flash storage", app.smart_fields["destination"].cget("text"))

    def test_tab_switch_defers_graph_redraw_and_shutdown_cancels_timer(self):
        app = self.app(FakeEngine())
        self.root.update()
        app.tabs.select(1)
        self.root.update()
        app.controller._publish({
            "kind": "progress", "state": "copying", "bytes_done": 100, "bytes_total": 1000,
            "sample_bps": 5000.0, "sampled_at": time.monotonic(),
        })
        self.until(lambda: app._graph_dirty)
        app.tabs.select(0)
        self.root.update()
        self.assertFalse(app._graph_dirty)
        self.assertEqual(len(app.graph.samples), 1)
        shut_root = tk.Tk()
        shut_app = TurboTransferApp(shut_root, TransferController(FakeEngine()),
                                    data_dir=self.folder / "shut_state")
        shut_root.update()
        self.assertIsNotNone(shut_app._after)
        shut_root.destroy()
        self.assertTrue(shut_app._closing)
        self.assertIsNone(shut_app._after)

    def test_paused_file_cancel_discards_checkpoint(self):
        try:
            import turbotransfer as native
        except ImportError:
            if os.environ.get("TURBO_PYTHON_DIR"):
                raise
            self.skipTest("optional native module unavailable")
        release = threading.Event()

        class Gate:
            plan = staticmethod(native.plan)
            inspect_checkpoint = staticmethod(native.inspect_checkpoint)
            discard_checkpoint = staticmethod(native.discard_checkpoint)

            def copy(self, *args, **kwargs):
                forward = args[-3]

                def observe(update):
                    forward(update)
                    if update["phase"] == "copying":
                        if not release.is_set():
                            if update["bytes_done"]:
                                release.wait(5)
                            else:
                                time.sleep(.06)
                        if release.is_set():
                            time.sleep(.03)

                return native.copy(*args[:-3], observe, *args[-2:], **kwargs)

        app = self.app(Gate())
        self.source.write_bytes(bytes(range(256)) * 8192)
        app.chunk_kib.set("1")
        self.start(app)
        self.until(lambda: app.controller.snapshot.bytes_done > 0 and
                   app.pause_button.instate(["!disabled"]))
        app.pause_button.invoke()
        release.set()
        self.until(lambda: app.pause_button.cget("text") == "Resume" and
                   app.controller.snapshot.state == "paused")
        target = self.destination / self.source.name
        self.assertTrue(native.inspect_checkpoint(str(self.source), str(target))["present"])
        app.cancel_button.invoke()
        self.until(lambda: app.controller.snapshot.state == "cancelled" and
                   not app.controller.busy and
                   "discarded" in app.notice.cget("text").lower())
        self.assertFalse(native.inspect_checkpoint(str(self.source), str(target))["present"])
        self.assertFalse(target.exists())
        self.assertFalse(list(self.destination.glob(".turbotransfer-*")))
        self.assertIn("discarded", app.notice.cget("text").lower())

    def test_native_completion_collision_and_summary(self):
        try:
            import turbotransfer
        except ImportError:
            if os.environ.get("TURBO_PYTHON_DIR"):
                raise
            self.skipTest("optional native module unavailable")
        app = self.app(turbotransfer)
        self.start(app)
        self.until(lambda: len(app.history_table.get_children()) == 1)
        self.assertEqual(app.history_info.cget("text"), "1 local record")
        target = self.destination / self.source.name
        self.assertEqual(target.read_bytes(), b"transfer fixture")
        self.assertEqual(app.controller.snapshot.files_done, 1)
        self.assertEqual(app.controller.snapshot.verification, "Verified")
        self.assertGreater(app.controller.snapshot.end_to_end_bps, 0)
        app._new_transfer()
        self.source.write_bytes(b"must never replace target")
        self.start(app)
        self.until(lambda: len(app.history_table.get_children()) == 2)
        self.assertEqual(app.history_info.cget("text"), "2 local records")
        self.assertEqual(target.read_bytes(), b"transfer fixture")
        self.assertEqual(app.controller.snapshot.state, "failed")
        self.assertIn("exists", app.controller.snapshot.message)

    def test_native_file_and_tree_resume_finish_exactly_once(self):
        try:
            import turbotransfer as native
        except ImportError:
            if os.environ.get("TURBO_PYTHON_DIR"):
                raise
            self.skipTest("optional native module unavailable")

        # Hold one real native callback so even on a fast disk Tk gets a turn
        # with the copy in progress. All bytes, checkpoints and outcomes are native.
        release = threading.Event()
        class Gate:
            plan = staticmethod(native.plan)
            inspect_checkpoint = staticmethod(native.inspect_checkpoint)

            def copy(self, *args, **kwargs):
                forward = args[-3]
                def observe(update):
                    forward(update)
                    if update["phase"] == "copying":
                        if not release.is_set():
                            if update["bytes_done"]:
                                release.wait(5)
                            else:
                                time.sleep(.06)
                        if release.is_set():
                            time.sleep(.03)
                return native.copy(*args[:-3], observe, *args[-2:], **kwargs)

        app = self.app(Gate())
        self.source.write_bytes(bytes(range(256)) * 256)
        tree = self.folder / "tree"
        tree.mkdir()
        (tree / "child").write_bytes(b"folder fixture" * 4096)
        for source, relative in ((self.source, Path("notes.txt")), (tree, Path("tree/child"))):
            release.clear()
            app.source.set(str(source))
            app.destination.set(str(self.destination))
            app.chunk_kib.set("1")
            app._start()
            self.until(lambda: app.controller.snapshot.bytes_done > 0 and
                       app.pause_button.instate(["!disabled"]))
            app.pause_button.invoke()
            release.set()
            self.until(lambda: app.pause_button.cget("text") == "Resume" and
                       app.pause_button.instate(["!disabled"]) and
                       app.controller.snapshot.state == "paused")
            if source == self.source:
                self.assertGreater(app.controller.snapshot.bytes_done, 0)
                self.assertTrue(app.start_button.instate(["disabled"]))
            app.pause_button.invoke()
            self.until(lambda: app._recorded and app.controller.snapshot.state == "completed")
            self.assertEqual(app.controller.snapshot.verification, "Verified")
            if source == self.source:
                self.assertTrue(app.controller.snapshot.resumed)
                self.assertGreater(app.controller.snapshot.resumed_from, 0)
            self.assertEqual((self.destination / relative).read_bytes(),
                             (tree / "child" if source == tree else source).read_bytes())
            app._new_transfer()

    def test_native_device_preview_and_reported_fallback(self):
        try:
            import turbotransfer as native
        except ImportError:
            if os.environ.get("TURBO_PYTHON_DIR"):
                raise
            self.skipTest("optional native module unavailable")
        app = self.app(native)
        app.source.set(str(self.source))
        app.destination.set(str(self.destination))
        app.smart_mode.set("Manual")
        app.strategy.set("Direct I/O")
        app.allow_fallback.set(True)
        self.until(lambda: "free of" in app.volume.cget("text"))
        self.assertIn("Alignment", app.device_labels["destination"].cget("text"))
        self.assertIn("profile", app.profile.cget("text").lower())
        app._start()
        self.until(lambda: app._recorded)
        self.assertTrue(app.controller.snapshot.fallback)
        self.assertEqual(app.controller.snapshot.strategy_used, "buffered")
        self.assertIn("Fallback", app.summary_note.cget("text"))
        self.assertIn("direct", app.summary_note.cget("text").lower())

    def test_native_smart_auto_manual_and_reset(self):
        try:
            import turbotransfer as native
        except ImportError:
            if os.environ.get("TURBO_PYTHON_DIR"):
                raise
            self.skipTest("optional native module unavailable")
        app = self.app(native)
        app.source.set(str(self.source))
        app.destination.set(str(self.destination))
        self.until(lambda: bool(app._smart))
        auto_chunk = str(app._smart["chunk_kib"])
        self.assertEqual(app.smart_mode.get(), "Automatic")
        self.assertEqual(app.chunk_kib.get(), auto_chunk)
        self.assertNotIn("Select", app.smart_fields["source"].cget("text"))
        self.assertNotIn("Select", app.smart_fields["destination"].cget("text"))

        app.smart_mode.set("Manual")
        app._smart_mode_changed()
        app.chunk_kib.set("512")
        second = self.folder / "second"
        second.mkdir()
        app.destination.set(str(second))
        self.until(lambda: app._smart.get("mode") == "manual" and
                   "Manual configuration" in app.smart_reason.cget("text"))
        self.assertEqual(app.chunk_kib.get(), "512")

        app.reset_smart.invoke()
        self.until(lambda: app._smart.get("mode") == "automatic")
        self.assertEqual(app.smart_mode.get(), "Automatic")
        self.assertEqual(app.chunk_kib.get(), auto_chunk)

    def test_rc_version_repeated_transfers_and_layout_stress(self):
        from ui.app import APP_VERSION
        self.assertEqual(APP_VERSION, "1.0.0-rc.2")
        engine = FakeEngine(total=500, step=50, delay=.01)
        app = self.app(engine)
        about_subtitle = app.about_text.master.winfo_children()[1].cget("text")
        self.assertIn("1.0.0-rc.2", about_subtitle)
        self.assertNotIn("Phase 6C", about_subtitle)

        for index in range(3):
            for i in range(6):
                app.custom_name.set(f"tmp-{index}-{i}")
            app.source.set(str(self.source))
            app.destination.set(str(self.destination))
            app.custom_name.set(f"run-{index}.bin")
            app.theme.set("Light" if index % 2 else "Dark")
            width, height = (660, 490) if index % 2 else (1100, 740)
            self.root.geometry(f"{width}x{height}")
            app.tabs.select(index % 4)
            self.root.update()
            app.tabs.select(0)
            self.root.update()
            app._start()
            self.until(lambda: app._recorded and app.controller.snapshot.state == "completed")
            self.assertEqual(len(app.history_table.get_children()), index + 1)
            self.assertLessEqual(len(app.graph.samples), 120)
            app._new_transfer()
            self.assertEqual(app.controller.snapshot.state, "idle")
            self.assertTrue(app.start_button.instate(["disabled"]))

    def test_bug_001_002_007_focus_icon_and_above_fold_layout(self):
        self.root.geometry("1090x800")
        app = self.app(FakeEngine())
        self.root.update()
        canvas = app.pages["Transfer"].canvas
        cy0 = canvas.winfo_rooty()
        cy1 = cy0 + canvas.winfo_height()
        smart_card = app.smart_reason.master
        if self.root.winfo_height() >= 790:
            self.assertLessEqual(smart_card.winfo_rooty() + smart_card.winfo_height(), cy1 + 5)
        else:
            self.assertLessEqual(app.smart_reason.winfo_rooty() + app.smart_reason.winfo_height(), cy1 + 5)

        for entry in (app.source_entry, app.destination_entry):
            entry.focus_set()
            self.root.update()
            self.assertEqual(canvas.yview()[0], 0.0)
            self.assertGreaterEqual(entry.winfo_rooty(), cy0)
            self.assertLessEqual(entry.winfo_rooty() + entry.winfo_height(), cy1)

        if os.name == "nt":
            import ctypes
            u32 = ctypes.windll.user32
            u32.SendMessageW.restype = ctypes.c_void_p
            hwnd = int(self.root.wm_frame(), 16)
            self.assertTrue(u32.SendMessageW(hwnd, 0x7F, 0, 0), "ICON_SMALL must be non-null")
            self.assertTrue(u32.SendMessageW(hwnd, 0x7F, 1, 0), "ICON_BIG must be non-null")

    def test_bug_003_004_simulated_stalls_2_10_30_60s_and_graph_gaps(self):
        from ui.controller import FLUSHING_CHECKPOINT, SAVING_CHECKPOINT, Snapshot
        now = [100.0]
        app = self.app(FakeEngine())
        self.root.update()
        # Add pre-stall samples and a 60s gap post-stall sample
        app.graph.samples.extend([(98.0, 20_000_000.0), (99.0, 25_000_000.0), (160.0, 18_000_000.0)])
        app.graph.draw()
        self.assertEqual(len(app.graph.samples), 3)
        self.assertIn("stall gap", app.graph.itemcget(app.graph._text["span"], "text"))

        with patch("ui.app.time.monotonic", side_effect=lambda: now[0]):
            for wait_s, state, expected_status, expected_rate in (
                (2.0, "copying", "Waiting for storage (2 s)", "Waiting…"),
                (10.0, "copying", "Waiting for storage (10 s)", "Waiting…"),
                (30.0, FLUSHING_CHECKPOINT, "Flushing checkpoint (30 s)", "Flushing…"),
                (60.0, FLUSHING_CHECKPOINT, "Flushing checkpoint (60 s)", "Flushing…"),
            ):
                now[0] = 200.0 + wait_s
                snap = Snapshot(
                    state=state,
                    bytes_done=512 * 1024 * 1024,
                    bytes_total=1024 * 1024 * 1024,
                    started=190.0,
                    sampled_at=199.0,
                    last_progress_at=200.0,
                    average_bps=13_300_000.0,
                    peak_bps=24_500_000.0,
                    samples=((198.0, 20_000_000.0), (199.0, 24_500_000.0)),
                )
                app._render(snap)
                self.assertIn(expected_status, app.status.cget("text"))
                self.assertEqual(app.metrics["Current"].cget("text"), expected_rate)
                self.assertEqual(app.metrics["Copy ETA"].cget("text"), "Recalculating…")
                self.assertNotEqual(app.metrics["Copy average"].cget("text"), "—")
                self.assertNotEqual(app.metrics["Sampled peak"].cget("text"), "—")

            save_snap = Snapshot(
                state=SAVING_CHECKPOINT, bytes_done=512 * 1024 * 1024,
                bytes_total=1024 * 1024 * 1024, started=190.0, last_progress_at=260.0,
            )
            now[0] = 260.1
            app._render(save_snap)
            self.assertEqual(app.status.cget("text"), "Saving checkpoint")

            # Pending cancel status during active transfer
            with patch.object(type(app.controller), "busy", property(lambda self: True)):
                app._pending_action = "cancel"
                app._render(save_snap)
                self.assertIn("Cancel pending", app.status.cget("text"))
                app._pending_action = ""


if __name__ == "__main__":
    result = unittest.main(exit=False).result
    if result.testsRun and len(result.skipped) == result.testsRun:
        sys.exit(77)
    sys.exit(0 if result.wasSuccessful() else 1)
