# Phase 7 · Recovery, Option A USB Screening, Profiling, and Validation

Date: 2026-12-11

## 1. Recovery, USB classification review, and safe local optimizations

- **USB media classification (`backend/capability.cpp`, `backend/smart.cpp`, `backend/adaptive_main.cpp`)**: Windows inspection reads `removable`/`removable_known` from `GetDriveTypeW` refined by `STORAGE_DEVICE_DESCRIPTOR::RemovableMedia`. Following review, `classify_device()` no longer forces `usb_flash` solely from `removable == true` when `rotational_known == false`: ambiguous USB drives remain `device_class = "unknown"` (with `bus = "usb"`, `removable`, `removable_known`, and an explanatory note) and still receive conservative `1024 KiB` `buffered` defaults.
- **Local throughput root-cause isolation (`backend/reliable.cpp`, `ui/app.py`)**:
  - Controlled profiling revealed `copy_reliable()` unconditionally set `state.hash_known = true`, running serial byte-by-byte FNV-1a hashing even when `control.resume == false` (`~1.05–1.19 ms/MiB`), and `identity_of()` ran `fs::weakly_canonical` on post-copy re-checks and `verify_equal()`. Setting `state.hash_known = control.resume` and `need_canonical = false` on those post-copy checks raised 64 MiB `reliable buffered` (`resume=false, verify=false`) from `480.3 MiB/s` to `1141.7 MiB/s` (matching V1 `1094.5 MiB/s`) and `engine buffered` from `448.3 MiB/s` to `815.0 MiB/s` (256 MiB: `501.8 -> 1047.7 MiB/s`), while `resume=true` retains full FNV-1a prefix hashing (`433.9–479.2 MiB/s`).
  - GUI profiling showed post-worker `_poll()` lag (`105–276 ms`) waiting on `100 ms` active / `250 ms` paused timers. Adding `_wake_poll(delay=20)` on `_start`/`_pause`/`_resume`/`_cancel` and `33 ms` active polling (`20 ms` while pending/closing) cut 64 MiB `gui-verified` median wall time (`0.363 -> 0.314 s`) and `gui-resume` (`0.678 -> 0.619 s`).
- **Ownership, locking, and cleanup (`backend/reliable.cpp`)**: `cleanup_orphans()` preserves unclaimed `.part` files and active/valid checkpoints; Linux `DestinationLease` unlinks newly created lock files if initialization/ownership checks fail and guards stale recovery with `st_size == sizeof(marker)` + `EINTR`-safe reads; `save_checkpoint()` cleans leftover `.state.tmp` under lock.

## 2. Final independent verification matrix

All suites passed independently (`@verifier`) on the final integrated working tree:

- **V1 reference**: `backend/transfer.cpp` SHA-256 unchanged (`2BD9B0F6E3761DC02D8ED642C232C8D0E2F9A8768D03F4E5B7EC46BFDA8927CA`). `build/Release/turbocopy.exe` currently hashes to `B2AC0076B87774D36AF9E00B7B370210A9CAB68008DFF02333DE4CBB62919CE6` (the Phase 1 ignored executable `9E4EF916...` was overwritten by earlier MSVC rebuilds with differing link metadata; source hash is the durable reference).
- **Windows Release (`build/swarm-val-win`)**: CTest **31/31** (`39.69s`); `tests/test_gui.py` **18/18** (`24.499s`, 0 skipped); `tests/test_hardware_benchmark.py` **11/11** (`4.792s`).
- **Windows Debug (`build/swarm-val-win-dbg`)**: CTest **27/27** (`17.23s`).
- **Linux + WSLg (`build/swarm-val-linux`)**: CTest **35/35** (`59.23s`, including `reliable_faults`, `python_bindings`, `python_controller`, `python_dashboard`, and WSLg `python_gui`); `tests/test_gui.py` **18/18** (`21.357s`, 0 skipped); `tests/test_hardware_benchmark.py` **11/11** (`10.408s`).
- **Sanitizers**: ASan+UBSan (`build/swarm-val-asan`, `ASAN_OPTIONS=verify_asan_link_order=0`) **31/31** (`68.06s`); TSan (`build/swarm-val-tsan` under `setarch x86_64 -R`) **31/31** (`103.38s`).
- **Packaging clean-env smoke (`packaging/smoke_test.py`)**: Windows `TurboTransfer.exe` (`14,832,675` B, `self_check_rc: 0`, `clean_module_smoke: ok`, `PIL` blocked) and WSL Linux (`prefix_checked: true`, `file_count: 29`, `clean_module_smoke: ok`).

## 3. Approved Option A physical USB screening (`E:\`)

Report `build/usb-option-a/report.json` (`benchmarks/usb_screen.py`, 256 MiB disposable `turbo-bench-*` fixtures on removable `exFAT` USB, `disk1`). Pre-flight and post-flight verified `126,489,985,024` B free and preserved existing root entries. Cumulative writes: **2,991,587,735 B (2,853.00 MiB)** <= 3,072 MiB cap; 100% SHA-256 verified on all completed transfers; 0 fallbacks.

- **Forward `C:\ -> E:\` (1 run each)**: `buffered-1m` 16.64 MiB/s (`6.03 MiB` RSS), `buffered-4m` 16.55 MiB/s (`9.02 MiB`), `direct-1m` 16.91 MiB/s (`6.03 MiB`), `async-1m` 16.45 MiB/s (`6.02 MiB`), `pipeline-1m` 16.87 MiB/s (`7.14 MiB`), `v1` 16.81 MiB/s (`8.82 MiB`), `robocopy` 16.55 MiB/s (`7.02 MiB`), `robocopy-j` 17.12 MiB/s (`7.01 MiB`).
- **Reverse `E:\ -> C:\` (one 256 MiB fixture on `E:\`)**: `robocopy-j` unbuffered read **25.80 MiB/s** (`9.923 s`); warm OS page cache affected buffered/V1/pipeline/direct-writer reads (`206.47–1217.57 MiB/s`).
- **GUI lifecycle on `E:\`**: `gui-verify` `12.00 MiB/s` (`21.444 s` wall, `55.55 MiB` RSS, SHA-256 verified); `gui-pause-resume` resumed from `18,874,368` B (`407` B checkpoint, `10.32 MiB/s`, `25.051 s` wall, SHA-256 verified); `gui-cancel` cancelled at `34,603,008` B and discarded staging/checkpoint cleanly.
- **Confirmation Set 1 (`build/usb-confirm-set1/report.json`, 3-run rotating × 256 MiB = `3,221,225,472` B / `3,072.00 MiB`, 12/12 SHA-256 verified, 0 fallbacks, `E:\` free bytes & entries unchanged)**:
  - `buffered-1m`: median **`16.872 MiB/s`** (`13.449–17.272`), wall `15.173 s`, CPU `0.234 s`, peak RSS `6.094 MiB`.
  - `buffered-4m`: median **`17.253 MiB/s`** (`16.906–17.305`), wall `14.838 s`, CPU `0.219 s`, peak RSS `9.098 MiB`.
  - `direct-1m`: median **`17.363 MiB/s`** (`16.264–17.385`), wall `14.744 s`, CPU `0.125 s`, peak RSS `6.105 MiB`.
  - `v1`: median **`17.262 MiB/s`** (`16.152–17.284`), wall `14.830 s`, CPU `0.203 s`, peak RSS `8.875 MiB`.
  - Promotion check: `direct-1m` is `+2.91%` vs `buffered-1m` and `+0.64%` vs `buffered-4m` (below the `5%` throughput gate on this write-saturated `exFAT` USB drive); `buffered` (`1024 KiB` conservative Smart default for `unknown` USB storage) remains the default and `direct` remains experimental/opt-in.

## 4. Local comparison & GUI smoothness observations (post-optimization)

- `build/swarm-val-local-after/report.json` (64 MiB × 3 on warm-cache local NVMe, 15/15 OK): `v1` 0.084 s (764.66 MiB/s), `buffered` 0.078 s (819.00 MiB/s), `verified` 0.106 s (601.36 MiB/s), `gui-verified` 0.314 s (204.05 MiB/s), `gui-resume` 0.619 s (103.47 MiB/s). Pre-recovery 42-row 14-mode report retained in `build/phase7-local/report.json`.
- `build/gui-observation-db829015/report.json` (fresh processes on `nvme_ssd NTFS disk0`): `controller` 8/128 MiB wall 0.0821/0.3853 s (33.30 MiB WS); `gui` 8/128 MiB startup 805.37/834.36 ms, idle CPU 0.0%, tab 21.14/18.37 ms, resize 44.00/46.20 ms, tick 14.76/16.30 ms, wall 0.1137/0.5036 s (50.15 MiB WS); `controls` 128 MiB pause 94.04 ms, resume 52.28 ms, cancel 70.06 ms.
