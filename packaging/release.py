#!/usr/bin/env python3
"""Assemble TurboTransfer RC release artifacts and SHA256SUMS.txt."""
from __future__ import annotations

import argparse
import hashlib
import importlib.machinery
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC_PATH = ROOT / "packaging" / "windows" / "turbotransfer.spec"
LINUX_STAGE = ROOT / "packaging" / "linux" / "stage.py"
RC_VERSION = "1.0.0-rc.2"
REQUIRED_NATIVE_API_VERSION = 2


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def validate_windows_module(module_dir: Path) -> tuple[Path, dict[str, object]]:
    """Select one Python-ABI-compatible module and verify its planning contract."""
    module_dir = module_dir.resolve(strict=True)
    candidates = sorted(module_dir.glob("turbotransfer*.pyd"))
    if len(candidates) != 1:
        raise RuntimeError(
            f"Expected exactly one turbotransfer .pyd in {module_dir}, found {len(candidates)}"
        )
    module_path = candidates[0]
    if not any(module_path.name == "turbotransfer" + suffix
               for suffix in importlib.machinery.EXTENSION_SUFFIXES):
        raise RuntimeError(
            f"Native extension ABI does not match Python {sys.version.split()[0]}: {module_path}"
        )
    probe = r'''
import importlib.util, json, pathlib, sys, tempfile
path = pathlib.Path(sys.argv[1]).resolve()
spec = importlib.util.spec_from_file_location("turbotransfer", path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
with tempfile.TemporaryDirectory(prefix="turbo-api-") as folder:
    source = pathlib.Path(folder) / "source.bin"
    source.write_bytes(b"api probe")
    destination = pathlib.Path(folder) / "destination.bin"
    plan = module.plan(str(source), str(destination), smart=True, chunk_kib=0,
                       preallocate=False, cancelled=lambda: False)
    if not plan.get("valid") or not plan.get("chunk_kib", 0):
        raise RuntimeError(f"Native automatic planning failed: {plan}")
print(json.dumps({"path": str(path), "api_version": getattr(module, "API_VERSION", None),
                  "python": sys.version.split()[0], "chunk_kib": plan["chunk_kib"]}))
'''
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    env.pop("TURBO_PYTHON_DIR", None)
    result = subprocess.run([sys.executable, "-c", probe, str(module_path)], cwd=str(ROOT),
                            env=env, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(
            f"Native module API probe failed for {module_path}: {result.stderr or result.stdout}"
        )
    details = json.loads(result.stdout.strip())
    if details["api_version"] != REQUIRED_NATIVE_API_VERSION:
        raise RuntimeError(
            f"Native API_VERSION {details['api_version']!r} at {module_path}; "
            f"RC2 requires {REQUIRED_NATIVE_API_VERSION}"
        )
    details["sha256"] = sha256_file(module_path)
    return module_path, details


def validate_embedded_windows_module(exe: Path, module_path: Path) -> str:
    """Prove the frozen executable contains exactly the selected extension bytes."""
    from PyInstaller.archive.readers import CArchiveReader

    archive = CArchiveReader(str(exe))
    candidates = [name for name in archive.toc
                  if Path(name).name.lower().startswith("turbotransfer")
                  and Path(name).suffix.lower() == ".pyd"]
    if len(candidates) != 1:
        raise RuntimeError(f"Expected one embedded turbotransfer .pyd; found {candidates}")
    embedded_hash = hashlib.sha256(archive.extract(candidates[0])).hexdigest()
    selected_hash = sha256_file(module_path)
    if embedded_hash != selected_hash:
        raise RuntimeError(
            f"Frozen module mismatch: embedded {embedded_hash}, selected {selected_hash}"
        )
    return embedded_hash


def build_windows_rc(out_dir: Path, module_dir: Path) -> Path:
    exe_name = f"TurboTransfer-{RC_VERSION}-win-x64"
    module_path, details = validate_windows_module(module_dir)
    with tempfile.TemporaryDirectory(prefix="turbo-rc-win-") as tmp:
        work = Path(tmp) / "work"
        dist = Path(tmp) / "dist"
        env = os.environ.copy()
        env["TURBO_PYTHON_DIR"] = str(module_dir.resolve(strict=True))
        env["PYTHONPATH"] = str(module_dir.resolve(strict=True))
        env["TURBO_EXE_NAME"] = exe_name
        cmd = [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            "--workpath",
            str(work),
            "--distpath",
            str(dist),
            str(SPEC_PATH),
        ]
        res = subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError(res.stderr or res.stdout or "PyInstaller RC build failed")
        built = dist / f"{exe_name}.exe"
        if not built.is_file():
            raise FileNotFoundError(f"Missing built RC executable: {built}")
        details["embedded_sha256"] = validate_embedded_windows_module(built, module_path)
        target = out_dir / built.name
        shutil.copy2(built, target)
        (out_dir / "windows-native-provenance.json").write_text(
            json.dumps(details, indent=2) + "\n", encoding="utf-8"
        )
        return target


def build_linux_rc(out_dir: Path, module_dir: Path) -> Path:
    archive_name = f"turbotransfer-{RC_VERSION}-linux-x86_64.tar.gz"
    target = out_dir / archive_name
    with tempfile.TemporaryDirectory(prefix="turbo-rc-linux-") as tmp:
        prefix = Path(tmp) / "stage"
        cmd = [
            sys.executable,
            str(LINUX_STAGE),
            "--prefix",
            str(prefix),
            "--module-dir",
            str(module_dir.resolve(strict=True)),
            "--require-module",
            "--tarball",
            str(target),
        ]
        res = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError(res.stderr or res.stdout or "Linux RC staging failed")
    return target


def update_checksums(out_dir: Path) -> Path:
    checksums = out_dir / "SHA256SUMS.txt"
    lines = []
    for path in sorted(out_dir.iterdir()):
        if path.is_file() and path.name != "SHA256SUMS.txt":
            lines.append(f"{sha256_file(path)}  {path.name}")
    checksums.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return checksums


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, default=ROOT / "build/release-rc2")
    parser.add_argument("--win-module-dir", type=Path)
    parser.add_argument("--linux-module-dir", type=Path)
    args = parser.parse_args()

    out_dir = args.out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    if args.win_module_dir:
        win_exe = build_windows_rc(out_dir, args.win_module_dir)
        print(f"windows_rc: {win_exe} ({win_exe.stat().st_size} bytes)")
    if args.linux_module_dir:
        linux_tgz = build_linux_rc(out_dir, args.linux_module_dir)
        print(f"linux_rc: {linux_tgz} ({linux_tgz.stat().st_size} bytes)")
    checksums = update_checksums(out_dir)
    print(f"checksums: {checksums}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
