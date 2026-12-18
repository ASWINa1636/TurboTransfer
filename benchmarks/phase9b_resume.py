"""Sequential same-source local resume comparison for Phase 9B."""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "build/phase9b-native/python"))
import turbotransfer as native  # noqa: E402

OUT = ROOT / "build/phase9b-perf"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest().upper()


def main() -> None:
    source_path = Path(os.environ["TURBO_BENCH_SOURCE"]).resolve(strict=True)
    expected = os.environ["TURBO_BENCH_SHA256"].upper()
    if sha256(source_path) != expected:
        raise RuntimeError("Source hash differs from durable USB QA evidence")
    OUT.mkdir(parents=True, exist_ok=True)
    report = OUT / "results.json"
    records = json.loads(report.read_text(encoding="utf-8")) if report.exists() else []
    if any(row["source_sha256"] != expected for row in records):
        raise RuntimeError("Existing benchmark report belongs to a different source")
    process = psutil.Process()
    for resume, verify in ((False, False), (True, False), (False, True), (True, True)):
        if any(row["resume"] == resume and row.get("verify", False) == verify for row in records):
            continue
        destination = OUT / f"phase9b-resume-{int(resume)}-verify-{int(verify)}-{os.getpid()}.mp4"
        if destination.exists():
            raise FileExistsError(destination)
        try:
            cpu_before = sum(process.cpu_times()[:2])
            started = time.perf_counter()
            result = native.copy(str(source_path), str(destination), strategy="buffered",
                                 resume=resume, verify=verify, chunk_kib=1024)
            elapsed = time.perf_counter() - started
            cpu = sum(process.cpu_times()[:2]) - cpu_before
            actual = sha256(destination)
            record = {"resume": resume, "verify": verify, "elapsed_s": elapsed,
                      "throughput_mib_s": source_path.stat().st_size / 1048576 / elapsed,
                      "cpu_s": cpu, "rss_bytes_after": process.memory_info().rss,
                      "source_sha256": expected, "destination_sha256": actual,
                      "native": result}
            records.append(record)
            report.write_text(json.dumps(records, indent=2), encoding="utf-8")
            if actual != expected:
                raise RuntimeError(f"Integrity failure: {destination}")
        finally:
            if destination.exists() and sha256(destination) == expected:
                destination.unlink()
    print(json.dumps(records, indent=2))


if __name__ == "__main__":
    main()
