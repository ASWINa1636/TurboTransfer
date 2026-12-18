# TurboTransfer v1.0.0-rc.2

Release candidate for Windows x64 and Linux x86_64. Local acceptance is complete; clean-machine, bare-metal Linux, and external device validation remain open.

## Features and fixes

- C++20 native data path with hardware-aware buffered defaults and optional preallocation, kernel-assisted, async, pipeline and aligned direct I/O strategies.
- Exact content verification, validated pause/resume checkpoints, cancellation cleanup, bounded memory and no-overwrite publication.
- Native API version 2 checks, cancellable planning and clear stale extension diagnostics.
- Windows staging visibility and reserved-name validation, improved focus scrolling, application icon, configuration layout and progress telemetry during storage stalls.

## Installation

Verify the downloaded artifact against `SHA256SUMS.txt`. Run the Windows executable directly. The Linux archive requires CPython 3.12, Tkinter and the standard C++ runtime. Extract it and run `install.sh --prefix "$HOME/.local"` from the extracted directory. See [Installation and usage](INSTALL.md).

## Verification and performance

Windows native Release 31/31 and Debug 27/27, Linux native 31/31, ASan/UBSan 31/31, TSan 31/31, API contract 7/7, and packaged Windows desktop 5/5 passed across the recorded focused runs. Both packages passed isolated native API smoke checks. The controlled packaged write stall confirmed storage-waiting status, retained graph samples, recalculating ETA and responsive GUI controls. Four internal SSD transfers of a 2.03 GiB representative workload matched independent SHA-256; without resume or verification the copy took 1.623 s, with verification 2.804 s, with resume 6.855 s, and with both 7.607 s. These are single-run measurements on one host. See [Phase 9B measurements](history/phase-9b.md) and [known limitations](qa/KNOWN_LIMITATIONS.md).

## External validation

Clean-machine execution, Linux desktop on a native installation and the interrupted physical USB campaign remain unverified. The USB slowdown investigation identified destination write, cache or storage latency as possibilities; the actual cause remains unmeasured. The candidate is intended for prerelease distribution after the repository privacy decision is resolved.
