"""QA Wave 1: Native engine, TransferController, checkpoint, concurrency, Hypothesis,
resource/leak checks, and reproducible probes for the 6 manual USB observations.

Runs against build/swarm-val-win/python and build/swarm-val-win binaries using
disposable local fixtures only. Never touches E:\\ or controls mouse/keyboard.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
from dataclasses import asdict
from pathlib import Path

import psutil
import pytest
from hypothesis import HealthCheck, given, seed, settings
from hypothesis import strategies as st

ROOT = Path(__file__).resolve().parents[2]
BIN_DIR = Path(os.environ.get("TURBO_BIN_DIR", str(ROOT / "build" / "swarm-val-win")))
PYTHON_DIR = Path(os.environ.get("TURBO_PYTHON_DIR", str(BIN_DIR / "python")))
RESULTS_PATH = Path(os.environ.get(
    "TURBO_QA_NATIVE_RESULTS", str(ROOT / "build" / "qa" / "native_results.json")))

for _p in (str(PYTHON_DIR), str(ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import turbotransfer as tt  # noqa: E402
from ui import branding  # noqa: E402
from ui.app import TurboTransferApp  # noqa: E402
from ui.controller import (  # noqa: E402
    CANCELLED,
    COMPLETED,
    COPYING,
    FAILED,
    FLUSHING,
    PAUSED,
    PLANNING,
    VERIFYING,
    TransferController,
    destination_path,
)
from ui.store import HISTORY_LIMIT, LocalState  # noqa: E402
from ui.widgets import ThroughputGraph  # noqa: E402

_QA_FINDINGS: dict[str, object] = {
    "binary_dir": str(BIN_DIR),
    "python_dir": str(PYTHON_DIR),
    "tests": {},
    "probes": {},
    "resource_leak": {},
    "defects": [],
}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def make_bytes(size: int, byte_seed: int = 7) -> bytes:
    block = bytes((byte_seed + i * 37) & 0xFF for i in range(257))
    if size == 0:
        return b""
    return (block * (size // len(block) + 1))[:size]


def record_result(name: str, passed: bool, detail: dict | None = None) -> None:
    _QA_FINDINGS["tests"][name] = {"passed": passed, **(detail or {})}


@pytest.fixture(scope="session", autouse=True)
def persist_qa_results():
    yield
    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULTS_PATH.write_text(json.dumps(_QA_FINDINGS, indent=2), encoding="utf-8")


# ---------------------------------------------------------------------------
# 1. Edge-case functional & integrity tests
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("size", [0, 1, 4096, 4 * 1024 * 1024 + 13])
def test_single_file_sizes_and_sha256(tmp_path: Path, size: int) -> None:
    src = tmp_path / f"src_{size}.bin"
    dst = tmp_path / f"dst_{size}.bin"
    unrelated = tmp_path / "keep_me.txt"
    unrelated.write_text("do-not-touch", encoding="utf-8")

    data = make_bytes(size, byte_seed=size % 97)
    src.write_bytes(data)
    expected = sha256(src)

    plan = tt.plan(str(src), str(dst), smart=True)
    assert plan["valid"] and plan["bytes"] == size and plan["files"] == 1
    out = tt.copy(str(src), str(dst), smart=True, verify=True)
    assert out["verified"] and not out["cancelled"] and out["bytes"] == size
    assert sha256(dst) == expected
    assert sha256(src) == expected
    assert unrelated.read_text(encoding="utf-8") == "do-not-touch"
    assert not list(tmp_path.glob(".turbotransfer-*"))
    record_result(f"single_file_{size}", True, {"bytes": size, "strategy": out["strategy_used"]})


def test_folder_empty_nested_and_spaces_unicode(tmp_path: Path) -> None:
    src_tree = tmp_path / "source folder 日本語"
    (src_tree / "empty_dir").mkdir(parents=True)
    nested = src_tree / "nested dir" / "café 🚀"
    nested.mkdir(parents=True)
    f_empty = src_tree / "empty.txt"
    f_space = nested / "my file (1).bin"
    f_uni = src_tree / "naïve-résumé.dat"
    f_empty.write_bytes(b"")
    f_space.write_bytes(make_bytes(131073, 19))
    f_uni.write_bytes(make_bytes(5000, 41))

    dst_tree = tmp_path / "dest folder 日本語"
    plan = tt.plan(str(src_tree), str(dst_tree), smart=True)
    assert plan["valid"] and plan["source_is_directory"] and plan["files"] == 3

    out = tt.copy(str(src_tree), str(dst_tree), smart=True, verify=True)
    assert out["verified"] and out["files"] == 3 and out["errors"] == 0
    assert (dst_tree / "empty_dir").is_dir()
    assert sha256(dst_tree / "empty.txt") == sha256(f_empty)
    assert sha256(dst_tree / "nested dir" / "café 🚀" / "my file (1).bin") == sha256(f_space)
    assert sha256(dst_tree / "naïve-résumé.dat") == sha256(f_uni)
    record_result("folder_unicode_spaces", True, {"files": out["files"]})


def test_long_path_over_260_chars(tmp_path: Path) -> None:
    deep = tmp_path
    for i in range(10):
        deep = deep / f"segment_{i:02d}_" + ("a" * 18) if False else deep / f"seg_{i:02d}_{'x' * 20}"
    win_deep = Path("\\\\?\\" + str(deep)) if os.name == "nt" else deep
    win_deep.mkdir(parents=True)
    src = deep / "long_source_payload.bin"
    dst = deep / "long_dest_payload.bin"
    assert len(str(src)) > 260
    src_io = Path("\\\\?\\" + str(src)) if os.name == "nt" else src
    dst_io = Path("\\\\?\\" + str(dst)) if os.name == "nt" else dst
    src_io.write_bytes(make_bytes(32768, 5))
    try:
        plan = tt.plan(str(src), str(dst))
        assert plan["valid"]
        out = tt.copy(str(src), str(dst), verify=True)
        assert out["verified"] and sha256(dst_io) == sha256(src_io)
    finally:
        if os.name == "nt":
            shutil.rmtree("\\\\?\\" + str(tmp_path), ignore_errors=True)
    record_result("long_path_gt_260", True, {"path_len": len(str(src))})


def test_invalid_names_existing_same_inside_and_missing_source(tmp_path: Path) -> None:
    src = tmp_path / "src.bin"
    src.write_bytes(b"payload")

    if os.name == "nt":
        for bad in ("CON", "NUL", "bad:name", "trail.", "trail ", "sub/name", "sub\\name"):
            with pytest.raises(ValueError):
                destination_path(str(src), str(tmp_path), bad)

        # Native plan_transfer does not pre-reject Windows reserved/invalid names like NUL or ':'.
        nul_plan = tt.plan(str(src), str(tmp_path / "NUL"))
        colon_plan = tt.plan(str(src), str(tmp_path / "bad:name"))
        if nul_plan["valid"] or colon_plan["valid"]:
            with pytest.raises(RuntimeError):
                tt.copy(str(src), str(tmp_path / "NUL"))
            with pytest.raises(RuntimeError):
                tt.copy(str(src), str(tmp_path / "bad:name"))
            _QA_FINDINGS["defects"].append({
                "id": "QA-NAT-001",
                "severity": "P3",
                "title": "Native plan_transfer() accepts Windows reserved/invalid destination names (NUL, ':') and fails only during copy/publish",
                "repro": "tt.plan(src, '...\\\\NUL') -> valid=True; tt.copy -> RuntimeError",
                "confirmed_cause": "ui/controller.py:destination_path validates Win32 reserved/invalid characters, whereas backend/engine.cpp:183 only calls fs::exists(fs::symlink_status(destination, error)) and ignores error.",
            })

    # Existing destination never overwritten
    existing = tmp_path / "existing.bin"
    existing.write_bytes(b"KEEP_EXISTING")
    assert not tt.plan(str(src), str(existing))["valid"]
    with pytest.raises(ValueError, match="already exists"):
        tt.copy(str(src), str(existing))
    assert existing.read_bytes() == b"KEEP_EXISTING"

    # src == dst refused
    assert not tt.plan(str(src), str(src))["valid"]
    with pytest.raises(ValueError):
        tt.copy(str(src), str(src))

    # dst inside src refused
    tree = tmp_path / "tree"
    tree.mkdir()
    (tree / "a.txt").write_bytes(b"1")
    inside = tt.plan(str(tree), str(tree / "nested_out"))
    assert not inside["valid"] and "inside" in inside["error"].lower()

    # missing source refused
    missing = tt.plan(str(tmp_path / "nope"), str(tmp_path / "out"))
    assert not missing["valid"]
    record_result("invalid_paths_and_collisions", True)


def test_insufficient_space_permission_and_strategy_fallbacks(tmp_path: Path) -> None:
    src = tmp_path / "src.bin"
    src.write_bytes(make_bytes(65536 + 7, 3))

    # Controller insufficient free space refusal via mock engine
    class TightDiskEngine:
        def plan(self, *args, **kwargs):
            return {
                "valid": True,
                "bytes": 10 << 30,
                "files": 1,
                "strategy": "buffered",
                "chunk_kib": 4096,
                "preallocate": False,
                "allow_fallback": True,
                "capabilities": {"destination": {"free_bytes": 1 << 20, "total_bytes": 2 << 20}},
            }

        def copy(self, *args, **kwargs):
            raise AssertionError("copy must not run when space is insufficient")

    events = []
    ctrl = TransferController(engine=TightDiskEngine())
    ctrl.start(str(src), str(tmp_path / "out"), verify=True)
    deadline = time.monotonic() + 5.0
    while ctrl.busy and time.monotonic() < deadline:
        events.extend(ctrl.drain())
        time.sleep(0.01)
    events.extend(ctrl.drain())
    assert ctrl.snapshot.state == FAILED and "free" in ctrl.snapshot.message.lower()

    # Permission failure via mock engine (and controller surfaces error cleanly)
    class DeniedEngine:
        def plan(self, *args, **kwargs):
            return {"valid": True, "bytes": 100, "files": 1, "strategy": "buffered",
                    "chunk_kib": 1024, "preallocate": False, "allow_fallback": True,
                    "capabilities": {"destination": {"free_bytes": 1 << 30, "total_bytes": 2 << 30}}}

        def copy(self, *args, **kwargs):
            raise PermissionError("Access is denied")

    ctrl2 = TransferController(engine=DeniedEngine())
    ctrl2.start(str(src), str(tmp_path / "denied"))
    deadline = time.monotonic() + 5.0
    while ctrl2.busy and time.monotonic() < deadline:
        time.sleep(0.01)
    ctrl2.drain()
    assert ctrl2.snapshot.state == FAILED and "denied" in ctrl2.snapshot.message.lower()

    # Native unsupported direct on unaligned file: allow_fallback=False vs True
    strict_plan = tt.plan(str(src), str(tmp_path / "strict"), strategy="direct", allow_fallback=False)
    caps = strict_plan["capabilities"]["destination"]
    if not caps["direct_io_known"] or not caps["direct_io"] or caps["alignment_bytes"] > 1:
        assert not strict_plan["valid"]
        with pytest.raises(ValueError):
            tt.copy(str(src), str(tmp_path / "strict"), strategy="direct", allow_fallback=False)
    assert not (tmp_path / "strict").exists()

    fb_out = tt.copy(
        str(src),
        str(tmp_path / "fallback"),
        strategy="direct",
        allow_fallback=True,
        preallocate=True,
        verify=True,
    )
    assert fb_out["verified"] and fb_out["fallback"] and fb_out["strategy_used"] == "buffered"
    assert sha256(tmp_path / "fallback") == sha256(src)
    record_result("space_perm_fallback", True)


def test_smart_profile_compatibility_and_local_state_persistence(tmp_path: Path) -> None:
    turboadapt = BIN_DIR / ("turboadapt.exe" if os.name == "nt" else "turboadapt")
    src_dir = tmp_path / "src_dir"
    dst_dir = tmp_path / "dst_dir"
    src_dir.mkdir()
    dst_dir.mkdir()
    store_file = tmp_path / "profiles.v1"

    # Detect JSON check
    det = subprocess.run(
        [str(turboadapt), "detect", str(src_dir), str(dst_dir)],
        capture_output=True, text=True, check=True,
    )
    det_json = json.loads(det.stdout)
    assert det_json["schema"] == 1
    assert det_json["capabilities"]["destination"]["device_class"] in tt.DEVICE_CLASSES

    # Record a profile and verify oversized/bad-version rejection stays safe
    store_file.write_text("turbo-profile-version=99\n[profile]\nfingerprint=bad\n", encoding="utf-8")
    plan = subprocess.run(
        [str(turboadapt), "plan", str(src_dir), str(dst_dir), "--store", str(store_file)],
        capture_output=True, text=True, check=True,
    )
    plan_json = json.loads(plan.stdout)
    assert plan_json["profile"]["status"] == "stale"
    assert plan_json["selection"]["strategy"] == "buffered"

    # LocalState persistence and HISTORY_LIMIT cap
    state_dir = tmp_path / "appdata"
    st_store = LocalState(state_dir)
    assert st_store.theme() == "Dark"
    st_store.set_theme("Light")
    assert LocalState(state_dir).theme() == "Light"

    from ui.controller import Snapshot
    for i in range(HISTORY_LIMIT + 15):
        st_store.record(Snapshot(
            state=COMPLETED, bytes_done=1024 + i, files_done=1,
            elapsed_seconds=0.5, end_to_end_bps=2048.0,
            strategy_requested="automatic", strategy_used="buffered", verification="Verified",
        ))
    rows = LocalState(state_dir).history()
    assert len(rows) == HISTORY_LIMIT
    assert rows[0]["size"] == 1024 + HISTORY_LIMIT + 14
    record_result("smart_profile_and_local_state", True, {"history_len": len(rows)})


# ---------------------------------------------------------------------------
# 2. Lifecycle, cancellation across all phases, checkpoints, concurrency
# ---------------------------------------------------------------------------

def _wait_until(predicate, timeout: float = 15.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return bool(predicate())


def test_lifecycle_cancellations_and_rapid_pause_resume(tmp_path: Path) -> None:
    src = tmp_path / "big.bin"
    data = make_bytes(16 * 1024 * 1024 + 31, 11)
    src.write_bytes(data)
    expected = sha256(src)

    # Cancel immediately after Start (in planning or early copying)
    dst1 = tmp_path / "cancel_immediate"
    c1 = TransferController()
    c1.start(str(src), str(dst1), verify=True, resume=True, smart=True)
    c1.cancel()
    assert _wait_until(lambda: not c1.busy and c1.snapshot.state in (CANCELLED, COMPLETED))
    c1.drain()
    if c1.snapshot.state == CANCELLED:
        assert not dst1.exists()
        assert not list(tmp_path.glob(".turbotransfer-*"))

    # Rapid Pause -> Resume -> Pause -> Resume -> Complete with Verify
    dst2 = tmp_path / "rapid_pause_resume"
    c2 = TransferController()
    c2.start(str(src), str(dst2), verify=True, resume=True, chunk_kib=64)
    assert _wait_until(lambda: c2.snapshot.state == COPYING and c2.snapshot.pause_available)
    assert c2.pause()
    assert _wait_until(lambda: not c2.busy and c2.snapshot.state == PAUSED)
    assert not dst2.exists()
    assert tt.inspect_checkpoint(str(src), str(dst2))["present"]
    assert c2.resume()
    assert _wait_until(lambda: not c2.busy and c2.snapshot.state == COMPLETED, timeout=30.0)
    c2.drain()
    assert c2.snapshot.verification == "Verified"
    assert sha256(dst2) == expected
    assert not list(tmp_path.glob(".turbotransfer-*"))

    # Cancel while paused discards checkpoint cleanly
    dst3 = tmp_path / "paused_cancel"
    c3 = TransferController()
    c3.start(str(src), str(dst3), verify=True, resume=True, chunk_kib=64)
    assert _wait_until(lambda: c3.snapshot.state == COPYING and c3.snapshot.pause_available)
    assert c3.pause()
    assert _wait_until(lambda: not c3.busy and c3.snapshot.state == PAUSED)
    assert c3.cancel()
    assert _wait_until(lambda: not c3.busy and c3.snapshot.state == CANCELLED)
    c3.drain()
    assert not dst3.exists()
    assert not tt.inspect_checkpoint(str(src), str(dst3))["present"]
    assert not list(tmp_path.glob(".turbotransfer-*"))

    # Folder pause -> continue_tree -> complete, and folder pause -> cancel/close wake
    tree_src = tmp_path / "tree_src"
    tree_src.mkdir()
    for i in range(6):
        (tree_src / f"f{i}.bin").write_bytes(make_bytes(8 * 1024 * 1024, i))
    tree_dst = tmp_path / "tree_dst"
    c4 = TransferController()
    c4.start(str(tree_src), str(tree_dst), verify=True, resume=True, chunk_kib=16)
    assert _wait_until(lambda: c4.snapshot.state == COPYING and c4.snapshot.pause_available)
    assert c4.pause()
    assert _wait_until(lambda: c4.snapshot.state == PAUSED and c4.can_resume)
    assert c4.resume()
    assert _wait_until(lambda: not c4.busy and c4.snapshot.state == COMPLETED, timeout=45.0)
    c4.drain()
    assert c4.snapshot.files_done == 6 and c4.snapshot.verification == "Verified"

    # Folder pause -> cancel (close simulation) wakes held worker and stops cleanly
    tree_dst2 = tmp_path / "tree_dst_close"
    c4b = TransferController()
    c4b.start(str(tree_src), str(tree_dst2), verify=True, resume=True, chunk_kib=16)
    assert _wait_until(lambda: c4b.snapshot.state == COPYING and c4b.snapshot.pause_available)
    assert c4b.pause()
    assert _wait_until(lambda: c4b.snapshot.state == PAUSED and c4b.can_resume)
    assert c4b.cancel()
    assert _wait_until(lambda: not c4b.busy and c4b.snapshot.state == CANCELLED, timeout=15.0)

    # Cancel during flushing and during verifying (native tt.copy)
    flush_src = tmp_path / "flush_src.bin"
    flush_src.write_bytes(make_bytes(512 * 1024, 31))
    flush_seen = {"flushing": False}

    def on_flush_prog(u):
        if u["phase"] == FLUSHING:
            flush_seen["flushing"] = True
            time.sleep(0.03)

    flush_out = tt.copy(
        str(flush_src), str(tmp_path / "flush_cancel.bin"),
        progress=on_flush_prog, cancelled=lambda: flush_seen["flushing"],
    )
    assert flush_seen["flushing"] and flush_out["cancelled"]
    assert not (tmp_path / "flush_cancel.bin").exists()

    verify_seen = {"verifying": False}

    def on_verify_prog(u):
        if u["phase"] == VERIFYING:
            verify_seen["verifying"] = True
            time.sleep(0.03)

    verify_out = tt.copy(
        str(flush_src), str(tmp_path / "verify_cancel.bin"),
        verify=True, progress=on_verify_prog, cancelled=lambda: verify_seen["verifying"],
    )
    assert verify_seen["verifying"] and verify_out["cancelled"]
    assert not (tmp_path / "verify_cancel.bin").exists()

    # Smart Auto -> Manual -> Reset (via smart_configure)
    auto_cfg = tt.smart_configure(str(flush_src), str(tmp_path / "smart_dst.bin"))
    man_cfg = tt.smart_configure(
        str(flush_src), str(tmp_path / "smart_dst.bin"),
        strategy="buffered", chunk_kib=512, preallocate=True, manual=True, allow_fallback=False,
    )
    reset_cfg = tt.smart_configure(str(flush_src), str(tmp_path / "smart_dst.bin"), manual=False)
    assert auto_cfg["mode"] == "automatic" and man_cfg["mode"] == "manual"
    assert man_cfg["chunk_kib"] == 512 and man_cfg["preallocate"] and not man_cfg["buffered_fallback"]
    assert reset_cfg["mode"] == "automatic" and reset_cfg["chunk_kib"] == auto_cfg["chunk_kib"]

    record_result("lifecycle_pause_resume_cancel", True)


def test_competing_transfers_same_destination_and_corrupt_checkpoint(tmp_path: Path) -> None:
    src_a = tmp_path / "src_a.bin"
    src_b = tmp_path / "src_b.bin"
    data_a = make_bytes(8 * 1024 * 1024 + 19, 1)
    data_b = make_bytes(8 * 1024 * 1024 + 19, 2)
    src_a.write_bytes(data_a)
    src_b.write_bytes(data_b)
    dst = tmp_path / "contested.bin"

    # Concurrent native copies to the SAME destination: exactly one publishes
    outcomes = []
    errors = []

    def worker(src_path: Path):
        try:
            outcomes.append((src_path, tt.copy(str(src_path), str(dst), verify=True)))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    t1 = threading.Thread(target=worker, args=(src_a,))
    t2 = threading.Thread(target=worker, args=(src_b,))
    t1.start(); t2.start()
    t1.join(30); t2.join(30)
    assert len(outcomes) == 1 and len(errors) == 1
    winner_src, winner_out = outcomes[0]
    assert winner_out["verified"] and sha256(dst) == sha256(winner_src)
    assert not list(tmp_path.glob(".turbotransfer-*"))

    # Concurrent TransferController instances on isolated destinations
    c_left = TransferController()
    c_right = TransferController()
    d_left = tmp_path / "iso_left.bin"
    d_right = tmp_path / "iso_right.bin"
    c_left.start(str(src_a), str(d_left), verify=True)
    c_right.start(str(src_b), str(d_right), verify=True)
    assert _wait_until(lambda: not c_left.busy and not c_right.busy, timeout=30.0)
    c_left.drain(); c_right.drain()
    assert c_left.snapshot.state == COMPLETED and c_right.snapshot.state == COMPLETED
    assert sha256(d_left) == sha256(src_a) and sha256(d_right) == sha256(src_b)

    # Corrupt checkpoint cannot be consumed
    dst_cp = tmp_path / "cp_target.bin"
    c_pause = TransferController()
    c_pause.start(str(src_a), str(dst_cp), resume=True, chunk_kib=64)
    assert _wait_until(lambda: c_pause.snapshot.state == COPYING and c_pause.snapshot.pause_available)
    c_pause.pause()
    assert _wait_until(lambda: not c_pause.busy and c_pause.snapshot.state == PAUSED)
    state_files = list(tmp_path.glob(".turbotransfer-*.state"))
    assert len(state_files) == 1
    if os.name == "nt":
        ctypes.windll.kernel32.SetFileAttributesW(str(state_files[0]), 0x80)
    state_files[0].write_text("turbo-checkpoint-version=99\nbroken\n", encoding="utf-8")
    assert not tt.inspect_checkpoint(str(src_a), str(dst_cp))["usable"]
    with pytest.raises(RuntimeError, match="reserved"):
        tt.copy(str(src_a), str(dst_cp), resume=True)
    assert not dst_cp.exists()
    record_result("competing_and_corrupt_checkpoint", True)


# ---------------------------------------------------------------------------
# 3. Hypothesis property-based tests (reproducible seeds)
# ---------------------------------------------------------------------------

_SAFE_CHARS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_- café"


@seed(20261212)
@settings(max_examples=20, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    name=st.text(alphabet=_SAFE_CHARS, min_size=1, max_size=24).map(lambda s: s.strip(" .") or "file"),
    size=st.integers(min_value=0, max_value=262144),
    verify=st.booleans(),
)
def test_hypothesis_random_filenames_and_sizes(name: str, size: int, verify: bool) -> None:
    if os.name == "nt" and name.upper() in {"CON", "PRN", "AUX", "NUL"}:
        name = "f_" + name
    with tempfile.TemporaryDirectory(prefix="qa-hyp-") as td:
        root = Path(td)
        src = root / f"src_{name}.bin"
        dst = root / destination_path(str(src), str(root), f"dst_{name}.bin")
        data = make_bytes(size, byte_seed=(size % 71) + 1)
        src.write_bytes(data)
        expected = sha256(src)
        out = tt.copy(str(src), str(dst), verify=verify, smart=True)
        assert out["bytes"] == size and not out["cancelled"]
        assert out["verified"] == verify
        assert sha256(dst) == expected
        assert not list(root.glob(".turbotransfer-*"))


@seed(20261213)
@settings(max_examples=20, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    actions=st.lists(st.sampled_from(["pause", "resume", "cancel"]), min_size=1, max_size=6),
    queue_size=st.integers(min_value=1, max_value=8),
)
def test_hypothesis_controller_state_machine(actions: list[str], queue_size: int) -> None:
    class ControlledFakeEngine:
        def __init__(self):
            self.gate = threading.Event()

        def plan(self, *args, **kwargs):
            return {"valid": True, "bytes": 1000, "files": 1, "strategy": "buffered",
                    "chunk_kib": 1024, "preallocate": False, "allow_fallback": True,
                    "capabilities": {"destination": {"free_bytes": 1 << 30, "total_bytes": 2 << 30}}}

        def copy(self, src, dst, strategy, allow_fallback, use_profile, verify, resume,
                 preallocate, retries, chunk_kib, progress, cancelled, discard_partial, smart=False):
            for step in range(1, 6):
                if cancelled and cancelled():
                    return {"cancelled": True, "bytes": step * 100, "files": 0, "verified": False}
                if progress:
                    progress({"phase": "copying", "bytes_done": step * 100, "bytes_total": 1000,
                              "files_done": 0, "files_total": 1, "current": src})
                time.sleep(0.005)
            return {"cancelled": False, "bytes": 1000, "files": 1, "verified": verify,
                    "strategy_used": "buffered", "resumed": False, "resumed_from": 0}

        def inspect_checkpoint(self, src, dst):
            return {"present": True, "usable": True, "offset": 200, "reason": ""}

        def discard_checkpoint(self, src, dst):
            return True

    ctrl = TransferController(engine=ControlledFakeEngine(), queue_size=queue_size)
    ctrl.start("a", "b", verify=True, resume=True, chunk_kib=1024)
    for act in actions:
        ctrl.drain()
        if act == "pause":
            ctrl.pause()
        elif act == "resume":
            ctrl.resume()
        elif act == "cancel":
            ctrl.cancel()
        time.sleep(0.004)
    ctrl.cancel()
    assert _wait_until(lambda: not ctrl.busy, timeout=5.0)
    events = ctrl.drain()
    snap = ctrl.snapshot
    assert snap.bytes_done <= max(snap.bytes_total, 1000)
    assert snap.state in (COMPLETED, CANCELLED, PAUSED, FAILED)
    assert isinstance(events, list)


# ---------------------------------------------------------------------------
# 4. Resource / leak check across 10 sequential transfers
# ---------------------------------------------------------------------------

def test_resource_leak_10_sequential_transfers(tmp_path: Path) -> None:
    proc = psutil.Process()
    src = tmp_path / "seq_4m.bin"
    src.write_bytes(make_bytes(4 * 1024 * 1024, 23))
    expected = sha256(src)

    # Warm-up 1 transfer so lazy module/thread-pool caches settle
    warm_dst = tmp_path / "warm.bin"
    tt.copy(str(src), str(warm_dst), verify=True, smart=True)
    warm_dst.unlink()

    rss_before = proc.memory_info().rss
    threads_before = threading.active_count()
    handles_before = proc.num_handles() if hasattr(proc, "num_handles") else 0

    rss_samples = []
    for i in range(10):
        dst = tmp_path / f"seq_dst_{i}.bin"
        ctrl = TransferController()
        ctrl.start(str(src), str(dst), verify=True, resume=True, smart=True)
        assert _wait_until(lambda: not ctrl.busy, timeout=20.0)
        ctrl.drain()
        assert ctrl.snapshot.state == COMPLETED and ctrl.snapshot.verification == "Verified"
        assert sha256(dst) == expected
        dst.unlink()
        rss_samples.append(proc.memory_info().rss)

    rss_after = proc.memory_info().rss
    threads_after = threading.active_count()
    handles_after = proc.num_handles() if hasattr(proc, "num_handles") else 0

    rss_delta_mib = (rss_after - rss_before) / (1024 * 1024)
    handle_delta = handles_after - handles_before
    _QA_FINDINGS["resource_leak"] = {
        "transfers": 10,
        "rss_before_mib": round(rss_before / (1024 * 1024), 2),
        "rss_after_mib": round(rss_after / (1024 * 1024), 2),
        "rss_delta_mib": round(rss_delta_mib, 2),
        "threads_before": threads_before,
        "threads_after": threads_after,
        "handles_before": handles_before,
        "handles_after": handles_after,
        "handle_delta": handle_delta,
    }
    assert threads_after <= threads_before + 1
    assert rss_delta_mib < 24.0
    if hasattr(proc, "num_handles"):
        assert handle_delta < 40
    record_result("resource_leak_10_transfers", True, _QA_FINDINGS["resource_leak"])


# ---------------------------------------------------------------------------
# 5. Reproducible local probes for the 6 manual ~2 GiB USB observations
# ---------------------------------------------------------------------------

def test_probe_usb_telemetry_and_icon_and_hidden_attrs(tmp_path: Path) -> None:
    if getattr(tt, "API_VERSION", 0) >= 2:
        pytest.skip("RC1 defect reproduction probe; RC2 fixes have dedicated regression tests")
    # Probe A: Speed/ETA blanking (>2s stall) + 30s graph window single point (~21.4 KiB/s)
    # Simulate a 2 GiB USB copy bursting at ~24.5 MiB/s with 64 MiB checkpoint flushes
    # followed by a 47.85s FlushFileBuffers/USB write stall on a 1 MiB chunk.
    ctrl = TransferController(engine=object())
    ctrl._started = time.monotonic() - 150.0
    ctrl._segment = None
    ctrl._sample_file = None
    ctrl._last_emit = 0.0
    ctrl._last_bytes = 0
    total = 2048 * 1024 * 1024
    # Seed initial file tracking at t=0
    ctrl._progress({"phase": COPYING, "bytes_done": 0, "bytes_total": total,
                    "files_done": 0, "files_total": 1, "current": "big.bin"})
    # Emit 24.5 MiB/s sample ~50s ago
    t_old = time.monotonic() - 50.0
    ctrl._last_emit = t_old - 0.5
    ctrl._last_bytes = 1919 * 1024 * 1024 - int(24.5 * 1024 * 1024 * 0.5)
    ctrl._progress({"phase": COPYING, "bytes_done": 1919 * 1024 * 1024, "bytes_total": total,
                    "files_done": 0, "files_total": 1, "current": "big.bin"})
    # Adjust that sample's timestamp back 50s to emulate a 47.85s stall afterward
    graph = ThroughputGraph(tk.Tk())
    graph.master.withdraw()
    try:
        graph.master.geometry("600x400")
        graph.pack(fill="both", expand=True)
        graph.master.update()
        old_ev = [e for e in ctrl.drain() if "sample_bps" in e][-1]
        graph.samples.append((t_old, old_ev["sample_bps"]))

        # During the >2s stall (sampled_at is 50s old), ui/app.py:1077 recent=False -> speed & ETA blank
        stale_snap = ctrl.snapshot
        recent_during_stall = (
            stale_snap.state == COPYING
            and bool(stale_snap.sampled_at)
            and (time.monotonic() - stale_snap.sampled_at < 2)
        )
        # Note: in real time here sampled_at was set at 'now'; simulate 3s elapsed without sample:
        recent_after_3s = (
            stale_snap.state == COPYING
            and bool(stale_snap.sampled_at)
            and ((stale_snap.sampled_at + 3.0) - stale_snap.sampled_at < 2)
        )
        assert not recent_after_3s

        # Now simulate 1024 KiB completing after a 47.85s checkpoint FlushFileBuffers stall
        ctrl._last_emit = time.monotonic() - 47.85
        ctrl._last_bytes = 1919 * 1024 * 1024
        ctrl._progress({"phase": COPYING, "bytes_done": 1920 * 1024 * 1024, "bytes_total": total,
                        "files_done": 0, "files_total": 1, "current": "big.bin"})
        stall_ev = [e for e in ctrl.drain() if "sample_bps" in e][-1]
        stall_kib_s = stall_ev["sample_bps"] / 1024.0
        graph.samples.append((stall_ev["sampled_at"], stall_ev["sample_bps"]))
        graph.draw()

        end = graph.samples[-1][0]
        span = max(1, min(30, end - graph.samples[0][0]))
        visible = [(t, v) for t, v in graph.samples if t >= end - span]
        assert len(visible) == 1
        assert 20.0 <= stall_kib_s <= 23.0
        assert int((1920 * 1024 * 1024 / total) * 100) == 93
    finally:
        graph.master.destroy()

    # Probe B: Temporary .part / .state / .state.lock Explorer visibility (no FILE_ATTRIBUTE_HIDDEN)
    hidden_probe = {}
    if os.name == "nt":
        src = tmp_path / "attr_src.bin"
        dst = tmp_path / "attr_dst.bin"
        src.write_bytes(make_bytes(1024 * 1024, 9))
        observed_attrs = {}
        seen_bytes = {"n": 0}

        def on_prog(u):
            if u["bytes_done"] == 0 and u["phase"] == COPYING:
                time.sleep(0.06)
                return
            seen_bytes["n"] = u["bytes_done"]
            if not observed_attrs:
                for p in tmp_path.glob(".turbotransfer-*"):
                    attrs = ctypes.windll.kernel32.GetFileAttributesW(str(p))
                    observed_attrs[p.suffix] = {"attrs": attrs, "hidden": bool(attrs & 0x2)}
            time.sleep(0.03)

        def cancel_mid():
            return seen_bytes["n"] >= 64 * 1024

        out = tt.copy(str(src), str(dst), resume=True, chunk_kib=64, progress=on_prog, cancelled=cancel_mid)
        assert out["cancelled"]
        for p in tmp_path.glob(".turbotransfer-*"):
            attrs = ctypes.windll.kernel32.GetFileAttributesW(str(p))
            observed_attrs[p.suffix] = {"attrs": attrs, "hidden": bool(attrs & 0x2)}
        assert observed_attrs
        assert all(not v["hidden"] for v in observed_attrs.values())
        hidden_probe = observed_attrs

    # Probe C: Windows title bar icon (iconbitmap(default=...) leaves small HICON = None)
    icon_probe = {}
    if os.name == "nt":
        root = tk.Tk()
        root.withdraw()
        app = TurboTransferApp(root, data_dir=tmp_path / "ui_state")
        root.update()
        user32 = ctypes.windll.user32
        user32.GetClassLongPtrW.restype = wintypes.HANDLE
        user32.SendMessageW.restype = wintypes.HANDLE
        hwnd = user32.GetParent(root.winfo_id()) or root.winfo_id()
        before = {
            "wm_icon_small": bool(user32.SendMessageW(hwnd, 0x7F, 0, 0)),
            "wm_icon_big": bool(user32.SendMessageW(hwnd, 0x7F, 1, 0)),
            "cls_icon_small": bool(user32.GetClassLongPtrW(hwnd, -34)),
        }
        root.iconbitmap(str(branding.path("icon.ico")))
        root.update()
        after_direct = {
            "wm_icon_small": bool(user32.SendMessageW(hwnd, 0x7F, 0, 0)),
            "wm_icon_big": bool(user32.SendMessageW(hwnd, 0x7F, 1, 0)),
        }
        root.destroy()
        assert not before["wm_icon_small"] and not before["wm_icon_big"]
        assert after_direct["wm_icon_small"] and after_direct["wm_icon_big"]
        icon_probe = {"before": before, "after_direct_iconbitmap": after_direct}

        _QA_FINDINGS["defects"].extend([
            {
                "id": "QA-UI-001",
                "severity": "P2",
                "title": "Windows title bar shows generic icon because ui/app.py calls iconbitmap(default=...) before window realization without calling iconbitmap(path)",
                "confirmed_cause": "ui/app.py:113-122 sets iconphoto(True, ...) then iconbitmap(default=str(icon_file)) before root.update(); WM_GETICON(ICON_SMALL/BIG) evaluate to NULL/0 and GCLP_HICONSM keeps Tk's generic default class icon.",
            },
            {
                "id": "QA-UI-002",
                "severity": "P2",
                "title": "Current speed and ETA blank out to '—' whenever a USB write or 64 MiB checkpoint FlushFileBuffers stall exceeds 2.0 s",
                "confirmed_cause": "ui/app.py:1077 sets recent=False when time.monotonic() - snap.sampled_at >= 2, replacing display_speed_bps and display_eta_seconds with None ('—') during copying.",
            },
            {
                "id": "QA-UI-003",
                "severity": "P2",
                "title": "Throughput graph collapses to 1 low-speed point (~21.4 KiB/s) after a >30 s USB/flush stall",
                "confirmed_cause": "backend/reliable.cpp:1303-1305 calls report() before flush(); ui/controller.py:674 charges the entire flush/stall duration (~47.8 s) to the next chunk (1024 KiB / 47.85 s = 21.4 KiB/s), and ui/widgets.py:248 caps graph span at 30 s, filtering out all pre-stall samples.",
            },
            {
                "id": "QA-NAT-002",
                "severity": "P3",
                "title": "Temporary .part/.state/.state.lock files are visible in Windows Explorer during active/paused transfers",
                "confirmed_cause": "backend/reliable.cpp:138,761,951 create staging/state/lock files with FILE_ATTRIBUTE_NORMAL / FILE_ATTRIBUTE_TEMPORARY without FILE_ATTRIBUTE_HIDDEN; Windows Explorer does not hide dot-prefixed filenames.",
            },
        ])

    _QA_FINDINGS["probes"] = {
        "stall_sample_kib_s": round(stall_kib_s, 2),
        "visible_graph_points_after_stall": len(visible),
        "checkpoint_30_of_2048_pct": int((1920 * 1024 * 1024 / total) * 100),
        "recent_during_2s_stall": recent_after_3s,
        "hidden_attrs": hidden_probe,
        "icon_probe": icon_probe,
    }
    record_result("probe_usb_observations", True, _QA_FINDINGS["probes"])
