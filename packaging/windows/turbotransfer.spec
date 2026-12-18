# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller recipe for the TurboTransfer desktop shell.

Build from the repository root after building the native module:

    pyinstaller packaging/windows/turbotransfer.spec

The spec expects ``turbotransfer*.pyd`` on ``PYTHONPATH`` (for example
``build/phase6c-py/python``) and bundles the pre-rendered brand assets. It does
not bundle Pillow; the UI loads PNG/ICO files directly through Tk.
"""
import os
from pathlib import Path

SPEC_DIR = Path(SPECPATH).resolve()
ROOT = SPEC_DIR.parents[1]
BRANDING = ROOT / "assets" / "branding"
LAUNCHER = SPEC_DIR / "launcher.py"
ICON_PATH = BRANDING / "icon.ico"
LICENSE_PATH = ROOT / "LICENSE"
NOTICES_PATH = ROOT / "THIRD_PARTY_NOTICES.md"
VERSION_PATH = SPEC_DIR / "version_info.txt"

if not LAUNCHER.is_file():
    raise FileNotFoundError(f"Missing Windows launcher entrypoint: {LAUNCHER}")
if not (ROOT / "ui" / "__main__.py").is_file():
    raise FileNotFoundError(f"Spec ROOT did not resolve to repository root: {ROOT}")
if not ICON_PATH.is_file():
    raise FileNotFoundError(f"Missing Windows icon asset: {ICON_PATH}")
if not LICENSE_PATH.is_file():
    raise FileNotFoundError(f"Missing license file: {LICENSE_PATH}")
if not NOTICES_PATH.is_file():
    raise FileNotFoundError(f"Missing third-party notices file: {NOTICES_PATH}")
if not VERSION_PATH.is_file():
    raise FileNotFoundError(f"Missing Windows version metadata file: {VERSION_PATH}")

PATHEX = [str(ROOT)]
TURBO_PYTHON_DIR = os.environ.get("TURBO_PYTHON_DIR")
if TURBO_PYTHON_DIR:
    PATHEX.insert(0, str(Path(TURBO_PYTHON_DIR).resolve()))

a = Analysis(
    [str(LAUNCHER)],
    pathex=PATHEX,
    binaries=[],
    datas=[
        (str(BRANDING), "assets/branding"),
        (str(LICENSE_PATH), "."),
        (str(NOTICES_PATH), "."),
    ],
    hiddenimports=["turbotransfer"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["PIL"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name=os.environ.get("TURBO_EXE_NAME", "TurboTransfer"),
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ICON_PATH),
    version=str(VERSION_PATH),
)
