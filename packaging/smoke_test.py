#!/usr/bin/env python3
"""Clean-environment packaging and runtime smoke tests for TurboTransfer."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC_PATH = ROOT / "packaging" / "windows" / "turbotransfer.spec"
LINUX_STAGE = ROOT / "packaging" / "linux" / "stage.py"

CLEAN_SMOKE_CODE = """
import builtins
import hashlib
import os
import sys
import tempfile
from pathlib import Path

real_import = builtins.__import__
def block_pil(name, globals=None, locals=None, fromlist=(), level=0):
    if name == "PIL" or name.startswith("PIL."):
        raise ImportError("PIL must not be required at runtime")
    return real_import(name, globals, locals, fromlist, level)
builtins.__import__ = block_pil

import ui
from ui.__main__ import main as ui_main

sys.argv = ["ui", "--self-check"]
assert ui_main() == 0
assert (Path(ui.__file__).resolve().parent.parent / "assets" / "branding" / "icon.png").is_file()

import turbotransfer
assert turbotransfer.API_VERSION == 2, (
    f"Incompatible native API at {turbotransfer.__file__}: "
    f"expected 2, got {getattr(turbotransfer, 'API_VERSION', None)!r}"
)
info = turbotransfer.detect_volume(os.getcwd())
assert isinstance(info, dict) and "device_class" in info

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    src = root / "source.bin"
    dst = root / "dest.bin"
    payload = os.urandom(512 * 1024)
    src.write_bytes(payload)
    expected = hashlib.sha256(payload).hexdigest()

    plan = turbotransfer.plan(str(src), str(dst), smart=True, chunk_kib=0,
                              preallocate=False, cancelled=lambda: False)
    assert plan["valid"] and plan["strategy"] == "buffered" and plan["chunk_kib"] > 0

    outcome = turbotransfer.copy(str(src), str(dst), verify=True, resume=False)
    assert outcome["verified"] and not outcome["cancelled"]
    assert hashlib.sha256(dst.read_bytes()).hexdigest() == expected

    try:
        turbotransfer.copy(str(src), str(dst))
    except Exception:
        pass
    else:
        raise AssertionError("No-overwrite invariant failed")
print("clean_smoke_ok")
"""


def check_windows_spec() -> dict[str, object]:
    text = SPEC_PATH.read_text(encoding="utf-8")
    ns: dict[str, object] = {
        "__file__": str(SPEC_PATH),
        "SPECPATH": str(SPEC_PATH.parent),
    }

    captured: dict[str, object] = {}

    class Capture:
        def __init__(self, tag: str):
            self.tag = tag

        def __call__(self, *args, **kwargs):
            captured[self.tag] = {"args": args, "kwargs": kwargs}
            if self.tag == "Analysis":
                return type("A", (), {"pure": [], "scripts": [], "binaries": [], "datas": []})()
            return object()

    ns["Analysis"] = Capture("Analysis")
    ns["PYZ"] = Capture("PYZ")
    ns["EXE"] = Capture("EXE")
    exec(compile(text, str(SPEC_PATH), "exec"), ns)

    if Path(ns["ROOT"]).resolve() != ROOT.resolve():
        raise AssertionError(f"Spec ROOT mismatch: {ns['ROOT']} != {ROOT}")
    analysis = captured["Analysis"]
    scripts = analysis["args"][0]
    if Path(scripts[0]).resolve() != (ROOT / "packaging" / "windows" / "launcher.py").resolve():
        raise AssertionError(f"Unexpected spec entrypoint: {scripts}")
    kwargs = analysis["kwargs"]
    if "turbotransfer" not in kwargs.get("hiddenimports", []):
        raise AssertionError("Spec must include turbotransfer hiddenimport")
    if "PIL" not in kwargs.get("excludes", []):
        raise AssertionError("Spec must exclude PIL")
    datas = kwargs.get("datas", [])
    if (str(ROOT / "assets" / "branding"), "assets/branding") not in datas:
        raise AssertionError(f"Spec datas missing branding assets: {datas}")
    if (str(ROOT / "LICENSE"), ".") not in datas or (str(ROOT / "THIRD_PARTY_NOTICES.md"), ".") not in datas:
        raise AssertionError(f"Spec datas missing LICENSE / THIRD_PARTY_NOTICES.md: {datas}")
    exe_kwargs = captured["EXE"]["kwargs"]
    if exe_kwargs.get("console") is not False:
        raise AssertionError("Windows spec EXE must be windowed (console=False)")
    if not exe_kwargs.get("version"):
        raise AssertionError("Windows spec EXE must specify version metadata")
    return {"spec": str(SPEC_PATH), "root": str(ns["ROOT"]), "entrypoint": scripts[0]}


def smoke_test_windows_exe(exe: Path) -> dict[str, object]:
    exe = exe.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="turbo-ext-win-") as ext_tmp:
        ext_root = Path(ext_tmp)
        clean_dir = ext_root / "cwd"
        local_app_data = ext_root / "localappdata"
        clean_dir.mkdir()
        local_app_data.mkdir()

        # Verify external execution outside repo root with PYTHONPATH/TURBO_PYTHON_DIR cleared.
        clean_env = {
            k: v
            for k, v in os.environ.items()
            if k.upper() in {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATH", "COMSPEC", "USERPROFILE"}
        }
        clean_env["LOCALAPPDATA"] = str(local_app_data)
        smoke = subprocess.run(
            [str(exe), "--self-check"],
            cwd=str(clean_dir),
            env=clean_env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        if smoke.returncode != 0:
            raise RuntimeError(f"Frozen --self-check failed ({smoke.returncode}): {smoke.stderr}")

        probe_dir = local_app_data / "TurboTransfer"
        probe_dir.mkdir(parents=True, exist_ok=True)
        probe_file = probe_dir / "write-check.tmp"
        probe_file.write_text("ok", encoding="utf-8")
        probe_file.unlink()
        return {
            "exe_bytes": exe.stat().st_size,
            "self_check_rc": smoke.returncode,
            "external_cwd": str(clean_dir),
            "writable_appdata": True,
            "isolation": "local-host temp dir outside repo, PYTHONPATH/TURBO_PYTHON_DIR cleared (not a separate VM)",
        }


def build_and_test_windows_exe(module_dir: Path) -> dict[str, object]:
    with tempfile.TemporaryDirectory(prefix="turbo-pyi-") as tmp:
        work = Path(tmp) / "work"
        dist = Path(tmp) / "dist"
        env = os.environ.copy()
        env["TURBO_PYTHON_DIR"] = str(module_dir.resolve())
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
        build = subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True, text=True)
        if build.returncode != 0:
            raise RuntimeError(build.stderr or build.stdout or "PyInstaller build failed")
        exe = dist / "TurboTransfer.exe"
        if not exe.is_file():
            raise FileNotFoundError(f"Missing frozen executable: {exe}")
        toc_text = "\n".join(p.read_text(encoding="utf-8", errors="ignore") for p in work.rglob("*.toc"))
        for doc_name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
            if doc_name not in toc_text:
                raise AssertionError(f"Built PyInstaller bundle missing {doc_name}")
        return smoke_test_windows_exe(exe)


def check_linux_stage(module_dir: Path | None, tarball_path: Path | None = None) -> dict[str, object]:
    with tempfile.TemporaryDirectory(prefix="turbo-linux-stage-") as tmp:
        tmp_path = Path(tmp)
        prefix = tmp_path / "usr"
        if tarball_path is None:
            tarball = tmp_path / "turbotransfer-test.tar.gz"
            cmd = [sys.executable, str(LINUX_STAGE), "--prefix", str(prefix), "--tarball", str(tarball)]
            if module_dir is not None:
                cmd.extend(["--module-dir", str(module_dir)])
                if os.name != "nt":
                    cmd.append("--require-module")
            res = subprocess.run(cmd, capture_output=True, text=True)
            if res.returncode != 0:
                raise RuntimeError(res.stderr or res.stdout or "Linux staging failed")
        else:
            tarball = tarball_path.resolve(strict=True)

        extract_root = tmp_path / "extracted"
        extract_root.mkdir()
        with tarfile.open(tarball, "r:gz") as tf:
            tf.extractall(extract_root, filter="data")
        roots = [p for p in extract_root.iterdir() if p.is_dir()]
        if len(roots) != 1:
            raise RuntimeError(f"Expected 1 archive root directory, got {roots}")
        ext_prefix = roots[0]

        required = [
            ext_prefix / "install.sh",
            ext_prefix / "uninstall.sh",
            ext_prefix / "bin" / "turbotransfer",
            ext_prefix / "share" / "applications" / "turbotransfer.desktop",
            ext_prefix / "share" / "icons" / "hicolor" / "scalable" / "apps" / "turbotransfer.svg",
            ext_prefix / "share" / "icons" / "hicolor" / "48x48" / "apps" / "turbotransfer.png",
            ext_prefix / "share" / "icons" / "hicolor" / "128x128" / "apps" / "turbotransfer.png",
            ext_prefix / "share" / "icons" / "hicolor" / "256x256" / "apps" / "turbotransfer.png",
            ext_prefix / "lib" / "turbotransfer" / "ui" / "__main__.py",
            ext_prefix / "lib" / "turbotransfer" / "assets" / "branding" / "icon.png",
            ext_prefix / "share" / "licenses" / "turbotransfer" / "LICENSE",
            ext_prefix / "share" / "licenses" / "turbotransfer" / "THIRD_PARTY_NOTICES.md",
        ]
        missing = [str(p) for p in required if not p.is_file()]
        if missing:
            raise FileNotFoundError(f"Missing staged files: {missing}")

        tk_checked = False
        if os.name != "nt":
            if not os.access(ext_prefix / "bin" / "turbotransfer", os.X_OK):
                raise PermissionError("Staged launcher is not executable")
            clean_dir = tmp_path / "clean"
            clean_dir.mkdir()
            clean_env = {
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "HOME": str(clean_dir),
                "TURBO_PYTHON": sys.executable,
            }
            for passthrough in ("DISPLAY", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "LD_LIBRARY_PATH", "TCL_LIBRARY", "TK_LIBRARY"):
                if passthrough in os.environ:
                    clean_env[passthrough] = os.environ[passthrough]
            launch = subprocess.run(
                [str(ext_prefix / "bin" / "turbotransfer"), "--self-check"],
                cwd=str(clean_dir),
                env=clean_env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            if launch.returncode != 0 or "controller ready:" not in launch.stdout:
                raise RuntimeError(f"Staged launcher self-check failed: {launch.stdout} {launch.stderr}")
            if module_dir is not None or list((ext_prefix / "lib" / "turbotransfer").glob("turbotransfer*.so")):
                env_mod = dict(clean_env)
                env_mod["PYTHONPATH"] = str(ext_prefix / "lib" / "turbotransfer")
                smoke = subprocess.run(
                    [sys.executable, "-c", CLEAN_SMOKE_CODE],
                    cwd=str(clean_dir),
                    env=env_mod,
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                if smoke.returncode != 0 or "clean_smoke_ok" not in smoke.stdout:
                    raise RuntimeError(f"Staged clean smoke failed: {smoke.stdout} {smoke.stderr}")

                if clean_env.get("DISPLAY") or clean_env.get("WAYLAND_DISPLAY"):
                    tk_probe = subprocess.run(
                        [
                            sys.executable,
                            "-c",
                            (
                                "import os, tempfile, tkinter as tk; "
                                "import turbotransfer as native; "
                                "from ui.app import TurboTransferApp; "
                                "from ui.controller import TransferController; "
                                "root = tk.Tk(); "
                                "app = TurboTransferApp(root, TransferController(native), data_dir=tempfile.mkdtemp()); "
                                "root.update(); root.destroy(); print('tk_smoke_ok')"
                            ),
                        ],
                        cwd=str(clean_dir),
                        env=env_mod,
                        capture_output=True,
                        text=True,
                        timeout=30,
                    )
                    if tk_probe.returncode == 0 and "tk_smoke_ok" in tk_probe.stdout:
                        tk_checked = True
        return {
            "prefix_checked": True,
            "file_count": sum(1 for p in ext_prefix.rglob("*") if p.is_file()),
            "tk_startup_checked": tk_checked,
        }


def run_clean_module_smoke(module_dir: Path) -> dict[str, object]:
    with tempfile.TemporaryDirectory(prefix="turbo-clean-smoke-") as tmp:
        clean_dir = Path(tmp)
        env = {
            k: v
            for k, v in os.environ.items()
            if k.upper() in {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATH", "HOME", "LOCALAPPDATA", "USERPROFILE"}
        }
        env["PYTHONPATH"] = os.pathsep.join([str(ROOT), str(module_dir.resolve())])
        result = subprocess.run(
            [sys.executable, "-c", CLEAN_SMOKE_CODE],
            cwd=str(clean_dir),
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        if result.returncode != 0 or "clean_smoke_ok" not in result.stdout:
            raise RuntimeError(f"Clean module smoke failed: {result.stdout}\n{result.stderr}")
        return {"module_smoke": "ok"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--module-dir", type=Path, help="Built turbotransfer module directory")
    parser.add_argument("--windows-spec-check", action="store_true")
    parser.add_argument("--build-exe", action="store_true", help="Build and smoke-test Windows PyInstaller EXE")
    parser.add_argument("--exe", type=Path, help="Existing built Windows EXE to smoke-test externally")
    parser.add_argument("--linux-stage-check", action="store_true")
    parser.add_argument("--linux-tarball", type=Path, help="Existing Linux RC tarball to extract and smoke-test")
    args = parser.parse_args()

    results: dict[str, object] = {}
    if args.windows_spec_check or args.build_exe:
        results["windows_spec"] = check_windows_spec()
    if args.build_exe:
        if not args.module_dir:
            raise ValueError("--build-exe requires --module-dir")
        results["windows_exe"] = build_and_test_windows_exe(args.module_dir)
    if args.exe:
        results["windows_exe_external"] = smoke_test_windows_exe(args.exe)
    if args.linux_stage_check or args.linux_tarball:
        results["linux_stage"] = check_linux_stage(args.module_dir, args.linux_tarball)
    if args.module_dir:
        results["clean_module_smoke"] = run_clean_module_smoke(args.module_dir)

    if not results:
        results["windows_spec"] = check_windows_spec()
        results["linux_stage"] = check_linux_stage(None)

    print(json.dumps(results, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
