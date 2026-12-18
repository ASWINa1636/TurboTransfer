# TurboTransfer `v1.0.0-rc.1` — QA Test Matrix

| Area | Scenario | Tool / Test | Status | Notes |
|---|---|---|---|---|
| Packaging | PE `WINDOWS_GUI` subsystem, embedded `RT_GROUP_ICON` (7 sizes), `RT_VERSION`, `RT_MANIFEST`, `LICENSE`, `THIRD_PARTY_NOTICES.md`, `assets/branding/*`, `PIL` excluded | `tests/qa/test_qa_packaging.py` | PASS | 6/7 packaging tests passed |
| Packaging | Win32 root HWND `WM_GETICON` / `GCLP_HICONSM` icon handles | `test_tk_root_window_sets_win32_wm_icon_handle` | FAIL | Reproduces `BUG-002` |
| Desktop UI | Packaged startup, idle CPU, window bounds, shutdown | `test_qa_desktop.py::test_01_...` | PASS | `1822 ms` startup, `0.0%` idle CPU |
| Desktop UI | All 4 tabs (`Transfer`, `History`, `Devices`, `Settings`), Dark & Light themes, compact `850x625`, Tab nav, native `File…` dialog | `test_qa_desktop.py::test_02_...` | PASS | Confirmed `BUG-001` (focus scroll) & `BUG-007` (fold) |
| Desktop UI | Unicode/spaces filename, nested folder + 0 B file, collision error, restart persistence (history + theme) | `test_qa_desktop.py::test_03_...` | PASS | Independent SHA-256 verified |
| Desktop UI | 1.5 GiB live copy telemetry, Pause/Resume, config lock while paused, Cancel cleanup, staging file attr inspection | `test_qa_desktop.py::test_04_...` | PASS | Confirmed `BUG-005` (`FILE_ATTRIBUTE_HIDDEN` absent) |
| Desktop UI | 5 sequential transfers leak check + `WM_CLOSE` mid-copy confirmation modal & cleanup | `test_qa_desktop.py::test_05_...` | PASS | Zero thread/handle leaks |
| Native/Ctrl | Single-file (0 B..4 MiB+), nested/empty folders, Unicode/spaces, `397`-char long path (`>260`) | `test_qa_native_and_controller.py` | PASS | SHA-256 verified |
| Native/Ctrl | Invalid names (`CON`, `NUL`, `:`, trailing `.`/` `), collisions, `src==dst`, `dst` inside `src` | `test_qa_native_and_controller.py` | PASS | Confirmed `BUG-006` in native `plan_transfer` |
| Native/Ctrl | Insufficient space (mock), permission failure, unsupported strategy, buffered fallback, preallocate | `test_qa_native_and_controller.py` | PASS | All passed |
| Native/Ctrl | Verify on/off, Resume on/off, Smart Auto/Manual/Reset, device changes, SQLite 200-row cap | `test_qa_native_and_controller.py` | PASS | All passed |
| Lifecycle | Rapid Start/Pause/Resume, cancel in planning/copying/flushing/verifying/paused, folder pause/resume | `test_qa_native_and_controller.py` | PASS | All passed |
| Concurrency | Competing same-dest transfers, concurrent isolated controllers, valid & corrupt checkpoint resume | `test_qa_native_and_controller.py` | PASS | Zero overwrites/corruption |
| Fuzzing | Hypothesis random filenames/sizes (`@seed(20261212)`, 20 runs) & random state sequences (`@seed(20261213)`, 20 runs) | `test_qa_native_and_controller.py` | PASS | 0 failures |
| Probes | 6 manual ~2 GiB USB observations (93%, avg/peak, 21.4 KiB/s dot, blank ETA/speed, Explorer visibility, title-bar icon) | `test_probe_usb_telemetry_and_icon_and_hidden_attrs` | PASS (Reproduced) | Confirmed `BUG-002`–`BUG-005` |
| Leaks | 10 sequential native/controller transfers (RSS, threads, handles) | `test_qa_native_and_controller.py` | PASS | `0.0 MiB` RSS delta, `0` handle/thread delta |
| Hardware | Additional physical USB/HDD write tests | — | BLOCKED | Not executed (requires explicit write-budget approval) |
| Hardware | Multi-monitor mixed-DPI scaling (`100%/125%/150%` live switches) | — | UNTESTED | Single-display environment |
| External | Separate clean Windows / bare-metal Linux machine | — | UNTESTED | Local-host isolation only |
