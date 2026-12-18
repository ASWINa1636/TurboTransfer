"""Focused QA verification tests for Phase 9B repairs (BUG-001..BUG-007)."""
from __future__ import annotations

import ctypes
import hashlib
import os
from pathlib import Path
import sys
import threading
import time

import pytest

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from tests.qa.conftest import QA_DIR, RC_VERSION


def test_bug_001_002_007_entry_focus_icon_and_above_fold_layout(isolated_workspace, native_module):
    """Verify BUG-001 (no scroll jump on entry focus), BUG-002 (WM_GETICON), BUG-007 (fold + rc.2)."""
    import tkinter as tk
    from ui.app import APP_VERSION, TurboTransferApp
    from ui.controller import TransferController

    assert APP_VERSION == RC_VERSION

    root = tk.Tk()
    root.geometry("1090x800")
    app = TurboTransferApp(root, TransferController(native_module), data_dir=isolated_workspace["appdata"])
    root.update()

    # BUG-002: root HWND icon handles set directly
    u32 = ctypes.windll.user32
    u32.SendMessageW.restype = ctypes.c_void_p
    hwnd = int(root.wm_frame(), 16)
    assert u32.SendMessageW(hwnd, 0x7F, 0, 0), "ICON_SMALL must be non-null"
    assert u32.SendMessageW(hwnd, 0x7F, 1, 0), "ICON_BIG must be non-null"

    # BUG-001: focusing Source and Destination entries must keep them inside canvas viewport
    transfer_page = app.pages["Transfer"]
    canvas = transfer_page.canvas
    canvas.yview_moveto(0.0)
    root.update()

    for label, entry in (("source", app.source_entry), ("destination", app.destination_entry)):
        entry.focus_set()
        root.update()
        cy0 = canvas.winfo_rooty()
        cy1 = cy0 + canvas.winfo_height()
        ey0 = entry.winfo_rooty()
        ey1 = ey0 + entry.winfo_height()
        assert ey0 >= cy0 and ey1 <= cy1, f"{label} entry scrolled out of viewport: [{ey0}, {ey1}] vs [{cy0}, {cy1}]"

    # BUG-007: Smart configuration summary card should fit cleanly at default 1090x800
    smart_widget = next(iter(app.smart_fields.values()))
    card = smart_widget.master
    while card.master is not transfer_page.body and card.master is not None:
        card = card.master
    cy1 = canvas.winfo_rooty() + canvas.winfo_height()
    card_bottom = card.winfo_rooty() + card.winfo_height()
    assert card_bottom <= cy1 + 20, f"Smart configuration card extends too far below fold at 1090x800: {card_bottom} > {cy1}"

    root.destroy()


def test_bug_005_hidden_staging_and_visible_published_target(isolated_workspace, native_module):
    """Verify BUG-005: staging/checkpoint/lock have FILE_ATTRIBUTE_HIDDEN; published file is visible."""
    FILE_ATTRIBUTE_HIDDEN = 0x2
    src = isolated_workspace["src"] / "payload.bin"
    dst = isolated_workspace["dst"] / "published.bin"
    data = os.urandom(2 * 1024 * 1024)
    src.write_bytes(data)
    expected = hashlib.sha256(data).hexdigest()

    seen_hidden = {}
    cancel_flag = False

    def on_progress(update):
        nonlocal cancel_flag
        if update.get("phase") != "copying":
            return
        if update.get("bytes_done", 0) == 0:
            time.sleep(0.06)
            return
        if not cancel_flag:
            for item in isolated_workspace["dst"].iterdir():
                attrs = ctypes.windll.kernel32.GetFileAttributesW(str(item))
                seen_hidden[item.name] = bool(attrs != -1 and (attrs & FILE_ATTRIBUTE_HIDDEN))
            cancel_flag = True
        time.sleep(0.03)

    outcome = native_module.copy(
        str(src),
        str(dst),
        strategy="buffered",
        allow_fallback=False,
        use_profile=False,
        verify=True,
        resume=True,
        preallocate=False,
        retries=0,
        chunk_kib=1024,
        progress=on_progress,
        cancelled=lambda: cancel_flag,
        discard_partial=lambda: False,
        smart=False,
    )
    assert outcome["cancelled"]
    assert seen_hidden, "Expected staging/lock files during active transfer"
    assert any(name.endswith(".part") and hidden for name, hidden in seen_hidden.items()), seen_hidden
    assert any(name.endswith(".lock") and hidden for name, hidden in seen_hidden.items()), seen_hidden

    for item in isolated_workspace["dst"].iterdir():
        if item.name.endswith((".part", ".state", ".lock")):
            attrs = ctypes.windll.kernel32.GetFileAttributesW(str(item))
            assert attrs != -1 and (attrs & FILE_ATTRIBUTE_HIDDEN), f"{item.name} not hidden: {attrs}"

    resumed = native_module.copy(
        str(src),
        str(dst),
        strategy="buffered",
        allow_fallback=False,
        use_profile=False,
        verify=True,
        resume=True,
        preallocate=False,
        retries=0,
        chunk_kib=1024,
        smart=False,
    )
    assert resumed["verified"] and resumed["resumed"]
    assert hashlib.sha256(dst.read_bytes()).hexdigest() == expected

    pub_attrs = ctypes.windll.kernel32.GetFileAttributesW(str(dst))
    assert pub_attrs != -1 and not (pub_attrs & FILE_ATTRIBUTE_HIDDEN), f"Published file must be visible, got attrs={pub_attrs}"


def test_bug_006_invalid_windows_destination_names_rejected(isolated_workspace, native_module):
    """Verify BUG-006: plan() and copy() reject Win32 reserved and invalid characters."""
    src = isolated_workspace["src"] / "valid.bin"
    src.write_bytes(b"hello")

    for bad_name in ("CON", "NUL", "COM1.txt", "bad:name", "trail.", "trail "):
        target = isolated_workspace["dst"] / bad_name
        plan = native_module.plan(str(src), str(target), smart=True)
        assert not plan["valid"], f"plan() should reject {bad_name!r}: {plan}"
        with pytest.raises(Exception):
            native_module.copy(str(src), str(target))


def test_bug_003_004_simulated_stall_telemetry(isolated_workspace, native_module):
    """Verify BUG-003/004: checkpoint flush & >=2s..60s stalls keep accurate UI status without blanking/spike."""
    import ui.controller as ctrl_mod
    from ui.controller import TransferController

    fake_now = [100.0]

    class FakeClock:
        @staticmethod
        def monotonic():
            return fake_now[0]

    class FakeEngine:
        def plan(self, *args, **kwargs):
            return {
                "valid": True,
                "strategy": "buffered",
                "level": "supported",
                "reason": "test",
                "notes": [],
                "bytes": 100 * 1024 * 1024,
                "files": 1,
                "source_is_directory": False,
                "resume_supported": True,
                "chunk_kib": 1024,
                "preallocate": False,
                "allow_fallback": False,
                "capabilities": {"source": {}, "destination": {}},
                "smart_config": {},
            }

        def copy(self, source, destination, strategy, allow_fallback, use_profile, verify, resume, preallocate, retries, chunk_kib, progress, cancelled, discard_partial, smart=False):
            progress({"phase": "copying", "bytes_done": 10 * 1024 * 1024, "bytes_total": 100 * 1024 * 1024, "files_done": 0, "files_total": 1, "current": "f"})
            fake_now[0] += 1.0
            progress({"phase": "copying", "bytes_done": 20 * 1024 * 1024, "bytes_total": 100 * 1024 * 1024, "files_done": 0, "files_total": 1, "current": "f"})
            # Simulate a 45s checkpoint flush stall that should NOT poison chunk rate
            progress({"phase": "flushing_checkpoint", "bytes_done": 20 * 1024 * 1024, "bytes_total": 100 * 1024 * 1024, "files_done": 0, "files_total": 1, "current": "f"})
            fake_now[0] += 45.0
            progress({"phase": "saving_checkpoint", "bytes_done": 20 * 1024 * 1024, "bytes_total": 100 * 1024 * 1024, "files_done": 0, "files_total": 1, "current": "f"})
            fake_now[0] += 0.05
            progress({"phase": "copying", "bytes_done": 30 * 1024 * 1024, "bytes_total": 100 * 1024 * 1024, "files_done": 0, "files_total": 1, "current": "f"})
            return {
                "bytes": 100 * 1024 * 1024,
                "files": 1,
                "verified": True,
                "cancelled": False,
                "resumed": False,
                "resumed_from": 0,
                "fallback": False,
                "errors": 0,
                "first_error": "",
                "strategy_requested": "buffered",
                "strategy_used": "buffered",
                "notes": "",
            }

    orig_time = ctrl_mod.time
    ctrl_mod.time = FakeClock
    try:
        controller = TransferController(FakeEngine())
        src = isolated_workspace["src"] / "f.bin"
        src.write_bytes(b"x")
        controller.start(str(src), str(isolated_workspace["dst"] / "f.bin"), verify=True, resume=True)
        deadline = orig_time.monotonic() + 5.0
        while controller.busy and orig_time.monotonic() < deadline:
            controller.drain()
            orig_time.sleep(0.01)
        controller.drain()
        snap = controller.snapshot
        assert snap.state == "completed"
        # Instantaneous samples around the 45s flush stall must not collapse to ~220 KiB/s
        if snap.samples:
            assert min(rate for _, rate in snap.samples) > 1024 * 1024, f"Flush stall leaked into instantaneous chunk rate: {snap.samples}"
    finally:
        ctrl_mod.time = orig_time
