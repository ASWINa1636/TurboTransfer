# Changelog

All notable changes for TurboTransfer release candidates.

## [1.0.0-rc.2] — local candidate, 2026-12-18

### Fixed
- Added native planning API version checks and clear diagnostics for stale extensions. Automatic planning accepts cancellation and a zero chunk override for automatic selection.
- Hid Windows staging/checkpoint artifacts while keeping published files visible, and rejected reserved or invalid Windows destination names.
- Repaired GUI focus scrolling, Windows icon handling, graph history during storage stalls, speed and ETA states, and Smart Configuration access.

### Validation
- Windows Release native 31/31, Debug native 27/27, Linux native 31/31, ASan+UBSan 31/31 and TSan 31/31 passed for their recorded builds.
- Four local same-MP4 combinations with resume and verification on/off passed independent SHA-256. Native timings show substantial resume checkpoint hashing overhead in this single-run screen. See `docs/history/phase-9b.md`.
- Local Windows (`TurboTransfer-1.0.0-rc.2-win-x64.exe`) and Linux (`turbotransfer-1.0.0-rc.2-linux-x86_64.tar.gz`) RC2 packages passed isolated native API smoke checks and packaged Windows desktop automation (`test_01`–`test_05`, including controlled 10 s storage stall telemetry in `build/qa-rc2-final-junit.xml`). External clean-machine and bare-metal Linux validation remain open.

## [1.0.0-rc.1] — 2026-12-11

### Added
- **C++20 reliability and adaptive engine**:
  - `backend/reliable.cpp` (`copy_reliable`): destination-local staging, checked `FlushFileBuffers`/`fsync`, checked close, no-replace publication, bounded transient retries (max 5), versioned checkpoints (`turbo-checkpoint-version=1`), FNV-1a prefix validation, exact byte-for-byte verification, `DestinationLease` interprocess destination locking, and conservative `cleanup_orphans()` preserving unclaimed legacy V1/probe staging files and active writers.
  - `backend/batch.cpp` (`turbobatch`): deterministic folder tree traversal, sequential bounded scheduling, symlink/reparse/special-file skipping, existing-destination refusal, and `--strategy`/`--allow-fallback`/`--preallocate`/`--chunk-kib`/`--verify`/`--resume` support.
  - `backend/capability.cpp`, `backend/profile.cpp`, `backend/selector.cpp`, `backend/smart.cpp` (`turboadapt`): read-only storage capability detection (`nvme_ssd`, `sata_ssd`, `internal_hdd`, `usb_flash`, `usb_ssd`, `external_hdd`, `network`, `unknown`), combination-scoped versioned performance profiles, conservative automatic defaults, and deterministic explanations.
  - `backend/engine.cpp` (`plan_transfer`, `run_transfer`): unified native execution API routing all six strategies (`buffered`, `preallocate`, `kernel`, `async`, `pipeline`, `direct`) through the shared reliability path with explicit fallback enforcement.
- **Python bindings and Tkinter desktop GUI**:
  - Optional `turbotransfer` pybind11 module (`-DTURBO_BUILD_PYTHON=ON`) releasing the GIL for native I/O and keeping file payload bytes strictly in C++.
  - Offline Tkinter/ttk application (`ui/`) with Transfer, History, Devices, and Settings pages; Dark and Light themes; Smart Device Configuration (Automatic/Manual/Reset to Automatic, locked while active/paused); dynamic `Pause`/`Resume`/`Cancel` controls; single-file checkpoint resume; in-session folder continuation; active/paused/wall timing; bounded SQLite history; and pre-rendered flat vector branding (`assets/branding/`).
- **Packaging, CI, licensing, and benchmarks**:
  - Windows standalone PyInstaller recipe (`packaging/windows/`) and reproducible Linux staged archive (`packaging/linux/`), plus external-directory smoke tests (`packaging/smoke_test.py`) and release assembler (`packaging/release.py`).
  - GitHub Actions workflow (`.github/workflows/ci.yml`) for Windows Release/Debug, Linux/WSLg, ASan+UBSan, TSan, and RC packaging checks.
  - Apache License 2.0 (`LICENSE`) and component attributions (`THIRD_PARTY_NOTICES.md`).
  - Reproducible local, tree, GUI observation, sustained (256 MiB–10 GiB), and physical USB benchmark scripts (`benchmarks/`).

### Fixed
- Eliminated unconditional FNV-1a prefix hashing in `copy_reliable()` when `resume == false` and skipped redundant `weakly_canonical` calls during post-copy checks and `verify_equal()`, restoring ordinary buffered local throughput to match V1 without relaxing safety checks.
- Fixed ambiguous USB classification so USB storage without confirmed rotational metadata remains `unknown` rather than being assumed `usb_flash`.
- Added post-flush cancellation check before `publish()` in `copy_reliable()` and fixed Linux `DestinationLease` lock-init error cleanup.
- Fixed UI `_wake_poll()` and adaptive active polling intervals, invalid-plan capability reuse, stale async preview rejection, and coalesced progress updates.
