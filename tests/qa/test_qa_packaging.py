"""Packaging, PE resource, archive, and clean-environment QA tests for v1.0.0-rc.2."""
from __future__ import annotations

import ast
import configparser
import ctypes
from ctypes import wintypes
import json
from pathlib import Path
import struct
import subprocess
import sys
import tarfile

import pytest

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from tests.qa.conftest import (
    EXPECTED_RC1_EXE_BYTES,
    EXPECTED_RC1_EXE_SHA256,
    EXPECTED_RC1_TARBALL_BYTES,
    EXPECTED_RC1_TARBALL_SHA256,
    EXPECTED_V1_CPP_SHA256,
    QA_DIR,
    RC1_EXE,
    RC1_TARBALL,
    RC2_EXE,
    RC2_SHA256SUMS,
    RC2_TARBALL,
    RC_LINUX_ROOT,
    RC_VERSION,
    ROOT,
    SWARM_VAL_WIN_PYTHON,
    clean_external_env,
    sha256_file,
)


def _read_pe_details(exe_path: Path) -> dict[str, object]:
    """Parse PE subsystem and RT_GROUP_ICON / RT_VERSION without external pefile."""
    data = exe_path.read_bytes()
    e_lfanew = struct.unpack_from("<I", data, 0x3C)[0]
    assert data[e_lfanew : e_lfanew + 4] == b"PE\x00\x00"
    num_sections = struct.unpack_from("<H", data, e_lfanew + 6)[0]
    opt_size = struct.unpack_from("<H", data, e_lfanew + 20)[0]
    opt_off = e_lfanew + 24
    magic = struct.unpack_from("<H", data, opt_off)[0]
    assert magic == 0x20B, f"Expected PE32+ (x64), got 0x{magic:x}"
    subsystem = struct.unpack_from("<H", data, opt_off + 68)[0]
    rsrc_rva, _ = struct.unpack_from("<II", data, opt_off + 112 + 2 * 8)

    sec_off = opt_off + opt_size
    sections = []
    for idx in range(num_sections):
        off = sec_off + idx * 40
        vsize, vrva, rsize, rptr = struct.unpack_from("<IIII", data, off + 8)
        sections.append((vrva, max(vsize, rsize), rptr))

    def rva_to_off(rva: int) -> int:
        for vrva, span, rptr in sections:
            if vrva <= rva < vrva + span:
                return rptr + (rva - vrva)
        raise ValueError(f"RVA 0x{rva:x} not mapped in sections")

    rsrc_base = rva_to_off(rsrc_rva)

    def read_dir(dir_off: int) -> list[tuple[int, bool, int]]:
        named, id_count = struct.unpack_from("<HH", data, dir_off + 12)
        entries = []
        for idx in range(named + id_count):
            name_or_id, offset_to_data = struct.unpack_from("<II", data, dir_off + 16 + idx * 8)
            is_dir = bool(offset_to_data & 0x80000000)
            rel = offset_to_data & 0x7FFFFFFF
            entries.append((name_or_id, is_dir, rel))
        return entries

    top = {k: (is_dir, rel) for k, is_dir, rel in read_dir(rsrc_base)}
    counts: dict[int, int] = {}
    group_icons: list[list[dict[str, int]]] = []
    for rtype, (is_dir, rel) in top.items():
        if not is_dir:
            continue
        lvl2 = read_dir(rsrc_base + rel)
        counts[rtype] = len(lvl2)
        if rtype == 14:  # RT_GROUP_ICON
            for _, is_dir2, rel2 in lvl2:
                if not is_dir2:
                    continue
                for _, is_dir3, rel3 in read_dir(rsrc_base + rel2):
                    if is_dir3:
                        continue
                    data_rva, data_sz = struct.unpack_from("<II", data, rsrc_base + rel3)
                    blob_off = rva_to_off(data_rva)
                    blob = data[blob_off : blob_off + data_sz]
                    cnt = struct.unpack_from("<HHH", blob, 0)[2]
                    frames = []
                    for f in range(cnt):
                        w, h, _, _, _, bpp, sz, icon_id = struct.unpack_from("<BBBBHHIH", blob, 6 + f * 14)
                        frames.append({"w": w or 256, "h": h or 256, "bpp": bpp, "bytes": sz, "id": icon_id})
                    group_icons.append(frames)

    return {
        "subsystem": subsystem,
        "resource_counts": counts,
        "group_icons": group_icons,
    }


def _read_win32_version_strings(exe_path: Path) -> dict[str, str]:
    version_dll = ctypes.WinDLL("version", use_last_error=True)
    handle = wintypes.DWORD(0)
    size = version_dll.GetFileVersionInfoSizeW(str(exe_path), ctypes.byref(handle))
    assert size > 0, "GetFileVersionInfoSizeW failed"
    buf = ctypes.create_string_buffer(size)
    assert version_dll.GetFileVersionInfoW(str(exe_path), 0, size, buf)
    out: dict[str, str] = {}
    ptr = ctypes.c_void_p()
    length = wintypes.UINT(0)
    for key in (
        "CompanyName",
        "FileDescription",
        "FileVersion",
        "InternalName",
        "LegalCopyright",
        "OriginalFilename",
        "ProductName",
        "ProductVersion",
    ):
        ok = version_dll.VerQueryValueW(
            buf,
            f"\\StringFileInfo\\040904B0\\{key}",
            ctypes.byref(ptr),
            ctypes.byref(length),
        )
        if ok and ptr.value and length.value:
            out[key] = ctypes.wstring_at(ptr.value, length.value - 1)
    return out


def _read_carchive_toc(exe_path: Path) -> list[str]:
    """Read PyInstaller PKG/CArchive TOC entries from the packaged executable."""
    sys_py = Path(sys.executable)
    proc = subprocess.run(
        [str(sys_py), "-m", "PyInstaller.utils.cliutils.archive_viewer", "-l", str(exe_path)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    entries = []
    for line in proc.stdout.splitlines():
        if line.strip().endswith("'") and ", '" in line:
            entries.append(ast.literal_eval("'" + line.rsplit(", '", 1)[-1]))
    return entries


def test_rc1_baseline_and_v1_immutability():
    assert sha256_file(ROOT / "backend" / "transfer.cpp") == EXPECTED_V1_CPP_SHA256
    if RC1_EXE.is_file():
        assert RC1_EXE.stat().st_size == EXPECTED_RC1_EXE_BYTES
        assert sha256_file(RC1_EXE) == EXPECTED_RC1_EXE_SHA256
    if RC1_TARBALL.is_file():
        assert RC1_TARBALL.stat().st_size == EXPECTED_RC1_TARBALL_BYTES
        assert sha256_file(RC1_TARBALL) == EXPECTED_RC1_TARBALL_SHA256


def test_rc2_checksums():
    assert RC2_EXE.is_file(), f"Missing RC2 executable: {RC2_EXE}"
    assert RC2_TARBALL.is_file(), f"Missing RC2 tarball: {RC2_TARBALL}"
    assert RC2_SHA256SUMS.is_file(), f"Missing RC2 SHA256SUMS: {RC2_SHA256SUMS}"
    exe_hash = sha256_file(RC2_EXE).lower()
    tgz_hash = sha256_file(RC2_TARBALL).lower()
    sums_text = RC2_SHA256SUMS.read_text(encoding="utf-8").lower()
    assert f"{exe_hash}  {RC2_EXE.name.lower()}" in sums_text
    assert f"{tgz_hash}  {RC2_TARBALL.name.lower()}" in sums_text


def test_rc2_exe_pe_subsystem_version_and_icons():
    pe = _read_pe_details(RC2_EXE)
    assert pe["subsystem"] == 2, f"Expected WINDOWS_GUI subsystem (2), got {pe['subsystem']}"
    counts = pe["resource_counts"]
    assert counts.get(3) == 7, f"Expected 7 RT_ICON entries, got {counts.get(3)}"
    assert counts.get(14) == 1, f"Expected 1 RT_GROUP_ICON, got {counts.get(14)}"
    assert counts.get(16) == 1, f"Expected 1 RT_VERSION, got {counts.get(16)}"
    assert counts.get(24) == 1, f"Expected 1 RT_MANIFEST, got {counts.get(24)}"

    frames = pe["group_icons"][0]
    assert [(f["w"], f["h"]) for f in frames] == [
        (16, 16),
        (24, 24),
        (32, 32),
        (48, 48),
        (64, 64),
        (128, 128),
        (256, 256),
    ]
    assert all(f["bpp"] == 32 for f in frames)

    ver = _read_win32_version_strings(RC2_EXE)
    assert ver["ProductName"] == "TurboTransfer"
    assert ver["FileVersion"] == RC_VERSION
    assert ver["ProductVersion"] == RC_VERSION
    assert ver["LegalCopyright"] == "Apache-2.0"
    assert ver["OriginalFilename"] == "TurboTransfer.exe"


def test_rc2_exe_embedded_archive_contents():
    entries = _read_carchive_toc(RC2_EXE)
    entry_set = set(entries)
    expected = {
        "LICENSE",
        "THIRD_PARTY_NOTICES.md",
        "turbotransfer.cp314-win_amd64.pyd",
        "assets\\branding\\icon.ico",
        "assets\\branding\\icon.png",
        "assets\\branding\\logo-32.png",
        "assets\\branding\\logo-48.png",
        "assets\\branding\\logo-64.png",
        "assets\\branding\\logo-128.png",
        "assets\\branding\\logo.png",
        "assets\\branding\\logo.svg",
    }
    missing = sorted(expected - entry_set)
    assert not missing, f"Missing embedded entries: {missing}"
    pil_entries = [name for name in entries if name.startswith("PIL\\") or name == "PIL"]
    assert not pil_entries, f"PIL should be excluded from runtime bundle: {pil_entries[:5]}"


def test_rc2_exe_external_clean_dir_launch(isolated_workspace):
    env = clean_external_env(isolated_workspace["appdata"])
    proc = subprocess.run(
        [str(RC2_EXE), "--self-check"],
        cwd=str(isolated_workspace["root"]),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr


def test_rc2_linux_tarball_layout_and_metadata():
    with tarfile.open(RC2_TARBALL, "r:gz") as tf:
        members = tf.getmembers()
        names = {m.name for m in members}
        prefix = RC_LINUX_ROOT
        expected = {
            f"{prefix}/install.sh",
            f"{prefix}/uninstall.sh",
            f"{prefix}/bin/turbotransfer",
            f"{prefix}/share/applications/turbotransfer.desktop",
            f"{prefix}/share/icons/hicolor/scalable/apps/turbotransfer.svg",
            f"{prefix}/share/icons/hicolor/48x48/apps/turbotransfer.png",
            f"{prefix}/share/icons/hicolor/128x128/apps/turbotransfer.png",
            f"{prefix}/share/icons/hicolor/256x256/apps/turbotransfer.png",
            f"{prefix}/share/licenses/turbotransfer/LICENSE",
            f"{prefix}/share/licenses/turbotransfer/THIRD_PARTY_NOTICES.md",
            f"{prefix}/lib/turbotransfer/ui/__main__.py",
            f"{prefix}/lib/turbotransfer/assets/branding/icon.png",
        }
        assert not (expected - names)
        assert any(n.startswith(f"{prefix}/lib/turbotransfer/turbotransfer") and n.endswith(".so") for n in names)
        for member in members:
            assert member.uid == 0 and member.gid == 0
            assert member.uname == "root" and member.gname == "root"
            if member.name.endswith(("bin/turbotransfer", "install.sh", "uninstall.sh")):
                assert member.mode & 0o111 == 0o111

        desktop_raw = tf.extractfile(f"{prefix}/share/applications/turbotransfer.desktop").read().decode("utf-8")
        cp = configparser.ConfigParser(interpolation=None)
        cp.optionxform = str
        cp.read_string(desktop_raw)
        assert cp["Desktop Entry"]["Exec"] == "turbotransfer"
        assert cp["Desktop Entry"]["Icon"] == "turbotransfer"
        assert cp["Desktop Entry"]["StartupWMClass"] == "TurboTransfer"


def test_tk_root_window_sets_win32_wm_icon_handle(isolated_workspace, native_module):
    """BUG-002 check: root HWND must receive custom WM_GETICON / non-default HICON."""
    import tkinter as tk
    from ui.app import TurboTransferApp
    from ui.controller import TransferController

    u32 = ctypes.windll.user32
    u32.SendMessageW.restype = ctypes.c_void_p
    u32.GetClassLongPtrW.restype = ctypes.c_void_p

    base_root = tk.Tk()
    base_root.update()
    base_hwnd = int(base_root.wm_frame(), 16)
    base_gcl_big = u32.GetClassLongPtrW(base_hwnd, -14)
    base_gcl_sm = u32.GetClassLongPtrW(base_hwnd, -34)
    base_root.destroy()

    root = tk.Tk()
    app = TurboTransferApp(root, TransferController(native_module), data_dir=isolated_workspace["appdata"])
    root.update()
    hwnd = int(root.wm_frame(), 16)
    wm_small = u32.SendMessageW(hwnd, 0x7F, 0, 0)
    wm_big = u32.SendMessageW(hwnd, 0x7F, 1, 0)
    gcl_big = u32.GetClassLongPtrW(hwnd, -14)
    gcl_sm = u32.GetClassLongPtrW(hwnd, -34)
    root.destroy()

    ok = bool(wm_small and wm_big)
    summary = {
        "rc2_exe": str(RC2_EXE),
        "rc2_exe_sha256": sha256_file(RC2_EXE) if RC2_EXE.is_file() else "",
        "rc2_tarball": str(RC2_TARBALL),
        "rc2_tarball_sha256": sha256_file(RC2_TARBALL) if RC2_TARBALL.is_file() else "",
        "pe_details": _read_pe_details(RC2_EXE) if RC2_EXE.is_file() else {},
        "version_strings": _read_win32_version_strings(RC2_EXE) if RC2_EXE.is_file() else {},
        "icon_probe": {
            "wm_geticon_small": wm_small,
            "wm_geticon_big": wm_big,
            "gcl_big": gcl_big,
            "gcl_small": gcl_sm,
            "base_gcl_big": base_gcl_big,
            "base_gcl_small": base_gcl_sm,
            "root_icon_applied": ok,
        },
        "defects": [],
    }
    if not ok:
        summary["defects"].append(
            {
                "id": "BUG-002",
                "severity": "P2",
                "title": "Windows title bar icon missing on root HWND (WM_GETICON small/big null)",
                "details": f"WM_GETICON(0/1)=({wm_small}, {wm_big}), GCL=({gcl_big}, {gcl_sm}) vs base ({base_gcl_big}, {base_gcl_sm}).",
            }
        )
    QA_DIR.mkdir(parents=True, exist_ok=True)
    (QA_DIR / "packaging_results.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")

    assert ok, (
        f"Title bar icon was not applied to root HWND: WM_GETICON=({wm_small}, {wm_big}), "
        f"GCL=({gcl_big}, {gcl_sm})"
    )


def test_smoke_script_spec_and_clean_module():
    proc = subprocess.run(
        [
            sys.executable,
            str(ROOT / "packaging" / "smoke_test.py"),
            "--windows-spec-check",
            "--module-dir",
            str(SWARM_VAL_WIN_PYTHON),
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["clean_module_smoke"]["module_smoke"] == "ok"
