# TurboTransfer `v1.0.0-rc.1` — Bug Report

All findings were discovered in **discovery-first QA mode** against the unmodified packaged baseline:

- **Version**: `1.0.0-rc.1`
- **Executable**: `build/release-rc1/TurboTransfer-1.0.0-rc.1-win-x64.exe` (`14,837,257` bytes)
- **SHA-256**: `8483CF6A5216F6B741A9A5471FE470EF07D96B8E6F0F87BC1AB9595CC50B9DA2`
- **Environment**: Windows 11 x64 (`Python 3.14.3` isolated `build/qa-venv`, `pytest 9.2.0`, `hypothesis 6.173.2`, `pyautogui 0.9.54`, `pywinauto 0.6.9`, `psutil 7.2.2`, `pillow 13.0.0`)

Severity rubric: **P0 Critical** (data loss/corruption/unsafe overwrite), **P1 High** (crash/deadlock/broken core transfer), **P2 Medium** (incorrect telemetry/broken UI behavior/recoverable defect), **P3 Low** (cosmetic/accessibility/minor usability).

**Summary**: `0` P0, `0` P1, `4` P2, `3` P3 confirmed bugs (`7` total). No production files were modified.

---

## BUG-001 — Clicking `Source` or `Destination` entry scrolls the field off the top of the viewport

- **Severity / Priority**: P2 Medium / High priority
- **Affected component**: `ui/widgets.py` (`ScrollPage.show_focus`)
- **Version / hash**: `1.0.0-rc.1` / `8483CF6A5216F6B741A9A5471FE470EF07D96B8E6F0F87BC1AB9595CC50B9DA2`
- **Environment**: Windows 11 x64 packaged GUI at default `1090x800`
- **Preconditions**: Launch `TurboTransfer-1.0.0-rc.1-win-x64.exe` on the `Transfer` tab.
- **Exact reproduction steps**:
  1. Launch the packaged executable.
  2. Click directly inside the `Source` or `Destination` `ttk.Entry` field with the mouse.
- **Expected behavior**: The clicked entry remains visible at its current viewport position.
- **Actual behavior**: The page automatically scrolls downward, pushing the clicked entry above the top edge of the viewport (`y_rel=305px -> -50px`).
- **Reproduction frequency**: Consistent (`100%` on packaged black-box desktop test).
- **Evidence**: `build/qa/logs/desktop_qa.log`, `build/qa/desktop_results.json`, `tests/qa/test_qa_desktop.py`.
- **Root cause (Confirmed)**: `ui/widgets.py:131-140` (`ScrollPage.show_focus`) binds `<FocusIn>` on the toplevel and executes on ancestor container frames (`columns`/`setup`, which are taller than the canvas viewport), computing a positive `bottom` scroll offset that scrolls past the focused entry.
- **Suggested correction**: Only scroll into view for actual leaf focusable widgets (or when the focused widget itself is smaller than the viewport and strictly clipped outside `[y0, y1]`). Skip ancestor container frames.
- **Regression test recommendation**: Automated Tk/desktop test verifying `Source`/`Destination` entry `winfo_rooty()` stays within the visible canvas bounds after mouse click and `<Tab>` focus.
- **Current status**: Open (discovery-only)

---

## BUG-002 — Windows title bar displays generic Tk feather icon despite valid PE and in-app logo

- **Severity / Priority**: P2 Medium / High priority
- **Affected component**: `ui/app.py` (window icon initialization)
- **Version / hash**: `1.0.0-rc.1` / `8483CF6A5216F6B741A9A5471FE470EF07D96B8E6F0F87BC1AB9595CC50B9DA2`
- **Environment**: Windows 11 x64 packaged GUI (`Subsystem == WINDOWS_GUI`, PyInstaller `RT_GROUP_ICON id=1` with 7 PNG frames: `16, 24, 32, 48, 64, 128, 256` px).
- **Preconditions**: Launch `TurboTransfer-1.0.0-rc.1-win-x64.exe`.
- **Exact reproduction steps**:
  1. Launch the packaged executable.
  2. Inspect the top-left Windows title bar icon and query Win32 `WM_GETICON` / `GetClassLongPtrW(GCLP_HICONSM)`.
- **Expected behavior**: The root window title bar displays the TurboTransfer logo icon matching the taskbar, child dialogs, and in-app header logo.
- **Actual behavior**: The title bar displays Tk's generic feather icon. `WM_GETICON` (`ICON_SMALL`, `ICON_BIG`, `ICON_SMALL2`) all return `0x0` / `NULL`, and `GCLP_HICONSM` remains Tk's default class icon.
- **Reproduction frequency**: Consistent (`100%`, independently confirmed by `@validation`, `@native`, and `@gui`).
- **Evidence**: `build/qa/screenshots/02_titlebar_icon.png`, `build/qa/screenshots/probe_titlebar.png`, `build/qa/logs/infra_packaging_pytest.log`, `tests/qa/test_qa_packaging.py::test_tk_root_window_sets_win32_wm_icon_handle` (failed as expected).
- **Root cause (Confirmed)**: `ui/app.py:113-122` calls `root.iconphoto(True, self._brand_icon)` before `root.update()`, then calls `root.iconbitmap(default=str(icon_file))`. On Windows Tk, `default=` only applies to future child windows, not the existing root HWND. Calling `root.iconbitmap(str(icon_file))` directly sets both `WM_SETICON` (`ICON_SMALL` and `ICON_BIG`) and `GCLP_HICON`.
- **Suggested correction**: Call `root.iconbitmap(str(icon_file))` directly on the root window on Windows (in addition to `default=` for child dialogs), and ensure it is applied after window creation / `wm` initialization.
- **Regression test recommendation**: Keep `tests/qa/test_qa_packaging.py::test_tk_root_window_sets_win32_wm_icon_handle` as a mandatory Windows regression gate.
- **Current status**: Open (discovery-only)

---

## BUG-003 — Throughput graph collapses to a single `~21.4 KiB/s` point during long flush/USB stalls

- **Severity / Priority**: P2 Medium / High priority
- **Affected component**: `backend/reliable.cpp`, `ui/controller.py`, `ui/widgets.py`
- **Version / hash**: `1.0.0-rc.1` / `8483CF6A5216F6B741A9A5471FE470EF07D96B8E6F0F87BC1AB9595CC50B9DA2`
- **Environment**: Slow/stalling storage (observed on ~2 GiB USB write; reproduced locally via probe).
- **Preconditions**: Transfer with `resume=True` hitting a multi-second `FlushFileBuffers` checkpoint stall (e.g. `>30 s` stall).
- **Exact reproduction steps**:
  1. Run a `2 GiB` resumable copy onto slow USB storage (or simulate a `~48 s` flush stall between chunk reports via `tests/qa/test_qa_native_and_controller.py::test_probe_usb_telemetry_and_icon_and_hidden_attrs`).
  2. Observe the throughput graph after the next `1024 KiB` chunk completes.
- **Expected behavior**: The graph retains transfer history (or shows an honest flush/stall indicator) without collapsing to a single misleading `~21.4 KiB/s` dot.
- **Actual behavior**: Only one point at `~21.4 KiB/s` (`1024 KiB / 47.85 s`) is visible on the throughput graph, and all pre-stall points disappear.
- **Reproduction frequency**: Consistent whenever a stall exceeds the `30 s` graph window.
- **Evidence**: `build/qa/logs/native_pytest.log`, `build/qa/native_results.json`, `tests/qa/test_qa_native_and_controller.py::test_probe_usb_telemetry_and_icon_and_hidden_attrs`.
- **Root cause (Confirmed)**: Three interacting behaviors:
  1. `backend/reliable.cpp:1303-1305` emits `report()` *before* `flush()`, so `ui/controller.py:674` attributes the entire checkpoint flush duration (`~47.85 s`) to the next `1024 KiB` chunk (`1024 KiB / 47.85 s ≈ 21.4 KiB/s`).
  2. `ui/widgets.py:248` enforces a `30 s` rolling window that filters out all pre-stall samples after a `>30 s` stall.
  3. `ui/widgets.py:257` omits connecting line segments across gaps `>1.5 s`, leaving a lone point.
- **Suggested correction**: Emit a distinct phase/flush boundary or reset instantaneous rate tracking across checkpoint flushes, show a `"Flushing / waiting on device…"` indicator during stalls, and retain at least a bounded number of recent samples regardless of elapsed wall gap (or widen the window / plot stall gaps distinctly).
- **Regression test recommendation**: Unit/controller test injecting a `>30 s` synthetic clock stall between `copying` updates and verifying the graph retains prior points and labels the flush stall honestly.
- **Current status**: Open (discovery-only)

---

## BUG-004 — Current speed and ETA turn blank (`"—"`) during `copying` whenever a write/flush stalls `>= 2 s`

- **Severity / Priority**: P2 Medium / Medium priority
- **Affected component**: `ui/app.py` (`display_speed_bps`, `display_eta_seconds`)
- **Version / hash**: `1.0.0-rc.1` / `8483CF6A5216F6B741A9A5471FE470EF07D96B8E6F0F87BC1AB9595CC50B9DA2`
- **Environment**: Slow USB storage or any transfer with `>= 2 s` gap between progress callbacks.
- **Preconditions**: Active `copying` transfer hitting a `>= 2 s` write or checkpoint `FlushFileBuffers` stall.
- **Exact reproduction steps**:
  1. Run a copy where `time.monotonic() - snap.sampled_at >= 2.0` during `copying` (reproduced via `test_probe_usb_telemetry_and_icon_and_hidden_attrs`).
  2. Inspect the `Current` speed and `ETA` labels.
- **Expected behavior**: During a device stall or checkpoint flush, show a clear status (e.g. `"Flushing…"`, `"Stalled (waiting on device)"`, or last average-based ETA with a stale indicator) instead of silently blanking both fields.
- **Actual behavior**: `Current` speed and `ETA` both go blank (`"—"`), making the transfer look hung or broken to users.
- **Reproduction frequency**: Consistent whenever callback gap `>= 2 s`.
- **Evidence**: `build/qa/logs/native_pytest.log`, `build/qa/native_results.json`.
- **Root cause (Confirmed)**: `ui/app.py:1077-1080` sets `recent = False` when `time.monotonic() - snap.sampled_at >= 2`, clearing `display_speed_bps` and `display_eta_seconds` to `None`.
- **Suggested correction**: Keep last-known `copy_average` / estimated ETA visible with a `"Waiting on device…"` or `"Flushing checkpoint…"` subtitle when `recent` is false, rather than blanking both labels.
- **Regression test recommendation**: UI test simulating `sampled_at = now - 3.0` during `copying` asserting status text explicitly indicates waiting/flushing rather than bare `"—"`.
- **Current status**: Open (discovery-only)

---

## BUG-005 — Temporary `.part`, `.state`, and `.state.lock` files are visible in Windows Explorer

- **Severity / Priority**: P3 Low / Low priority
- **Affected component**: `backend/reliable.cpp` (Win32 staging/checkpoint/lock file creation)
- **Version / hash**: `1.0.0-rc.1` / `8483CF6A5216F6B741A9A5471FE470EF07D96B8E6F0F87BC1AB9595CC50B9DA2`
- **Environment**: Windows 11 x64 (`NTFS`, `exFAT`)
- **Preconditions**: Active or paused resumable transfer on Windows.
- **Exact reproduction steps**:
  1. Start a large transfer (`1.5 GiB` or USB copy) and pause or inspect the destination folder in Windows Explorer.
  2. Check Win32 file attributes of `.turbotransfer-*.part`, `.state`, and `.state.lock`.
- **Expected behavior**: Staging/lock/checkpoint files remain functional and protected while minimizing Explorer clutter (optional `FILE_ATTRIBUTE_HIDDEN` on Windows, keeping cleanup/ownership semantics intact).
- **Actual behavior**: Windows Explorer displays `.part`, `.state`, and `.state.lock` alongside user files because they carry `FILE_ATTRIBUTE_NORMAL` (`32`) / `FILE_ATTRIBUTE_TEMPORARY` (`288`) without `FILE_ATTRIBUTE_HIDDEN` (`0x2`).
- **Reproduction frequency**: Consistent (`100%` on Windows, confirmed by `@native` and `@gui`).
- **Evidence**: `build/qa/desktop_results.json`, `build/qa/native_results.json`, `build/qa/screenshots/09_paused_state.png`.
- **Root cause (Confirmed)**: `backend/reliable.cpp:138,761,951` create staging/checkpoint/lock files without `FILE_ATTRIBUTE_HIDDEN` (`0x2`); Windows Explorer does not hide dot-prefixed filenames. (Clear `FILE_ATTRIBUTE_HIDDEN` before/upon publishing the final destination file if set on `.part`!)
- **Suggested correction**: Optionally apply `FILE_ATTRIBUTE_HIDDEN` on `.part`, `.state`, and `.state.lock` on Windows and **ensure** it is cleared before/after publication on the final target file. Do **not** alter ownership, locking, or unclaimed-file preservation rules.
- **Regression test recommendation**: Test verifying published target does NOT have `FILE_ATTRIBUTE_HIDDEN` while active staging/lock/checkpoint files are safely handled during resume/cancel/cleanup.
- **Current status**: Open (discovery-only)

---

## BUG-006 — Native `plan_transfer()` accepts Win32 reserved/invalid names (`NUL`, `bad:name`)

- **Severity / Priority**: P3 Low / Low priority
- **Affected component**: `backend/engine.cpp` (`plan_transfer`)
- **Version / hash**: `1.0.0-rc.1` / `8483CF6A5216F6B741A9A5471FE470EF07D96B8E6F0F87BC1AB9595CC50B9DA2`
- **Environment**: Windows 11 x64 native API (`turbotransfer` / `turbobatch`). GUI is shielded by `ui/controller.py:destination_path()`.
- **Preconditions**: Direct native `plan_transfer` / `turbotransfer.plan` call with a reserved or illegal Windows destination filename.
- **Exact reproduction steps**:
  1. Call `turbotransfer.plan(src, "<dir>/NUL")` or `turbotransfer.plan(src, "<dir>/bad:name")`.
  2. Call `turbotransfer.copy(src, "<dir>/trail.")`.
- **Expected behavior**: `plan()` rejects reserved/invalid Windows filenames (`valid=False` with a clear error message) consistently with `ui/controller.py:destination_path()`.
- **Actual behavior**: `plan()` returns `valid=True` and fails only later inside `copy_reliable()` (`RuntimeError: symlink_status: The parameter is incorrect`). Direct `copy()` to `"trail."` has its trailing `.` silently stripped by Win32.
- **Reproduction frequency**: Consistent (`100%`).
- **Evidence**: `build/qa/native_results.json`, `build/qa/logs/native_pytest.log`.
- **Root cause (Confirmed)**: `backend/engine.cpp:183` ignores the `symlink_status` error code and does not validate Win32 reserved device names, `:`, or trailing `.`/` `.
- **Suggested correction**: Validate destination filename syntax in `plan_transfer()` / `copy_reliable()` on Windows to match `ui/controller.py:destination_path()`.
- **Regression test recommendation**: Add invalid-name cases (`NUL`, `CON`, `bad:name`, `trail.`) to `tests/engine_unit.cpp` and `tests/test_bindings.py`.
- **Current status**: Open (discovery-only)

---

## BUG-007 — `Smart configuration` card extends `~340 px` below the scroll fold at default `1090x800`

- **Severity / Priority**: P3 Low / Low priority
- **Affected component**: `ui/app.py` (Transfer page layout / default geometry)
- **Version / hash**: `1.0.0-rc.1` / `8483CF6A5216F6B741A9A5471FE470EF07D96B8E6F0F87BC1AB9595CC50B9DA2`
- **Environment**: Windows 11 x64 packaged GUI at default `1090x800`.
- **Preconditions**: Launch `TurboTransfer-1.0.0-rc.1-win-x64.exe` at default window size.
- **Exact reproduction steps**:
  1. Launch the packaged executable without scrolling.
  2. Observe the bottom of the `Transfer` tab.
- **Expected behavior**: Either the primary `Smart configuration` summary fits comfortably above the fold or a tighter vertical layout exposes key readouts without requiring scrolling.
- **Actual behavior**: Only the heading of `Smart configuration` peeks above the bottom fold; `~340 px` of the card lies below the fold.
- **Reproduction frequency**: Consistent at `1090x800`.
- **Evidence**: `build/qa/screenshots/01_initial_dark.png`, `build/qa/screenshots/05_advanced_and_smart.png`, `build/qa/desktop_results.json`.
- **Root cause (Confirmed)**: Cumulative vertical padding and card heights on the `Transfer` tab exceed the visible canvas height at `1090x800`.
- **Suggested correction**: Compact vertical spacing on the `Transfer` tab or increase default height modestly so the `Smart configuration` summary sits cleanly above the fold.
- **Regression test recommendation**: Layout assertion checking key card visibility bounds at default startup geometry.
- **Current status**: Open (discovery-only)

---

## Explicitly Classified Non-Bugs / Expected Behavior

1. **Progress showed `93%` during a `~2 GiB` USB transfer**: Expected. `ui/app.py:1059-1061` clamps progress to `99%` only after `bytes_done == bytes_total`. `93%` (`1920/2048 MiB = 93.75%`) corresponds to checkpoint #30 `FlushFileBuffers` stalling before the final `64 MiB` chunk (`BUG-003`/`BUG-004` describe the misleading UI telemetry during that stall).
2. **Copy average `13.3 MiB/s` vs sampled peak `24.5 MiB/s`**: Expected buffered USB behavior. Windows page-cache write bursts yield higher `200 ms` samples (`24.5 MiB/s`) between `FlushFileBuffers` flushes while the flush-inclusive sustained average settles lower (`~12–17 MiB/s`).
3. **Existence of `.part`, `.state`, and `.state.lock` during active/paused transfers**: Intentional for destination-local staging, interprocess locking, no-overwrite safety, and validated resume. Never delete active or unclaimed staging files; Explorer visibility is tracked separately as `BUG-005`.
# Phase 9B verification update — 2026-12-18

BUG-001 through BUG-008 have implementations in the current source. Native API contract tests passed 7/7. Windows Release native 31/31 covers BUG-005 and BUG-006, and targeted GUI/controller/dashboard checks passed 53 with one headless skip after correcting a stale test assertion. Packaged RC2 desktop automation remains blocked by a hanging accessibility harness. Per-bug states, build identities and remaining actions are in `docs/qa/PHASE9B_VERIFICATION_LEDGER.md`.

