"""GUI controller tests with a fake engine; no Tk display required."""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, os.environ.get("TURBO_SOURCE_DIR", str(Path(__file__).resolve().parents[1])))

from ui.controller import (  # noqa: E402
    CANCELLED,
    COMPLETED,
    COPYING,
    FAILED,
    PAUSED,
    TERMINAL,
    TransferController,
    describe,
)

FAILURES = 0


def check(condition: bool, message: str) -> None:
    global FAILURES
    if condition:
        return
    FAILURES += 1
    print(f"FAIL: {message}", file=sys.stderr)


class FakeEngine:
    """Mimics turbotransfer.copy: emits phases, honours cancellation."""

    def __init__(
        self,
        *,
        total: int = 8,
        step: int = 2,
        delay: float = 0.01,
        verify_ok: bool = True,
        failure: BaseException | None = None,
        files: int = 1,
        fallback: bool = False,
        outcome_errors: int = 0,
        first_error: str = "",
        plan_result: dict | None = None,
        plan_failure: BaseException | None = None,
    ) -> None:
        self.total = total
        self.step = step
        self.delay = delay
        self.verify_ok = verify_ok
        self.failure = failure
        self.files = files
        self.fallback = fallback
        self.outcome_errors = outcome_errors
        self.first_error = first_error
        self.plan_result = plan_result
        self.plan_failure = plan_failure
        self.calls: list[dict] = []
        self.plan_calls: list[dict] = []
        self.discard_calls: list[tuple[str, str]] = []

    def plan(
        self,
        source,
        destination,
        strategy="",
        allow_fallback=False,
        use_profile=True,
        smart=False,
        chunk_kib=4096,
        preallocate=False,
        cancelled=None,
    ) -> dict:
        self.plan_calls.append(
            {
                "source": source,
                "destination": destination,
                "strategy": strategy,
                "allow_fallback": allow_fallback,
                "use_profile": use_profile,
                "smart": smart,
                "chunk_kib": chunk_kib,
                "preallocate": preallocate,
            }
        )
        if self.plan_failure is not None:
            raise self.plan_failure
        if self.plan_result is not None:
            return self.plan_result
        return {
            "valid": True,
            "bytes": self.total,
            "files": self.files,
            "strategy": strategy or "buffered",
            "fallback": False,
            "reason": "fake automatic selection",
            "notes": "",
            "chunk_kib": 4096,
            "preallocate": False,
            "smart": smart,
            "smart_config": {
                "valid": True,
                "mode": "automatic" if smart else "manual",
                "strategy": strategy or "buffered",
                "chunk_kib": 4096,
                "preallocate": False,
                "buffered_fallback": allow_fallback,
                "profile_status": "missing",
                "reason": "fake smart configuration",
            },
            "capabilities": {"destination": {"free_bytes": 1 << 40}},
        }

    def discard_checkpoint(self, source, destination) -> bool:
        self.discard_calls.append((source, destination))
        return True

    def copy(
        self,
        source,
        destination,
        strategy="",
        allow_fallback=False,
        use_profile=True,
        verify=False,
        resume=False,
        preallocate=False,
        retries=0,
        chunk_kib=4096,
        progress=None,
        cancelled=None,
        discard_partial=None,
        smart=False,
    ) -> dict:
        self.calls.append(
            {
                "source": source,
                "destination": destination,
                "strategy": strategy,
                "allow_fallback": allow_fallback,
                "verify": verify,
                "resume": resume,
                "preallocate": preallocate,
                "chunk_kib": chunk_kib,
                "smart": smart,
            }
        )
        if self.failure is not None:
            raise self.failure

        def report(phase: str, done: int) -> None:
            if progress is None:
                return
            progress(
                {
                    "phase": phase,
                    "bytes_done": done,
                    "bytes_total": self.total,
                    "files_done": 0,
                    "files_total": self.files,
                    "current": str(source),
                }
            )

        done = 0
        report("copying", 0)
        while done < self.total:
            if cancelled is not None and cancelled():
                discard = bool(discard_partial()) if discard_partial is not None else False
                report("copying", done)
                return {
                    "bytes": done,
                    "files": 0,
                    "verified": False,
                    "cancelled": True,
                    "resumed": False,
                    "resumed_from": 0,
                    "fallback": self.fallback,
                    "errors": 0,
                    "first_error": "",
                    "strategy_requested": strategy or "automatic",
                    "strategy_used": "buffered",
                    "notes": "discarded" if discard else "checkpoint kept",
                }
            time.sleep(self.delay)
            done = min(self.total, done + self.step)
            report("copying", done)
        report("flushing", done)
        report("publishing", done)
        if verify:
            report("verifying", done)
            if not self.verify_ok:
                return {
                    "bytes": done,
                    "files": self.files,
                    "verified": False,
                    "cancelled": False,
                    "resumed": False,
                    "resumed_from": 0,
                    "fallback": self.fallback,
                    "errors": 0,
                    "first_error": "",
                    "strategy_requested": strategy or "automatic",
                    "strategy_used": "buffered",
                    "notes": "",
                }
            report("verified", done)
        return {
            "bytes": done,
            "files": self.files,
            "verified": verify,
            "cancelled": False,
            "resumed": False,
            "resumed_from": 0,
            "fallback": self.fallback,
            "errors": self.outcome_errors,
            "first_error": self.first_error,
            "strategy_requested": strategy or "automatic",
            "strategy_used": "buffered",
            "notes": "fake note" if self.fallback else "",
        }


def wait_terminal(controller: TransferController, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        controller.drain()
        if controller.snapshot.state in TERMINAL and not controller.busy:
            return
        time.sleep(0.005)
    raise AssertionError(f"transfer did not finish; state={controller.snapshot.state}")


def wait_state(controller: TransferController, state: str, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        controller.drain()
        if controller.snapshot.state == state:
            return
        time.sleep(0.002)
    raise AssertionError(f"state {state} not reached; got {controller.snapshot.state}")


def test_completed_after_verification() -> None:
    engine = FakeEngine(total=8, step=2)
    controller = TransferController(engine=engine)
    check(controller.start("src", "dst", verify=True, chunk_kib=1024), "complete: started")
    wait_terminal(controller)
    snapshot = controller.snapshot
    check(snapshot.state == COMPLETED, f"complete: state is completed ({snapshot.state})")
    check(snapshot.bytes_done == 8, "complete: bytes reported")
    call = engine.calls[-1]
    check(call["verify"] is True, "complete: verify forwarded")
    check(call["chunk_kib"] == 1024, "complete: chunk forwarded")
    check("fake automatic selection" in snapshot.notes, "complete: plan reason shown")


def test_pause_keeps_resumable_checkpoint() -> None:
    engine = FakeEngine(total=200, step=2, delay=0.01)
    controller = TransferController(engine=engine)
    controller.start("src", "dst", resume=True)
    wait_state(controller, COPYING)
    check(controller.pause(), "pause: accepted")
    wait_terminal(controller)
    check(controller.snapshot.state == PAUSED, "pause: state is paused")
    check(controller.snapshot.resumable, "pause: snapshot is resumable")
    check("Paused" in describe(controller.snapshot), "pause: described as paused")


def test_cancel_discards_partial() -> None:
    engine = FakeEngine(total=200, step=2, delay=0.01)
    controller = TransferController(engine=engine)
    controller.start("src", "dst", resume=True)
    wait_state(controller, COPYING)
    check(controller.cancel(), "cancel: accepted")
    wait_terminal(controller)
    check(controller.snapshot.state == CANCELLED, "cancel: state is cancelled")
    check(not controller.snapshot.resumable, "cancel: not resumable")


def test_cancel_without_resume_is_cancel() -> None:
    engine = FakeEngine(total=200, step=2, delay=0.01)
    controller = TransferController(engine=engine)
    controller.start("src", "dst", resume=False)
    wait_state(controller, COPYING)
    controller.cancel()
    wait_terminal(controller)
    check(controller.snapshot.state == CANCELLED, "cancel-nr: cancelled, not paused")


def test_resume_reuses_the_original_request() -> None:
    engine = FakeEngine(total=1000, step=10, delay=0.01)
    controller = TransferController(engine=engine)
    request = dict(strategy="pipeline", allow_fallback=True, verify=True, resume=True,
                   preallocate=True, retries=2, chunk_kib=1024)
    check(controller.start("source", "destination", **request), "resume-request: started")
    wait_state(controller, COPYING)
    check(controller.pause(), "resume-request: paused")
    wait_terminal(controller)
    check(controller.snapshot.state == PAUSED, "resume-request: paused state")
    check(controller.resume(), "resume-request: resume accepted")
    wait_terminal(controller)
    snapshot = controller.snapshot
    check(snapshot.state == COMPLETED, "resume-request: completed")
    check(len(engine.calls) == 2, "resume-request: second native copy requested")
    second = engine.calls[-1]
    check(second["source"] == "source" and second["destination"] == "destination",
          "resume-request: same source and destination")
    check(second["strategy"] == "pipeline", "resume-request: strategy preserved")
    check(second["allow_fallback"] is True, "resume-request: fallback preserved")
    check(second["verify"] is True, "resume-request: verification preserved")
    check(second["resume"] is True, "resume-request: resume preserved")
    check(second["preallocate"] is True, "resume-request: preallocation preserved")
    check(second["chunk_kib"] == 1024, "resume-request: chunk preserved")


def test_paused_time_is_reported_separately() -> None:
    engine = FakeEngine(total=1000, step=10, delay=0.01)
    controller = TransferController(engine=engine)
    controller.start("source", "destination", resume=True)
    wait_state(controller, COPYING)
    check(controller.pause(), "paused-time: paused")
    wait_terminal(controller)
    time.sleep(0.30)
    check(controller.resume(), "paused-time: resumed")
    wait_terminal(controller)
    snapshot = controller.snapshot
    check(snapshot.state == COMPLETED, "paused-time: completed")
    check(snapshot.paused_seconds >= 0.25,
          f"paused-time: pause interval recorded ({snapshot.paused_seconds:.3f}s)")
    check(snapshot.elapsed_seconds > 0, "paused-time: active elapsed reported")
    check(snapshot.active_seconds > 0, "paused-time: active copy time reported")
    check(snapshot.elapsed_seconds < snapshot.wall_seconds,
          "paused-time: active and wall time are distinct")
    check(snapshot.average_bps and snapshot.average_bps > 0,
          "paused-time: active throughput remains positive")


def test_cancel_paused_file_discards_checkpoint() -> None:
    engine = FakeEngine(total=1000, step=10, delay=0.01)
    controller = TransferController(engine=engine)
    controller.start("source", "destination", resume=True)
    wait_state(controller, COPYING)
    check(controller.pause(), "cancel-paused: paused")
    wait_terminal(controller)
    check(controller.snapshot.state == PAUSED, "cancel-paused: paused state")
    check(controller.cancel(), "cancel-paused: cancel accepted without a worker")
    wait_terminal(controller)
    snapshot = controller.snapshot
    check(snapshot.state == CANCELLED, "cancel-paused: state cancelled")
    check(snapshot.bytes_done == 0, "cancel-paused: discarded progress is reported")
    check(engine.discard_calls == [("source", "destination")],
          "cancel-paused: native checkpoint discard requested")
    check(not controller.busy, "cancel-paused: no worker left")


def test_pause_requires_the_resume_option() -> None:
    engine = FakeEngine(total=1000, step=10, delay=0.01)
    controller = TransferController(engine=engine)
    controller.start("source", "destination", resume=False)
    wait_state(controller, COPYING)
    check(not controller.pause(), "pause-option: pause refused when checkpoints are off")
    check(controller.cancel(), "pause-option: cancelled")
    wait_terminal(controller)


def test_resume_is_refused_before_a_pause() -> None:
    engine = FakeEngine(total=1000, step=10, delay=0.01)
    controller = TransferController(engine=engine)
    check(not controller.resume(), "resume-idle: refused while idle")
    controller.start("source", "destination")
    wait_state(controller, COPYING)
    check(not controller.resume(), "resume-idle: refused while copying")
    controller.cancel()
    wait_terminal(controller)


def test_failure_reports_message() -> None:
    engine = FakeEngine(failure=RuntimeError("disk full"))
    controller = TransferController(engine=engine)
    controller.start("src", "dst")
    wait_terminal(controller)
    snapshot = controller.snapshot
    check(snapshot.state == FAILED, "failure: state is failed")
    check("disk full" in snapshot.message, "failure: message surfaced")


def test_verification_missing_is_failure() -> None:
    engine = FakeEngine(verify_ok=False)
    controller = TransferController(engine=engine)
    controller.start("src", "dst", verify=True)
    wait_terminal(controller)
    check(controller.snapshot.state == FAILED, "verify-missing: failed")
    check(
        "not confirmed" in controller.snapshot.message,
        "verify-missing: message explains",
    )


def test_fallback_is_surfaced() -> None:
    engine = FakeEngine(fallback=True)
    controller = TransferController(engine=engine)
    controller.start("src", "dst", strategy="direct", allow_fallback=True, verify=True)
    wait_terminal(controller)
    snapshot = controller.snapshot
    check(snapshot.state == COMPLETED, "fallback: completed")
    check(snapshot.fallback, "fallback: flagged")
    check(snapshot.notes == "fake note", "fallback: note surfaced")


def test_progress_reports_speed_and_eta() -> None:
    engine = FakeEngine(total=100, step=10, delay=0.05)
    controller = TransferController(engine=engine)
    controller.start("src", "dst")
    wait_state(controller, COPYING)
    time.sleep(0.35)
    controller.drain()
    snapshot = controller.snapshot
    check(snapshot.speed_bps > 0, "speed: reported")
    check(snapshot.eta_seconds is not None, "eta: reported")
    check(snapshot.bytes_total == 100, "progress: total reported")
    check(0 <= snapshot.fraction <= 1, "progress: fraction bounded")
    check("Completed" not in describe(snapshot), "progress: no premature completion")
    wait_terminal(controller)


def test_start_rejects_busy_and_bad_strategy() -> None:
    engine = FakeEngine(total=200, step=2, delay=0.01)
    controller = TransferController(engine=engine)
    controller.start("src", "dst")
    wait_state(controller, COPYING)
    check(not controller.start("src", "other"), "busy: second start rejected")
    try:
        TransferController(engine=engine).start("src", "dst", strategy="warp")
    except ValueError:
        pass
    else:
        check(False, "busy: unknown strategy must raise")
    check(controller.cancel(), "busy: cancelled for cleanup")
    wait_terminal(controller)


def test_tree_errors_fail_even_without_verify() -> None:
    engine = FakeEngine(outcome_errors=2, first_error="Failed b.bin: disk full")
    controller = TransferController(engine=engine)
    controller.start("src", "dst", verify=False)
    wait_terminal(controller)
    snapshot = controller.snapshot
    check(snapshot.state == FAILED, "tree-errors: failed")
    check("disk full" in snapshot.message, "tree-errors: first error surfaced")


def test_plan_failure_is_reported() -> None:
    engine = FakeEngine(
        plan_result={"valid": False, "error": "source does not exist"}
    )
    controller = TransferController(engine=engine)
    controller.start("missing", "dst")
    wait_terminal(controller)
    snapshot = controller.snapshot
    check(snapshot.state == FAILED, "plan-fail: failed")
    check("source does not exist" in snapshot.message, "plan-fail: reason surfaced")
    check(not engine.calls, "plan-fail: no copy attempted")


def test_insufficient_space_is_refused_before_copy() -> None:
    engine = FakeEngine(
        plan_result={
            "valid": True,
            "bytes": 100 * 1024 * 1024,
            "files": 1,
            "strategy": "buffered",
            "fallback": False,
            "reason": "buffered",
            "notes": "",
            "capabilities": {"destination": {"free_bytes": 1024}},
        }
    )
    controller = TransferController(engine=engine)
    controller.start("src", "dst")
    wait_terminal(controller)
    snapshot = controller.snapshot
    check(snapshot.state == FAILED, "space: failed")
    check("free" in snapshot.message, "space: message explains free space")
    check(not engine.calls, "space: no copy attempted")


def test_plan_reason_is_shown() -> None:
    engine = FakeEngine()
    controller = TransferController(engine=engine)
    controller.start("src", "dst", strategy="pipeline", allow_fallback=True)
    wait_terminal(controller)
    snapshot = controller.snapshot
    check(snapshot.state == COMPLETED, "plan-reason: completed")
    check("fake automatic selection" in snapshot.notes, "plan-reason: reason surfaced")
    check(engine.plan_calls[0]["strategy"] == "pipeline", "plan-reason: strategy forwarded")
    check(engine.plan_calls[0]["allow_fallback"] is True, "plan-reason: fallback forwarded")


def test_smart_automatic_resume_preserves_original_effective_config() -> None:
    engine = FakeEngine(
        total=1000,
        step=10,
        delay=0.01,
        plan_result={
            "valid": True,
            "bytes": 1000,
            "files": 1,
            "strategy": "pipeline",
            "chunk_kib": 1024,
            "preallocate": True,
            "allow_fallback": True,
            "fallback": False,
            "reason": "initial smart plan",
            "notes": "",
            "smart_config": {"valid": True, "strategy": "pipeline", "chunk_kib": 1024},
            "capabilities": {"destination": {"free_bytes": 1 << 40}},
        },
    )
    controller = TransferController(engine=engine)
    check(controller.start("src", "dst", verify=True, resume=True, smart=True), "smart-resume: started")
    wait_state(controller, COPYING)
    check(controller.pause(), "smart-resume: paused")
    wait_terminal(controller)
    engine.plan_result = {
        "valid": True,
        "bytes": 1000,
        "files": 1,
        "strategy": "direct",
        "chunk_kib": 512,
        "preallocate": False,
        "allow_fallback": False,
        "fallback": False,
        "reason": "mutated plan",
        "notes": "",
        "capabilities": {"destination": {"free_bytes": 1 << 40}},
    }
    check(controller.resume(), "smart-resume: resumed")
    wait_terminal(controller)
    check(len(engine.calls) == 2, "smart-resume: two copy calls")
    second = engine.calls[1]
    check(second["strategy"] == "pipeline", "smart-resume: original strategy kept")
    check(second["chunk_kib"] == 1024, "smart-resume: original chunk kept")
    check(second["preallocate"] is True, "smart-resume: original prealloc kept")
    check(second["allow_fallback"] is True, "smart-resume: original fallback kept")
    check(second["smart"] is False, "smart-resume: smart re-selection suppressed")


def test_preview_reuses_invalid_plan_smart_and_capabilities() -> None:
    class InvalidPlanEngine(FakeEngine):
        detect_calls = 0

        def detect_volume(self, path):
            self.detect_calls += 1
            return {"filesystem": "NTFS", "total_bytes": 1 << 30}

    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "file.bin"
        src.write_bytes(b"abc")
        dst = Path(tmp) / "out"
        dst.mkdir()
        engine = InvalidPlanEngine(
            plan_result={
                "valid": False,
                "error": "direct I/O unavailable",
                "capabilities": {
                    "source": {"filesystem": "NTFS", "total_bytes": 1 << 30},
                    "destination": {"filesystem": "exFAT", "total_bytes": 1 << 30},
                },
                "smart_config": {"valid": False, "error": "direct I/O unavailable"},
            }
        )
        controller = TransferController(engine=engine)
        info = controller.preview(str(src), str(dst), "", "direct", False, smart=False, chunk_kib=4096)
        check(info.get("error") == "direct I/O unavailable", "preview-invalid: error kept")
        check(info.get("smart", {}).get("error") == "direct I/O unavailable",
              "preview-invalid: smart config preserved")
        check(info.get("capabilities", {}).get("destination", {}).get("filesystem") == "exFAT",
              "preview-invalid: capabilities reused")
        check(engine.detect_calls == 0, "preview-invalid: avoided redundant detect_volume")


def test_progress_coalescing_preserves_lifecycle_and_samples() -> None:
    class BurstEngine(FakeEngine):
        def copy(self, *args, **kwargs):
            progress = args[-3]
            for i in range(1, 20):
                progress({"phase": "copying", "bytes_done": i * 10, "bytes_total": 200,
                          "files_done": 0, "files_total": 1, "current": "src"})
            progress({"phase": "flushing", "bytes_done": 200, "bytes_total": 200,
                      "files_done": 0, "files_total": 1, "current": "src"})
            progress({"phase": "publishing", "bytes_done": 200, "bytes_total": 200,
                      "files_done": 0, "files_total": 1, "current": "src"})
            return {"bytes": 200, "files": 1, "verified": False, "cancelled": False,
                    "resumed": False, "resumed_from": 0, "fallback": False, "errors": 0,
                    "first_error": "", "strategy_requested": "automatic",
                    "strategy_used": "buffered", "notes": ""}

    controller = TransferController(engine=BurstEngine(total=200), queue_size=2)
    controller.start("src", "dst")
    controller._thread.join(2)
    events = controller.drain()
    kinds = [e["kind"] for e in events]
    check("planned" in kinds, "coalesce: planned event preserved")
    check("finished" in kinds, "coalesce: finished event preserved")
    check(len(events) <= 5, f"coalesce: queue stayed bounded ({len(events)})")


def test_real_engine_if_available() -> None:
    python_dir = os.environ.get("TURBO_PYTHON_DIR")
    if not python_dir or not Path(python_dir).exists():
        return
    sys.path.insert(0, python_dir)
    try:
        import turbotransfer  # noqa: F401
    except (ImportError, OSError):
        return
    folder = Path(tempfile.mkdtemp(prefix=".turbo-controller-"))
    try:
        source = folder / "source"
        data = bytes(range(256)) * (2 * 1024 * 1024 // 256)
        source.write_bytes(data)
        destination = folder / "destination"
        controller = TransferController()
        controller.start(str(source), str(destination), verify=True, chunk_kib=1024)
        wait_terminal(controller, timeout=120)
        snapshot = controller.snapshot
        check(snapshot.state == COMPLETED, f"real: completed ({snapshot.state})")
        check(destination.read_bytes() == data, "real: content matches")
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def test_checkpoint_flush_subphase_does_not_poison_chunk_speed() -> None:
    import ui.controller as ctrl_mod

    now = [100.0]
    pre_stall_ready = threading.Event()
    pre_stall_drained = threading.Event()

    class FakeClock:
        @staticmethod
        def monotonic() -> float:
            return now[0]

    class FlushStallEngine(FakeEngine):
        def copy(self, *args, **kwargs):
            progress = args[-3]
            progress({"phase": "copying", "bytes_done": 1024, "bytes_total": 10240,
                      "files_done": 0, "files_total": 1, "current": "big"})
            now[0] += 0.5
            progress({"phase": "copying", "bytes_done": 2048, "bytes_total": 10240,
                      "files_done": 0, "files_total": 1, "current": "big"})
            pre_stall_ready.set()
            if not pre_stall_drained.wait(2):
                raise RuntimeError("test did not drain pre-stall progress")
            now[0] += 0.1
            progress({"phase": "copying", "subphase": "flushing_checkpoint", "bytes_done": 2048,
                      "bytes_total": 10240, "files_done": 0, "files_total": 1, "current": "big"})
            now[0] += 45.0
            progress({"phase": "saving_checkpoint", "bytes_done": 2048, "bytes_total": 10240,
                      "files_done": 0, "files_total": 1, "current": "big"})
            now[0] += 0.05
            progress({"phase": "copying", "bytes_done": 3072, "bytes_total": 10240,
                      "files_done": 0, "files_total": 1, "current": "big"})
            now[0] += 0.5
            progress({"phase": "copying", "bytes_done": 4096, "bytes_total": 10240,
                      "files_done": 0, "files_total": 1, "current": "big"})
            return {"bytes": 10240, "files": 1, "verified": False, "cancelled": False,
                    "resumed": False, "resumed_from": 0, "fallback": False, "errors": 0,
                    "first_error": "", "strategy_requested": "buffered",
                    "strategy_used": "buffered", "notes": ""}

    orig_time = ctrl_mod.time
    ctrl_mod.time = FakeClock
    try:
        controller = TransferController(engine=FlushStallEngine(total=10240))
        controller.start("src", "dst", resume=True)
        check(pre_stall_ready.wait(2), "flush-stall: pre-stall progress arrived")
        controller.drain()
        pre_stall_drained.set()
        controller._thread.join(2)
        controller.drain()
        snap = controller.snapshot
        check(snap.state == COMPLETED, "flush-stall: completed")
        check(len(snap.samples) >= 1, f"flush-stall: expected a clean post-stall sample, got {snap.samples}")
        check(all(bps >= 2000 for _, bps in snap.samples),
              f"flush-stall: flush gap leaked into chunk rate {snap.samples}")
        check(snap.average_bps is not None and snap.average_bps < 300,
              f"flush-stall: copy average includes stall overhead ({snap.average_bps})")
    finally:
        ctrl_mod.time = orig_time


def main() -> int:
    tests = [
        ("complete", test_completed_after_verification),
        ("pause", test_pause_keeps_resumable_checkpoint),
        ("resume-request", test_resume_reuses_the_original_request),
        ("paused-time", test_paused_time_is_reported_separately),
        ("cancel-paused", test_cancel_paused_file_discards_checkpoint),
        ("pause-option", test_pause_requires_the_resume_option),
        ("resume-idle", test_resume_is_refused_before_a_pause),
        ("cancel", test_cancel_discards_partial),
        ("cancel-no-resume", test_cancel_without_resume_is_cancel),
        ("failure", test_failure_reports_message),
        ("verify-missing", test_verification_missing_is_failure),
        ("fallback", test_fallback_is_surfaced),
        ("speed", test_progress_reports_speed_and_eta),
        ("busy", test_start_rejects_busy_and_bad_strategy),
        ("tree-errors", test_tree_errors_fail_even_without_verify),
        ("plan-fail", test_plan_failure_is_reported),
        ("space", test_insufficient_space_is_refused_before_copy),
        ("plan-reason", test_plan_reason_is_shown),
        ("smart-resume", test_smart_automatic_resume_preserves_original_effective_config),
        ("preview-invalid", test_preview_reuses_invalid_plan_smart_and_capabilities),
        ("coalesce", test_progress_coalescing_preserves_lifecycle_and_samples),
        ("flush-stall", test_checkpoint_flush_subphase_does_not_poison_chunk_speed),
        ("real", test_real_engine_if_available),
    ]
    for name, test in tests:
        try:
            test()
        except BaseException as error:  # noqa: BLE001
            global FAILURES
            FAILURES += 1
            print(f"FAIL: unexpected exception in {name}: {error!r}", file=sys.stderr)
    if FAILURES:
        print(f"{FAILURES} controller check(s) failed", file=sys.stderr)
        return 1
    print("controller checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
