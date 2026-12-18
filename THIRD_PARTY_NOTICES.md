# Third-Party Notices

TurboTransfer is licensed under the Apache License, Version 2.0 (see [LICENSE](LICENSE)).

## Native C++20 engine (`backend/`)

The native executables (`turbocopy`, `turbobatch`, `turboprobe`, `turboadapt`) and static libraries (`transfer`, `adaptive`, `engine`) depend only on the C++20 standard library and OS platform APIs (Win32 on Windows, POSIX/libc/pthreads on Linux). No third-party runtime libraries are linked into the core data path.

## Optional Python, GUI, benchmark, and packaging components

| Component | Role | License |
| --- | --- | --- |
| Python (`CPython`) | Optional bindings & GUI runtime (`ui/`) | Python Software Foundation License (PSF-2.0) |
| Tcl / Tk (`tkinter`) | Desktop GUI toolkit (`ui/`) | Tcl/Tk License (BSD-style) |
| `pybind11` | Optional C++20/Python binding layer (`-DTURBO_BUILD_PYTHON=ON`) | BSD-3-Clause |
| `psutil` | Benchmark & resource observation scripts (`benchmarks/`) | BSD-3-Clause |
| `Pillow` | Build-time branding raster generator (`tools/generate_branding.py` only; not used at runtime) | HPND / MIT-CMU |
| `PyInstaller` | Optional frozen Windows single-file executable packaging (`packaging/windows/`) | GPLv2 with bootloader exception |
