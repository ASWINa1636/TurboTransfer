#!/usr/bin/env python3
"""Stage and validate the Linux packaging layout into a target prefix."""
from __future__ import annotations

import argparse
import configparser
import gzip
import hashlib
import importlib.machinery
import os
import shutil
import stat
import subprocess
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REQUIRED_NATIVE_API_VERSION = 2
RC_ARCHIVE_ROOT = "turbotransfer-1.0.0-rc.2-linux-x86_64"
FIXED_MTIME = 1765411200

ICON_MAP = (
    ("assets/branding/logo.svg", "share/icons/hicolor/scalable/apps/turbotransfer.svg"),
    ("assets/branding/logo-48.png", "share/icons/hicolor/48x48/apps/turbotransfer.png"),
    ("assets/branding/logo-128.png", "share/icons/hicolor/128x128/apps/turbotransfer.png"),
    ("assets/branding/icon.png", "share/icons/hicolor/256x256/apps/turbotransfer.png"),
)

DESKTOP_SRC = "packaging/linux/turbotransfer.desktop"
DESKTOP_DST = "share/applications/turbotransfer.desktop"
LAUNCHER_SRC = "packaging/linux/turbotransfer"
LAUNCHER_DST = "bin/turbotransfer"
INSTALL_SRC = "packaging/linux/install.sh"
UNINSTALL_SRC = "packaging/linux/uninstall.sh"


def validate_desktop_file(path: Path) -> None:
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str
    if not parser.read(path, encoding="utf-8"):
        raise ValueError(f"Failed to read desktop file: {path}")
    if "Desktop Entry" not in parser:
        raise ValueError(f"Missing [Desktop Entry] section in {path}")
    entry = parser["Desktop Entry"]
    expected = {
        "Type": "Application",
        "Name": "TurboTransfer",
        "Exec": "turbotransfer",
        "TryExec": "turbotransfer",
        "Icon": "turbotransfer",
        "Terminal": "false",
        "StartupWMClass": "TurboTransfer",
    }
    for key, value in expected.items():
        if entry.get(key) != value:
            raise ValueError(f"{path}: expected {key}={value!r}, got {entry.get(key)!r}")
    validator = shutil.which("desktop-file-validate")
    if validator:
        result = subprocess.run([validator, str(path)], capture_output=True, text=True)
        if result.returncode != 0:
            raise RuntimeError(result.stderr or result.stdout or f"desktop-file-validate failed for {path}")


def copy_file_lf(src: Path, dst: Path, executable: bool = False) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    data = src.read_bytes().replace(b"\r\n", b"\n")
    dst.write_bytes(data)
    if executable and os.name != "nt":
        mode = dst.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH
        dst.chmod(mode)


def stage(prefix: Path, module_dir: Path | None, require_module: bool) -> dict[str, object]:
    prefix = prefix.resolve()
    app_dir = prefix / "lib" / "turbotransfer"
    staged_files: list[str] = []

    for rel_src, rel_dst in ICON_MAP:
        src = ROOT / rel_src
        if not src.is_file():
            raise FileNotFoundError(f"Missing branding icon asset: {src}")
        dst = prefix / rel_dst
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        staged_files.append(rel_dst)

    desktop_src = ROOT / DESKTOP_SRC
    desktop_dst = prefix / DESKTOP_DST
    validate_desktop_file(desktop_src)
    copy_file_lf(desktop_src, desktop_dst)
    validate_desktop_file(desktop_dst)
    staged_files.append(DESKTOP_DST)

    launcher_src = ROOT / LAUNCHER_SRC
    if not launcher_src.is_file():
        raise FileNotFoundError(f"Missing Linux launcher: {launcher_src}")
    launcher_dst = prefix / LAUNCHER_DST
    copy_file_lf(launcher_src, launcher_dst, executable=True)
    staged_files.append(LAUNCHER_DST)

    ui_src = ROOT / "ui"
    ui_dst = app_dir / "ui"
    if ui_dst.exists():
        shutil.rmtree(ui_dst)
    shutil.copytree(
        ui_src,
        ui_dst,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
    )
    staged_files.extend(
        str(p.relative_to(prefix)).replace("\\", "/")
        for p in sorted(ui_dst.rglob("*"))
        if p.is_file()
    )

    branding_dst = app_dir / "assets" / "branding"
    branding_dst.mkdir(parents=True, exist_ok=True)
    for asset in sorted((ROOT / "assets" / "branding").iterdir()):
        if asset.is_file() and asset.suffix.lower() in {".png", ".ico", ".svg"}:
            shutil.copy2(asset, branding_dst / asset.name)
            staged_files.append(str((branding_dst / asset.name).relative_to(prefix)).replace("\\", "/"))

    license_dst = prefix / "share" / "licenses" / "turbotransfer"
    for doc_name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
        doc_src = ROOT / doc_name
        if not doc_src.is_file():
            raise FileNotFoundError(f"Missing license/notice file: {doc_src}")
        copy_file_lf(doc_src, license_dst / doc_name)
        staged_files.append(f"share/licenses/turbotransfer/{doc_name}")

    modules: list[str] = []
    if module_dir is not None:
        module_dir = module_dir.resolve()
        candidates = sorted(module_dir.glob("turbotransfer*.so"))
        if require_module:
            if len(candidates) != 1:
                raise RuntimeError(
                    f"Expected exactly one Linux turbotransfer .so in {module_dir}, found {len(candidates)}"
                )
            candidate = candidates[0]
            if candidate.name not in {"turbotransfer" + suffix for suffix in importlib.machinery.EXTENSION_SUFFIXES}:
                raise RuntimeError(f"Native extension ABI does not match Python {sys.version.split()[0]}: {candidate}")
            probe = (
                "import importlib.util,pathlib,sys,tempfile; "
                "p=pathlib.Path(sys.argv[1]); s=importlib.util.spec_from_file_location('turbotransfer',p); "
                "m=importlib.util.module_from_spec(s); s.loader.exec_module(m); "
                "assert m.API_VERSION==2, f'API_VERSION={getattr(m,\"API_VERSION\",None)!r}'; "
                "t=tempfile.TemporaryDirectory(); a=pathlib.Path(t.name)/'a'; a.write_bytes(b'api probe'); "
                "q=m.plan(str(a),str(pathlib.Path(t.name)/'b'),smart=True,chunk_kib=0,"
                "preallocate=False,cancelled=lambda:False); "
                "assert q.get('valid') and q.get('chunk_kib',0)>0, q; t.cleanup()"
            )
            result = subprocess.run([sys.executable, "-c", probe, str(candidate)],
                                    capture_output=True, text=True)
            if result.returncode:
                raise RuntimeError(f"Linux native API probe failed for {candidate}: {result.stderr or result.stdout}")
        for candidate in candidates:
            shutil.copy2(candidate, app_dir / candidate.name)
            modules.append(candidate.name)
            staged_files.append(f"lib/turbotransfer/{candidate.name}")
    if require_module and not modules:
        raise FileNotFoundError(f"No compiled Linux turbotransfer module found in {module_dir}")

    for script_src, script_name in ((INSTALL_SRC, "install.sh"), (UNINSTALL_SRC, "uninstall.sh")):
        src_path = ROOT / script_src
        if src_path.is_file():
            copy_file_lf(src_path, prefix / script_name, executable=True)
            staged_files.append(script_name)

    return {
        "prefix": str(prefix),
        "staged_count": len(staged_files),
        "modules": modules,
        "desktop": DESKTOP_DST,
        "launcher": LAUNCHER_DST,
    }


def write_reproducible_tarball(prefix: Path, output_path: Path, archive_root: str = RC_ARCHIVE_ROOT) -> str:
    prefix = prefix.resolve()
    output_path = output_path.resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    files = sorted(p for p in prefix.rglob("*") if p.is_file())
    with open(output_path, "wb") as raw_out:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw_out, mtime=0) as gz:
            with tarfile.open(fileobj=gz, mode="w", format=tarfile.PAX_FORMAT) as tf:
                for path in files:
                    rel = path.relative_to(prefix).as_posix()
                    arcname = f"{archive_root}/{rel}" if archive_root else rel
                    info = tf.gettarinfo(str(path), arcname=arcname)
                    info.uid = 0
                    info.gid = 0
                    info.uname = "root"
                    info.gname = "root"
                    info.mtime = FIXED_MTIME
                    is_exec = rel.startswith("bin/") or rel.endswith(".sh")
                    info.mode = 0o755 if is_exec else 0o644
                    with path.open("rb") as stream:
                        tf.addfile(info, stream)
    return hashlib.sha256(output_path.read_bytes()).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prefix", type=Path, required=True, help="Destination prefix directory")
    parser.add_argument("--module-dir", type=Path, help="Directory containing built turbotransfer module")
    parser.add_argument("--require-module", action="store_true", help="Fail if no native module is staged")
    parser.add_argument("--tarball", type=Path, help="Optional output .tar.gz path")
    parser.add_argument("--archive-root", default=RC_ARCHIVE_ROOT, help="Top-level directory inside tarball")
    args = parser.parse_args()
    summary = stage(args.prefix, args.module_dir, args.require_module)
    if args.tarball:
        summary["tarball"] = str(args.tarball.resolve())
        summary["tarball_sha256"] = write_reproducible_tarball(args.prefix, args.tarball, args.archive_root)
    print(summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
