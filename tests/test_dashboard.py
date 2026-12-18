"""Phase 6B controller and local history regressions, independent of a display."""
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ui import controller
from test_controller import FakeEngine, wait_terminal


class DashboardTests(unittest.TestCase):
    def test_folder_target_preserves_name_and_rejects_escape(self):
        self.assertTrue(hasattr(controller, "destination_path"))
        resolve = controller.destination_path
        for source in ("in/report.pdf", "in/photos"):
            self.assertEqual(Path(resolve(source, "output", "")), Path("output") / Path(source).name)
        self.assertEqual(Path(resolve("in/report.pdf", "output", "copy.pdf")), Path("output/copy.pdf"))
        invalid = ["..", ".", "/outside", "../escape", "dir/file"]
        if os.name == "nt":
            invalid.extend([r"dir\file", "C:escape", "CON", "file:stream"])
        else:
            self.assertEqual(Path(resolve("source", "output", "10:30")), Path("output/10:30"))
        for name in invalid:
            with self.subTest(name=name), self.assertRaises(ValueError):
                resolve("source", "output", name)

    def test_resumed_bytes_and_durability_time_do_not_inflate_rates(self):
        now = [10.0]
        class Measured(FakeEngine):
            def copy(self, *args, **kwargs):
                progress = args[-3]
                for phase, offset, timestamp in [
                    ("copying", 800, 11), ("copying", 900, 12), ("flushing", 1000, 13),
                    ("publishing", 1000, 15), ("verifying", 1000, 16),
                ]:
                    now[0] = timestamp
                    progress(dict(phase=phase, bytes_done=offset, bytes_total=1000,
                                  current="src", files_total=1, files_done=0))
                now[0] = 20
                return dict(bytes=1000, files=1, resumed=True, resumed_from=800, verified=True,
                            strategy_used="buffered")

        transfer = controller.TransferController(engine=Measured(total=1000), queue_size=1)
        with patch("ui.controller.time.monotonic", side_effect=lambda: now[0]):
            transfer.start("src", "dst", verify=True, resume=True)
            transfer._thread.join(2)
        summary = transfer.snapshot
        self.assertEqual(summary.files_done, 1)
        self.assertEqual(summary.bytes_done, 1000)
        self.assertEqual(summary.elapsed_seconds, 10)
        # Copy starts at 11 and reaches publication at 15 after flushing.
        self.assertEqual(summary.average_bps, 50)
        self.assertEqual(summary.peak_bps, 100)
        self.assertEqual(summary.end_to_end_bps, 20)
        self.assertEqual(summary.verification, "Verified")
        self.assertIsNone(summary.eta_seconds)
        lifecycle = [e["kind"] for e in transfer.drain() if e["kind"] != "progress"]
        self.assertEqual(lifecycle, ["planned", "finished"])

    def test_failed_partial_tree_uses_native_counts_and_no_verified_rate(self):
        transfer = controller.TransferController(FakeEngine(files=3, outcome_errors=1,
            first_error="permission denied"))
        transfer.start("src", "dst", verify=True)
        wait_terminal(transfer)
        self.assertEqual(transfer.snapshot.files_done, 3)
        self.assertIsNone(transfer.snapshot.end_to_end_bps)
        self.assertEqual(transfer.snapshot.state, controller.FAILED)

    def test_tree_pause_continues_same_run(self):
        from test_controller import wait_state
        plan = dict(valid=True, bytes=100, files=2, source_is_directory=True)
        engine = FakeEngine(plan_result=plan, files=2, total=100, step=5, delay=.01)
        transfer = controller.TransferController(engine)
        transfer.start("tree", "dst", verify=True, resume=True)
        wait_state(transfer, controller.COPYING)
        self.assertTrue(transfer.pause())
        wait_state(transfer, controller.PAUSED)
        self.assertTrue(transfer.busy)
        self.assertTrue(transfer.continue_tree())
        wait_terminal(transfer)
        self.assertEqual(len(engine.calls), 1)
        self.assertEqual(transfer.snapshot.files_done, 2)
        self.assertEqual(transfer.snapshot.verification, "Verified")

    def test_cancel_paused_tree_releases_the_worker(self):
        from test_controller import wait_state
        plan = dict(valid=True, bytes=100, files=2, source_is_directory=True)
        engine = FakeEngine(plan_result=plan, files=2, total=100, step=5, delay=.01)
        transfer = controller.TransferController(engine)
        transfer.start("tree", "dst", verify=True, resume=True)
        wait_state(transfer, controller.COPYING)
        self.assertTrue(transfer.pause())
        wait_state(transfer, controller.PAUSED)
        self.assertTrue(transfer.busy)
        self.assertTrue(transfer.cancel())
        deadline = time.monotonic() + 3
        while transfer.busy and time.monotonic() < deadline:
            transfer.drain()
            time.sleep(.005)
        self.assertFalse(transfer.busy, "a paused folder must not hold off cancellation")
        self.assertEqual(transfer.snapshot.state, controller.CANCELLED)
        self.assertEqual(len(engine.calls), 1)

    def test_same_file_resume_includes_prior_elapsed_time(self):
        from test_controller import wait_state
        engine = FakeEngine(total=50, step=2, delay=.01)
        transfer = controller.TransferController(engine)
        transfer.start("src", "dst", resume=True)
        wait_state(transfer, controller.COPYING)
        started = transfer.snapshot.started
        transfer.pause()
        wait_terminal(transfer)
        transfer.start("src", "dst", resume=True)
        wait_terminal(transfer)
        self.assertEqual(transfer.snapshot.started, started)
        self.assertEqual(transfer.snapshot.end_to_end_bps, 50 / transfer.snapshot.elapsed_seconds)

    def test_paused_discard_runs_off_the_caller_thread(self):
        from test_controller import wait_state
        class Discard(FakeEngine):
            caller = None

            def discard_checkpoint(self, *args):
                self.caller = threading.get_ident()
                return super().discard_checkpoint(*args)

        engine = Discard(total=100, step=1)
        transfer = controller.TransferController(engine)
        transfer.start("src", "dst", resume=True)
        wait_state(transfer, controller.COPYING)
        transfer.pause()
        wait_terminal(transfer)
        transfer.cancel()
        wait_terminal(transfer)
        self.assertIsNotNone(engine.caller)
        self.assertNotEqual(engine.caller, threading.get_ident())

    def test_cancel_during_plan_does_not_enter_copy(self):
        entered, release = threading.Event(), threading.Event()
        class SlowPlan(FakeEngine):
            def plan(self, *args, **kwargs):
                entered.set()
                release.wait(3)
                return super().plan(*args, **kwargs)
        engine = SlowPlan()
        transfer = controller.TransferController(engine)
        transfer.start("src", "dst")
        self.assertTrue(entered.wait(2))
        transfer.cancel()
        release.set()
        wait_terminal(transfer)
        self.assertEqual(engine.calls, [])
        self.assertEqual(transfer.snapshot.state, controller.CANCELLED)

    def test_tree_pause_cancel_accounts_for_paused_time(self):
        from test_controller import wait_state
        plan = dict(valid=True, bytes=100, files=2, source_is_directory=True)
        engine = FakeEngine(plan_result=plan, files=2, total=100, step=5, delay=.01)
        transfer = controller.TransferController(engine)
        transfer.start("tree", "dst", resume=True)
        wait_state(transfer, controller.COPYING)
        self.assertTrue(transfer.pause())
        wait_state(transfer, controller.PAUSED)
        time.sleep(0.15)
        self.assertTrue(transfer.cancel())
        wait_terminal(transfer)
        self.assertFalse(transfer.busy)
        self.assertEqual(transfer.snapshot.state, controller.CANCELLED)
        self.assertGreaterEqual(transfer.snapshot.paused_seconds, 0.10)
        self.assertGreater(transfer.snapshot.wall_seconds, transfer.snapshot.elapsed_seconds)

    def test_metadata_survives_restart_and_retention_is_bounded(self):
        from ui import store
        with tempfile.TemporaryDirectory() as folder:
            local = store.LocalState(Path(folder))
            transfer = controller.TransferController(FakeEngine(delay=0))
            transfer.start("sensitive-source-name", "dst", verify=True)
            wait_terminal(transfer)
            for _ in range(store.HISTORY_LIMIT + 2):
                local.record(transfer.snapshot)
            local.set_theme("Light")
            reopened = store.LocalState(Path(folder))
            rows = reopened.history()
            self.assertEqual(len(rows), store.HISTORY_LIMIT)
            self.assertEqual(rows[0]["verification"], "Verified")
            self.assertEqual(rows[0]["size"], 8)
            self.assertEqual(reopened.theme(), "Light")
            self.assertNotIn("sensitive-source-name", str(rows))

    def test_stall_phases_and_last_progress_at_track_waiting_time(self):
        now = [50.0]

        class StallEngine(FakeEngine):
            def copy(self, *args, **kwargs):
                progress = args[-3]
                progress(dict(phase="copying", bytes_done=100, bytes_total=1000,
                              current="f", files_total=1, files_done=0))
                now[0] += 10.0
                progress(dict(phase="flushing_checkpoint", bytes_done=100, bytes_total=1000,
                              current="f", files_total=1, files_done=0))
                self.mid_state = transfer.snapshot.state
                self.mid_anchor = transfer.snapshot.last_progress_at
                now[0] += 30.0
                progress(dict(phase="saving_checkpoint", bytes_done=100, bytes_total=1000,
                              current="f", files_total=1, files_done=0))
                self.save_state = transfer.snapshot.state
                return dict(bytes=1000, files=1, verified=False, strategy_used="buffered")

        engine = StallEngine(total=1000)
        transfer = controller.TransferController(engine)
        with patch("ui.controller.time.monotonic", side_effect=lambda: now[0]):
            transfer.start("src", "dst", resume=True)
            transfer._thread.join(2)
        self.assertEqual(engine.mid_state, controller.FLUSHING_CHECKPOINT)
        self.assertEqual(engine.mid_anchor, 60.0)
        self.assertEqual(engine.save_state, controller.SAVING_CHECKPOINT)
        self.assertEqual(transfer.snapshot.state, controller.COMPLETED)


if __name__ == "__main__":
    unittest.main()
