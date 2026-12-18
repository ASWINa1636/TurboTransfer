# Phase 6C — Branding and Resume UI corrections

Date: 2026-12-11

## Objective

Complete the two remaining Phase 6/6B acceptance gaps without changing the
native data path:

1. Original TurboTransfer branding and application identity.
2. A visible, reliable Resume action after pausing a transfer.

The C++ engine, bounded memory, explicit flush, checkpoint validation,
verification and no-overwrite publication were preserved.

## Root-cause investigation

The systematic-debugging pass reproduced both pause paths with diagnostic
scripts (`build/phase6c_diag.py`, `build/phase6c_diag_folder.py`). The UI had no
dedicated Resume control:

- A single-file pause ended the worker in a `PAUSED` terminal state. The
  dashboard hid Pause/Cancel and merely relabelled the hidden Start button.
- A folder pause held the worker, but left the Pause button disabled and again
  relabelled Start.
- `_request_pending` was a single flag shared by pause, cancel and resume, so
  rapid presses could leave controls stuck.
- Paused time was included in elapsed time, so throughput and wall time were
  mixed.

The fix is a dedicated control and an explicit controller request path rather
than a cosmetic relabel.

## Branding

Created original, flat vector assets under `assets/branding/`:

- `logo.svg` — editable master: rounded blue/cyan gradient badge, white speed
  lines and a geometric lightning bolt.
- `logo.png` — 1024 px transparent mark.
- `icon.png` — 512 px square icon.
- `icon.ico` — 16/24/32/48/64/128/256 px Windows icon.
- `logo-32.png`, `logo-48.png`, `logo-64.png`, `logo-128.png` — pre-rendered Tk
  sizes.
- `logo-lockup-dark.svg/png`, `logo-lockup-light.svg/png` — documentation
  lockups.

`tools/generate_branding.py` reproduces the rasters from the same geometry using
Pillow at build time. The application never imports Pillow. `ui/branding.py`
loads the pre-rendered files, resolves development and frozen (`sys._MEIPASS`)
paths, and the app keeps `PhotoImage` references alive.

Integration points:

- Header mark and wordmark.
- Window title and Windows taskbar identity
  (`SetCurrentProcessExplicitAppUserModelID`).
- Windows `iconbitmap` and Tk `iconphoto` for the window/taskbar icon.
- Settings About card with logo, version and a short engine statement.
- `README.md` and `packaging/` stubs for Windows PyInstaller and a Linux desktop
  entry/icon layout.

## Pause / Resume behavior

`TransferController` now exposes:

- `resume()` — reuses the exact stored request. A single file restarts from its
  validated checkpoint; a paused folder releases the existing worker.
- `cancel()` while paused — calls `discard_checkpoint(source, destination)` so
  only the matching staging file and checkpoint are removed. The native helper
  validates recorded source and destination identity first.
- `active_seconds`, `paused_seconds`, `resumed` and `resumed_from` snapshot
  fields. Paused intervals are excluded from active elapsed time and throughput;
  the summary reports active, paused and wall time.

The dashboard maps states as follows:

| State | Start | Dynamic control | Cancel |
| --- | --- | --- | --- |
| Idle | enabled | `Pause` disabled | disabled |
| Planning | disabled | disabled | enabled |
| Copying (resumable) | disabled | `Pause` enabled | enabled |
| Pause requested | disabled | `Pausing…` disabled | enabled |
| Paused | disabled | `Resume` enabled | enabled |
| Resume requested | disabled | `Resuming…` disabled | enabled |
| Flushing/publishing/verifying | disabled | disabled | enabled |
| Completed | hidden | hidden | hidden; New/Open shown |
| Failed/cancelled | hidden | hidden | hidden; New/Open shown |

Single-file resume keeps the original source, destination, strategy options,
verification/resume settings and confirmed offset. Folder resume never
recreates the destination tree; it continues the held worker. A persistent
restart recovery remains a separate explicit resume option, not an in-session
folder continuation. A pause that reaches the paused boundary inside the click
handler clears its pending request immediately, so the Resume control is never
left disabled by a completed pause.

## Verification

Windows (Visual Studio 18 2026, Python 3.14.3):

- Native CTest: 26/26 Release, 26/26 Debug.
- `tests/test_bindings.py`: 12 checks passed, including the new
  `discard_checkpoint` identity/refusal/removal case.
- `tests/test_controller.py`: 19 checks passed.
- `tests/test_dashboard.py`: 8 tests passed.
- `tests/test_gui.py`: 10 Tk tests passed, including Pause→Resume, Resume→Pause,
  repeated cycles, native single-file checkpoint resume, folder worker resume,
  paused cancel, paused close, rapid presses, both themes, compact layout and
  exact post-resume integrity.

Linux (clean `build/phase6b-linux-fresh` under WSLg):

- CTest 34/34, including Python bindings, controller, dashboard and all 10 Tk
  tests.
- ASan+UBSan `build/phase4-asan`: 30/30 with
  `ASAN_OPTIONS=verify_asan_link_order=0`.
- TSan `build/phase4-tsan`: 30/30 under `setarch x86_64 -R`.

Screenshots (125% Windows scaling):

- [Dark theme and logo](phase-6c-dark.png)
- [Light theme and logo](phase-6c-light.png)
- [Active transfer](phase-6c-active.png)
- [Paused transfer with Resume](phase-6c-paused.png)
- [Paused transfer, light theme](phase-6c-paused-light.png)
- [Completed verified transfer](phase-6c-complete.png)
- [Settings/About](phase-6c-settings.png)

The screenshot run paused and resumed a disposable 64 MiB file, copied through
the native engine with verification. The final target bytes matched the source;
the summary showed `Resumed from 1.0 MiB` and `Verification Verified`. This is
functional evidence only, not a throughput benchmark.

## V1 reference reconciliation

`backend/transfer.cpp` still matches the Phase 1 source hash:

`2BD9B0F6E3761DC02D8ED642C232C8D0E2F9A8768D03F4E5B7EC46BFDA8927CA`

The Phase 1 `build/Release/turbocopy.exe` hash
`9E4EF916D0074944F03503E4849CCE72FAD15AA843A97BFAA1FF008737F39C2B`
could not be re-verified: that ignored build artifact was rebuilt during later
development, and MSVC link metadata makes repeated builds non-identical. A fresh
build of the unchanged V1 source produced `510B3C29…30E8`; the current
`build/Release/turbocopy.exe` is `B2AC0076…9CE6`. The source hash is therefore
the durable V1 reference. `AGENTS.md` now states this explicitly. Future
reference binaries should be archived outside ignored build directories before
rebuilding.

## Decisions and limits

- Branding is original and asset-only; no third-party logo or emoji.
- No runtime imaging dependency was added.
- Pause is available only when the native plan supports resumable checkpoints.
- Pause is cancel-with-resume for single files and a held worker for folders;
  these remain distinct semantics.
- Paused cancel discards the checkpoint rather than keeping a hidden resumable
  state.
- No physical USB/HDD write benchmark, commit, push or release was performed.

## Next action

Phase 7: final validation and benchmarking. Any USB/HDD write matrix still needs
a fresh volume identity check, exact total-write preview and explicit approval.
A local commit of Phases 6/6B/6C is `0fa7a16`; it was not pushed.
