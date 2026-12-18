# Phase 3 · Native batch transfer and mixed-size trees

## Implementation

`turbobatch` is a separate executable; V1 `transfer.cpp` and `turbocopy` remain unchanged. `turbo::batch_copy` handles one regular file or a directory:

- A regular file copies to the exact new destination path.
- A directory copies its contents into a new destination root. Existing destinations are never merged.
- Traversal is deterministic (sorted names), iterative and sequential: one file at a time, so destination writes stay sequential and memory stays bounded by the V1 4 MiB working buffer.
- Symbolic links, Windows reparse points/junctions and special files are skipped and counted, never followed. A source link/reparse point is refused.
- Hard links are copied as independent regular files. Timestamps, permissions, ACLs and sparse layout are not preserved.
- The destination may not lie inside the source tree. Every per-file copy uses V1 staging, flush, checked close and no-replace publication.
- Per-file errors are recorded and the run continues; the process exits nonzero if any error occurred. Issue detail is capped at 100 entries with full counts retained.

`tests/batch.cmake` covers nested and empty directories, empty/small/64 KiB/1 MiB files, hashes, exact counts, existing-destination refusal, destination-inside-source refusal, missing source, single-file mode, source symlink refusal, symlink-entry skipping and hard-link copying.

## Verification

- Windows MSVC Release: CTest 21/21; benchmark harness 11/11.
- Linux GCC Release in WSL Ubuntu: CTest 24/24; benchmark harness 11/11.
- ASan + UBSan: 24/24. TSan: 24/24.
- A Windows directory junction was created manually; `turbobatch` skipped it as a reparse point, copied the real tree and exited 0.
- V1 reference hashes still match `phase-1.md`.

## Mixed-size tree benchmark

`benchmarks/trees.py` is preview-first. It creates a deterministic 200-file tree (40 empty, 80 × 4 KiB, 50 × 64 KiB, 30 × 1 MiB; 35,061,760 bytes) with nested and empty directories, then verifies file set, size and SHA-256 for every file plus a tree digest. Timing includes process run and an external per-file durability fence; the fence is also reported separately.

- Windows NTFS, same C: volume, three runs, report `build/trees-uwc8pzqt`: turbobatch median 249.11 files/s, 41.65 MiB/s; Robocopy 176.76 files/s, 29.55 MiB/s.
- Linux ext4 in WSL, same volume, three runs, report `build/trees-9pns2fcx`: turbobatch median 303.28 files/s, 50.70 MiB/s; `cp -a` 470.57 files/s, 78.67 MiB/s.

These are same-volume local results with different durability behavior: turbobatch flushes and publishes each file before continuing, while the controls do not fsync each file and rely on the external fence. The Windows screen shows a local files/s lead over Robocopy, but the Linux screen is slower than `cp -a`; therefore no cross-platform throughput claim or default promotion is made.

## Decision

Batch/folder transfer and mixed-size verification are complete for local validation. Optional compression is deferred because no workload evidence currently justifies changing ordinary copy semantics. Physical-tree validation remains Phase 7 work.
