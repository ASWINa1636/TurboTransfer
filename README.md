
<p align="center">
  <img src="assets/branding/logo-lockup-dark.png" alt="TurboTransfer" width="420">
</p>

<h3 align="center">
  Lightweight. Reliable. Hardware-aware file transfers.
</h3>

<p align="center">
  An open-source, native C++20 file-transfer engine with a lightweight Python desktop interface for Windows and Linux.
</p>

<p align="center">
  <a href="https://github.com/ASWINa1636/TurboTransfer/actions/workflows/ci.yml">
    <img src="https://github.com/ASWINa1636/TurboTransfer/actions/workflows/ci.yml/badge.svg" alt="CI Status">
  </a>
  <a href="https://github.com/ASWINa1636/TurboTransfer/releases">
    <img src="https://img.shields.io/badge/release-v1.0.0--rc.2-orange" alt="Release">
  </a>
  <a href="LICENSE">
    <img src="https://img.shields.io/badge/License-Apache_2.0-blue.svg" alt="License">
  </a>
  <img src="https://img.shields.io/badge/C++-20-00599C?logo=cplusplus&logoColor=white" alt="C++20">
  <img src="https://img.shields.io/badge/Python-Tkinter-3776AB?logo=python&logoColor=white" alt="Python">
  <img src="https://img.shields.io/badge/Platform-Windows%20%7C%20Linux-blue" alt="Platforms">
  <img src="https://img.shields.io/badge/Runtime-Offline-success" alt="Offline">
</p>

<p align="center">
  <a href="https://github.com/ASWINa1636/TurboTransfer/releases/tag/v1.0.0-rc.2"><strong>Download</strong></a>
  ·
  <a href="docs/INSTALL.md">Installation</a>
  ·
  <a href="docs/BENCHMARKS.md">Benchmarks</a>
  ·
  <a href="docs/ARCHITECTURE.md">Architecture</a>
  ·
  <a href="https://github.com/ASWINa1636/TurboTransfer/issues">Report a Bug</a>
</p>

---

## Overview

TurboTransfer is a lightweight, offline file-transfer application designed
for reliable and memory-efficient transfers across different storage
devices.

It combines a native **C++20 transfer engine** with a **Python Tkinter/ttk
desktop interface**. Python controls transfer planning, configuration,
progress reporting, and lifecycle management, while file payload bytes
remain strictly in native C++ memory.

Rather than assuming that a single transfer strategy is optimal for
every device, TurboTransfer uses hardware-aware configuration and
conservative defaults to balance performance, memory consumption,
and reliability.

The native engine maintains bounded memory usage, writes sequentially,
validates resumable checkpoints, explicitly flushes and closes files,
and never silently replaces an existing destination.

> [!NOTE]
> TurboTransfer is currently available as **v1.0.0-rc.2**, a public
> release candidate. Automated CI and local acceptance testing have
> passed. Additional clean-machine, bare-metal Linux, and external
> storage-device validation remain open.

## Key features

| Feature | Description |
|---|---|
| Native C++20 engine | File payloads remain in native memory without passing through Python. |
| Bounded memory | Approximately 6–13 MiB peak native process RSS in recorded transfers up to 10 GiB. |
| Smart Device Configuration | Hardware-aware transfer planning based on source and destination metadata. |
| Pause and Resume | Validated persistent checkpoints for single-file transfers and controlled folder-transfer lifecycle. |
| File verification | Exact post-copy byte comparison before reporting verified completion. |
| Adaptive transfer strategies | Buffered, preallocated, kernel-assisted, asynchronous, pipeline, and direct I/O. |
| Safe destination handling | Destination-local staging and no silent replacement of existing files. |
| Cross-platform GUI | Lightweight Windows and Linux desktop interface with Dark and Light themes. |
| Transfer history | Bounded local SQLite transfer history. |
| Offline operation | No cloud services or account required. |
| Device inspection | Read-only storage capability and metadata inspection. |

## Application views

| Dark theme & Smart Config | Active transfer & Pause/Resume | Light theme & completion |
|---|---|---|
| ![Dark theme](docs/history/phase-6c-dark.png) | ![Paused with Resume](docs/history/phase-6c-paused.png) | ![Light theme](docs/history/phase-6c-light.png) |

## Download

Download the latest release candidate from the
[GitHub Releases page](https://github.com/ASWINa1636/TurboTransfer/releases/tag/v1.0.0-rc.2).

| Platform | Download | Architecture |
|---|---|---|
| Windows | [TurboTransfer-1.0.0-rc.2-win-x64.exe](https://github.com/ASWINa1636/TurboTransfer/releases/download/v1.0.0-rc.2/TurboTransfer-1.0.0-rc.2-win-x64.exe) | x64 |
| Linux | [turbotransfer-1.0.0-rc.2-linux-x86_64.tar.gz](https://github.com/ASWINa1636/TurboTransfer/releases/download/v1.0.0-rc.2/turbotransfer-1.0.0-rc.2-linux-x86_64.tar.gz) | x86_64 |
| Checksums | [SHA256SUMS.txt](https://github.com/ASWINa1636/TurboTransfer/releases/download/v1.0.0-rc.2/SHA256SUMS.txt) | All platforms |

### Windows

1. Download the Windows executable.
2. Verify its SHA-256 checksum.
3. Run the executable directly.
4. Select a source file or folder and a destination.
5. Review Smart Device Configuration and start the transfer.

Verify the downloaded executable using PowerShell:

```powershell
Get-FileHash .\TurboTransfer-1.0.0-rc.2-win-x64.exe -Algorithm SHA256
```

Compare the result against the Windows entry in `SHA256SUMS.txt`.

### Linux

The Linux release requires CPython 3.12, Tkinter, and the standard
C++ runtime.

Extract the release archive:

```bash
tar -xzf turbotransfer-1.0.0-rc.2-linux-x86_64.tar.gz

cd turbotransfer-1.0.0-rc.2-linux-x86_64

./install.sh --prefix "$HOME/.local"
```

Verify the downloaded archive before installation:

```bash
sha256sum turbotransfer-1.0.0-rc.2-linux-x86_64.tar.gz
```

Compare the result against the Linux entry in `SHA256SUMS.txt`.

For complete installation instructions, dependencies, and
troubleshooting, see the [Installation Guide](docs/INSTALL.md).

## Build from source

### Prerequisites

- C++20-compatible compiler
- CMake
- Python development environment
- Tkinter/ttk
- Platform-specific build dependencies

See [docs/INSTALL.md](docs/INSTALL.md) for the supported toolchain,
Python versions, and dependency installation instructions.

### Clone the repository

```bash
git clone https://github.com/ASWINa1636/TurboTransfer.git

cd TurboTransfer
```

Use a Git version that supports the repository's SHA-256 object format.

### Configure, build, and test

Replace `<python>` with the appropriate Python executable path.

```sh
cmake -S . -B build/release -DCMAKE_BUILD_TYPE=Release -DTURBO_BUILD_PYTHON=ON -DPython_EXECUTABLE=<python>

cmake --build build/release --config Release --parallel 4

ctest --test-dir build/release -C Release --output-on-failure
```

### Launch the desktop application

Set `TURBO_PYTHON_DIR` to the directory containing the compiled
Python extension when running the GUI directly from source.

Then launch:

```sh
python -m ui
```

Run a headless controller self-check:

```sh
python -m ui --self-check
```

## Usage

### Desktop application

1. Select a source file or directory.
2. Choose the destination directory.
3. Optionally specify a custom output name.
4. Review the automatically selected transfer configuration.
5. Enable file verification or pause/resume support as needed.
6. Start the transfer.
7. Monitor transfer progress, throughput, and estimated completion time.

### Smart Device Configuration

TurboTransfer inspects source and destination metadata to classify
storage devices into the following categories:

| Device type | Classification |
|---|---|
| NVMe SSD | `nvme_ssd` |
| SATA SSD | `sata_ssd` |
| Internal HDD | `internal_hdd` |
| USB flash drive | `usb_flash` |
| External USB SSD | `usb_ssd` |
| External HDD | `external_hdd` |
| Network storage | `network` |
| Unclassified storage | `unknown` |

Automatic configuration uses conservative buffered defaults:

| Storage category | Default chunk size |
|---|---:|
| USB, network, or unknown | 1024 KiB |
| SSD or HDD | 4096 KiB |

Ambiguous USB devices without reliable rotational metadata remain
classified as `unknown` rather than being assumed to be flash drives.

- **Automatic:** Selects conservative settings based on detected metadata.
- **Manual:** Preserves user-defined overrides across path edits.
- **Reset to Automatic:** Restores automatically selected defaults.

Transfer settings are locked while a transfer is active or paused.

### Pause, Resume, and Cancel

- **Pause:** Persists a validated checkpoint for single-file transfers.
  Folder transfers hold the active worker in place.
- **Resume:** Continues using the original effective transfer configuration.
- **Cancel:** Discards owned partial staging data and its checkpoint cleanly.

Persistent single-file checkpoints and in-process folder pauses have
different lifecycle semantics. See the architecture documentation
for the complete reliability contract.

### File integrity verification

The optional **Verify file contents** setting performs an exact
post-copy byte comparison before reporting verified completion.

Verification introduces additional read I/O and can reduce
end-to-end throughput, particularly on slower storage devices.

### History, Devices, and Settings

- Bounded local SQLite transfer history.
- Read-only device inspection.
- Dark and Light desktop themes.
- Application configuration and About details.

## Command-line interface

TurboTransfer includes native command-line utilities for device
inspection, transfer planning, and file or directory copying.

### Inspect a storage device

Windows examples:

```powershell
turboadapt detect E:\
```

### Generate a transfer plan

```powershell
turboadapt plan C:\data E:\backup
```

### Copy a file with verification and resume support

```powershell
turbobatch C:\data\large.bin E:\backup\large.bin --verify --resume
```

### Select an explicit transfer strategy

```powershell
turbobatch C:\data\large.bin E:\backup\large.bin --strategy direct --chunk-kib 1024 --allow-fallback
```

### Linux examples

```bash
turboadapt detect /mnt/backup

turboadapt plan /home/user/data /mnt/backup

turbobatch /home/user/data/large.bin /mnt/backup/large.bin --verify --resume
```

Ensure the native executables are available on your `PATH`, or invoke
them using their built executable paths.

## Transfer strategies

TurboTransfer provides multiple native transfer strategies with
explicit support levels.

| Strategy | Support level | Behavior |
|---|---|---|
| `buffered` | Supported — Default | Bounded reusable chunk buffer, destination-local staging, checked flush/close, and no-replace publication. |
| `preallocate` | Supported — Opt-in | `FileAllocationInfo` on Windows or `fallocate(KEEP_SIZE)` on supported POSIX systems, followed by buffered writes. |
| `kernel` | Supported — Opt-in | `NtCopyFileChunk` on Windows or `sendfile` on POSIX, with safe buffered fallback when permitted. |
| `async` | Experimental — Opt-in | Depth-one ordered asynchronous writes drained before EOF and flush. |
| `pipeline` | Experimental — Opt-in | Bounded two-slot reader/writer double buffering. |
| `direct` | Experimental — Opt-in | `FILE_FLAG_NO_BUFFERING` or `O_DIRECT`, with sector-alignment validation and buffered fallback when permitted. |

Buffered transfers remain the default because experimental
strategies do not consistently outperform buffered I/O across
different storage devices.

Experimental strategies remain opt-in until target-device evidence
justifies promotion.

## Architecture

TurboTransfer separates desktop presentation, transfer orchestration,
hardware-aware planning, and native storage operations.

```mermaid
flowchart LR
    UI["Tkinter Desktop UI (ui/)"]
    CTRL["TransferController (ui/controller.py)"]
    ENG["Unified Engine (backend/engine.cpp)"]
    ADAPT["Smart Planner (capability, profile, selector, smart)"]
    REL["Reliability Core (backend/reliable.cpp)"]
    BATCH["Sequential Batch (backend/batch.cpp)"]
    OS["Win32 / POSIX Storage"]

    UI -->|Main-thread commands| CTRL
    CTRL -->|pybind11 GIL-released| ENG
    ENG -->|Read-only metadata| ADAPT
    ENG --> REL
    ENG --> BATCH
    BATCH --> REL
    REL -->|Staging, locking, flush, publish, verify| OS
```

### Architecture components

| Component | Responsibility |
|---|---|
| Desktop UI | Transfer configuration, progress visualization, lifecycle controls, and history. |
| TransferController | Coordinates GUI state, native operations, and transfer lifecycle. |
| Python bindings | Exposes the native engine through pybind11. |
| Unified Engine | Coordinates transfer planning and execution. |
| Smart Planner | Inspects storage capabilities and selects effective transfer settings. |
| Reliability Core | Manages staging, checkpoints, verification, and safe publication. |
| Sequential Batch | Handles file and directory transfer workloads. |
| Platform storage layer | Performs native Windows and POSIX storage operations. |

The Python layer does not handle file payload bytes. Native transfer
operations remain in C++ memory.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the complete
architecture and reliability contract.

## Performance and benchmarks

TurboTransfer prioritizes bounded memory, correctness, and
predictable transfer behavior alongside throughput.

Benchmark results distinguish:

- Warm-cache local NVMe and ext4 measurements.
- Physical external USB measurements.
- Native CLI process measurements.
- Whole-GUI process measurements.
- Ordinary, verified, and resumable transfers.

### Sustained local NVMe transfers

The sustained local benchmark campaign completed **63/63
SHA-256-verified transfers**.

| Strategy | Workload | Throughput | Peak native RSS |
|---|---:|---:|---:|
| Buffered 1 MiB | 256 MiB | 821.35 MiB/s | 6.09–6.10 MiB |
| Buffered 1 MiB | 10 GiB | 136.06 MiB/s | 6.09–6.10 MiB |
| Buffered 4 MiB | 10 GiB | 139.88 MiB/s | 9.09 MiB |
| Verified 4 MiB | 10 GiB | 128.05 MiB/s | 13.05–13.11 MiB |

The recorded native memory footprint remained approximately constant
as transfer size increased.

These RSS measurements describe the native benchmark process,
not the entire Python desktop application's memory consumption.

### Local 10 GiB comparison

| Transfer method | Throughput |
|---|---:|
| TurboTransfer V1 | 107.22 MiB/s |
| TurboTransfer Buffered 1 MiB | 136.06 MiB/s |
| TurboTransfer Buffered 4 MiB | 139.88 MiB/s |
| TurboTransfer Verified 4 MiB | 128.05 MiB/s |
| Robocopy | 128.77 MiB/s |
| Robocopy /J | 146.21 MiB/s |

Robocopy `/J` achieved the highest throughput in this recorded
comparison. TurboTransfer's results demonstrate competitive local
performance rather than universal superiority.

Verified transfers include additional integrity-checking work and
are not directly equivalent to ordinary copy-only operations.

### Local 64 MiB comparison

| Transfer method | Throughput |
|---|---:|
| TurboTransfer V1 | 764.66 MiB/s |
| TurboTransfer Buffered | 819.00 MiB/s |
| TurboTransfer Verified | 601.36 MiB/s |
| GUI Verified | 204.05 MiB/s |
| GUI Resume | 103.47 MiB/s |

### Physical exFAT USB transfers

Physical USB measurements used three rotating 256 MiB workloads.

| Strategy | Throughput | Peak native RSS |
|---|---:|---:|
| Buffered 1 MiB | 16.872 MiB/s | 6.094 MiB |
| Buffered 4 MiB | 17.253 MiB/s | 9.098 MiB |
| Direct 1 MiB | 17.363 MiB/s | 6.105 MiB |
| TurboTransfer V1 | 17.262 MiB/s | 8.875 MiB |

Direct I/O recorded approximately `0.125 s` CPU time in this
measurement.

The write-saturated exFAT device showed less than 5% throughput
variation across the measured strategies. Buffered I/O therefore
remains the conservative default.

> [!IMPORTANT]
> Benchmark results are specific to the measured hardware,
> filesystem, workload, operating system, and cache conditions.
> TurboTransfer does not claim to outperform every operating-system
> copy utility or storage device.

### Reproduce benchmarks

Run the following benchmark scripts using disposable internal
fixtures:

```sh
python benchmarks/local_final.py --mib 64 --repeats 3

python benchmarks/sustained_local.py --execute

python benchmarks/gui_observation.py

python benchmarks/trees.py --execute
```

Generated benchmark reports include:

- `build/phase7-sustained/report.json`
- `build/swarm-val-local-after/report.json`
- `build/usb-confirm-set1/report.json`

These are local benchmark output paths, not downloadable release
assets.

Review the benchmark configuration and available storage capacity
before running sustained tests.

See [docs/BENCHMARKS.md](docs/BENCHMARKS.md) for benchmark methodology,
recorded results, and interpretation.

## Reliability and safety

TurboTransfer's reliability model includes:

- Destination-local staging before final publication.
- Explicitly checked file flush and close operations.
- No silent replacement of existing destination files.
- Validated single-file resume checkpoints.
- Cancellation cleanup for owned staging data.
- Bounded native transfer buffers.
- Optional exact file-content verification.
- Conservative fallback behavior.
- Preservation of unclaimed legacy staging files.

### Safety limitations

TurboTransfer preserves file bytes and directory structure only.

The current release does not preserve:

- File timestamps.
- Access control lists (ACLs).
- File ownership.
- Alternate data streams (ADS).

Durability means checked flush, checked close, and no-replace
publication. It does not constitute a guarantee against power loss,
hardware failure, or filesystem corruption.

TurboTransfer is a file-transfer utility, not a replacement for
a complete backup or disaster-recovery system.

## Testing and quality assurance

The project uses automated native tests, Python tests, GUI
verification, sanitizer builds, and packaged application smoke tests.

### Recorded RC2 verification

| Test category | Result |
|---|---|
| Windows Release CTest | 31/31 passed |
| Windows Debug native CTest | 27/27 passed |
| Linux native CTest | 31/31 passed |
| AddressSanitizer + UndefinedBehaviorSanitizer | 31/31 passed |
| ThreadSanitizer | 31/31 passed |
| Phase 9B / RC2 Python QA | 33 passed, 1 expected skip |
| Native API contract | 7/7 passed |
| Packaged Windows desktop checks | 5/5 passed |
| Windows package smoke test | Passed |
| Linux package smoke test | Passed |
| OpenSpec strict validation | 4/4 specifications passed |

These results summarize the recorded focused verification runs.
They are not a single combined test execution.

### Continuous integration

GitHub Actions provides automated verification for:

- Windows native and Python builds.
- Linux native and Python builds.
- Native and GUI regression tests.
- AddressSanitizer and UndefinedBehaviorSanitizer.
- ThreadSanitizer.
- Release artifact packaging.
- Packaged application smoke checks.
- Binary privacy scanning.
- SHA-256 checksum verification.

View the [GitHub Actions workflows](https://github.com/ASWINa1636/TurboTransfer/actions)
for current build and test results.

## Supported platforms

| Platform | Status |
|---|---|
| Windows 11 x64 | Development-host and CI validation completed. |
| Windows 10 x64 | Target platform; independent clean-machine validation remains open. |
| Linux x86_64 | Validated under Ubuntu 24.04 WSLg and Linux CI. |
| Bare-metal Linux | External desktop and storage validation remains open. |
| macOS | Not currently supported. |
| ARM64 | Not currently supported by the published release artifacts. |

The Windows executable and Linux archive are distributed separately.

See [docs/INSTALL.md](docs/INSTALL.md) for runtime requirements
and platform-specific instructions.

## Project structure

```text
TurboTransfer/
├── .github/
│   └── workflows/       # Continuous integration
├── assets/
│   └── branding/        # Application branding
├── backend/             # Native C++20 transfer engine
├── benchmarks/          # Benchmark and measurement harnesses
├── docs/                # Architecture, QA and project documentation
│   └── history/         # Development phase history
├── openspec/            # Specifications and archived changes
├── packaging/           # Release packaging and smoke checks
├── tests/               # Native, Python and GUI tests
├── tools/               # Development and branding utilities
├── ui/                  # Python Tkinter desktop application
├── CMakeLists.txt       # Native build configuration
├── CHANGELOG.md         # Version history
├── LICENSE              # Apache License 2.0
├── PLAN.md              # Project development plan
├── PROJECT_STATUS.md    # Current project status
└── README.md
```

## Branding

TurboTransfer uses original flat vector branding assets under
`assets/branding/`.

Branding assets are generated using:

```text
tools/generate_branding.py
```

Pillow is a build-time branding dependency and is not required
at runtime.

## Roadmap

### Completed

- [x] Native C++20 file-transfer engine.
- [x] Python desktop interface.
- [x] Bounded-memory transfer strategies.
- [x] File and directory transfers.
- [x] Pause, resume, and cancellation.
- [x] Exact file-content verification.
- [x] Hardware-aware transfer planning.
- [x] Transfer history and device inspection.
- [x] Windows and Linux release packaging.
- [x] Automated CI and sanitizer verification.
- [x] OpenSpec specification validation.
- [x] Public RC2 pre-release.

### Upcoming validation

- [ ] Independent clean-machine Windows testing.
- [ ] Bare-metal Linux desktop and storage testing.
- [ ] Expanded physical USB, HDD, and SSD benchmark coverage.
- [ ] Interrupted multi-gigabyte external-device transfer testing.
- [ ] External user feedback and confirmed defect resolution.
- [ ] Stable v1.0.0 release.

See [docs/ROADMAP.md](docs/ROADMAP.md) for the detailed roadmap.

## Documentation

| Document | Description |
|---|---|
| [Installation Guide](docs/INSTALL.md) | Prebuilt installation, dependencies, and source builds. |
| [Architecture](docs/ARCHITECTURE.md) | Native engine, controller, planning, and reliability contracts. |
| [Benchmarks](docs/BENCHMARKS.md) | Performance methodology and recorded results. |
| [Release Notes](docs/RELEASE_NOTES_v1.0.0-rc.2.md) | RC2 features, verification, and limitations. |
| [Release Checklist](docs/RELEASE_CHECKLIST.md) | Acceptance requirements and remaining coverage gaps. |
| [Roadmap](docs/ROADMAP.md) | Future development and validation milestones. |
| [Packaging Guide](packaging/README.md) | Windows and Linux release packaging. |
| [Project Status](PROJECT_STATUS.md) | Current implementation and verification state. |
| [Master Plan](PLAN.md) | Development plan and project scope. |
| [Changelog](CHANGELOG.md) | Version and implementation history. |
| [Phase Histories](docs/history/) | Detailed development phase records. |
| [OpenSpec](openspec/) | Project specifications and archived changes. |

## Contributing

Contributions, bug reports, benchmark results, and constructive
feedback are welcome.

Useful areas for contribution include:

- External storage-device testing.
- Cross-platform compatibility testing.
- Transfer reliability and edge-case testing.
- Performance measurements.
- Documentation improvements.
- Confirmed bug fixes.

Before submitting changes:

1. Review the architecture and relevant OpenSpec specifications.
2. Create a focused branch for the proposed change.
3. Preserve existing reliability and safety guarantees.
4. Add regression tests where applicable.
5. Run relevant native and Python tests.
6. Include evidence for performance-related claims.
7. Submit a pull request describing the changes and verification.

## Reporting issues

Report problems through
[GitHub Issues](https://github.com/ASWINa1636/TurboTransfer/issues).

When reporting a transfer-related issue, include:

- TurboTransfer version.
- Operating system and architecture.
- Source and destination storage types.
- Filesystem type.
- Approximate file size or directory workload.
- Selected transfer strategy and chunk size.
- Whether verification or resume support was enabled.
- Expected and actual behavior.
- Relevant sanitized logs or screenshots.

Do not include private file contents, credentials, personal paths,
or sensitive storage identifiers.

## License

TurboTransfer is licensed under the
[Apache License, Version 2.0](LICENSE).

See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for optional
Python, GUI, benchmark, and packaging component notices.

---

<p align="center">
  <strong>TurboTransfer</strong>
  <br>
  Built for reliable, memory-efficient, and hardware-aware file transfers.
</p>

<p align="center">
  <a href="https://github.com/ASWINa1636/TurboTransfer/releases">Download</a>
  ·
  <a href="https://github.com/ASWINa1636/TurboTransfer/issues">Issues</a>
  ·
  <a href="https://github.com/ASWINa1636/TurboTransfer/actions">CI</a>
  ·
  <a href="https://github.com/ASWINa1636">Developer</a>
</p>
