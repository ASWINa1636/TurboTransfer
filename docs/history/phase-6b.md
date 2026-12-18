# Phase 6B · Desktop UI/UX refinement

Status: complete locally on 2026-12-10. No native data-path change, no strategy promotion and no physical-device benchmark. V1 and its reference hashes remain untouched.

## Scope and preserved contract

Phase 6B refines the Tkinter/ttk front end built in Phase 6. The native engine remains the only payload path: planning is read-only, the worker thread calls the same `turbotransfer` bindings, and Tk is updated only on the main thread. Pause on a file is native cancel-with-resume; pause on a folder holds the active worker so the existing destination tree continues in place; cancel requests discard-partial. Completion is still reported only after flush, checked close, no-replace publication and requested verification.

V1 evidence is unchanged:

- `backend/transfer.cpp` `2BD9B0F6E3761DC02D8ED642C232C8D0E2F9A8768D03F4E5B7EC46BFDA8927CA`
- `build/Release/turbocopy.exe` `9E4EF916D0074944F03503E4849CCE72FAD15AA843A97BFAA1FF008737F39C2B`

## Implementation

- `ui/app.py`: Transfer, History, Devices and Settings pages; dark/light palettes; file and folder source pickers; folder destination plus optional output name; read-only native plan preview; source and destination volume information; advanced strategy/fallback/retry/chunk controls; live progress, speed, ETA, sampled throughput graph, elapsed/copy/end-to-end rates and terminal summary; capped history table; device preview; theme persistence; safe close.
- `ui/controller.py`: Tk-independent worker and bounded queue; plan-first lifecycle; `idle → planning → copying → flushing → publishing → verifying → completed`, plus `paused`, `cancelled` and `failed`; progress/ETA smoothing; tree pause event; cancellation that wakes a held folder worker; history timing based on native phases.
- `ui/store.py`: versioned SQLite history with a bounded row count and persisted theme choice. History is metadata only; it is not a checkpoint or integrity record.
- `ui/widgets.py`: palette application, responsive scrolling and the bounded throughput graph; no extra payload copies or image-library dependency.
- Linux builds: the optional Python target now builds the native static libraries with `POSITION_INDEPENDENT_CODE`. A clean out-of-source configure/build proved this instead of relying on an incremental directory.

Daily-use details and completion statistics use the native outcome (bytes, files, verification and actual strategy), not inferred UI values. A completed one-file transfer renders `1 file`, and the history header renders `1 local record`; both singular/plural cases are covered by GUI checks.

## Verification

### Automated suites

| Environment | Result | Notes |
|---|---|---|
| Windows native Release (`build/phase4`) | 26/26 passed, 5.47 s | Re-run after the 6B changes |
| Windows native Debug (`build/phase4`) | 26/26 passed, 11.21 s | Re-run after the 6B changes |
| Windows Python build (`build/phase6-py`, Release) | 30/30 passed, 14.49 s | 26 native + 4 Python targets |
| Windows Python checks | 39 tests | bindings 11, controller 14, dashboard 8, GUI 6 |
| Linux clean Release (`build/phase6b-linux-fresh`) | 34/34 passed, 38.49 s | Fresh configure/build; `python_gui` passed in 8.22 s, not skipped |
| Linux Python checks under WSLg (`build/phase6b-linux-fresh`) | 4/4 targets passed | Re-run with display env; dashboard 8 and GUI 6 tests executed |
| Linux ASan+UBSan (`build/phase4-asan`) | 30/30 passed | Native suite; `verify_asan_link_order=0` required for the preload fault shims |
| Linux TSan (`build/phase4-tsan`) | 30/30 passed | Run under `setarch x86_64 -R` |

Python test targets run real disposable fixtures: binding plan/copy/verification/cancel/resume/fallback, controller lifecycle, dashboard history/destination/planning, and Tk end-to-end copies including file and folder pause/resume and native verification. `python_gui` uses `SKIP_RETURN_CODE 77` only when the display or tkinter is genuinely missing; on the WSLg re-run of the fresh build it executed all six GUI tests.

ASan requires `ASAN_OPTIONS=verify_asan_link_order=0` because `reliable_faults` and `storage_fallback` preload their fault shims; a plain invocation makes those two tests abort with "ASan runtime does not come first" before exercising the product. With that option the full native suite is 30/30.

### Shutdown regression for a paused folder

Two regressions target the deadlock risk that folder pause holds the worker on an event:

- `test_dashboard.py::test_cancel_paused_tree_releases_the_worker` pauses a fake-engine tree transfer, cancels it and requires the worker to exit promptly with state `cancelled`.
- `test_gui.py::test_close_releases_a_paused_folder_worker` pauses a real Tk/controller folder transfer, invokes `_on_close()` with a confirmed close and requires the worker to exit, state `cancelled`, and `_closing` to be set.

Both pass on Windows and in the Linux CTest run, so a paused worker cannot hang shutdown.

### Screenshots

Captured from the current build on Windows at 125% scaling:

- [Dark dashboard](phase-6b-dark.png) — transfer paths, source/destination volume details, options and empty activity view.
- [Light completion](phase-6b-light.png) — verified 24 MiB copy, 1 file, native elapsed time and copy/end-to-end rates.
- [Compact layout](phase-6b-compact.png) — 660×490 window; sections stack and scroll rather than clipping.
- [History](phase-6b-history.png) — persisted completion record.
- [Devices](phase-6b-devices.png) — read-only volume/device preview.

The screenshots are functional evidence, not benchmark evidence.

### Resource observations

Measured on a single local NTFS volume with a disposable 128 MiB file, warm cache, SHA-256 verified after each copy, final flush included in the timed native call. Three runs per mode, each run in a fresh worker process so peak RSS cannot accumulate across runs. Raw summary: `build/phase6b-resources.json`; driver: `build/phase6b_measure.py`.

| Mode | Wall (s, median) | Process CPU (s, median) | Base RSS (MiB) | Peak RSS (MiB, median) |
|---|---|---|---|---|
| Native `turbobatch --verify` | 0.313 | 0.266 | n/a (child started after measurement) | 13.01 |
| `turbotransfer.copy` (Python process) | 0.306 | 0.266 | 21.87 | 30.30 |
| Whole Tk GUI process | 0.475 | 0.391 | 38.29 | 46.70 |

Ranges: native wall 0.312–0.335, module 0.295–0.327, GUI 0.469–0.480; peak RSS within 0.01 MiB (native), 0.06 MiB (module) and 0.20 MiB (GUI) across runs. Interpretation:

- The native engine stayed near 13 MiB peak RSS for a 128 MiB transfer, consistent with bounded chunk buffers rather than file-size memory.
- The Python module process adds the interpreter and module mapping (about 30 MiB peak).
- The whole GUI adds Tk and SQLite state (about 47 MiB peak), roughly 34 MiB above the native CLI process.
- GUI wall/CPU include read-only planning and idle Tk polling, so the differences are whole-app overhead observations, not a throughput claim. This is a warm same-volume screen, not USB/HDD validation.

## Decisions and limits

- The existing dashboard design was retained and completed, not redesigned from scratch. The UI keeps the Phase 6 safety semantics and does not bypass the native planner.
- Automatic strategy selection remains buffered: no physical device profile is validated. Experimental modes remain explicit overrides.
- Linux GUI and bindings are now executed under WSLg with user-space extracted dependencies. This is real Tk execution but still not a packaged native-Linux installation and not physical Linux hardware validation.
- No USB, HDD or external-storage write was performed in Phase 6B. Physical device validation, CLI-vs-GUI comparisons and final benchmark methodology remain Phase 7.
- Windows screenshots include 125% display scaling; layout geometry was additionally inspected at 980×700 through 1150×740 widths and at the 660×490 compact size.

## Reproduction

```powershell
# Windows suites
ctest --test-dir build/phase4 -C Release --output-on-failure
ctest --test-dir build/phase4 -C Debug --output-on-failure
ctest --test-dir build/phase6-py -C Release --output-on-failure

# Screenshots and resource observations (Python module on PYTHONPATH)
python build/phase6b_capture.py
python build/phase6b_measure.py
```

```bash
# Linux clean build, full CTest, then a fresh-build CTest with the WSLg display env
wsl.exe -d Ubuntu --cd "<repo>" bash ./build/phase6b_clean_linux.sh
wsl.exe -d Ubuntu --cd "<repo>" bash ./build/phase6b_fresh_all.sh

# Sanitizers. The ASan fault tests preload a shim, so waive the link-order check.
wsl.exe -d Ubuntu --cd "<repo>" bash -lc \
  'ASAN_OPTIONS=verify_asan_link_order=0 ctest --test-dir build/phase4-asan --output-on-failure'
wsl.exe -d Ubuntu --cd "<repo>" bash -lc \
  'setarch x86_64 -R ctest --test-dir build/phase4-tsan --output-on-failure'
```

The Linux scripts use extracted packages under `build/phase6b-deps/root/usr`; no system-wide package installation was performed.
