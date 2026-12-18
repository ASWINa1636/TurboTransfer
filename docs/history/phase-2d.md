# Phase 2D · Asynchronous, double-buffered and direct I/O prototypes

## Implementation

`turboprobe` now adds three opt-in strategies to the frozen V1 reference:

- `async`: one ordered overlapped write on Windows or POSIX `aio_write` on Linux, depth one. Each write is submitted and drained before the next chunk, EOF, flush or publication. Telemetry records completion wait, completion count and peak outstanding bytes.
- `pipeline`: exactly two fixed slots with one reader thread and one sequential writer thread. The writer visits slots in read order, so destination writes stay sequential and memory stays bounded at two chunks. Telemetry records writer starvation and reader backpressure.
- `direct`: Win32 `FILE_FLAG_NO_BUFFERING` or POSIX `O_DIRECT`, with queried alignment, an aligned reusable buffer, aligned request lengths/offsets and an aligned EOF probe. Unsupported or non-aligned files fall back to buffered before payload; mid-copy errors abort and remove staging.

Every path retains destination-local staging, final flush, checked close, no-replace publication and the external publication fence. Direct mode reports actual direct bytes and alignment; async reports whether the native path was used. `tests/storage_probe.cmake` exercises 64/1024/4096 KiB pipeline chunks, async accounting, direct success/fallback and collision rejection. `tests/storage_faults.cmake` injects unsupported async, async failure, an interrupt after submission, kernel partial progress, ENOSPC/EIO and pipeline writer failure.

## Verification

- Windows MSVC Release: CTest 20/20; benchmark harness 11/11.
- Linux GCC Release (WSL Ubuntu): CTest 23/23; benchmark harness 11/11.
- ThreadSanitizer: 23/23. WSL required `setarch x86_64 -R` to avoid its ASLR mapping conflict.
- AddressSanitizer + UndefinedBehaviorSanitizer: 23/23. The `LD_PRELOAD` fault shim required `verify_asan_link_order=0`.
- Native direct I/O was exercised, not only fallback: NTFS reported 4096-byte alignment and ext4 reported 512-byte alignment, both with exact SHA-256 matches. A non-aligned fixture safely used the buffered fallback.
- V1 reference hashes still match `phase-1.md`.

## Local screening (not promotion evidence)

Report `build/hardware-9y_ds_pa/report.json`: Windows NTFS, same C: volume, 256 MiB, three repetitions, timed 1 MiB strategies, rotating tool order. All integrity checks passed.

| Tool | Median MiB/s | Range |
|---|---:|---|
| V1 | 681.17 | 402.95–1159.49 |
| Robocopy | 1141.40 | 941.63–1157.98 |
| Robocopy /J | 1302.77 | 1058.77–1363.37 |
| buffered probe | 939.61 | 915.34–955.62 |
| preallocate probe | 1142.38 | 1050.71–1269.27 |
| kernel probe | 1068.43 | 995.82–1098.68 |
| async probe | 1106.07 | 1105.51–1131.97 |
| pipeline probe | 1206.68 | 927.41–1250.13 |
| direct probe | 1407.89 | 1202.36–1496.54 |

Direct I/O reported full direct bytes at 4096-byte alignment. Its final flush was 0.5–0.9 ms versus 68–129 ms for buffered paths because writes bypass the cache; the timed total still includes reads, writes, flush, close and publication. Pipeline was variable and async showed no material gain over preallocation at depth one.

These are same-volume, warm-cache laptop measurements with one payload size. They justify keeping the modes opt-in and testing them on physical USB/HDD targets in Phase 7; they do not justify a default change or a USB speed claim.

## Decision

Phase 2D local prototypes are complete. Do not promote async, pipeline or direct I/O without repeatable target-device evidence and the promotion gates. Direct I/O currently requires the whole file length to be alignment-compatible; other files use the safe buffered fallback. Physical-device validation remains Phase 7 work.
