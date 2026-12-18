"""Phase 9B native planning contract and stale-module regression checks."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
STALE_DIR = ROOT / "build" / "phase6-py" / "python"
RC1_MATCH_DIR = ROOT / "build" / "swarm-val-win" / "python"
DEFAULT_NEW_DIR = ROOT / "build" / "phase9b-native" / "python"


def _module_dir() -> Path:
    return Path(os.environ.get("PHASE9B_NATIVE_DIR", DEFAULT_NEW_DIR))


def _run_isolated(module_dir: Path, code: str, *args: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(module_dir)
    env.pop("TURBO_PYTHON_DIR", None)
    return subprocess.run(
        [sys.executable, "-c", code, str(module_dir), *args],
        cwd=ROOT / "build", env=env, capture_output=True, text=True, timeout=30,
    )


def test_legacy_phase6_binding_reproduces_cancelled_keyword_failure(tmp_path: Path) -> None:
    """The legacy development binary reproduces BUG-008 without USB access."""
    assert list(STALE_DIR.glob("turbotransfer*.pyd")), "Legacy phase6 native binary missing"
    source = tmp_path / "source.bin"
    source.write_bytes(b"planning only")
    destination = tmp_path / "destination.bin"
    code = r'''
import hashlib, json, pathlib, sys, turbotransfer as tt
module = pathlib.Path(tt.__file__).resolve()
result = {"path": str(module), "sha256": hashlib.sha256(module.read_bytes()).hexdigest(),
          "abi": sys.implementation.cache_tag, "python": sys.version.split()[0]}
try:
    tt.plan(sys.argv[2], sys.argv[3], smart=True, chunk_kib=0,
            preallocate=False, cancelled=lambda: False)
except TypeError as error:
    result["error"] = str(error)
print(json.dumps(result))
'''
    result = _run_isolated(STALE_DIR, code, str(source), str(destination))
    assert result.returncode == 0, result.stderr
    record = json.loads(result.stdout)
    assert Path(record["path"]).parent == STALE_DIR.resolve()
    assert record["abi"] == "cpython-314"
    assert record["sha256"] == "af318d85c07fd2047ad3778f670d3e5359830c395787b1356f419be92a3597a2"
    assert "cancelled" in record["error"] and "incompatible function arguments" in record["error"]


def test_rc1_packaged_binding_accepts_cancelled_keyword(tmp_path: Path) -> None:
    """The packaged rc.1 engine itself is newer than the incompatible phase6 one."""
    source = tmp_path / "source.bin"
    source.write_bytes(b"planning only")
    destination = tmp_path / "destination.bin"
    code = r'''
import hashlib, json, pathlib, turbotransfer as tt, sys
p = tt.plan(sys.argv[2], sys.argv[3], smart=True, chunk_kib=0,
            preallocate=False, cancelled=lambda: False)
m = pathlib.Path(tt.__file__).resolve()
print(json.dumps({"path": str(m), "sha256": hashlib.sha256(m.read_bytes()).hexdigest(),
                  "valid": p["valid"], "chunk_kib": p["chunk_kib"]}))
'''
    result = _run_isolated(RC1_MATCH_DIR, code, str(source), str(destination))
    assert result.returncode == 0, result.stderr
    record = json.loads(result.stdout)
    assert Path(record["path"]).parent == RC1_MATCH_DIR.resolve()
    assert record["sha256"] == "2987e66c58407ba3c6863d3e7cf512066c6319e48b6840aa7c8af95ee4614021"
    assert record["valid"] and record["chunk_kib"] > 0


def test_api_v2_plan_auto_manual_and_cancellation(tmp_path: Path) -> None:
    """A newly built module must accept the exact GUI keywords and cancellation."""
    module_dir = _module_dir()
    assert list(module_dir.glob("turbotransfer*.pyd")), f"New native module missing: {module_dir}"
    source = tmp_path / "source.bin"
    source.write_bytes(os.urandom(65536))
    destination = tmp_path / "destination.bin"
    code = r'''
import hashlib, json, pathlib, sys, turbotransfer as tt
module = pathlib.Path(tt.__file__).resolve()
auto = tt.plan(sys.argv[2], sys.argv[3], smart=True, chunk_kib=0,
               preallocate=False, cancelled=lambda: False)
manual = tt.plan(sys.argv[2], sys.argv[3], strategy="buffered", smart=False,
                 chunk_kib=1024, preallocate=False, cancelled=lambda: False)
cancelled_plan = tt.plan(sys.argv[2], sys.argv[3], smart=True, chunk_kib=0,
                         preallocate=False, cancelled=lambda: True)
print(json.dumps({"path": str(module), "abi": sys.implementation.cache_tag,
                  "api_version": tt.API_VERSION, "auto": auto,
                  "manual": manual, "cancelled_plan": cancelled_plan}))
'''
    result = _run_isolated(module_dir, code, str(source), str(destination))
    assert result.returncode == 0, result.stderr
    record = json.loads(result.stdout)
    assert Path(record["path"]).parent == module_dir.resolve()
    assert record["abi"] == "cpython-314"
    assert record["api_version"] >= 2
    assert record["auto"]["valid"] and record["auto"]["chunk_kib"] > 0
    assert record["manual"]["valid"] and record["manual"]["chunk_kib"] == 1024
    assert not record["cancelled_plan"]["valid"]
    assert record["cancelled_plan"]["error"] == "Planning cancelled"
    assert not destination.exists(), "Planning must not create the destination"


def test_controller_preview_preserves_exact_cancellable_plan_contract(tmp_path: Path) -> None:
    from ui.controller import TransferController

    source = tmp_path / "source.bin"
    source.write_bytes(b"tiny")
    calls: list[tuple[tuple, dict]] = []

    class ContractEngine:
        API_VERSION = 2

        def plan(self, *args, **kwargs):
            calls.append((args, kwargs))
            return {"valid": True, "bytes": 4, "files": 1,
                    "strategy": "buffered", "chunk_kib": 1024,
                    "capabilities": {}, "smart_config": {}}

    cancel = lambda: False
    info = TransferController(engine=ContractEngine()).preview(
        str(source), str(tmp_path), "destination.bin", "", False,
        smart=True, chunk_kib=0, preallocate=False, cancelled=cancel,
    )
    assert info["plan"]["valid"]
    assert len(calls) == 1
    args, kwargs = calls[0]
    assert args[0] == str(source) and args[1] == str(tmp_path / "destination.bin")
    assert kwargs == {"smart": True, "chunk_kib": 0,
                      "preallocate": False, "cancelled": cancel}


def test_controller_reports_stale_binding_without_pybind_dump(tmp_path: Path) -> None:
    from ui.controller import TransferController

    source = tmp_path / "source.bin"
    source.write_bytes(b"tiny")

    class StaleEngine:
        API_VERSION = 1
        __file__ = str(STALE_DIR / "turbotransfer.cp314-win_amd64.pyd")

        def plan(self, *args, **kwargs):
            raise TypeError("plan(): incompatible function arguments. Supported: <huge pybind dump>")

    info = TransferController(engine=StaleEngine()).preview(
        str(source), str(tmp_path), "destination.bin", "", False,
        smart=True, chunk_kib=0, preallocate=False, cancelled=lambda: False,
    )
    error = info.get("error", "")
    assert "incompatible" in error.lower() or "outdated" in error.lower()
    assert "turbotransfer" in error.lower()
    assert "huge pybind dump" not in error


def _release_module():
    spec = importlib.util.spec_from_file_location(
        "phase9b_release_under_test", ROOT / "packaging" / "release.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_rc2_packager_rejects_stale_native_api() -> None:
    release = _release_module()
    with pytest.raises(RuntimeError, match="API probe failed|API_VERSION") as error:
        release.validate_windows_module(STALE_DIR)
    assert str(STALE_DIR) in str(error.value)


def test_rc2_packager_rejects_duplicate_and_wrong_abi_modules(tmp_path: Path) -> None:
    release = _release_module()
    old = next(STALE_DIR.glob("turbotransfer*.pyd"))
    shutil.copy2(old, tmp_path / old.name)
    shutil.copy2(old, tmp_path / "turbotransfer-extra.cp314-win_amd64.pyd")
    with pytest.raises(RuntimeError, match="exactly one"):
        release.validate_windows_module(tmp_path)

    (tmp_path / old.name).unlink()
    (tmp_path / "turbotransfer-extra.cp314-win_amd64.pyd").unlink()
    shutil.copy2(old, tmp_path / "turbotransfer.cp313-win_amd64.pyd")
    with pytest.raises(RuntimeError, match="ABI"):
        release.validate_windows_module(tmp_path)
