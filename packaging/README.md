# Packaging

These files describe and validate the reproducible Windows and Linux packaging
shapes. No public release artifact has been published.

- `windows/launcher.py`, `windows/version_info.txt`, and `windows/turbotransfer.spec` —
  PyInstaller recipe for a single-file windowed `TurboTransfer.exe` (`v1.0.0-rc.2`).
  Build the optional native module first and pass `TURBO_PYTHON_DIR` (or `PYTHONPATH`)
  so `turbotransfer*.pyd` is bundled alongside `assets/branding/`, `LICENSE`, and
  `THIRD_PARTY_NOTICES.md`. Set `TURBO_EXE_NAME` to produce versioned release binaries.
- `linux/turbotransfer`, `linux/install.sh`, `linux/uninstall.sh` — POSIX launcher
  script resolving `lib/turbotransfer` relative to the installed prefix and
  user-prefix install/uninstall helpers (`PREFIX=${1:-$HOME/.local}`).
- `linux/turbotransfer.desktop` — desktop entry using the installed
  `turbotransfer` launcher and icon theme name `turbotransfer`.
- `linux/stage.py` — stages the Linux layout into a chosen `--prefix`,
  validates `.desktop` keys (`desktop-file-validate` when installed), and
  optionally builds a reproducible `.tar.gz` archive (`--tarball`).
- `release.py` — assembles `build/release-rc2/` (`TurboTransfer-1.0.0-rc.2-win-x64.exe`,
  `turbotransfer-1.0.0-rc.2-linux-x86_64.tar.gz`, and `SHA256SUMS.txt`).
- `smoke_test.py` — clean-environment verification script checking the Windows
  spec (`--windows-spec-check`, `--build-exe`), external-dir `.exe` launch with
  `PYTHONPATH`/`TURBO_PYTHON_DIR` cleared, Linux tarball/prefix staging
  (`--linux-stage-check`), native module transfer/no-overwrite/verify, and
  headless `--self-check` with `PIL` import blocked.

A Linux package should install:

| Source | Destination |
| --- | --- |
| `assets/branding/logo.svg` | `share/icons/hicolor/scalable/apps/turbotransfer.svg` |
| `assets/branding/logo-48.png` | `share/icons/hicolor/48x48/apps/turbotransfer.png` |
| `assets/branding/logo-128.png` | `share/icons/hicolor/128x128/apps/turbotransfer.png` |
| `assets/branding/icon.png` | `share/icons/hicolor/256x256/apps/turbotransfer.png` |
| `packaging/linux/turbotransfer.desktop` | `share/applications/turbotransfer.desktop` |
| `packaging/linux/turbotransfer` | `bin/turbotransfer` |
| `LICENSE`, `THIRD_PARTY_NOTICES.md` | `share/licenses/turbotransfer/` |
| `ui/`, `assets/branding/`, and the built `turbotransfer` module | `lib/turbotransfer/` |

The runtime never needs Pillow; all branding rasters are pre-rendered.
