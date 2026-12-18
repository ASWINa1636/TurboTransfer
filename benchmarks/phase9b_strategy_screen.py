"""Sequential RC2 local strategy integrity screen on disposable fixtures."""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "build/phase9b-native/python"))
import turbotransfer as native  # noqa: E402

OUT = ROOT / "build/phase9b-strategies"


def digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    source = OUT / "phase9b-source-64m-plus-one.bin"
    if source.exists():
        raise FileExistsError(source)
    results = []
    expected = None
    try:
        with source.open("xb") as stream:
            for _ in range(64):
                stream.write(os.urandom(1024 * 1024))
            stream.write(b"x")
            stream.flush()
            os.fsync(stream.fileno())
        expected = digest(source)
        cases = [
            ("automatic", "", 0, False),
            ("buffered-1m", "buffered", 1024, False),
            ("buffered-4m", "buffered", 4096, False),
            ("preallocate", "preallocate", 1024, False),
            ("kernel", "kernel", 1024, False),
            ("direct", "direct", 1024, False),
            ("async", "async", 1024, False),
            ("pipeline", "pipeline", 1024, False),
            ("direct-fallback", "direct", 1024, True),
        ]
        for label, strategy, chunk, fallback in cases:
            destination = OUT / f"phase9b-{label}.bin"
            if destination.exists():
                raise FileExistsError(destination)
            record = {"case": label, "requested": strategy or "automatic"}
            try:
                start = time.perf_counter()
                outcome = native.copy(str(source), str(destination), strategy=strategy,
                                      allow_fallback=fallback, chunk_kib=chunk,
                                      smart=not strategy, verify=True)
                record.update({"status": "PASS", "elapsed_s": time.perf_counter() - start,
                               "actual": outcome["strategy_used"], "fallback": outcome["fallback"],
                               "native": outcome, "sha256": digest(destination)})
                if record["sha256"] != expected:
                    raise RuntimeError(f"Integrity failure for {label}")
            except ValueError as error:
                record.update({"status": "UNSUPPORTED", "error": str(error)})
            finally:
                if destination.exists() and digest(destination) == expected:
                    destination.unlink()
            results.append(record)
            (OUT / "results.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    finally:
        if source.exists() and expected is not None and digest(source) == expected:
            source.unlink()
    print(json.dumps([{k: r.get(k) for k in ("case", "status", "actual", "fallback", "elapsed_s")}
                      for r in results], indent=2))


if __name__ == "__main__":
    main()
