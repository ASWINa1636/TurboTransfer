# Phase 2B · Chunk size and bottleneck analysis

## USB evidence

Latest report `build/hardware-pcfeeayy/report.json`, 15 hashes passed. Three forward 2 GiB repetitions/tool. V1 median 23.879 MiB/s, Robocopy 23.207, Robocopy /J 23.430. Probe 1 MiB and 4 MiB medians 23.890 and 23.894 MiB/s. Writes consume about 99.5% elapsed time. Median reads 0.347 and 0.380 seconds. Ideal overlap saves 0.4–0.45%. Peak memory 1 MiB 5.80 MiB, 4 MiB 8.81 MiB.

Earlier reports: `build/hardware-2ffv2v5k/report.json` (2 GiB), `build/hardware-ksa4gkyp/report.json` (1 GiB), `build/hardware-738t5ovq/report.json` (256 MiB).

## Probe and laptop reports

Separate `turboprobe` supports configurable 1–65536 KiB chunks, plain/timed modes, read/write calls and latency, flush and queue-starvation (null for synchronous copy). Harness flags are `--probe`, `--chunks-kib`, `--probe-mode`.

Windows laptop report `build/hardware-vehserka`: 5 repetitions of 16 MiB. Linux report `build/hardware-rtjydj3j`: 5 repetitions of 256 MiB, Windows mount to WSL ext4. All 105 hashes passed. Warm cache and short files limit interpretation.

## Decisions

Preserve V1 defaults/reference. Double buffering is not a USB priority. The Phase 2C experiment tests allocation and CPU separately. V1 hashes are in `phase-1.md`.
