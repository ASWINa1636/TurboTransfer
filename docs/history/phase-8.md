# Phase 8 · Packaging, Release Candidate `v1.0.0-rc.1`, and Hygiene

Date: 2026-12-11

## 1. Version alignment and licensing

- Updated CMake project version to `1.0.0` ([CMakeLists.txt](../../CMakeLists.txt)) and GUI application version to `1.0.0-rc.1` ([ui/app.py](../../ui/app.py), replacing the stale `"Phase 6C"` label with `"C++20 Native Transfer Engine"`).
- Added [LICENSE](../../LICENSE) (Apache License 2.0) and [THIRD_PARTY_NOTICES.md](../../THIRD_PARTY_NOTICES.md), and bundled both into the Windows PyInstaller recipe and the Linux staged distribution archive.

## 2. Release artifacts (`build/release-rc1/`)

Generated via `packaging/release.py` from the verified `build/swarm-val-win/python` and `build/swarm-val-linux/python` builds:

- **Windows standalone executable**: `build/release-rc1/TurboTransfer-1.0.0-rc.1-win-x64.exe` (`14,837,257` bytes, SHA-256 `8483cf6a5216f6b741a9a5471fe470ef07d96b8e6f0f87bc1ab9595cc50b9da2`), built with `packaging/windows/turbotransfer.spec`, `packaging/windows/launcher.py`, and `packaging/windows/version_info.txt`.
- **Linux staged distribution tarball**: `build/release-rc1/turbotransfer-1.0.0-rc.1-linux-x86_64.tar.gz` (`614,261` bytes, SHA-256 `40ace5342c64bfa09df7a89561f658f0044fc6cd8ceafea5586f19a97d0e10af`), produced by `packaging/linux/stage.py --tarball` and containing `bin/turbotransfer`, `lib/turbotransfer/` (`ui/`, `assets/branding/`, `turbotransfer*.so`), `share/applications/turbotransfer.desktop`, `share/icons/hicolor/`, `share/licenses/turbotransfer/{LICENSE,THIRD_PARTY_NOTICES.md}`, `install.sh`, and `uninstall.sh`.
- **Checksum manifest**: `build/release-rc1/SHA256SUMS.txt`.

## 3. Clean-environment isolation smoke tests

Executed `packaging/smoke_test.py` outside the repository directory with `PYTHONPATH` and `TURBO_PYTHON_DIR` cleared and isolated user data directories (`PIL` import blocked):

- **Windows `.exe`**: `self_check_rc: 0`, `writable_appdata: true`, `clean_module_smoke: ok` (local-host temp isolation; separate clean Windows VM remains open).
- **Linux `.tar.gz` under WSLg**: extracted to an external clean prefix (`file_count: 33`), `bin/turbotransfer --self-check` passed, native copy/verify/no-overwrite smoke passed, and Tk startup succeeded under WSLg (`tarball_wslg_tk_ok`).

## 4. CI workflow and documentation

- Updated [.github/workflows/ci.yml](../../.github/workflows/ci.yml) (`windows`, `linux` with `xvfb-run` + tarball check, and `linux-sanitizers` ASan+UBSan + TSan; YAML validated via `yaml.safe_load`; not executed on hosted GitHub runners yet).
- Added [CHANGELOG.md](../../CHANGELOG.md), [docs/INSTALL.md](../INSTALL.md), [docs/RELEASE_NOTES_v1.0.0-rc.1.md](../RELEASE_NOTES_v1.0.0-rc.1.md), and updated [README.md](../../README.md), [docs/ARCHITECTURE.md](../ARCHITECTURE.md), [docs/BENCHMARKS.md](../BENCHMARKS.md), [docs/ROADMAP.md](../ROADMAP.md), [docs/RELEASE_CHECKLIST.md](../RELEASE_CHECKLIST.md), [PLAN.md](../../PLAN.md), and [PROJECT_STATUS.md](../../PROJECT_STATUS.md).
