# Phase 1 · Environment and native baseline

MSVC Release on Windows x64 and GCC Release on Ubuntu 24.04 under WSL. CMake 4.4.0-rc3 / MSVC 19.51.36248, and CMake 3.28.3 / GCC 13.3.0. Tests passed 9/9 Windows and 10/10 Linux.

Native `turbo::copy` and `turbocopy SOURCE NEW_DESTINATION`. Sequential regular-file copy with one reusable 4 MiB buffer. Stages beside destination, flushes, closes, and publishes without replacement. Win32 uses `FlushFileBuffers` and write-through move. Linux uses `fsync`, no-replace rename with hard-link fallback. Short writes, source size changes, I/O and publication errors are handled.

## Reference hashes

- `backend/transfer.cpp` SHA-256 `2BD9B0F6E3761DC02D8ED642C232C8D0E2F9A8768D03F4E5B7EC46BFDA8927CA`
- `build/Release/turbocopy.exe` SHA-256 `9E4EF916D0074944F03503E4849CCE72FAD15AA843A97BFAA1FF008737F39C2B`

Preserve both as the V1 reference.

## Baseline

Same-volume warm-source C: benchmark, three runs. 256 MiB median 1110.99 MiB/s. 2 GiB median 988.10 MiB/s. All six hashes matched. Not a physical USB estimate.

## Limits

Regular files only. Same-size concurrent source rewrites can escape the size check. Metadata, runtime digest, resume and crash cleanup are absent. Linux directory-entry durability across power loss is unverified. Buffered I/O only.
