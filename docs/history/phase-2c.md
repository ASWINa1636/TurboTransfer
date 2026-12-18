# Phase 2C · Native storage experiments

## Strategies

V1 unchanged. Separate `turboprobe` offers buffered, preallocated and kernel-assisted strategies at 1 or 4 MiB. Windows preallocation uses `FileAllocationInfo`, Linux uses `fallocate(FALLOC_FL_KEEP_SIZE)`. Kernel copy uses runtime `NtCopyFileChunk` on Windows and `sendfile` on Linux. Unsupported capability falls back, including after partial progress, with offsets resumed from confirmed bytes. Reports show actual path and native/buffered byte counts. Fatal I/O/disk-full errors abort. All paths retain staging, flush, checked close, no-replace publication and external fence.

Timer includes process startup, allocation, copy, flush, close, publication. Fixture creation and SHA-256 are outside. Large same-volume runs require exact `--local-volume-id`.

## Laptop reports

- `build/hardware-5l5c80w1/report.json`: Windows NTFS, 256 MiB, five repetitions, 45/45 verified.
- `build/hardware-o5wl8pay/report.json`: Windows mount to WSL ext4, 256 MiB, three repetitions, 24/24 verified.
- `build/hardware-jwbuxj_a/report.json`: Windows NTFS, 1 GiB, three repetitions, 18/18 verified.

256 MiB medians, Windows/Linux MiB/s: 1 MiB buffered 986.50/178.33, preallocate 1136.28/186.21, kernel 1110.49/113.00; 4 MiB buffered 1184.04/174.27, preallocate 1221.94/186.08, kernel 1101.32/115.51. On Windows 1 GiB: buffered 1012.74, preallocated 1404.95, kernel 667.39. V1 1269.65, Robocopy 1437.68, /J 1456.29. See reports for CPU, flush, spread and per-trial detail.

Preallocation on NTFS merits an exFAT trial but does not predict USB performance. Kernel copy reduced CPU but regressed throughput on both tested paths.

## Verification and next action

Windows CTest 20/20, harness 11/11. Linux CTest 23/23, harness 11/11. Linux fault tests covered unsupported allocation, partial native copy and continuation, ENOSPC/EIO and cleanup, and procfs zero-size rejection. V1 hashes remain in `phase-1.md`.

## USB screening result (2026-12-09)

The approved one-run 1 GiB screen completed on the recovered exFAT USB: report `build/hardware-bity_3ed/report.json`, started 2026-12-09T13:42:01Z. All five trials succeeded with matching source/destination SHA-256, so 5/5 integrity checks passed and exactly 5 GiB was written. The volume remained the inspected GUID `\\?\Volume{<redacted-usb-guid>}\` with 126686068736 bytes free; the benchmark removed its owned files and E: now contains only System Volume Information.

| 1 GiB forward, one run | MiB/s | Actual path |
|---|---:|---|
| V1 | 23.508 | V1 buffered |
| 1 MiB buffered probe | 23.219 | buffered |
| 1 MiB preallocated probe | 22.273 | preallocate |
| Robocopy | 22.230 | buffered |
| Robocopy /J | 22.603 | unbuffered |

Preallocation was real (`preallocated=true`, `fallback_code=0`, 3.93 ms allocation), but it did not improve USB throughput: it trailed the buffered probe by about 4% and V1 by about 5% in this single run. The destination is write-bound, so the result is consistent with the earlier ~24 MiB/s ceiling. Because there is no material benefit, preallocation is not promoted and the larger 30 GiB confirmation is not justified. This is a one-run exFAT screen, not a claim about other devices or filesystems.

Windows report `hardware-o7ascyfk` covers the older chunk comparison only. The three Phase 2C laptop JSON reports contain 87 matching hash pairs. Preserve all historical hardware-* folders before any build cleanup.
