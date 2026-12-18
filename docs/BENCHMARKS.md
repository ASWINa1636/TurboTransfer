# Benchmark guide and evidence index

## Safety and method

Use uniquely named disposable files. Preview and verify volume IDs first. Check free space and filesystem limits. Never overwrite existing data. USB write measurements require explicit user approval. Source generation, source flush and source SHA-256 verification are outside timed transfer. Timer includes launch, copy, final file flush/close, and publication. Destination SHA-256 is checked after timing. Cache warming and firmware/OS write caches limit interpretation; read [Phase 2A history](history/phase-2a.md).

## Completed target screen

The approved Phase 2C USB screen ran on 2026-12-09 and completed 5/5 verified trials (one 1 GiB run per tool), writing exactly 5 GiB to the recovered exFAT USB. Report: `build/hardware-bity_3ed/report.json`. Single-run MiB/s: V1 23.508, buffered probe 23.219, preallocated probe 22.273, Robocopy 22.230, Robocopy /J 22.603. This is one screen, not repeated median evidence, so no throughput difference is claimed. Preallocation was real but did not help; it is not promoted. The USB was cleaned and retains its original free space. Details: [Phase 2C](history/phase-2c.md).

## Phase 2D local screen

Report `build/hardware-9y_ds_pa/report.json`: Windows NTFS, same C: volume, 256 MiB, three repetitions, 1 MiB timed strategies, rotating order. Medians in MiB/s: buffered 939.61, preallocate 1142.38, kernel 1068.43, async 1106.07, pipeline 1206.68, direct 1407.89; V1 681.17, Robocopy 1141.40, /J 1302.77. All hashes matched. Direct native alignment was 4096 bytes. Same-volume warm-cache data only; no default promotion. Details: [Phase 2D](history/phase-2d.md).

## Phase 3 mixed-size tree screen

`benchmarks/trees.py` uses a deterministic 200-file tree (40 empty, 80 × 4 KiB, 50 × 64 KiB, 30 × 1 MiB) with nested/empty directories and verifies file set, size and SHA-256 for every file. External per-file fence is included in elapsed time and reported separately. Same-volume local screens, three runs each:

- Windows NTFS `build/trees-uwc8pzqt`: turbobatch median 249.11 files/s, 41.65 MiB/s; Robocopy 176.76 files/s, 29.55 MiB/s.
- Linux ext4 in WSL `build/trees-9pns2fcx`: turbobatch median 303.28 files/s, 50.70 MiB/s; `cp -a` 470.57 files/s, 78.67 MiB/s.

turbobatch flushes each file before publishing; controls rely on the external fence, so durability behavior differs. No cross-platform speed claim is made. Details: [Phase 3](history/phase-3.md).

## Capability detection is not a benchmark

`turboadapt detect` and `turboadapt plan` perform read-only metadata queries only: volume, filesystem, device identity, sector/alignment information and free space. They do not create fixtures, time I/O or write payload data. Device profiles are recorded only by an explicit `turboadapt profile record` with caller-supplied measurements; the tool itself never runs a write benchmark.

The Phase 5 fault, resume and verification suites are correctness tests, not performance benchmarks. They use disposable fixtures under the build directory or the system temporary directory and record no throughput.

Phase 6 added no benchmark. Binding, strategy and GUI-controller tests are functional checks of cancellation, resume, fallback reporting, verification and UI states with disposable fixtures. No strategy was promoted by default, and no physical-device result was produced.

## Phase 6B whole-process observations

Phase 6B measured GUI overhead against the native engine on one local NTFS volume: warm cache, disposable 128 MiB file, SHA-256 verified after every run, three runs per mode, each in a fresh worker process. Medians:

| Mode | Wall | Process CPU | Peak RSS |
|---|---|---|---|
| Native `turbobatch --verify` | 0.313 s | 0.266 s | 13.01 MiB |
| `turbotransfer.copy` process | 0.306 s | 0.266 s | 30.30 MiB |
| Whole Tk GUI process | 0.475 s | 0.391 s | 46.70 MiB |

GUI wall time includes read-only planning and Tk polling, so this is whole-app overhead, not a throughput comparison. It does show bounded engine memory independent of file size and roughly 34 MiB additional peak RSS for Tk, SQLite and the Python GUI layer. Raw summary: `build/phase6b-resources.json`; method and screenshots: [Phase 6B](history/phase-6b.md). Same-volume warm-cache data only; not a USB/HDD benchmark.

## Phase 7 local comparison and GUI smoothness observations

All local runs used disposable fixtures on the same internal NVMe NTFS volume (`disk0`, warm cache). They measure integrated CLI, module, and GUI overhead and do not establish physical USB/HDD speed or promote any strategy.

### 14-mode local comparison (64 MiB × 3 repeats, 42/42 verified)

Report `build/phase7-local/report.json` (`benchmarks/local_final.py --mib 64 --repeats 3`, pre-recovery baseline on `965b2b2`):

| Mode | Median wall | Median MiB/s | Median CPU | Median peak RSS | Actual strategy |
|---|---:|---:|---:|---:|---|
| `v1` (`turbocopy`) | 0.078 s | 819.13 | 0.047 s | 8.78 MiB | V1 |
| `buffered` (`turbobatch`) | 0.138 s | 465.24 | 0.109 s | 8.99 MiB | `buffered` |
| `verified` (`turbobatch --verify`) | 0.177 s | 361.22 | 0.141 s | 13.01 MiB | `buffered` |
| `module-verified` | 0.164 s | 391.38 | 0.172 s | 25.77 MiB | `buffered` |
| `module-resume` (from 1 MiB) | 0.280 s | 228.29 | 0.203 s | 26.09 MiB | `buffered` |
| `gui-verified` | 0.352 s | 182.05 | 0.328 s | 50.58 MiB | `buffered` |
| `gui-resume` (from 1 MiB) | 0.628 s | 101.92 | 0.594 s | 43.98 MiB | `buffered` |
| `strategy-preallocate` | 0.131 s | 487.05 | 0.109 s | 9.00 MiB | `preallocate` |
| `strategy-kernel` | 0.066 s | 966.61 | 0.016 s | 4.99 MiB | `kernel` |
| `strategy-async` | 0.132 s | 484.45 | 0.109 s | 9.00 MiB | `async` |
| `strategy-pipeline` | 0.126 s | 507.67 | 0.141 s | 13.13 MiB | `pipeline` |
| `strategy-direct` | 0.126 s | 506.76 | 0.078 s | 9.00 MiB | `direct` |
| `robocopy` | 0.044 s | 1448.06 | 0.031 s | 6.84 MiB | control |
| `robocopy-j` | 0.061 s | 1049.73 | 0.016 s | 7.16 MiB | control |

- `build/swarm-val-local-after/report.json` (post-optimization): `v1` 0.084 s (764.66 MiB/s), `buffered` 0.078 s (819.00 MiB/s), `verified` 0.106 s (601.36 MiB/s), `gui-verified` 0.314 s (204.05 MiB/s), `gui-resume` 0.619 s (103.47 MiB/s).

### Sustained local benchmarks (256 MiB to 10 GiB + 1 GiB GUI + mixed trees)

Report `build/phase7-sustained/report.json` (`benchmarks/sustained_local.py --execute`, warm-cache internal NVMe NTFS `C:\`, 63/63 SHA-256 verified, 0 fallbacks; peak RSS stayed bounded across 40× file-size growth):

| Workload | `v1` | `buffered-1m` | `buffered-4m` | `verified-1m` | `verified-4m` | `robocopy` | `robocopy-j` |
|---|---:|---:|---:|---:|---:|---:|---:|
| 256 MiB (n=3 med) | 998.16 MiB/s (8.89 MiB) | 821.35 MiB/s (6.09 MiB) | 766.66 MiB/s (9.09 MiB) | 759.01 MiB/s (13.11 MiB) | 661.59 MiB/s (13.10 MiB) | 1209.37 MiB/s | 1327.42 MiB/s |
| 1024 MiB (n=3 med) | 939.46 MiB/s (8.88 MiB) | 993.02 MiB/s (6.09 MiB) | 864.92 MiB/s (9.09 MiB) | 422.38 MiB/s (12.27 MiB) | 508.57 MiB/s (13.09 MiB) | 739.12 MiB/s | 1376.56 MiB/s |
| 2048 MiB (n=2 med) | 647.02 MiB/s (8.88 MiB) | 441.46 MiB/s (6.10 MiB) | 188.59 MiB/s (9.09 MiB) | 378.97 MiB/s (13.10 MiB) | 304.92 MiB/s (13.11 MiB) | 264.16 MiB/s | 124.77 MiB/s |
| 10 GiB (n=1 sustained) | 107.22 MiB/s (95.51 s, 0.619 s/GiB, 8.88 MiB) | 136.06 MiB/s (75.26 s, 0.594 s/GiB, 6.09 MiB) | 139.88 MiB/s (73.21 s, 0.622 s/GiB, 9.09 MiB) | 116.97 MiB/s (87.55 s, 1.347 s/GiB, 13.04 MiB) | 128.05 MiB/s (79.97 s, 1.211 s/GiB, 13.05 MiB) | 128.77 MiB/s (79.52 s, 0.067 s/GiB, fence 2.68 s) | 146.21 MiB/s (70.04 s, 0.164 s/GiB, 7.06 MiB) |

- **1 GiB GUI & strategy comparison (`build/phase7-local-1g/report.json`, 7/7 verified)**: `v1` 0.746 s (1373.19 MiB/s, 8.89 MiB), `buffered` 0.727 s (1408.18 MiB/s, 9.09 MiB), `verified` 1.468 s (697.63 MiB/s, 13.11 MiB), `gui-verified` 3.342 s (306.38 MiB/s, 52.09 MiB), `gui-resume` 7.408 s (138.24 MiB/s, `resumed_from` 4,194,304 B, `paused_s` 0.134 s, 52.46 MiB), `strategy-direct` 2.886 s (354.83 MiB/s, 9.06 MiB), `strategy-pipeline` 6.644 s (154.12 MiB/s, 13.17 MiB).
- **Mixed-size 200-file tree (`benchmarks/trees.py`, ×3)**: Windows NTFS (`build/phase7-trees-win/trees-ufwvn5mq/report.json`) `turbobatch` 148.39 files/s (24.81 MiB/s) vs `robocopy` 163.75 files/s (27.38 MiB/s); WSL Linux ext4 (`build/phase7-trees-linux/trees-95_32ir1/report.json`) `turbobatch` 183.47 files/s (30.67 MiB/s) vs `cp` 453.99 files/s (75.90 MiB/s). (`turbobatch` flushes each file individually before publication.)

### GUI smoothness and resource observations

Report `build/gui-observation-db829015/report.json` (final post-optimization run of `benchmarks/gui_observation.py`, fresh processes on `nvme_ssd NTFS disk0`; intermediate pre-`_wake_poll` run in `build/gui-observation-3uwg_cbj/report.json`). Honest baseline gap: no pre-recovery `gui_observation.py` baseline is available (`build/gui-observation-9r5vmpfe` is ACL-inaccessible).

| Mode & size | Runs | Startup | Idle CPU (1 core) | Median wall | Median CPU | Median peak WS | Responsiveness / notes |
|---|---:|---:|---:|---:|---:|---:|---|
| `controller` 8 MiB | 3 | — | — | 0.0821 s | 0.0625 s | 33.28 MiB | SHA-256 verified |
| `controller` 128 MiB | 3 | — | — | 0.3853 s | 0.2969 s | 33.30 MiB | SHA-256 verified |
| `gui` 8 MiB | 3 | 805.37 ms (med) | 0.0% (max 1.55%) | 0.1137 s | 0.1562 s | 50.20 MiB | tab 21.14 ms (max 60.86), resize 44.00 ms (max 78.99), tick 14.76 ms (max 39.56) |
| `gui` 128 MiB | 3 | 834.36 ms (med) | 0.0% (max 1.545%) | 0.5036 s | 0.5625 s | 50.15 MiB | tab 18.37 ms (max 69.05), resize 46.20 ms (max 109.20), tick 16.30 ms (max 53.55) |
| `controls` 128 MiB | 1 | 869.23 ms | 0.0% | 0.3365 s | 0.3438 s | 42.80 MiB | 60 ms delayed callbacks; pause 94.04 ms, resume 52.28 ms, cancel 70.06 ms |

## Connected physical USB (`E:\`) screening (Option A, 2026-12-11)

Report `build/usb-option-a/report.json` (`benchmarks/usb_screen.py`). Pre-flight and post-flight verified identical removable `exFAT` USB drive (`disk1`, `bus="usb"`, 512 B logical/physical sector, `alignment_bytes=512`, `direct_io=true`, `free_bytes=126,489,985,024` unchanged before and after, existing root entries preserved). Total written: **2,991,587,735 B (2,853.00 MiB)** within the approved 3,072 MiB cap; 0 failed trials, 0 fallbacks.

- **Forward `C:\ -> E:\` (256 MiB disposable fixture, 1 run each, SHA-256 verified)**: `buffered-1m` 16.64 MiB/s (`15.388 s`, CPU `0.531 s`, peak RSS `6.03 MiB`), `buffered-4m` 16.55 MiB/s (`15.471 s`, `0.547 s`, `9.02 MiB`), `direct-1m` 16.91 MiB/s (`15.139 s`, `0.453 s`, `6.03 MiB`), `async-1m` 16.45 MiB/s (`15.564 s`, `0.625 s`, `6.02 MiB`), `pipeline-1m` 16.87 MiB/s (`15.173 s`, `0.656 s`, `7.14 MiB`), `v1` 16.81 MiB/s (`15.228 s`, `0.250 s`, `8.82 MiB`), `robocopy` 16.55 MiB/s (`15.472 s`, `0.063 s`, `7.02 MiB`), `robocopy-j` 17.12 MiB/s (`14.956 s`, `0.000 s`, `7.01 MiB`).
- **Reverse `E:\ -> C:\` (one 256 MiB fixture on `E:\`, read sequentially 8×, SHA-256 verified)**: `robocopy-j` unbuffered source read measured **25.80 MiB/s** (`9.923 s`); buffered/V1/pipeline/direct-writer reads hit the warm OS page cache after fixture creation (`direct-1m` 371.74 MiB/s, `async-1m` 206.47 MiB/s, `buffered-1m` 527.37 MiB/s, `buffered-4m` 487.02 MiB/s, `pipeline-1m` 536.45 MiB/s, `v1` 995.51 MiB/s, `robocopy` 1217.57 MiB/s).
- **GUI lifecycle on `E:\` (`C:\ -> E:\`, 256 MiB, Smart Config `buffered` / `1024 KiB`)**: `gui-verify` completed Verified (`12.00 MiB/s`, active `21.330 s`, wall `21.444 s`, CPU `2.156 s`, RSS `55.55 MiB`); `gui-pause-resume` paused at `18,874,368` B (`407` B checkpoint), resumed cleanly (`10.32 MiB/s`, active `24.814 s`, paused `0.103 s`, wall `25.051 s`, pause `2,625.7 ms`, resume `50.1 ms`, SHA-256 verified); `gui-cancel` cancelled at `34,603,008` B (`cancel_ms: 2,588.3 ms`, <= `38,797,312` B written) and removed staging/checkpoint cleanly.
- **Post-screen classification review**: `backend/capability.cpp` was subsequently updated so ambiguous USB storage with `rotational_known == false` reports `device_class="unknown"` (`bus="usb"`, `removable=true`, `removable_known=true`) with an explanatory note while keeping the conservative `1024 KiB` `buffered` automatic default (verified read-only via `turboadapt.exe detect E:\` and live Tk GUI).
## Connected physical USB (`E:\`) confirmation Set 1 (3-run rotating, 2026-12-11)

Report `build/usb-confirm-set1/report.json` (`benchmarks/usb_screen.py --matrix confirm-set1 --execute`). Same removable `exFAT` USB drive (`disk1`, `bus="usb"`, `device_class="unknown"`, `removable=true`, `removable_known=true`, `rotational_known=false`, `free_bytes=126,489,985,024` unchanged before and after). Total written: **3,221,225,472 B (3,072.00 MiB)** (exact 3.00 GiB budget; 12/12 SHA-256 verified, 0 fallbacks).

| Mode (`256 MiB` forward `C:\ -> E:\`, n=3) | Median MiB/s (range) | Median wall (range) | Median CPU | Median peak RSS | Actual strategy |
|---|---|---|---:|---:|---|
| `buffered-1m` (`1024 KiB`) | 16.872 (13.449–17.272) | 15.173 s (14.821–19.035) | 0.234 s | 6.094 MiB | `buffered` |
| `buffered-4m` (`4096 KiB`) | 17.253 (16.906–17.305) | 14.838 s (14.794–15.142) | 0.219 s | 9.098 MiB | `buffered` |
| `direct-1m` (`1024 KiB`) | 17.363 (16.264–17.385) | 14.744 s (14.726–15.740) | 0.125 s | 6.105 MiB | `direct` |
| `v1` (`turbocopy`, `4096 KiB`) | 17.262 (16.152–17.284) | 14.830 s (14.812–15.849) | 0.203 s | 8.875 MiB | V1 |

Decision against `PLAN.md` promotion criteria: `direct-1m` (`17.363 MiB/s`) gains only `+2.91%` over `buffered-1m` (`16.872 MiB/s`) and `+0.64%` over `buffered-4m` (`17.253 MiB/s`), below the `5%` throughput gate because the `exFAT` USB flash write path is device-saturated. While `direct-1m` lowered host CPU (`0.125` vs `0.219 s`, `-42.9%`) and RSS (`6.105` vs `9.098 MiB`, `-32.9%`), and `buffered-1m` lowered RSS by `33.0%` vs `buffered-4m` (`6.094` vs `9.098 MiB`, with runs 2–3 at `17.272` and `16.872 MiB/s` and one `13.449 MiB/s` run-1 outlier), `buffered` (`1024 KiB` conservative Smart default for `unknown` USB storage) remains the default and `direct` remains opt-in/experimental.

## Coverage gaps

- Sustained 1–2 GiB+ multi-gigabyte USB writes on the final integrated engine require separate approval.
- No physical HDD or external USB SSD/HDD hardware is connected or measured.
- Linux results are WSL2/WSLg (`ext4`), not bare-metal Linux physical storage.

## Report index

- Phase 7 sustained 256 MiB–10 GiB local benchmarks: `build/phase7-sustained/report.json`, `build/phase7-local-1g/report.json`, `build/phase7-trees-win/`, `build/phase7-trees-linux/`.

- Phase 7 USB Confirmation Set 1 (3-run rotating): `build/usb-confirm-set1/report.json` ([Phase 7 history](history/phase-7.md)).
- Phase 7 USB Option A screen: `build/usb-option-a/report.json`.
- Phase 7 local 42-row screen: `build/phase7-local/report.json`; post-optimization confirmation: `build/swarm-val-local-after/report.json` (pre-optimization confirmation: `build/swarm-val-local-confirm/report.json`).
- Phase 7 GUI smoothness & resource observation: `build/gui-observation-db829015/report.json` (pre-`_wake_poll`: `build/gui-observation-3uwg_cbj/report.json`).
- Phase 3 tree screens: `build/trees-uwc8pzqt`, `build/trees-9pns2fcx`.
- USB Phase 2C screen: `build/hardware-bity_3ed`.
- USB bottleneck and Phase 2B chunk data: `build/hardware-pcfeeayy`, `build/hardware-o7ascyfk` (1 GiB chunk screen), `build/hardware-2ffv2v5k`, `build/hardware-ksa4gkyp`, `build/hardware-738t5ovq`.
- Phase 2C laptop comparison: `build/hardware-5l5c80w1`, `build/hardware-o5wl8pay`, `build/hardware-jwbuxj_a`.
- Phase 2D local strategy screen: `build/hardware-9y_ds_pa`.
- Earlier harness smoke: `build/hardware-mweochqi`, `build/hardware-a05bbkpk`.
- Phase 2B chunk smoke: `build/hardware-vehserka`, `build/hardware-rtjydj3j`.
- Phase 6B resource observations: `build/phase6b-resources.json` (not a device benchmark).

Sanitizer and CTest evidence is recorded in the phase histories rather than duplicated here.

Reports remain in `build/`. Read detailed result JSON only for a task needing those measurements. See [phase histories](history/) and [current roadmap](ROADMAP.md).

## Phase 9B local resume and verification screen

The representative 2,130,496,630-byte MP4 passed independent SHA-256 in all four resume/verification combinations. Resume off/on without verification measured 1.623/6.855 s; with verification measured 2.804/7.607 s. Native checkpoint hashing consumed 4.415/4.065 s in the resume runs, and checkpoint flushes consumed 0.975/0.999 s. These are single-run internal SSD measurements, so no performance improvement is claimed. Full table and source identity are in `docs/history/phase-9b.md`; raw results are `build/phase9b-perf/results.json`.
