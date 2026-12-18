# Phase 4 · Adaptive transfer strategy

## Implementation

`turboadapt` is a separate read-only planner; V1 `transfer.cpp`/`turbocopy` and the existing batch/probe paths are unchanged.

- `backend/capability.*` inspects source and destination paths without writing payload data or running timed I/O.
- `backend/profile.*` stores versioned device profiles in a strict line format (`turbo-profile-version=1`), capped at 1 MiB on read. A missing store is normal; a malformed, oversized or differently versioned store is rejected and never trusted.
- `backend/selector.*` is a pure, deterministic selector producing the same strategy and reason for identical inputs.
- `backend/adaptive_main.cpp` exposes JSON for future GUI integration:
  - `turboadapt detect SOURCE [DESTINATION]`
  - `turboadapt plan SOURCE DESTINATION [--override NAME] [--allow-fallback] [--file-size BYTES] [--store PATH] [--no-profile]`
  - `turboadapt profile show|record ...` (the only command that writes, and only a caller-supplied profile record).

Detection reports canonical path, mount point, filesystem, volume identity, physical device identity, fixed/removable/network/memory kind, remote flag, rotational hint, free/total bytes, logical/physical sector size, required direct-I/O alignment and direct-I/O support/unknown.

- Windows: `GetVolumePathNameW`, `GetVolumeNameForVolumeMountPointW`, `GetVolumeInformationW`, `GetDiskFreeSpaceExW`, `IOCTL_STORAGE_GET_DEVICE_NUMBER` on `\\.\X:`, `StorageDeviceSeekPenaltyProperty`, `FileStorageInfo` and `FileAlignmentInfo`. Alignment uses the strictest of logical, physical-performance and handle alignment, matching the direct-I/O probe.
- Linux: `stat`/`statvfs`/`statfs`, `/proc/self/mountinfo`, `/sys/dev/block`, `/sys/class/block/<disk>/queue/{rotational,logical_block_size,physical_block_size,removable}`. Filesystem magic numbers map to names.

Same-volume is identity equality. Same-device is physical-disk identity equality when both sides expose it (Windows disk number, Linux parent block device). Unknowns stay unknown; notes explain reduced information.

## Selection rules

Candidate order is fixed: buffered, preallocate, kernel, async, pipeline, direct.

- `buffered` is always available and is the automatic default.
- `preallocate` and `kernel` are supported with tested buffered fallback.
- `async`, `pipeline` and `direct` are experimental and opt-in.
- `direct` also requires known support, a power-of-two alignment and, when the file size is supplied, an alignment-compatible size.
- A profile record is usable only with at least 3 runs, checksum verification, included final flush, at least 64 MiB per run and positive throughput.
- Automatic promotion also requires a validated same-device buffered baseline and at least a 5% measured gain. Ties break by the fixed preference order.
- A stale profile (version, fingerprint or hardware-field mismatch) is rejected wholesale and reported as `stale`.
- An explicit override is honored as the user's choice. If the capability gate rejects it, the result is an error unless `--allow-fallback` is given, in which case buffered is used with `is_fallback=true`.
- Unknown strategy names are rejected with exit code 3 and a diagnostic.

The profile fingerprint covers volume, filesystem, device, required alignment, direct-I/O state, remote flag and rotational hint; capacity changes do not invalidate a profile.

## Verification

- Windows MSVC Release: CTest 23/23 (including `adaptive_unit` and `adaptive_cli`); benchmark harness 11/11.
- Linux GCC Release in WSL Ubuntu: CTest 26/26.
- ASan + UBSan: 26/26. TSan: 26/26.
- Detection samples, read-only:
  - Windows C: NTFS, `disk0`, fixed, `rotational_known=false`, alignment 4096, direct supported.
  - Recovered E: exFAT, `disk1`, removable, alignment 512, direct supported; only metadata was read.
  - WSL `/tmp`: ext4, `8:48`, `sdd`, rotational, logical sector 512, alignment 512, direct supported.
- Unit tests cover unknown devices, invalid overrides, unsupported modes with and without fallback, misaligned sizes, stale/foreign/forged profiles, evidence gates, determinism, bounded store parsing and fingerprint invalidation.
- CLI tests cover JSON capability output, buffered default, disabled lookup, invalid override exit code, persistence, replacement of a record, stale and oversized stores.

## Decisions

- No strategy is auto-promoted: no benchmark-validated profile exists yet, so automatic selection is buffered everywhere.
- Selection is advisory in this phase. No copy path silently changes strategy; the GUI/integration phase must pass the chosen mode explicitly. V1 remains the default engine.
- Detection performs no timed I/O and no write probes. `profile record` is explicit and records caller-supplied evidence; it does not measure anything itself.
- The Phase 2C USB screen is one run per tool, not repeated median evidence; documentation was corrected accordingly.

## Limits

- Windows USB seek-penalty and Linux sysfs fields are unavailable on some devices; those fields remain unknown and are treated conservatively.
- WSL results are not physical Linux hardware validation.
- No physical USB/HDD profile has been recorded; promoting direct, async or pipeline remains Phase 7 work.
