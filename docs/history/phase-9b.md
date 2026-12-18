# Phase 9B stabilization and RC2 local evidence

OpenSpec change `phase-9b-stabilization-rc2` defines the acceptance contract. `docs/qa/PHASE9B_VERIFICATION_LEDGER.md` tracks test state and build identity.

## API and regression evidence

- Phase 9B API contract 7/7 passed. The RC1 packaged module accepts `cancelled`; older Phase 6 and baseline `.pyd` modules reject it. RC2 reports `API_VERSION=2` and rejects stale modules with their path.
- Windows Release native 31/31 passed for the recorded 2026-12-17 build. Windows Debug native 27/27 passed on 2026-12-18.
- Targeted GUI, controller and dashboard tests passed 53, skipped 1. One outdated reset-button assertion was corrected and its focused rerun passed. The GUI suite includes 2, 10, 30 and 60 second simulated stall cases.
- Linux native Release 31/31, ASan+UBSan 31/31 and TSan 31/31 passed. Linux with Python extension had 33 passes, one skipped Tk case and one controller test assumption failure. The controller test was corrected for bounded sample history and its focused rerun passed.

## Internal SSD MP4 screen

Source `<local-mp4-fixture>/1000086431.mp4`, 2,130,496,630 bytes, SHA-256 `437868093F0485EDF5F90048554F4434CA7D0B0EBA48BCC839DCB2BABA0283EF`. `benchmarks/phase9b_resume.py` copied sequentially to uniquely named workspace destinations. All four independent destination hashes matched. Each destination was removed after verification. Raw metrics are in `build/phase9b-perf/results.json`.

| Resume | Verify | Elapsed s | MiB/s | Native write s | Checkpoint flush s | Checkpoint hash s | Verification s |
|---|---|---:|---:|---:|---:|---:|---:|
| Off | Off | 1.623 | 1251.8 | 0.860 | 0 | 0 | 0 |
| On | Off | 6.855 | 296.4 | 0.810 | 0.975 | 4.415 | 0 |
| Off | On | 2.804 | 724.7 | 0.907 | 0 | 0 | 1.110 |
| On | On | 7.607 | 267.1 | 0.806 | 0.999 | 4.065 | 1.078 |

The resume path maintains an incremental FNV-1a prefix hash and saves 32 checkpoints in this run. Hashing dominates its measured overhead. This screen has one run per combination and does not establish a performance improvement. It does not explain the earlier physical USB stall, which occurred with resume off.

## Local strategy integrity screen

`benchmarks/phase9b_strategy_screen.py` used a unique disposable 64 MiB plus one byte source and independently verified each completed destination by SHA-256 before removing it. Automatic, buffered 1 MiB, buffered 4 MiB, preallocate, kernel, async and pipeline completed with their requested strategies. Strict direct I/O was unsupported for the unaligned source. Direct I/O with fallback completed as buffered and reported `fallback=true`. Raw timings and reasons are in `build/phase9b-strategies/results.json`. These short cache-sensitive runs establish function and integrity, not a sustained throughput ranking.

## Package evidence

Windows RC2 `build/release-rc2/TurboTransfer-1.0.0-rc.2-win-x64.exe` was built from the Release extension. `windows-native-provenance.json` records the selected and embedded extension hash. External-directory smoke and four Windows packaging regressions passed. Linux RC2 `build/release-rc2/turbotransfer-1.0.0-rc.2-linux-x86_64.tar.gz` was built from a fresh CPython 3.12 extension and passed Linux stage smoke with 33 files. Build dependencies were extracted locally under `build/phase9b-deps/`. WSL lacked Tk for GUI startup, and clean-machine execution remains open.

Packaged Windows desktop automation (`tests/qa/test_qa_desktop.py` against `TurboTransfer-1.0.0-rc.2-win-x64.exe`, SHA-256 `6B7E83F489F9660EDA5BB05A5BF3A66167BA34B1C2D1F3131DA0CDBE8B208518`) passed `test_01`–`test_03` (`build/qa-rc2/screenshots/`) and `test_04`–`test_05` (`2/2`, `138.77 s` in `build/qa-rc2-final-junit.xml`). A controlled 10 s native staging write stall (`build/qa-rc2-final/screenshots/rc2_controlled_storage_stall.png`) verified retained graph samples, storage-waiting status, recalculating ETA, responsive Win32 controls, pause/resume SHA-256 integrity, cancel cleanup, hidden staging files, and 5-transfer bounded resources (`51.41–56.52 MiB` RSS, `11` threads, `252` handles).
