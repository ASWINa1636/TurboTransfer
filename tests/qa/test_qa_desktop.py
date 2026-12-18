"""Black-box desktop QA suite against packaged build/release-rc1/TurboTransfer-1.0.0-rc.1-win-x64.exe."""
from __future__ import annotations

import ctypes
import hashlib
import json
import logging
import os
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
from ctypes import wintypes
from pathlib import Path

import psutil
import pyautogui
import pyperclip
import pytest
from PIL import ImageGrab
from pywinauto import Application

pyautogui.FAILSAFE = False
pyautogui.PAUSE = 0.03

ROOT = Path(__file__).resolve().parents[2]
EXE = Path(os.environ.get("TURBO_DESKTOP_EXE", str(
    ROOT / "build" / "release-rc1" / "TurboTransfer-1.0.0-rc.1-win-x64.exe")))
EXPECTED_EXE_SHA256 = os.environ.get(
    "TURBO_DESKTOP_SHA256", "8483cf6a5216f6b741a9a5471fe470ef07d96b8e6f0f87bc1ab9595cc50b9da2")
QA_DIR = Path(os.environ.get("TURBO_DESKTOP_QA_DIR", str(ROOT / "build" / "qa")))
SHOTS_DIR = QA_DIR / "screenshots"
LOGS_DIR = QA_DIR / "logs"
RESULTS_PATH = QA_DIR / "desktop_results.json"

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WM_GETICON = 0x007F
WM_CLOSE = 0x0010
ICON_SMALL = 0
ICON_BIG = 1
ICON_SMALL2 = 2
GCLP_HICON = -14
GCLP_HICONSM = -34
SW_RESTORE = 9
HWND_TOPMOST = -1
HWND_NOTOPMOST = -2
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
SWP_SHOWWINDOW = 0x0040
FILE_ATTRIBUTE_HIDDEN = 0x2


def _setup_logger() -> logging.Logger:
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    SHOTS_DIR.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("qa.desktop")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        fh = logging.FileHandler(LOGS_DIR / "desktop_qa.log", mode="w", encoding="utf-8")
        fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(fh)
    return logger


LOG = _setup_logger()
FINDINGS: list[dict] = []
METRICS: dict = {"tests": {}, "observations": {}}


def record_finding(fid: str, severity: str, title: str, detail: str, evidence: str = "") -> None:
    entry = {
        "id": fid,
        "severity": severity,
        "title": title,
        "detail": detail,
        "evidence": evidence,
    }
    FINDINGS.append(entry)
    LOG.warning("FINDING %s [%s] %s: %s (%s)", fid, severity, title, detail, evidence)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(4 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def write_payload(path: Path, size: int) -> str:
    block = bytes((i * 41 + 17) & 0xFF for i in range(65536))
    h = hashlib.sha256()
    with path.open("wb") as f:
        written = 0
        while written < size:
            chunk = block[: min(len(block), size - written)]
            f.write(chunk)
            h.update(chunk)
            written += len(chunk)
        f.flush()
    return h.hexdigest()


def pid_tree(root_pid: int) -> list[int]:
    try:
        parent = psutil.Process(root_pid)
        return [parent.pid] + [c.pid for c in parent.children(recursive=True)]
    except psutil.Error:
        return [root_pid]


def focus_hwnd(hwnd: int) -> None:
    user32.ShowWindow(hwnd, SW_RESTORE)
    user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW)
    user32.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW)
    fg = user32.GetForegroundWindow()
    fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
    tgt_tid = user32.GetWindowThreadProcessId(hwnd, None)
    cur_tid = kernel32.GetCurrentThreadId()
    if fg_tid and fg_tid != cur_tid:
        user32.AttachThreadInput(cur_tid, fg_tid, True)
    if tgt_tid and tgt_tid != cur_tid:
        user32.AttachThreadInput(cur_tid, tgt_tid, True)
    user32.SetForegroundWindow(hwnd)
    user32.BringWindowToTop(hwnd)
    if fg_tid and fg_tid != cur_tid:
        user32.AttachThreadInput(cur_tid, fg_tid, False)
    if tgt_tid and tgt_tid != cur_tid:
        user32.AttachThreadInput(cur_tid, tgt_tid, False)


def icon_handles(hwnd: int) -> dict[str, str]:
    out = {}
    for name, kind in (("ICON_SMALL", ICON_SMALL), ("ICON_BIG", ICON_BIG), ("ICON_SMALL2", ICON_SMALL2)):
        res = ctypes.c_size_t(0)
        user32.SendMessageTimeoutW(hwnd, WM_GETICON, kind, 0, 0x0002, 500, ctypes.byref(res))
        out[name] = hex(res.value)
    out["GCLP_HICON"] = hex(user32.GetClassLongPtrW(hwnd, GCLP_HICON))
    out["GCLP_HICONSM"] = hex(user32.GetClassLongPtrW(hwnd, GCLP_HICONSM))
    return out


class PackagedSession:
    """Manages one isolated live packaged TurboTransfer.exe desktop session."""

    def __init__(self, localappdata: Path) -> None:
        self.localappdata = localappdata
        self.proc: subprocess.Popen | None = None
        self.app: Application | None = None
        self.win = None
        self.hwnd: int = 0
        self.child_pid: int = 0
        self.startup_ms: float = 0.0

    def launch(self) -> None:
        env = os.environ.copy()
        env.pop("PYTHONPATH", None)
        env.pop("TURBO_PYTHON_DIR", None)
        env["LOCALAPPDATA"] = str(self.localappdata)
        t0 = time.perf_counter()
        self.proc = subprocess.Popen([str(EXE)], cwd=str(self.localappdata), env=env)
        deadline = time.perf_counter() + 20.0
        while time.perf_counter() < deadline:
            for pid in pid_tree(self.proc.pid):
                try:
                    app = Application(backend="uia").connect(process=pid, timeout=0.3)
                    wins = app.windows(title="TurboTransfer", class_name="TkTopLevel")
                    if wins:
                        w = wins[0]
                        if w.is_visible():
                            self.startup_ms = (time.perf_counter() - t0) * 1000
                            self.app = app
                            self.hwnd = w.handle
                            self.win = app.window(handle=self.hwnd)
                            self.child_pid = pid
                            user32.SetWindowPos(self.hwnd, 0, 10, 10, 0, 0, SWP_NOSIZE | 0x0004)
                            focus_hwnd(self.hwnd)
                            time.sleep(0.4)
                            LOG.info("Launched TurboTransfer pid=%s child=%s hwnd=%s startup=%.1f ms",
                                     self.proc.pid, pid, hex(self.hwnd), self.startup_ms)
                            return
                except Exception:
                    pass
            time.sleep(0.05)
        raise TimeoutError("Packaged TurboTransfer window did not become visible within 20s")

    def rect(self) -> tuple[int, int, int, int]:
        r = self.win.rectangle()
        return (r.left, r.top, r.right, r.bottom)

    def screenshot(self, filename: str, crop: tuple[int, int, int, int] | None = None,
                   focus: bool = True) -> Path:
        if focus:
            focus_hwnd(self.hwnd)
            time.sleep(0.15)
        box = crop or self.rect()
        out = SHOTS_DIR / filename
        ImageGrab.grab(bbox=box).save(out)
        LOG.info("Saved screenshot %s box=%s", out.name, box)
        return out

    def click_rel(self, x_rel: int, y_rel: int) -> None:
        focus_hwnd(self.hwnd)
        left, top, _, _ = self.rect()
        pyautogui.click(left + x_rel, top + y_rel)
        time.sleep(0.08)

    def select_tab(self, index: int) -> float:
        # Notebook tab bar sits at y_rel ~ 128; tabs occupy x_rel ~ 30..565
        centers = (101, 236, 366, 498)
        t0 = time.perf_counter()
        self.click_rel(centers[index], 128)
        time.sleep(0.15)
        return (time.perf_counter() - t0) * 1000

    def footer_buttons(self) -> list[tuple[int, int, int, int]]:
        """Return visible footer buttons sorted left-to-right in screen coords."""
        wr = self.win.rectangle()
        btns = []
        for d in self.win.descendants():
            r = d.rectangle()
            h = r.height()
            w = r.width()
            # Footer buttons sit strictly in the bottom action row (y_rel ~ h-75..h-48, w <= 185)
            if (wr.bottom - 76 <= r.top <= wr.bottom - 48 and 32 <= h <= 56 and 95 <= w <= 185
                    and wr.left + 20 <= r.left <= wr.left + 500):
                btns.append((r.left, r.top, r.right, r.bottom))
        # Deduplicate overlapping rects
        unique: list[tuple[int, int, int, int]] = []
        for b in sorted(btns):
            if not any(abs(b[0] - u[0]) < 8 and abs(b[1] - u[1]) < 8 for u in unique):
                unique.append(b)
        return unique

    def click_footer_button(self, index: int) -> None:
        focus_hwnd(self.hwnd)
        if index == 0:
            for control in self.win.descendants():
                if control.window_text().strip().lower() == "start transfer":
                    deadline = time.perf_counter() + 10.0
                    while not control.is_enabled() and time.perf_counter() < deadline:
                        time.sleep(0.1)
                    assert control.is_enabled(), "Start transfer did not become enabled after planning"
                    break
        btns = self.footer_buttons()
        assert index < len(btns), f"Expected footer button {index}, got {btns}"
        b = btns[index]
        pyautogui.click((b[0] + b[2]) // 2, (b[1] + b[3]) // 2)
        time.sleep(0.08)

    def start_transfer(self, destination: Path) -> None:
        """Wait for real transfer activity; retry only while no copy has started."""
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if destination.exists() or list(destination.parent.glob(".turbotransfer-*")):
                return
            self.click_footer_button(0)
            for _ in range(10):
                if destination.exists() or list(destination.parent.glob(".turbotransfer-*")):
                    return
                time.sleep(0.1)
        self.screenshot("start_transfer_timeout.png")
        raise AssertionError(f"Transfer never started: {destination.name}")

    def path_entries(self) -> list[tuple[int, int, int, int]]:
        """Find source, destination, custom_name Entry boxes on Transfer tab (even if scrolled)."""
        wr = self.win.rectangle()
        entries = []
        for d in self.win.descendants():
            r = d.rectangle()
            # Entry widgets have height ~28-44 and width 250..700 in left half of window
            if (wr.top - 400 <= r.top <= wr.bottom + 400 and 28 <= r.height() <= 44
                    and 250 <= r.width() <= 700 and r.left < wr.left + 200):
                entries.append((r.left, r.top, r.right, r.bottom))
        # Sort top-to-bottom and deduplicate
        unique: list[tuple[int, int, int, int]] = []
        for e in sorted(entries, key=lambda x: x[1]):
            if not any(abs(e[1] - u[1]) < 15 for u in unique):
                unique.append(e)
        return unique

    def scroll_transfer_top(self) -> None:
        wr = self.win.rectangle()
        pyautogui.moveTo(wr.left + 700, wr.top + 400)
        for _ in range(5):
            entries = self.path_entries()
            if entries and entries[0][1] >= wr.top + 200:
                break
            pyautogui.scroll(600)
            time.sleep(0.08)

    def set_entry(self, entry_index: int, value: str) -> None:
        focus_hwnd(self.hwnd)
        self.scroll_transfer_top()
        wr = self.win.rectangle()
        entries = self.path_entries()
        assert entry_index < len(entries), f"Missing entry {entry_index}: {entries}"
        e = entries[entry_index]
        before_top = e[1] - wr.top
        pyautogui.click((e[0] + e[2]) // 2, (e[1] + e[3]) // 2)
        time.sleep(0.08)
        # Check if clicking a visible Entry caused ScrollPage.show_focus to jump it off-screen
        after_entries = self.path_entries()
        if entry_index < len(after_entries):
            after_top = after_entries[entry_index][1] - wr.top
            if before_top >= 160 and after_top < 150 and not any(f["id"] == "QA-GUI-004" for f in FINDINGS):
                record_finding(
                    "QA-GUI-004", "P1",
                    "Clicking Source/Destination Entry scrolls the clicked field off the top of the viewport",
                    f"ScrollPage.show_focus() binds <FocusIn> on the toplevel and fires for ancestor "
                    f"frames (columns/setup height > canvas height), scrolling Entry {entry_index} from "
                    f"y_rel={before_top}px to y_rel={after_top}px (above the tab bar).",
                    "tests/qa/test_qa_desktop.py::set_entry",
                )
        pyautogui.hotkey("ctrl", "a")
        time.sleep(0.04)
        if value:
            pyperclip.copy(value)
            pyautogui.hotkey("ctrl", "v")
        else:
            pyautogui.press("backspace")
        # Move pointer off the Entry to avoid triggering a 500ms tooltip
        pyautogui.moveTo(wr.left + 60, wr.top + 190)
        time.sleep(0.08)

    def child_proc(self) -> psutil.Process:
        return psutil.Process(self.child_pid)

    def close_clean(self, timeout: float = 10.0) -> float:
        t0 = time.perf_counter()
        if self.hwnd and user32.IsWindow(self.hwnd):
            user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)
        if self.proc is not None:
            try:
                self.proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                pass
        return (time.perf_counter() - t0) * 1000

    def force_cleanup(self) -> None:
        if self.proc is not None:
            for pid in pid_tree(self.proc.pid):
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)


@pytest.fixture
def qa_env(tmp_path):
    assert EXE.is_file(), f"Missing baseline exe: {EXE}"
    actual_hash = sha256_file(EXE)
    assert actual_hash == EXPECTED_EXE_SHA256, f"Baseline exe hash changed: {actual_hash}"
    appdata = tmp_path / "appdata"
    appdata.mkdir()
    session = PackagedSession(appdata)
    yield session, tmp_path, appdata
    session.force_cleanup()


def test_01_startup_icon_bounds_and_idle_cpu(qa_env):
    session, _, _ = qa_env
    session.launch()
    p = session.child_proc()
    rss_mib = p.memory_info().rss / (1024 * 1024)
    threads = p.num_threads()
    handles = p.num_handles()

    # Measure idle CPU over 1.2s
    c0 = p.cpu_times()
    t0 = time.perf_counter()
    time.sleep(1.2)
    c1 = p.cpu_times()
    idle_cpu_pct = 100.0 * ((c1.user + c1.system) - (c0.user + c0.system)) / (time.perf_counter() - t0)

    icons = icon_handles(session.hwnd)
    LOG.info("Win32 icon handles: %s", icons)
    if icons["ICON_SMALL"] == "0x0" and icons["ICON_BIG"] == "0x0" and icons["GCLP_HICONSM"] == "0x0":
        record_finding(
            "QA-GUI-001", "P2",
            "Windows title bar displays generic Tk icon instead of TurboTransfer icon",
            "WM_GETICON (ICON_SMALL/ICON_BIG/ICON_SMALL2) and GCLP_HICONSM all return 0x0 on the "
            "packaged TkTopLevel HWND, causing Windows DWM to draw the generic Tk icon in the title bar "
            "even though the taskbar and internal header logo show TurboTransfer's icon.",
            "build/qa/screenshots/02_titlebar_icon.png",
        )

    wr = session.win.rectangle()
    session.screenshot("01_initial_dark.png")
    session.screenshot(
        "02_titlebar_icon.png",
        crop=(wr.left, wr.top, min(wr.right, wr.left + 420), min(wr.bottom, wr.top + 60)),
    )

    # Check whether Smart configuration card body is visible or clipped below scroll fold
    scroll_canvas_bottom = None
    body_bottom = None
    for d in session.win.descendants():
        r = d.rectangle()
        if r.width() > 1200 and 700 <= r.height() <= 820:
            scroll_canvas_bottom = r.bottom
        if r.width() > 1200 and r.height() > 950:
            body_bottom = r.bottom
    if scroll_canvas_bottom and body_bottom and body_bottom > scroll_canvas_bottom + 100:
        record_finding(
            "QA-GUI-002", "P3",
            "Smart configuration card sits mostly below initial scroll fold at default 1090x800 size",
            f"ScrollPage body bottom ({body_bottom}) extends {body_bottom - scroll_canvas_bottom}px "
            f"below viewport bottom ({scroll_canvas_bottom}), leaving only the Smart configuration heading peeking.",
            "build/qa/screenshots/01_initial_dark.png",
        )

    shutdown_ms = session.close_clean()
    METRICS["tests"]["startup_icon"] = {
        "startup_ms": round(session.startup_ms, 1),
        "idle_cpu_pct": round(idle_cpu_pct, 2),
        "rss_mib": round(rss_mib, 2),
        "threads": threads,
        "handles": handles,
        "icons": icons,
        "shutdown_ms": round(shutdown_ms, 1),
    }
    assert session.startup_ms < 10000
    assert idle_cpu_pct < 5.0


def test_02_screens_themes_compact_and_keyboard(qa_env):
    session, _, _ = qa_env
    session.launch()

    # Check tab switching latencies and capture Devices + Settings
    tab_times = []
    for idx in (1, 2, 3, 0):
        tab_times.append(round(session.select_tab(idx), 1))
        if idx == 2:
            session.screenshot("06_devices_tab.png")
        elif idx == 3:
            session.screenshot("07_settings_tab.png")

    # Open Advanced settings on Transfer tab
    session.click_rel(140, 815)
    time.sleep(0.2)
    session.screenshot("05_advanced_and_smart.png")

    # Switch to Settings -> click Light theme radio -> verify pixel background changes -> screenshot
    session.select_tab(3)
    time.sleep(0.15)
    # Light radio sits beside Dark on Appearance card around (135, 290)
    session.click_rel(145, 275)
    time.sleep(0.25)
    session.select_tab(0)
    light_shot = session.screenshot("03_light_theme.png")
    from PIL import Image
    im = Image.open(light_shot)
    bg_pixel = im.getpixel((im.width - 40, 120))
    assert sum(bg_pixel[:3]) > 500, f"Expected bright Light theme pixel, got {bg_pixel}"

    # Switch back to Dark
    session.select_tab(3)
    session.click_rel(70, 290)
    time.sleep(0.2)
    session.select_tab(0)

    # Resize to compact layout (~850x625 physical = ~680x500 logical at 125% DPI)
    wr = session.win.rectangle()
    t_res0 = time.perf_counter()
    user32.MoveWindow(session.hwnd, wr.left, wr.top, 850, 625, True)
    time.sleep(0.35)
    resize_ms = (time.perf_counter() - t_res0) * 1000
    session.screenshot("04_compact_layout.png")

    cwr = session.win.rectangle()
    btns = session.footer_buttons()
    assert len(btns) >= 3, f"Footer buttons missing at compact size: {btns}"
    for b in btns:
        assert b[3] <= cwr.bottom, f"Button clipped below compact window bottom: {b} vs {cwr}"
        assert b[2] <= cwr.right, f"Button clipped right of compact window: {b} vs {cwr}"

    # Keyboard navigation + File dialog Esc check
    focus_hwnd(session.hwnd)
    for _ in range(4):
        pyautogui.press("tab")
    # Click File... button (next to source Entry) and close dialog with Esc
    session.scroll_transfer_top()
    entries = session.path_entries()
    src_entry = entries[0]
    pyautogui.click(src_entry[2] + 60, (src_entry[1] + src_entry[3]) // 2)
    time.sleep(0.6)
    pyautogui.press("esc")
    time.sleep(0.3)

    session.close_clean()
    METRICS["tests"]["screens_themes_compact"] = {
        "tab_switch_ms": tab_times,
        "resize_ms": round(resize_ms, 1),
        "light_bg_pixel": bg_pixel,
        "compact_footer_buttons": len(btns),
    }


def test_03_transfers_unicode_collision_and_persistence(qa_env):
    session, tmp_path, appdata = qa_env
    session.launch()

    src_dir = tmp_path / "src_files"
    dst_dir = tmp_path / "dst_files"
    src_dir.mkdir()
    dst_dir.mkdir()

    unicode_file = src_dir / "résumé café 2026 — test.bin"
    expected_file_hash = write_payload(unicode_file, 4 * 1024 * 1024)

    tree_src = src_dir / "nested folder"
    (tree_src / "sub dir").mkdir(parents=True)
    nested_a = tree_src / "sub dir" / "alpha.txt"
    nested_empty = tree_src / "sub dir" / "empty.bin"
    nested_a_hash = write_payload(nested_a, 256 * 1024)
    nested_empty.write_bytes(b"")

    # 1. Single Unicode file transfer
    session.set_entry(0, str(unicode_file))
    session.set_entry(1, str(dst_dir))
    time.sleep(0.6)  # allow 300ms debounce + native plan
    session.click_footer_button(0)  # Start transfer

    out_file = dst_dir / unicode_file.name
    deadline = time.perf_counter() + 20.0
    while time.perf_counter() < deadline:
        if out_file.is_file() and len(session.footer_buttons()) == 2:
            break
        time.sleep(0.1)
    if not out_file.is_file():
        session.screenshot("rc2_unicode_transfer_missing.png")
    assert out_file.is_file(), "Unicode destination file was not published"
    assert sha256_file(out_file) == expected_file_hash
    assert sha256_file(unicode_file) == expected_file_hash
    session.screenshot("10_completed_summary.png")

    # 2. Click New transfer (button 0 when finished), then attempt collision on existing file
    session.click_footer_button(0)
    time.sleep(0.2)
    session.set_entry(0, str(unicode_file))
    session.set_entry(1, str(dst_dir))
    time.sleep(0.5)
    session.click_footer_button(0)  # Start transfer -> must fail, not overwrite!
    deadline = time.perf_counter() + 10.0
    while time.perf_counter() < deadline:
        if len(session.footer_buttons()) == 2:
            break
        time.sleep(0.1)
    assert sha256_file(out_file) == expected_file_hash
    session.screenshot("12_error_collision.png")

    # 3. Click New transfer, then folder transfer with nested + empty file
    session.click_footer_button(0)
    time.sleep(0.2)
    session.set_entry(0, str(tree_src))
    session.set_entry(1, str(dst_dir))
    time.sleep(0.6)
    session.click_footer_button(0)
    out_nested_a = dst_dir / "nested folder" / "sub dir" / "alpha.txt"
    out_nested_empty = dst_dir / "nested folder" / "sub dir" / "empty.bin"
    deadline = time.perf_counter() + 20.0
    while time.perf_counter() < deadline:
        if out_nested_a.is_file() and out_nested_empty.is_file() and len(session.footer_buttons()) == 2:
            break
        time.sleep(0.1)
    assert sha256_file(out_nested_a) == nested_a_hash
    assert out_nested_empty.read_bytes() == b""

    # 4. Inspect History tab + switch theme to Light + restart & verify persistence
    session.select_tab(1)
    time.sleep(0.25)
    session.screenshot("11_history_tab.png")
    session.select_tab(3)
    session.click_rel(145, 275)  # Light theme
    time.sleep(0.25)
    session.close_clean()

    db_path = appdata / "TurboTransfer" / "dashboard.sqlite3"
    assert db_path.is_file(), "dashboard.sqlite3 not created"
    with sqlite3.connect(db_path) as db:
        rows = db.execute("SELECT status, verification FROM history ORDER BY id").fetchall()
        theme = db.execute("SELECT theme FROM appearance WHERE id=1").fetchone()
    assert len(rows) == 2, f"Expected 2 completed history rows, got {rows}"
    assert theme == ("Light",), f"Expected Light theme persisted, got {theme}"

    # Restart packaged exe with same isolated LOCALAPPDATA and confirm Light theme persisted
    session2 = PackagedSession(appdata)
    try:
        session2.launch()
        shot2 = session2.screenshot("11b_restarted_light_persisted.png")
        from PIL import Image
        im2 = Image.open(shot2)
        bg2 = im2.getpixel((im2.width - 40, 120))
        assert sum(bg2[:3]) > 500, f"Theme did not persist across restart: {bg2}"
        session2.close_clean()
    finally:
        session2.force_cleanup()

    METRICS["tests"]["transfers_persistence"] = {
        "history_rows": rows,
        "persisted_theme": theme[0],
        "unicode_verified": True,
        "folder_empty_file_verified": True,
        "collision_preserved_target": True,
    }


def test_04_large_telemetry_pause_resume_cancel_and_temp_visibility(qa_env):
    session, tmp_path, _ = qa_env
    session.launch()

    src_dir = tmp_path / "big_src"
    dst_dir = tmp_path / "big_dst"
    src_dir.mkdir()
    dst_dir.mkdir()
    big_file = src_dir / "payload_1536m.bin"
    big_hash = write_payload(big_file, 1536 * 1024 * 1024)
    # Delay actual native staging writes in the isolated packaged child. The
    # delay is bounded and the hook disappears when the QA process exits.
    import frida
    injection = frida.attach(session.child_pid)
    stall = threading.Event()
    script = injection.create_script(r'''
const kernel = Process.getModuleByName("KernelBase.dll");
const pathOf = new NativeFunction(kernel.getExportByName("GetFinalPathNameByHandleW"),
                                  "uint32", ["pointer", "pointer", "uint32", "uint32"]);
let bytes = 0;
let stalled = false;
Interceptor.attach(kernel.getExportByName("WriteFile"), {
    onEnter(args) {
        const buffer = Memory.alloc(65536);
        const n = pathOf(args[0], buffer, 32768, 0);
        if (!n || n >= 32768) return;
        const path = buffer.readUtf16String(n).toLowerCase();
        if (!path.includes("big_dst") || !path.endsWith(".part")) return;
        bytes += args[2].toUInt32();
        Thread.sleep(0.04);
        if (!stalled && bytes >= 128 * 1024 * 1024) {
            stalled = true;
            send({event: "stall", bytes: bytes});
            Thread.sleep(10);
        }
    }
});
''')
    script.on("message", lambda message, _: stall.set() if message.get("payload", {}).get("event") == "stall" else None)
    script.load()

    try:
        session.set_entry(0, str(big_file))
        session.set_entry(1, str(dst_dir))
        time.sleep(0.7)

        # Start 1.5 GiB copy
        session.start_transfer(dst_dir / big_file.name)
        assert stall.wait(30), "Native staging-write stall was not injected"
        time.sleep(3)
        session.screenshot("rc2_controlled_storage_stall.png")
        response = ctypes.c_size_t()
        assert user32.SendMessageTimeoutW(session.hwnd, 0, 0, 0, 2, 1000, ctypes.byref(response)), "GUI blocked during storage stall"
        part_seen = []
        hidden_flags = {}
        copy_shot_taken = False
        paused = False
        pause_ms = None

        deadline = time.perf_counter() + 40.0
        while time.perf_counter() < deadline:
            temp_entries = list(dst_dir.glob(".turbotransfer-*"))
            for p in temp_entries:
                if p.name not in hidden_flags:
                    attrs = kernel32.GetFileAttributesW(str(p))
                    hidden_flags[p.name] = bool(attrs != 0xFFFFFFFF and (attrs & FILE_ATTRIBUTE_HIDDEN))
                    part_seen.append(p.name)
            if not copy_shot_taken and any(p.name.endswith(".part") and p.stat().st_size > 64 * 1024 * 1024 for p in temp_entries):
                session.screenshot("08_copying_telemetry.png")
                copy_shot_taken = True
                # Pause mid-transfer
                t_p0 = time.perf_counter()
                session.click_footer_button(1)  # Pause
                # Wait until Pause thread settles (lock file disappears when worker stops)
                p_deadline = time.perf_counter() + 15.0
                while time.perf_counter() < p_deadline:
                    locks = list(dst_dir.glob("*.lock"))
                    if not locks and list(dst_dir.glob("*.state")):
                        pause_ms = (time.perf_counter() - t_p0) * 1000
                        paused = True
                        break
                    time.sleep(0.05)
                # Let Tk poll cycle flip "Pausing..." -> "Resume" and render paused summary
                time.sleep(0.8)
                session.screenshot("09_paused_state.png")
                # Check controls locked while paused: trying to edit Source entry must not mutate it
                session.set_entry(0, "SHOULD_BE_LOCKED")
                break
            time.sleep(0.05)

        assert paused, "Failed to pause 1.5 GiB transfer with checkpoint state"
        if any(not is_hidden for is_hidden in hidden_flags.values()):
            record_finding(
                "QA-GUI-003", "P3",
                "Temporary staging/checkpoint/lock files do not set Windows FILE_ATTRIBUTE_HIDDEN",
                f"Observed visible Explorer files in destination: {hidden_flags}. "
                "Setting FILE_ATTRIBUTE_HIDDEN on Windows temp files keeps Explorer clean while preserving safety.",
                "tests/qa/test_qa_desktop.py::test_04",
            )

        # Resume and wait for verified completion
        t_r0 = time.perf_counter()
        session.click_footer_button(1)  # Resume
        time.sleep(0.15)
        resume_ms = (time.perf_counter() - t_r0) * 1000
        out_big = dst_dir / big_file.name
        c_deadline = time.perf_counter() + 60.0
        while time.perf_counter() < c_deadline:
            if out_big.is_file() and len(session.footer_buttons()) == 2:
                break
            time.sleep(0.15)
        assert out_big.is_file(), "Resumed 1.5 GiB transfer did not complete"
        assert sha256_file(out_big) == big_hash
        assert not list(dst_dir.glob(".turbotransfer-*"))
        out_big.unlink()

        # Second run: Cancel mid-copy and verify clean discard
        session.click_footer_button(0)  # New transfer
        time.sleep(0.2)
        session.set_entry(0, str(big_file))
        session.set_entry(1, str(dst_dir))
        time.sleep(0.6)
        session.click_footer_button(0)  # Start
        cancel_ms = None
        cancel_clicked = False
        c2_deadline = time.perf_counter() + 25.0
        while time.perf_counter() < c2_deadline:
            temp_now = list(dst_dir.glob(".turbotransfer-*"))
            if any(p.name.endswith(".part") and p.stat().st_size > 8 * 1024 * 1024 for p in temp_now):
                t_c0 = time.perf_counter()
                session.click_footer_button(2)  # Cancel
                cancel_clicked = True
                while time.perf_counter() < c2_deadline:
                    if len(session.footer_buttons()) == 2 and not list(dst_dir.glob(".turbotransfer-*")):
                        cancel_ms = (time.perf_counter() - t_c0) * 1000
                        break
                    time.sleep(0.05)
                break
            if (dst_dir / big_file.name).is_file():
                LOG.warning("Second run finished before cancel check could click")
                break
            time.sleep(0.03)
        if cancel_ms is None:
            LOG.warning("Cancel debug: clicked=%s dst=%s btns=%s",
                        cancel_clicked, [p.name for p in dst_dir.iterdir()], session.footer_buttons())
        assert cancel_ms is not None, "Mid-transfer cancel did not clean up staging"
        assert not (dst_dir / big_file.name).exists()

        METRICS["tests"]["large_telemetry"] = {
            "copy_shot_taken": copy_shot_taken,
            "temp_files_seen": part_seen,
            "hidden_flags": hidden_flags,
            "pause_ms": round(pause_ms, 1),
            "resume_ms": round(resume_ms, 1),
            "cancel_ms": round(cancel_ms, 1),
        }
    finally:
        injection.detach()
        session.close_clean()
        big_file.unlink(missing_ok=True)
        shutil.rmtree(dst_dir, ignore_errors=True)


def test_05_close_while_copying_and_resource_growth(qa_env):
    session, tmp_path, _ = qa_env
    session.launch()
    p = session.child_proc()

    src_dir = tmp_path / "res_src"
    dst_dir = tmp_path / "res_dst"
    src_dir.mkdir()
    dst_dir.mkdir()
    small = src_dir / "small.bin"
    small_hash = write_payload(small, 4 * 1024 * 1024)

    # 5 sequential transfers to measure RSS / thread / handle growth
    rss_samples = []
    thread_samples = []
    handle_samples = []
    for i in range(5):
        session.set_entry(0, str(small))
        session.set_entry(1, str(dst_dir))
        session.set_entry(2, f"copy_{i}.bin")
        time.sleep(0.45)
        target = dst_dir / f"copy_{i}.bin"
        session.start_transfer(target)
        deadline = time.perf_counter() + 15.0
        while time.perf_counter() < deadline:
            if target.is_file() and len(session.footer_buttons()) == 2:
                break
            time.sleep(0.08)
        assert sha256_file(target) == small_hash
        rss_samples.append(round(p.memory_info().rss / (1024 * 1024), 2))
        thread_samples.append(p.num_threads())
        handle_samples.append(p.num_handles())
        session.click_footer_button(0)  # New transfer
        time.sleep(0.15)
    assert max(rss_samples) - min(rss_samples) < 32, rss_samples
    assert max(thread_samples) - min(thread_samples) <= 3, thread_samples
    assert max(handle_samples) - min(handle_samples) <= 20, handle_samples

    # Start a 1.5 GiB transfer and close window mid-copy -> confirm Yes -> clean exit
    big = src_dir / "big_close.bin"
    write_payload(big, 1536 * 1024 * 1024)
    try:
        session.set_entry(0, str(big))
        session.set_entry(1, str(dst_dir))
        time.sleep(0.5)
        session.click_footer_button(0)  # Start
        deadline = time.perf_counter() + 15.0
        while time.perf_counter() < deadline:
            if list(dst_dir.glob(".turbotransfer-*")):
                break
            time.sleep(0.05)
        user32.PostMessageW(session.hwnd, WM_CLOSE, 0, 0)
        time.sleep(0.5)
        session.screenshot("13_close_confirm_dialog.png", focus=False)
        pyautogui.press("y")
        session.proc.wait(timeout=15)
        assert not list(dst_dir.glob(".turbotransfer-*")), "Close-while-copying leaked staging files"
        assert not (dst_dir / big.name).exists()
    finally:
        big.unlink(missing_ok=True)
        shutil.rmtree(dst_dir, ignore_errors=True)

    METRICS["tests"]["close_and_resources"] = {
        "rss_mib_series": rss_samples,
        "threads_series": thread_samples,
        "handles_series": handle_samples,
    }


def teardown_module():
    payload = {
        "exe": str(EXE),
        "exe_sha256": EXPECTED_EXE_SHA256,
        "metrics": METRICS,
        "findings": FINDINGS,
    }
    RESULTS_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    LOG.info("Wrote %s", RESULTS_PATH)
