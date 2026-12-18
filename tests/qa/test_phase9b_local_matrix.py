"""Small, sequential local-storage integrity and option regressions for RC2."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest


def _digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _source(tmp_path: Path) -> tuple[Path, str]:
    source = tmp_path / "phase9b-original.bin"
    source.write_bytes(os.urandom(8 * 1024 * 1024 + 257))
    return source, _digest(source)


@pytest.mark.parametrize("strategy", ["", "buffered", "preallocate", "kernel", "direct", "async", "pipeline"])
def test_local_strategies_integrity_and_observable_timing(native_module, tmp_path: Path, strategy: str) -> None:
    source, expected = _source(tmp_path)
    destination = tmp_path / "phase9b-output.bin"
    events: list[dict] = []
    options = dict(strategy=strategy, allow_fallback=True, use_profile=False,
                   verify=True, resume=True, preallocate=strategy == "preallocate",
                   retries=0, chunk_kib=1024, smart=False)
    plan = native_module.plan(str(source), str(destination), **{
        k: options[k] for k in ("strategy", "allow_fallback", "preallocate", "chunk_kib", "smart")
    }, cancelled=lambda: False)
    assert plan["valid"], (strategy, plan)
    result = native_module.copy(str(source), str(destination), progress=events.append, **options)
    assert result["verified"] and not result["cancelled"], (strategy, result)
    assert result["strategy_used"] in {strategy or "buffered", "buffered"}, result
    assert _digest(destination) == expected
    assert any(e.get("phase") == "copying" for e in events)
    for key in ("write_seconds", "checkpoint_flush_seconds", "checkpoint_save_seconds",
                "checkpoint_hash_seconds", "final_flush_seconds", "verify_seconds",
                "publish_seconds", "checkpoint_count"):
        assert key in result and result[key] >= 0, (key, result)
    destination.unlink()
    assert not destination.exists()


@pytest.mark.parametrize("resume,verify,preallocate,chunk_kib", [
    (False, False, False, 1024), (False, True, False, 4096),
    (True, False, False, 1024), (True, True, True, 4096),
])
def test_local_buffered_options_and_no_overwrite(native_module, tmp_path: Path,
                                                  resume: bool, verify: bool,
                                                  preallocate: bool, chunk_kib: int) -> None:
    source, expected = _source(tmp_path)
    destination = tmp_path / "phase9b-output.bin"
    options = dict(strategy="buffered", allow_fallback=False, use_profile=False,
                   verify=verify, resume=resume, preallocate=preallocate,
                   retries=0, chunk_kib=chunk_kib, smart=False)
    result = native_module.copy(str(source), str(destination), **options)
    assert not result["cancelled"] and result["verified"] == verify, result
    assert _digest(destination) == expected
    with pytest.raises(Exception):
        native_module.copy(str(source), str(destination), **options)
    assert _digest(destination) == expected, "No-overwrite failure changed the published target"
    destination.unlink()
    assert not destination.exists()
