"""Shared paths and isolation helpers for the TurboTransfer QA suite."""
from __future__ import annotations

import hashlib
import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
BUILD_DIR = ROOT / "build"
QA_DIR = BUILD_DIR / "qa"
QA_LOGS_DIR = QA_DIR / "logs"
QA_SCREENSHOTS_DIR = QA_DIR / "screenshots"

RC1_DIR = BUILD_DIR / "release-rc1"
RC1_EXE = RC1_DIR / "TurboTransfer-1.0.0-rc.1-win-x64.exe"
RC1_TARBALL = RC1_DIR / "turbotransfer-1.0.0-rc.1-linux-x86_64.tar.gz"
RC1_SHA256SUMS = RC1_DIR / "SHA256SUMS.txt"

RC2_DIR = BUILD_DIR / "release-rc2"
RC2_EXE = RC2_DIR / "TurboTransfer-1.0.0-rc.2-win-x64.exe"
RC2_TARBALL = RC2_DIR / "turbotransfer-1.0.0-rc.2-linux-x86_64.tar.gz"
RC2_SHA256SUMS = RC2_DIR / "SHA256SUMS.txt"

RC_VERSION = "1.0.0-rc.2"
RC_LINUX_ROOT = f"turbotransfer-{RC_VERSION}-linux-x86_64"

PHASE9B_WIN = BUILD_DIR / "phase9b-native"
PHASE9B_WIN_PYTHON = PHASE9B_WIN / "python"
SWARM_VAL_WIN = PHASE9B_WIN if PHASE9B_WIN_PYTHON.is_dir() else (BUILD_DIR / "swarm-val-win")
SWARM_VAL_WIN_PYTHON = SWARM_VAL_WIN / "python"

EXPECTED_V1_CPP_SHA256 = "2BD9B0F6E3761DC02D8ED642C232C8D0E2F9A8768D03F4E5B7EC46BFDA8927CA"
EXPECTED_RC1_EXE_BYTES = 14837257
EXPECTED_RC1_EXE_SHA256 = "8483CF6A5216F6B741A9A5471FE470EF07D96B8E6F0F87BC1AB9595CC50B9DA2"
EXPECTED_RC1_TARBALL_BYTES = 614261
EXPECTED_RC1_TARBALL_SHA256 = "40ACE5342C64BFA09DF7A89561F658F0044FC6CD8CEAFEA5586F19A97D0E10AF"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest().upper()


def clean_external_env(local_appdata: Path | None = None) -> dict[str, str]:
    keep = {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATH", "COMSPEC", "USERPROFILE", "HOME"}
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    if local_appdata is not None:
        env["LOCALAPPDATA"] = str(local_appdata)
    return env


@pytest.fixture(scope="session")
def qa_dirs() -> dict[str, Path]:
    QA_LOGS_DIR.mkdir(parents=True, exist_ok=True)
    QA_SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)
    return {
        "qa": QA_DIR,
        "logs": QA_LOGS_DIR,
        "screenshots": QA_SCREENSHOTS_DIR,
    }


@pytest.fixture
def isolated_workspace():
    with tempfile.TemporaryDirectory(prefix="turbo-qa-") as tmp:
        root = Path(tmp)
        src = root / "src"
        dst = root / "dst"
        appdata = root / "localappdata"
        src.mkdir()
        dst.mkdir()
        appdata.mkdir()
        yield {"root": root, "src": src, "dst": dst, "appdata": appdata}


@pytest.fixture(scope="session")
def native_module():
    mod_dir = os.environ.get("PHASE9B_NATIVE_DIR", str(SWARM_VAL_WIN_PYTHON))
    if mod_dir not in sys.path:
        sys.path.insert(0, mod_dir)
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    import turbotransfer

    return turbotransfer
