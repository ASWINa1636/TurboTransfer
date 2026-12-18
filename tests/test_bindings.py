"""Native binding tests: plan, copy, verification, cancellation, resume, GIL."""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, os.environ["TURBO_PYTHON_DIR"])

import turbotransfer as tt  # noqa: E402

FAILURES = 0


def check(condition: bool, message: str) -> None:
    global FAILURES
    if condition:
        return
    FAILURES += 1
    print(f"FAIL: {message}", file=sys.stderr)


def payload(size: int, seed: int = 1) -> bytes:
    block = bytes((seed + index * 31) & 0xFF for index in range(256))
    return (block * (size // 256 + 1))[:size]


def fresh() -> Path:
    return Path(tempfile.mkdtemp(prefix=".turbo-binding-"))


def test_plan() -> None:
    folder = fresh()
    try:
        source = folder / "source"
        source.write_bytes(b"hello")
        destination = folder / "destination"
        plan = tt.plan(str(source), str(destination))
        check(plan["valid"], "plan: valid")
        check(plan["strategy"] == "buffered", "plan: buffered default")
        check(plan["level"] == "supported", "plan: supported level")
        check(plan["bytes"] == 5 and plan["files"] == 1, "plan: size")
        check(
            "verification is off" in plan["notes"],
            "plan: verification-off note is explicit",
        )
        check(isinstance(plan["capabilities"], dict), "plan: capabilities present")
        check(isinstance(plan["selection"]["candidates"], list), "plan: candidates present")
        plan = tt.plan(str(source), str(destination), strategy="teleport")
        check(not plan["valid"], "plan: unknown strategy invalid")
        check("unknown strategy" in plan["error"], "plan: unknown strategy explained")
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def test_read_only_device_inspection() -> None:
    with tempfile.TemporaryDirectory() as folder:
        target = str(Path(folder) / "future")
        report = tt.detect_capabilities(folder, target)
        check(report["source"]["path_exists"], "detect: existing source")
        check(not report["destination"]["path_exists"], "detect: missing destination")
        check(report["source"]["filesystem"] == report["destination"]["filesystem"],
              "detect: same filesystem")
        check(not list(Path(folder).iterdir()), "detect: no files created")


def test_copy_and_verify() -> None:
    folder = fresh()
    try:
        source = folder / "source"
        data = payload(5 * 1024 * 1024 + 7)
        source.write_bytes(data)
        destination = folder / "destination"
        outcome = tt.copy(str(source), str(destination), verify=True)
        check(outcome["verified"], "copy: verified")
        check(not outcome["cancelled"], "copy: not cancelled")
        check(outcome["strategy_used"] == "buffered", "copy: reports strategy")
        check(not outcome["fallback"], "copy: no fallback")
        check(destination.read_bytes() == data, "copy: content matches")
        check(not list(folder.glob(".turbotransfer-*")), "copy: no staging survives")
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def test_tiny_file_reports_copy_start_before_flush() -> None:
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / "one"
        source.write_bytes(b"x")
        events = []
        tt.copy(str(source), str(Path(folder) / "two"), verify=True, progress=events.append)
        check(events[0]["phase"] == "copying" and events[0]["bytes_done"] == 0,
              "tiny: receives initial copy offset even below callback interval")


def test_existing_destination_is_never_replaced() -> None:
    folder = fresh()
    try:
        source = folder / "source"
        source.write_bytes(b"new")
        destination = folder / "destination"
        destination.write_bytes(b"keep")
        try:
            tt.copy(str(source), str(destination))
        except ValueError as error:
            check("already exists" in str(error), "existing: explained")
        else:
            check(False, "existing: must raise ValueError")
        check(destination.read_bytes() == b"keep", "existing: untouched")
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def test_verify_reports_mismatch() -> None:
    folder = fresh()
    try:
        source = folder / "source"
        source.write_bytes(payload(4096))
        destination = folder / "destination"
        tt.copy(str(source), str(destination), verify=True)
        with open(destination, "ab") as handle:
            handle.write(b"x")
        try:
            tt.verify(str(source), str(destination))
        except tt.VerificationError:
            pass
        else:
            check(False, "verify: mismatch must raise VerificationError")
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def test_progress_is_bounded_and_monotonic() -> None:
    folder = fresh()
    try:
        source = folder / "source"
        source.write_bytes(payload(8 * 1024 * 1024, 3))
        destination = folder / "destination"
        events: list[dict] = []

        def progress(update: dict) -> None:
            events.append(update)

        outcome = tt.copy(
            str(source), str(destination), verify=True, chunk_kib=4, progress=progress
        )
        check(outcome["verified"], "progress: verified")
        check(events, "progress: events delivered")
        check(len(events) < 2000, f"progress: bounded ({len(events)} events)")
        points = [event["bytes_done"] for event in events]
        check(points == sorted(points), "progress: bytes never regress")
        check(
            all(event["phase"] in tt.PHASES for event in events),
            "progress: phases known",
        )
        check(
            any(event["phase"] == "verified" for event in events),
            "progress: verified phase reported",
        )
        check(events[-1]["bytes_done"] == 8 * 1024 * 1024, "progress: final bytes")
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def test_cancel_keeps_resumable_checkpoint() -> None:
    folder = fresh()
    try:
        source = folder / "source"
        data = payload(64 * 1024 * 1024, 5)
        source.write_bytes(data)
        destination = folder / "destination"
        calls = {"count": 0}

        def cancelled() -> bool:
            calls["count"] += 1
            return calls["count"] >= 2

        outcome = tt.copy(
            str(source),
            str(destination),
            resume=True,
            chunk_kib=1,
            cancelled=cancelled,
        )
        check(outcome["cancelled"], "resume: first pass cancelled")
        check(not destination.exists(), "resume: never published")
        status = tt.inspect_checkpoint(str(source), str(destination))
        check(status["present"], "resume: checkpoint kept")
        check(status["usable"], "resume: checkpoint usable")
        check(0 < status["offset"] < len(data), "resume: offset is inside the file")
        resumed = tt.copy(
            str(source), str(destination), resume=True, verify=True, chunk_kib=1
        )
        check(resumed["resumed"], "resume: resumed")
        check(resumed["verified"], "resume: verified")
        check(destination.read_bytes() == data, "resume: content matches")
        check(not list(folder.glob(".turbotransfer-*")), "resume: staging removed")
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def test_cancel_can_discard_partial() -> None:
    folder = fresh()
    try:
        source = folder / "source"
        source.write_bytes(payload(32 * 1024 * 1024, 7))
        destination = folder / "destination"
        calls = {"count": 0}

        def cancelled() -> bool:
            calls["count"] += 1
            return calls["count"] >= 2

        outcome = tt.copy(
            str(source),
            str(destination),
            resume=True,
            chunk_kib=1,
            cancelled=cancelled,
            discard_partial=lambda: True,
        )
        check(outcome["cancelled"], "discard: cancelled")
        check(not tt.inspect_checkpoint(str(source), str(destination))["present"],
              "discard: checkpoint removed")
        check(not list(folder.glob(".turbotransfer-*")), "discard: staging removed")
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def test_tree_cancel_discards_partial() -> None:
    folder = fresh()
    try:
        source = folder / "tree"
        source.mkdir()
        source.joinpath("single.bin").write_bytes(payload(16 * 1024 * 1024, 9))
        destination = folder / "destination"
        calls = {"count": 0}

        def cancelled() -> bool:
            calls["count"] += 1
            return calls["count"] >= 2

        outcome = tt.copy(
            str(source),
            str(destination),
            resume=True,
            chunk_kib=1,
            cancelled=cancelled,
            discard_partial=lambda: True,
        )
        check(outcome["cancelled"], "tree-discard: cancelled")
        check(not list(folder.rglob(".turbotransfer-*")), "tree-discard: staging removed")
        check(
            not (destination / "single.bin").exists(),
            "tree-discard: file not published",
        )
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def test_discard_checkpoint_binding() -> None:
    folder = fresh()
    try:
        source = folder / "source"
        source.write_bytes(payload(16 * 1024 * 1024, 11))
        other = folder / "other"
        other.write_bytes(b"unrelated")
        destination = folder / "destination"
        calls = {"count": 0}

        def cancelled() -> bool:
            calls["count"] += 1
            return calls["count"] >= 2

        outcome = tt.copy(
            str(source), str(destination), resume=True, chunk_kib=1, cancelled=cancelled
        )
        check(outcome["cancelled"], "discard-binding: paused checkpoint kept")
        check(tt.inspect_checkpoint(str(source), str(destination))["present"],
              "discard-binding: checkpoint exists")
        check(not tt.discard_checkpoint(str(other), str(destination)),
              "discard-binding: a different source is refused")
        check(tt.inspect_checkpoint(str(source), str(destination))["present"],
              "discard-binding: refusal leaves the checkpoint")
        check(tt.discard_checkpoint(str(source), str(destination)),
              "discard-binding: matching checkpoint removed")
        check(not tt.inspect_checkpoint(str(source), str(destination))["present"],
              "discard-binding: checkpoint no longer present")
        check(not list(folder.glob(".turbotransfer-*")), "discard-binding: staging removed")
        check(not destination.exists(), "discard-binding: destination not published")
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def test_parallel_copies_release_the_gil() -> None:
    folder = fresh()
    try:
        results: list[dict] = []
        errors: list[BaseException] = []

        def copy_pair(index: int) -> None:
            try:
                source = folder / f"source-{index}"
                data = payload(4 * 1024 * 1024, index)
                source.write_bytes(data)
                outcome = tt.copy(
                    str(source), str(folder / f"destination-{index}"), verify=True
                )
                results.append(outcome)
            except BaseException as error:  # noqa: BLE001
                errors.append(error)

        threads = [threading.Thread(target=copy_pair, args=(index,)) for index in range(2)]
        started = time.monotonic()
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(120)
        check(not errors, f"parallel: no errors ({errors})")
        check(len(results) == 2, "parallel: both copies completed")
        check(all(result["verified"] for result in results), "parallel: both verified")
        check(time.monotonic() - started < 120, "parallel: finished in time")
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def test_smart_configuration_binding() -> None:
    folder = fresh()
    try:
        source = folder / "source"
        source.write_bytes(payload(64 * 1024))
        destination = folder / "destination"
        check("usb_flash" in tt.DEVICE_CLASSES, "smart: flash class is exposed")
        check("nvme_ssd" in tt.DEVICE_CLASSES, "smart: NVMe class is exposed")
        volume = tt.detect_volume(str(source))
        check(volume["device_class"] in tt.DEVICE_CLASSES,
              "smart: detected class is known")
        check(volume["device_class_label"], "smart: class has a readable label")
        check("bus" in volume and "removable_known" in volume,
              "smart: bus and removable metadata are exposed")
        config = tt.smart_configure(str(source), str(destination))
        check(config["valid"], "smart: automatic configuration is valid")
        check(config["mode"] == "automatic", "smart: automatic mode")
        check(1 <= config["chunk_kib"] <= 65536, "smart: chunk is bounded")
        check(config["buffered_fallback"], "smart: buffered fallback is available")
        check(config["strategy"], "smart: a strategy is selected")
        check(config["reason"], "smart: a reason is reported")
        manual = tt.smart_configure(
            str(source), str(destination), "buffered", 512, True, True, False, False
        )
        check(manual["mode"] == "manual", "smart: manual mode")
        check(manual["chunk_kib"] == 512, "smart: manual chunk is kept")
        check(manual["preallocate"], "smart: manual preallocation is kept")
        check(not manual["buffered_fallback"], "smart: manual fallback is kept")
        plan = tt.plan(str(source), str(destination), smart=True)
        check(plan["valid"] and plan["smart"], "smart: smart plan is valid")
        check(plan["chunk_kib"] == plan["smart_config"]["chunk_kib"],
              "smart: effective chunk matches the configuration")
        check(plan["preallocate"] == plan["smart_config"]["preallocate"],
              "smart: effective preallocation matches the configuration")
        outcome = tt.copy(str(source), str(destination), smart=True, verify=True)
        check(outcome["verified"], "smart: smart copy is verified")
        check(destination.read_bytes() == source.read_bytes(),
              "smart: smart copy content matches")
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def test_cancelled_plan_stops_before_scanning_tree() -> None:
    with tempfile.TemporaryDirectory() as directory:
        folder = Path(directory)
        source = folder / "tree"
        source.mkdir()
        (source / "child").touch()
        result = tt.plan(str(source), str(folder / "out"), cancelled=lambda: True)
        check(not result["valid"] and "cancel" in result["error"].lower(),
              "cancelled planning stops before scanning a tree")
        check(not (folder / "out").exists(), "cancelled planning is read-only")


def test_smart_resume_and_unaligned_manual_refusal() -> None:
    folder = fresh()
    try:
        source = folder / "source"
        data = payload(12 * 1024 * 1024 + 17, 13)
        source.write_bytes(data)
        destination = folder / "destination"

        planned = tt.plan(str(source), str(destination), smart=True)
        check(planned["valid"] and planned["smart"], "smart-resume: plan valid")

        calls = {"bytes": 0, "started": False}

        def on_progress(update: dict) -> None:
            if not calls["started"] and update["phase"] == "copying":
                calls["started"] = True
                time.sleep(0.06)
            elif update["bytes_done"] > 0 and calls["bytes"] == 0:
                calls["bytes"] = update["bytes_done"]
                time.sleep(0.03)

        def cancelled() -> bool:
            return calls["bytes"] > 0

        paused = tt.copy(
            str(source),
            str(destination),
            strategy=planned["strategy"],
            allow_fallback=planned["allow_fallback"],
            use_profile=False,
            resume=True,
            preallocate=planned["preallocate"],
            chunk_kib=1,
            progress=on_progress,
            cancelled=cancelled,
        )
        check(paused["cancelled"], "smart-resume: first pass paused")
        status = tt.inspect_checkpoint(str(source), str(destination))
        check(status["present"] and status["usable"], "smart-resume: checkpoint usable")
        check(0 < status["offset"] < len(data), "smart-resume: partial offset preserved")

        resumed = tt.copy(
            str(source),
            str(destination),
            strategy=planned["strategy"],
            allow_fallback=planned["allow_fallback"],
            use_profile=False,
            verify=True,
            resume=True,
            preallocate=planned["preallocate"],
            chunk_kib=planned["chunk_kib"],
        )
        check(resumed["resumed"] and resumed["verified"], "smart-resume: resumed and verified")
        check(destination.read_bytes() == data, "smart-resume: content matches")

        strict = tt.plan(
            str(source),
            str(folder / "unaligned"),
            strategy="direct",
            allow_fallback=False,
            smart=True,
            chunk_kib=1024,
        )
        caps = strict["capabilities"]["destination"]
        if not caps["direct_io_known"] or not caps["direct_io"] or caps["alignment_bytes"] > 1:
            check(not strict["valid"], "smart-manual: unaligned direct without fallback rejected")
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def test_subphases_timing_hidden_staging_and_invalid_names() -> None:
    folder = fresh()
    try:
        source = folder / "source"
        source.write_bytes(payload(2 * 1024 * 1024 + 5, 19))
        destination = folder / "destination"
        events: list[dict] = []

        outcome = tt.copy(
            str(source),
            str(destination),
            verify=True,
            resume=True,
            chunk_kib=512,
            progress=events.append,
        )
        check(outcome["verified"], "timing-binding: verified")
        for key in (
            "write_seconds",
            "checkpoint_flush_seconds",
            "checkpoint_save_seconds",
            "checkpoint_hash_seconds",
            "final_flush_seconds",
            "verify_seconds",
            "publish_seconds",
            "checkpoint_count",
        ):
            check(key in outcome and outcome[key] >= 0, f"timing-binding: {key} present")
        check(
            all(event.get("subphase") in tt.SUBPHASES for event in events),
            "timing-binding: all subphases valid",
        )
        if os.name == "nt":
            import ctypes

            attrs = ctypes.windll.kernel32.GetFileAttributesW(str(destination))
            check(attrs != -1 and not (attrs & 0x2), "timing-binding: published file is visible")
            for bad in ("CON", "NUL", "COM1.txt", "bad:name", "trail.", "trail "):
                p = tt.plan(str(source), str(folder / bad))
                check(not p["valid"] and p["error"], f"invalid-win-name plan rejected: {bad}")
                try:
                    tt.copy(str(source), str(folder / bad))
                except ValueError:
                    pass
                else:
                    check(False, f"invalid-win-name copy must raise ValueError: {bad}")
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def main() -> int:
    tests = [
        ("plan", test_plan),
        ("cancel-plan", test_cancelled_plan_stops_before_scanning_tree),
        ("detect", test_read_only_device_inspection),
        ("smart", test_smart_configuration_binding),
        ("smart-resume", test_smart_resume_and_unaligned_manual_refusal),
        ("timing-and-names", test_subphases_timing_hidden_staging_and_invalid_names),
        ("copy", test_copy_and_verify),
        ("tiny", test_tiny_file_reports_copy_start_before_flush),
        ("existing", test_existing_destination_is_never_replaced),
        ("verify", test_verify_reports_mismatch),
        ("progress", test_progress_is_bounded_and_monotonic),
        ("resume", test_cancel_keeps_resumable_checkpoint),
        ("discard", test_cancel_can_discard_partial),
        ("discard-checkpoint", test_discard_checkpoint_binding),
        ("tree-discard", test_tree_cancel_discards_partial),
        ("parallel", test_parallel_copies_release_the_gil),
    ]
    for name, test in tests:
        try:
            test()
        except BaseException as error:  # noqa: BLE001
            global FAILURES
            FAILURES += 1
            print(f"FAIL: unexpected exception in {name}: {error!r}", file=sys.stderr)
    if FAILURES:
        print(f"{FAILURES} binding check(s) failed", file=sys.stderr)
        return 1
    print("binding checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
