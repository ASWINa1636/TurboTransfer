<p align="center">
  <img src="assets/branding/logo-lockup-dark.png" alt="TurboTransfer" width="420">
</p>

# TurboTransfer (`v1.0.0-rc.2`)

TurboTransfer is a lightweight, offline Windows/Linux file-transfer application with a C++20 native data path and a Python Tkinter/ttk desktop interface. The Python layer controls planning, progress, and lifecycle only; file payload bytes stay strictly in native C++ memory.

The engine keeps memory bounded (`~6–13 MiB` native RSS even across `10 GiB` transfers), writes sequentially, flushes and closes explicitly, validates resumable checkpoints, verifies contents on request, and never silently replaces an existing destination. Experimental strategies remain opt-in until target-device evidence justifies promotion.

## Application views

| Dark theme & Smart Config | Active transfer & Pause/Resume | Light theme & completion |
|---|---|---|
| ![Dark theme](docs/history/phase-6c-dark.png) | ![Paused with Resume](docs/history/phase-6c-paused.png) | ![Light theme](docs/history/phase-6c-light.png) |

## Quick start and installation

See [docs/INSTALL.md](docs/INSTALL.md) for prebuilt release artifact installation (`TurboTransfer-1.0.0-rc.2-win-x64.exe` and `turbotransfer-1.0.0-rc.2-linux-x86_64.tar.gz`).

Build and test from source:

```sh
cmake -S . -B build/release -DCMAKE_BUILD_TYPE=Release -DTURBO_BUILD_PYTHON=ON -DPython_EXECUTABLE=<python>
cmake --build build/release --parallel 4
ctest --test-dir build/release --output-on-failure
python -m ui
```

`python -m ui --self-check` runs a headless controller check. Set `TURBO_PYTHON_DIR` to the built module directory when running the Python tests or GUI directly from source.

## CLI and GUI examples

```sh
# Read-only device detection & Smart Device Configuration plan
turboadapt detect E:\
turboadapt plan C:\data E:\backup

# Sequential file or directory copy with verification & explicit resume
turbobatch C:\data\large.bin E:\backup\large.bin --verify --resume

# Explicit opt-in strategy with reported fallback permission
turbobatch C:\data\large.bin E:\backup\large.bin --strategy direct --chunk-kib 1024 --allow-fallback
```

- **Transfer**: Choose a file or folder, destination folder, and optional output name. **Smart Device Configuration** inspects source/destination metadata (`nvme_ssd`, `sata_ssd`, `internal_hdd`, `usb_flash`, `usb_ssd`, `external_hdd`, `network`, `unknown`) and defaults to conservative **Automatic** buffered settings (`1024 KiB` on USB/network/unknown, `4096 KiB` on SSD/HDD). Ambiguous USB drives without rotational metadata stay `unknown` rather than assuming flash. **Manual** preserves overrides across path edits; **Reset to Automatic** restores defaults; settings lock while active or paused.
- **Pause / Resume / Cancel**: **Pause** persists a validated checkpoint for single files and holds the worker in place for folder trees. **Resume** reuses the original effective configuration. **Cancel** discards partial staging and its checkpoint cleanly.
- **Verify file contents**: Performs an exact post-copy byte comparison before reporting completion.
- **History / Devices / Settings**: Bounded local SQLite history, read-only device inspection, Dark/Light themes, and About details.

## Transfer strategies

| Strategy | Level | Behavior |
|---|---|---|
| `buffered` | Supported (Default) | Bounded reusable chunk buffer, destination-local staging, checked flush/close, no-replace publication |
| `preallocate` | Supported (Opt-in) | `FileAllocationInfo` (Win32) / `fallocate(KEEP_SIZE)` (POSIX) allocation hint + buffered write |
| `kernel` | Supported (Opt-in) | `NtCopyFileChunk` (Win32) / `sendfile` (POSIX) with safe buffered fallback when permitted |
| `async` | Experimental (Opt-in) | Depth-one ordered asynchronous writes drained before EOF/flush |
| `pipeline` | Experimental (Opt-in) | Bounded two-slot reader/writer double buffering |
| `direct` | Experimental (Opt-in) | `FILE_FLAG_NO_BUFFERING` / `O_DIRECT` with sector-alignment validation and buffered fallback when permitted |

## Architecture

```mermaid
flowchart LR
    UI["Tkinter Desktop UI (ui/)"] -->|Main-thread commands| CTRL["TransferController (ui/controller.py)"]
    CTRL -->|pybind11 GIL-released| ENG["Unified Engine (backend/engine.cpp)"]
    ENG -->|Read-only metadata| ADAPT["Smart Planner (capability, profile, selector, smart)"]
    ENG --> REL["Reliability Core (backend/reliable.cpp)"]
    ENG --> BATCH["Sequential Batch (backend/batch.cpp)"]
    BATCH --> REL
    REL --> OS["Win32 / POSIX Storage (staging, lock, flush, no-replace publish, verify)"]
```

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the full contract.

## Benchmark summary and reproduction

All metrics distinguish warm-cache local NVMe/ext4 screens from physical external USB runs and report CLI and whole-GUI processes separately:

- **Sustained local NVMe (`C:\`, `build/phase7-sustained/report.json`, 63/63 SHA-256 verified)**: `buffered-1m` held `6.09–6.10 MiB` peak RSS from `256 MiB` (`821.35 MiB/s`) to `10 GiB` (`136.06 MiB/s`); `buffered-4m` held `9.09 MiB` RSS (`139.88 MiB/s` at `10 GiB`, vs `v1` `107.22 MiB/s`, `robocopy` `128.77 MiB/s`, `robocopy-j` `146.21 MiB/s`); `verified-4m` held `13.05–13.11 MiB` RSS (`128.05 MiB/s` end-to-end verified at `10 GiB`).
- **Local 64 MiB comparison (`build/swarm-val-local-after/report.json`)**: `v1` `764.66 MiB/s`, `buffered` `819.00 MiB/s`, `verified` `601.36 MiB/s`, `gui-verified` `204.05 MiB/s`, `gui-resume` `103.47 MiB/s`.
- **Physical exFAT USB (256 MiB × 3 rotating `build/usb-confirm-set1/report.json`)**: `buffered-1m` `16.872 MiB/s` (`6.094 MiB` RSS), `buffered-4m` `17.253 MiB/s` (`9.098 MiB` RSS), `direct-1m` `17.363 MiB/s` (`0.125 s` CPU, `6.105 MiB` RSS), `v1` `17.262 MiB/s` (`8.875 MiB` RSS). Write-saturated exFAT showed `<5%` throughput gain, so `buffered` remains the safe default.

Reproduce locally (disposable internal fixtures only):

```sh
python benchmarks/local_final.py --mib 64 --repeats 3
python benchmarks/sustained_local.py --execute
python benchmarks/gui_observation.py
python benchmarks/trees.py --execute
```

## Supported platforms, safety guarantees, and limitations

- **Supported platforms**: Windows 10/11 x64 (`TurboTransfer-1.0.0-rc.2-win-x64.exe` tested on Windows 11) and Linux x86_64 (`turbotransfer-1.0.0-rc.2-linux-x86_64.tar.gz` tested on Ubuntu 24.04 under WSLg; bare-metal Linux storage and physical HDDs remain unmeasured).
- **Branding**: Original flat vector assets under `assets/branding/` generated at build time (`tools/generate_branding.py`); Pillow is never required at runtime.
- **Safety limits**: Copies preserve file bytes and directory structure only (no timestamps, ACLs, ownership, or ADS). Durability means checked flush, checked close, and no-replace publication, not a power-loss guarantee. Unclaimed legacy staging files are preserved during cleanup.

## Documentation and packaging

- [Project status](PROJECT_STATUS.md) · [Master plan](PLAN.md) · [Changelog](CHANGELOG.md)
- [Release notes (`v1.0.0-rc.2`)](docs/RELEASE_NOTES_v1.0.0-rc.2.md) · [Installation guide](docs/INSTALL.md)
- [Architecture](docs/ARCHITECTURE.md) · [Benchmarks](docs/BENCHMARKS.md) · [Roadmap](docs/ROADMAP.md)
- [Release checklist and coverage gaps](docs/RELEASE_CHECKLIST.md) · [Packaging guide](packaging/README.md) · [Phase histories](docs/history/)

## License

TurboTransfer is licensed under the [Apache License, Version 2.0](LICENSE).
See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for optional Python, GUI,
benchmark, and packaging component notices.
