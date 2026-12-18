# TurboTransfer `v1.0.0-rc.1` Release Notes

**Status**: Release Candidate 1 (`v1.0.0-rc.1`) — Locally complete, packaged, and verified on Windows 11 x64 and Ubuntu 24.04 WSL2/WSLg; awaiting external clean-machine validation and maintainer commit/tag/publish authorization.

## Highlights
- **C++20 Reliability Core**: Bounded memory (`6–13 MiB` RSS even across `10 GiB` sustained transfers), sequential slow-media writes, destination-local staging, checked `FlushFileBuffers`/`fsync` + close, no-replace publication, interprocess `DestinationLease` locking, conservative orphan cleanup preserving unclaimed V1/probe staging files, and validated checkpoint resume.
- **Smart Device Configuration**: Read-only storage classification (`nvme_ssd`, `sata_ssd`, `internal_hdd`, `usb_flash`, `usb_ssd`, `external_hdd`, `network`, `unknown`), conservative automatic defaults (`1024 KiB` buffered on unknown USB/network, `4096 KiB` buffered on SSD/HDD), Manual overrides, Reset to Automatic, and locked active/paused settings.
- **Desktop GUI (`ui/`)**: Offline Tkinter/ttk dashboard with Dark/Light themes, Transfer/History/Devices/Settings pages, dynamic `Pause`/`Resume`/`Cancel` lifecycle, active/paused/wall timing, exact byte verification toggle, and pre-rendered flat vector branding (`assets/branding/`) with zero runtime imaging dependencies.
- **Sustained & Physical USB Validation**: Verified `256 MiB`, `1 GiB`, `2 GiB`, and `10 GiB` sustained local NVMe transfers (`63/63` SHA-256 verified) plus approved `Option A` (`2,853 MiB`) and 3-repeat rotating `Confirmation Set 1` (`3,072 MiB`, `12/12` SHA-256 verified) benchmarks on a physical exFAT USB drive.

## Checksums (`build/release-rc1/SHA256SUMS.txt`)
- `TurboTransfer-1.0.0-rc.1-win-x64.exe` (`14,837,257` bytes): `8483cf6a5216f6b741a9a5471fe470ef07d96b8e6f0f87bc1ab9595cc50b9da2`
- `turbotransfer-1.0.0-rc.1-linux-x86_64.tar.gz` (`614,261` bytes): `40ace5342c64bfa09df7a89561f658f0044fc6cd8ceafea5586f19a97d0e10af`

## Known Limitations & Coverage Gaps
- File bytes and directory structure are copied; timestamps, ACLs, ownership, and alternate data streams are not preserved.
- `direct`, `async`, `pipeline`, `kernel`, and `preallocate` remain opt-in/experimental (no physical USB throughput promotion met the 5% threshold).
- Physical HDD, external USB SSD/HDD, bare-metal non-WSL Linux storage, and separate clean-machine testing of the Windows `.exe` remain unverified outside the development host/WSL2.
- Licensed under [Apache-2.0](../LICENSE); see [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md).
