"""Run with python tests/test_hardware_benchmark.py PATH_TO_TURBOCOPY."""
import csv
import json
import os
from pathlib import Path
import statistics
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

CLI = Path(__file__).resolve().parents[1] / "benchmarks" / "hardware.py"
ENGINE = Path(sys.argv.pop(1)).resolve()
sys.path.insert(0, str(CLI.parent))
import hardware


class HardwareBenchmark(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.a, self.b, self.reports = [self.root / n for n in ("laptop a", "device b", "reports")]
        for p in (self.a, self.b, self.reports):
            p.mkdir()
        (self.b / "payload.bin").write_bytes(b"keep")

    def invoke(self, *extra):
        return subprocess.run([sys.executable, str(CLI), "--source", str(self.a),
                               "--destination", str(self.b), "--reports", str(self.reports),
                               "--engine", str(ENGINE), "--sizes-mib", "1", "--runs", "2",
                               *extra], capture_output=True, text=True)

    def test_refuses_same_volume(self):
        result = self.invoke("--execute")
        self.assertIn("same volume", result.stderr)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(list(self.reports.iterdir()), [])

    def test_fat_max_file_size(self):
        vol = dict(path="test", filesystem="FAT32", free_bytes=16 * 2**30)
        hardware.check_capacity(vol, 2**32 - 1, 1)
        with self.assertRaisesRegex(ValueError, "cannot hold"):
            hardware.check_capacity(vol, 2**32, 1)

    def test_space_accounts_for_both_local_files_and_reserve(self):
        vol = dict(path="test", filesystem="exFAT", free_bytes=2 * hardware.MIB + hardware.RESERVE - 1)
        hardware.check_capacity(vol, hardware.MIB, 1)
        with self.assertRaisesRegex(ValueError, "Insufficient"):
            hardware.check_capacity(vol, hardware.MIB, 2)

    def test_existing_fixture_is_preserved(self):
        path = self.b / "payload.bin"
        with self.assertRaises(FileExistsError), hardware.fixture(path, 1):
            self.fail("Unexpected access to existing file")
        self.assertEqual(path.read_bytes(), b"keep")

    def test_corruption_excluded_and_cleaned_up(self):
        src, dst = self.a / "source", self.b / "new"
        with hardware.fixture(src, hardware.MIB) as expected:
            row = dict(status="failed", size_mib=1, source_sha256=expected)
            def corrupt_after_copy(path):
                with path.open("r+b") as stream:
                    byte = stream.read(1)[0]
                    stream.seek(0)
                    stream.write(bytes([byte ^ 1]))
                real_fence(path)
            real_fence = hardware.fence
            with patch.object(hardware, "fence", corrupt_after_copy):
                with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                    hardware.trial("turbo", ENGINE, src, dst, row)
        self.assertFalse(dst.exists())
        self.assertEqual(hardware.summarize([row]), [])

    def test_preview_has_no_side_effects(self):
        result = self.invoke("--allow-same-volume")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(list(self.a.iterdir()), [])
        self.assertEqual(list(self.reports.iterdir()), [])

    def test_local_volume_pin_fails_closed(self):
        result = self.invoke("--execute", "--local-volume-id", "incorrect-volume")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(list(self.reports.iterdir()), [])

    def test_storage_paths_and_reports(self):
        probe = ENGINE.with_name("turboprobe" + ENGINE.suffix)
        if not probe.is_file():
            self.skipTest("Requires experimental probe")
        result = self.invoke("--probe", str(probe), "--chunks-kib", "1024", "--strategies",
                             "buffered", "preallocate", "kernel", "async", "pipeline", "direct",
                             "--local-volume-id", hardware.volume(self.a)["id"], "--direction",
                             "forward", "--runs", "1", "--execute")
        self.assertEqual(result.returncode, 0, result.stderr)
        folder, = self.reports.iterdir()
        report = json.loads((folder / "report.json").read_text())
        rows = [r for r in report["trials"] if "strategy" in r]
        self.assertEqual({r["strategy"] for r in rows},
                         {"buffered", "preallocate", "kernel", "async", "pipeline", "direct"})
        for row in rows:
            if row["strategy"] == "async" and not row["fallback_code"]:
                self.assertEqual(row["async_completions"], 1)
                self.assertEqual(row["peak_outstanding_bytes"], hardware.MIB)
                self.assertLessEqual(row["completion_wait_ns"], row["write_ns"])
            if row["strategy"] == "direct" and not row["fallback_code"]:
                self.assertEqual(row["direct_bytes"], hardware.MIB)
                self.assertGreaterEqual(row["alignment_bytes"], 1)
            self.assertEqual(row["native_bytes"] + row["buffered_bytes"]
                             + row.get("direct_bytes", 0), hardware.MIB)
            self.assertEqual(row["status"], "ok")
            self.assertGreaterEqual(row["seconds"] * 1e9, row["allocation_ns"] + row["native_ns"] + row["flush_ns"])
            group, = [g for g in report["summary"] if g["tool"] == row["tool"]]
            self.assertEqual(row["actual_path"], group["actual_path"])

    def test_probe_reports_modes_and_timings(self):
        probe = ENGINE.with_name("turboprobe" + ENGINE.suffix)
        if not probe.is_file():
            self.skipTest("Run with an engine from a build containing turboprobe")
        result = self.invoke("--probe", str(probe), "--chunks-kib", "64",
                             "--probe-mode", "both", "--direction", "forward",
                             "--runs", "1", "--allow-same-volume", "--execute")
        self.assertEqual(result.returncode, 0, result.stderr)
        folder, = self.reports.iterdir()
        rows = json.loads((folder / "report.json").read_text())["trials"]
        modes = {r["probe_mode"]: r for r in rows if "probe_mode" in r}
        timed = modes["timed"]
        self.assertEqual((timed["read_calls"], timed["write_calls"]), (16, 16))
        self.assertIsNone(timed["queue_starvation_ns"])
        self.assertNotIn("read_ns", modes["plain"])
        for row in rows:
            self.assertEqual(row["status"], "ok")
            self.assertGreaterEqual(row["seconds"], row["publication_fence_s"])

    def test_real_comparisons(self):
        result = self.invoke("--allow-same-volume", "--execute")
        self.assertEqual(result.returncode, 0, result.stderr)
        folder, = self.reports.iterdir()
        report = json.loads((folder / "report.json").read_text())
        tools = {"turbo", "robocopy", "robocopy-j"} if os.name == "nt" else {"turbo"}
        if os.name != "nt" and shutil.which("cp"):
            tools.add("cp")
        rows = report["trials"]
        self.assertEqual(len(rows), len(tools) * 4)
        self.assertEqual({r["tool"] for r in rows}, tools)
        for row in rows:
            self.assertEqual(row["status"], "ok")
            self.assertEqual(row["source_sha256"], row["destination_sha256"])
            self.assertEqual(len(row["source_sha256"]), 64)
            self.assertGreater(row["peak_rss_bytes"], 0)
            self.assertGreaterEqual(row["cpu_seconds"], 0)
            self.assertGreater(row["seconds"], 0)
            self.assertAlmostEqual(row["mib_s"], 1 / row["seconds"])
        self.assertEqual(len(report["summary"]), 2 * len(tools))
        for group in report["summary"]:
            rates = [r["mib_s"] for r in rows if r["tool"] == group["tool"]
                     and r["direction"] == group["direction"]]
            self.assertEqual((group["min_mib_s"], group["median_mib_s"], group["max_mib_s"]),
                             (min(rates), statistics.median(rates), max(rates)))
        for filename, records in [("trials.csv", rows), ("summary.csv", report["summary"])]:
            with (folder / filename).open(newline="") as f:
                self.assertEqual(len(list(csv.DictReader(f))), len(records))
        self.assertEqual(list(self.a.iterdir()), [])
        self.assertEqual(list(self.b.iterdir()), [self.b / "payload.bin"])
        self.assertEqual((self.b / "payload.bin").read_bytes(), b"keep")

    def test_cpu_sampler_observes_busy_process(self):
        workload = "import time\nend = time.monotonic() + 0.8\nwhile time.monotonic() < end: pass"
        with tempfile.TemporaryFile() as log:
            _, rc, cpu, peak, peak_cpu = hardware.measure([sys.executable, "-c", workload], log)
        self.assertEqual(rc, 0)
        self.assertGreater(cpu, 0)
        self.assertGreater(peak, 0)
        self.assertGreater(peak_cpu, 0)

if __name__ == "__main__":
    unittest.main()
