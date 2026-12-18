# Release Checklist and Coverage Gaps (`v1.0.0-rc.2`)

Status: **Locally complete & Release Candidate `v1.0.0-rc.2` ready** — packaged, licensed, OpenSpec-archived, and verified on Windows 11 x64 and Ubuntu 24.04 WSL2/WSLg; external clean-machine validation, bare-metal Linux/HDD hardware coverage, and publication authorization remain open.

Detailed Phase 9B evidence: [Phase 9B history](history/phase-9b.md), [Phase 9B verification ledger](qa/PHASE9B_VERIFICATION_LEDGER.md), [Release notes (`v1.0.0-rc.2`)](RELEASE_NOTES_v1.0.0-rc.2.md).

## Supported environments and runtime dependencies

- **Windows (x64)**: Windows 10/11 x64, Python 3.13/3.14 with Tkinter (`tk`), and the compiled `turbotransfer` native module (`turbotransfer*.pyd`). The PyInstaller single-file recipe (`packaging/windows/turbotransfer.spec`) bundles Python, Tk, `turbotransfer`, and `assets/branding/`.
- **Linux (x86_64)**: Tested on Ubuntu 24.04 under WSLg with `python3`, `python3-tk`, `libstdc++6`, and `turbotransfer*.so` staged via `packaging/linux/stage.py`.
- **Runtime constraints**: No Pillow/imaging dependency is required at runtime; pre-rendered branding rasters live under `assets/branding/`. Standard transfers do not require administrator/root privileges.

## Pre-release checklist

- [x] **V1 immutability**: `backend/transfer.cpp` SHA-256 matches Phase 1 (`2BD9B0F6E3761DC02D8ED642C232C8D0E2F9A8768D03F4E5B7EC46BFDA8927CA`); `backend/transfer.hpp` and `backend/main.cpp` untouched. (`build/Release/turbocopy.exe` currently hashes to `B2AC0076...9CE6` vs Phase 1 `9E4EF916...39C2B` because that ignored build artifact was overwritten by earlier MSVC rebuilds.)
- [x] **Local test & sanitizer suites**: Windows Release `31/31`, Windows Debug `27/27`, Linux native `31/31` + Python extension `34/35` (`1` headless Tk skip), ASan+UBSan `31/31`, TSan `31/31`, Phase 9B API contract `7/7`, packaged desktop automation `test_01`–`test_05` passed.
- [x] **Option A & Confirmation Set 1 physical USB (RC1)**: Option A (`2,991,587,735` B) and 3-repeat rotating Confirmation Set 1 (`3,221,225,472` B, 12/12 SHA-256 verified) completed on removable exFAT USB (`<redacted-usb-volume>`) with user files preserved (`build/usb-option-a/report.json`, `build/usb-confirm-set1/report.json`).
- [x] **Reproducible RC2 packaging & external-dir smoke checks**: `build/release-rc2/TurboTransfer-1.0.0-rc.2-win-x64.exe` (`14,883,574` B, SHA-256 `6b7e83f489f9660eda5bb05a5bf3a66167ba34b1c2d1f3131da0cdbe8b208518`) and `build/release-rc2/turbotransfer-1.0.0-rc.2-linux-x86_64.tar.gz` (`621,214` B, SHA-256 `0490073c97c0d9da07505796bbf9cc233c592760d1a846edf3e078e6ce24b979`, `33` staged files) passed isolated self-checks (`build/release-rc2/SHA256SUMS.txt`).
- [x] **CI workflow**: `.github/workflows/ci.yml` defines `windows`, `linux` (`xvfb-run` + tarball check), and `linux-sanitizers` (ASan+UBSan, TSan), with `v1.0.0-rc.2` checks and artifact uploads.
- [x] **License and third-party notices**: Added Apache-2.0 (`LICENSE`) and `THIRD_PARTY_NOTICES.md` (and bundled both in Windows/Linux packaging recipes).
- [x] **Sustained local transfers (256 MiB – 10 GiB & 2.03 GiB MP4)**: `build/phase7-sustained/report.json` (`63/63` SHA-256 verified through `10 GiB`), `build/phase9b-perf/results.json` (`4/4` verified), `build/phase9b-strategies/results.json` (`7/7` verified).
- [ ] **Clean-machine smoke execution**: Verify `TurboTransfer-1.0.0-rc.2-win-x64.exe` and `turbotransfer-1.0.0-rc.2-linux-x86_64.tar.gz` on a genuinely separate machine without dev toolchains installed (current checks used isolated temp directories on the development host/WSL).
- [ ] **GitHub publication & release tag**: Public GitHub publication is on hold pending owner privacy review of historical commits (`v1.0.0-rc.2` local commit prepared separately).

## Documented coverage gaps

- **Sustained multi-gigabyte physical USB (1–2 GiB+)**: 256 MiB 1-run Option A (`16.45–17.12 MiB/s` forward) and 3-repeat rotating Confirmation Set 1 (`16.872–17.363 MiB/s` forward) are complete; 1–2 GiB+ sustained USB runs require separate write approval.
- **Physical HDD & external USB HDD/SSD**: No physical spinning HDD or USB-attached SSD/HDD hardware was connected or benchmarked.
- **Native non-WSL Linux**: Linux tests and packaging checks ran under Ubuntu 24.04 WSL2/WSLg; bare-metal Linux block devices (`ext4`/`xfs`/`btrfs`/`exFAT` USB) are unverified.
- **Before-optimization `gui_observation.py` baseline**: No pre-recovery baseline from `gui_observation.py` is available (`build/gui-observation-9r5vmpfe` is ACL-inaccessible); pre-`_wake_poll` (`build/gui-observation-3uwg_cbj/report.json`) and post-`_wake_poll` (`build/gui-observation-db829015/report.json`) metrics are both retained.
