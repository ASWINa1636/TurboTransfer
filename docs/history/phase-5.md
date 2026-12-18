# Phase 5 · Reliability and transfer lifecycle

## Implementation

`backend/reliable.*` is the reliability core used by `turbobatch` (single files and trees). V1 `transfer.cpp`/`turbocopy` are untouched and still match the Phase 1 hashes.

- Staging, flush, checked close and no-replace publication mirror V1: `CREATE_NEW` staging on Windows, `O_EXCL` on POSIX; final flush; checked close; `MoveFileExW(MOVEFILE_WRITE_THROUGH)` or `renameat2(RENAME_NOREPLACE)`/`link` on POSIX. A best-effort directory `fsync` follows publication on POSIX.
- `CopyControl` adds cancellation, progress phases (`copying`, `flushing`, `publishing`, `verifying`, `verified`), exact verification, resumable checkpoints and bounded retries (0–5, immediately retried; no unbounded loop).
- `BatchOptions` exposes the same verify/resume/retry controls; `turbobatch` gained `--verify`, `--resume` and `--retries N`. Batch cancellation keeps files already published and verified.
- `verify_equal` compares length and every byte in bounded 4 MiB passes. A mismatch or cancellation during verification removes the destination this call created; it can never remove pre-existing user data.

## Checkpoints

A checkpoint is a sibling file named `.turbotransfer-<fnv1a(destination)>.state`, written atomically (temp file, flush, replace) after the staging file is flushed. It is a strict line format:

```
turbo-checkpoint-version=1
source=<canonical UTF-8 path>
destination=<canonical UTF-8 path>
staging=.turbotransfer-<random>.part
source_size=... source_mtime=... source_file_id=... source_volume=...
destination_device=...
offset=<durable bytes>
prefix_hash=<FNV-1a 64 of the durable prefix>
chunk=4194304
```

- Reads are capped at 64 KiB; unknown, duplicate or missing fields and any other version are rejected.
- A checkpoint is used only when the canonical source and destination match, the source size/mtime/file identity/volume are unchanged, the staging file is regular and at least as long as the offset, both staging and destination are on the recorded device, and both the staging prefix and the current source prefix hash to the recorded value. Otherwise the state and its staging file are discarded and the copy restarts; the tool never appends blindly.
- The source and staging handles are both positioned at the confirmed offset before resuming. This was a real defect found in review/testing: only staging was seeked, so the prefix was copied twice. It is now covered by a resume test that verifies the final bytes.
- Checkpoints are saved every 64 MiB by default (configurable in the API), on explicit cancellation, and after the final flush. Only flushed bytes are recorded. On an I/O error the last durable checkpoint, if any, is preserved and the staging file is truncated back to it; without a durable checkpoint, staging is removed.
- A paused transfer is therefore a cancelled transfer with `resume=true`. Batch pauses between files; a partially copied file resumes from its checkpoint.

## Retries

Transient open/read/write/flush failures are retried immediately up to the caller's bound (maximum 5). Transients are `EAGAIN`/`EWOULDBLOCK`/`ENOMEM`/`EBUSY`/`EINTR` on POSIX and `ERROR_LOCK_VIOLATION`, `ERROR_NOT_ENOUGH_MEMORY`, `ERROR_NOT_ENOUGH_QUOTA`, `ERROR_RETRY` on Windows. Non-transient errors are never retried.

## Orphan recovery

`cleanup_orphans(folder, minimum_age_seconds)` only touches names starting with `.turbotransfer-`:

- removes `.part` files that no checkpoint references and that are older than the threshold;
- removes checkpoints whose staging file is gone, and corrupt checkpoints, once older than the threshold;
- removes stale checkpoint temp files.

It never deletes unrelated files, and a live checkpoint + staging pair is retained even when old.

## Bug found and fixed

The first resume implementation read from source offset 0 while appending at the durable offset. The copy stopped early with "Source grew during transfer"; when verification was enabled it surfaced as an uncaught exception and an `abort()` dialog under MSVC. Root cause: only the staging handle was repositioned. Fix: seek the source to the checkpoint offset as well, and additionally require the current source prefix to match the checkpoint hash before resuming. The test executable now reports unexpected exceptions on stderr instead of aborting, and Debug MSVC runs redirect CRT failures to stderr so automated runs cannot block on a dialog.

## Verification

- Windows MSVC Release: CTest 25/25 (includes `reliable_unit`, `batch_verify`, `adaptive_*`, V1/probe/batch suites); `reliable_unit` also passes in Debug; benchmark harness 11/11.
- Linux GCC Release in WSL Ubuntu: CTest 29/29; fault-injection suite `reliable_faults` included.
- ASan + UBSan: 29/29. TSan: 29/29.
- Fault coverage: disk full (`ENOSPC`), device error (`EIO`), single transient `EAGAIN` with and without retry budget, short writes, access denied (POSIX mode, `/tmp`), procfs destination, source growth, cancellation at chunk boundaries, collision race (two threads, exactly one publisher), corrupted checkpoint offset, corrupted staging prefix, changed source, foreign/stale profiles, orphan cleanup.
- V1 unchanged: `backend/transfer.cpp` `2BD9B0F6…8927CA`, `build/Release/turbocopy.exe` `9E4EF916…F39C2B`.

## Limits

- Prefix hashing is FNV-1a 64-bit, not cryptographic. It detects accidental corruption and most tampering, but is not a security boundary. Exact `--verify` remains the integrity gate.
- Source mutation with unchanged size, mtime, inode and volume between the durable checkpoint and resume could evade the identity checks; use `--verify` when the source is not trusted to be quiescent.
- Metadata (timestamps, ACLs, ownership, alternate data streams) is not preserved; only file bytes and directory structure are copied. This matches V1 behavior.
- Durability claims are limited to flush + checked close + write-through/no-replace publication. Power-loss survival was not tested and is not promised. POSIX directory fsync is best effort.
- Windows has no equivalent automated fault-injection suite; failure paths there are covered by unit tests and the shared implementation.
- No USB/HDD write benchmarking was performed in this phase.
