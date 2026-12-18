# Installation and Usage Guide (`v1.0.0-rc.2`)

## Windows (Standalone Portable Executable)

1. Download or locate `TurboTransfer-1.0.0-rc.2-win-x64.exe` and verify its SHA-256 against `SHA256SUMS.txt`.
2. Run `TurboTransfer-1.0.0-rc.2-win-x64.exe` directly — no installation, Python runtime, Pillow, or administrator privileges are required.
3. Settings and transfer history are stored per-user under `%LOCALAPPDATA%\TurboTransfer\`.
4. To uninstall: delete `TurboTransfer-1.0.0-rc.2-win-x64.exe` and optionally remove `%LOCALAPPDATA%\TurboTransfer\`.

## Linux (`x86_64` Staged Distribution)

### Runtime requirements
- `python3` (3.12+ matching the built `turbotransfer` extension module ABI)
- `python3-tk` (Tkinter)
- Standard C++ runtime (`libstdc++6`)
- No Pillow or root access is required for user-prefix installation.

### Install from release tarball
```sh
sha256sum -c SHA256SUMS.txt --ignore-missing
tar -xzf turbotransfer-1.0.0-rc.2-linux-x86_64.tar.gz
./turbotransfer-1.0.0-rc.2-linux-x86_64/install.sh --prefix "$HOME/.local"
```
Ensure `"$HOME/.local/bin"` is on your `PATH`, then launch:
```sh
turbotransfer
```
To run a headless self-check:
```sh
turbotransfer --self-check
```

### Uninstall
```sh
./turbotransfer-1.0.0-rc.2-linux-x86_64/uninstall.sh --prefix "$HOME/.local"
```

## Building from Source

### Windows (MSVC / Ninja + Python)
```powershell
cmake -S . -B build/release -G Ninja -DCMAKE_BUILD_TYPE=Release -DTURBO_BUILD_PYTHON=ON -DPython_EXECUTABLE="<path-to-python.exe>"
cmake --build build/release --parallel 4
ctest --test-dir build/release --output-on-failure
```

### Linux (GCC/Clang + Ninja + Python/Tk)
```sh
cmake -S . -B build/linux -G Ninja -DCMAKE_BUILD_TYPE=Release -DTURBO_BUILD_PYTHON=ON
cmake --build build/linux --parallel 4
ctest --test-dir build/linux --output-on-failure
```

## CLI Examples

```sh
# Read-only storage capability & smart plan inspection
turboadapt detect E:\
turboadapt plan C:\data E:\backup

# Safe sequential file/folder copy with exact byte verification
turbobatch C:\data\archive.iso E:\backup\archive.iso --verify

# Resumable copy with explicit strategy override and fallback permission
turbobatch C:\data\large.bin E:\backup\large.bin --resume --strategy buffered --chunk-kib 1024 --allow-fallback
```
