# Phase 6 · Unified API, pybind11 bindings and Tkinter GUI

## Implementation

Phase 6 connects the existing capability/profile/selector layer to real execution and exposes it through one native API and one Python module. V1 `backend/transfer.cpp` and `build/Release/turbocopy.exe` remain untouched and match the Phase 1 hashes.

### Unified native API (`backend/engine.*`)

- `TransferRequest`: source, destination, optional strategy name (empty = automatic), `allow_fallback`, `use_profile`, `verify`, `resume`, `preallocate`, `retries` (0–5) and `chunk_kib` (1–65536).
- `TransferPlan`: validity/error, requested and selected strategy, support level, override/fallback flags, reason, profile status, explicit combination notes, byte/file totals, directory flag and the read-only `CapabilityReport`/`Selection`.
- `TransferCallbacks`: cancellation, discard-partial and progress.
- `TransferOutcome`: bytes, files, verified/cancelled/resumed/fallback flags, error count, first error, requested and actual strategy, notes.
- `plan_transfer` validates the source (regular file or directory; links/reparse points refused), refuses an existing destination and a destination inside a source tree, counts tree bytes/files, detects capabilities and loads the profile store. It performs no timed I/O and writes nothing.
- `run_transfer` plans, then executes:
  - single file: `copy_reliable` with the selected strategy, so cancellation, checkpoints, flush, checked close, no-replace publication and verification are unchanged;
  - directory: sequential `batch_copy` with the same strategy per file.

Planning notes are explicit about experimental opt-in, fallback, resume validation, verification-off behavior, per-file strategy evaluation for trees and preallocation as an additional option. A plan never silently switches mode: `allow_fallback` must be set for an unavailable override to degrade to buffered, and the outcome reports `strategy_used` plus the reason.

### Strategy execution inside the reliability core

`CopyControl` now carries `strategy` (default buffered), `allow_fallback` and `chunk_bytes`, and `CopyOutcome` reports `strategy_used`, `strategy_fallback` and `strategy_note`. All six strategies run through the same staging/checkpoint/flush/publication/verification path:

- `buffered`: one reusable chunk, sequential reads and writes.
- `preallocate`: reserves staging space first (`FileAllocationInfo` / `fallocate KEEP_SIZE`); failure falls back only when permitted.
- `kernel`: `NtCopyFileChunk` on Windows, `sendfile` on Linux, hashing the prefix on demand when a checkpoint is needed.
- `async`: depth-one asynchronous writes (`OVERLAPPED` / POSIX `aio`), drained before the next chunk and before EOF/flush.
- `pipeline`: bounded two-slot reader/writer pipeline with one sequential writer.
- `direct`: aligned buffer/offset/length with `FILE_FLAG_NO_BUFFERING` or `O_DIRECT`; alignment is queried, not assumed.

Fallback rules and limits:

- Opening the staging file for async/direct, preallocation, or the first kernel/async/direct chunk can report an unavailable mode. With `allow_fallback` the copy continues buffered and the note names the mode and platform error; without it the call throws and no destination is published.
- Kernel-assisted copying may stop mid-transfer (for example a file-system transition). The already-written staging bytes are kept, the source and staging handles are repositioned to the written offset, and buffered copying continues only when fallback is allowed.
- A cancellation inside any strategy loop persists the confirmed prefix before closing: the staging file is flushed, closed, then the checkpoint prefix is re-hashed from the closed file. Without this, a cancel before the periodic checkpoint interval would silently restart the file.
- Checkpoints are per file, so tree transfers pause between files and resume a partially written file from its validated offset.

### pybind11 module (`turbotransfer`)

Optional target, enabled with `-DTURBO_BUILD_PYTHON=ON`; CMake locates Python and `pybind11_DIR` (falling back to `python -m pybind11 --cmakedir` and stripping the quotes that module prints on Windows).

- `plan(source, destination, strategy="", allow_fallback=False, use_profile=True)` returns a dictionary mirroring `TransferPlan` (including capabilities, selection, candidates and notes). Invalid input is reported as `valid=false` with an error, not an exception, so a UI can display it.
- `copy(...)` returns `TransferOutcome` as a dictionary and accepts optional `progress`, `cancelled` and `discard_partial` callables.
- `inspect_checkpoint(source, destination)`, `cleanup_orphans(folder, minimum_age_seconds=86400)` and `verify(source, destination, cancelled=None)` expose the Phase 5 lifecycle helpers.
- `STRATEGIES` and `PHASES` constants are exported.

GIL handling: `plan`, `copy`, `inspect_checkpoint`, `cleanup_orphans` and `verify` release the GIL for the native work. Callbacks reacquire it only for the duration of the Python call. Progress is throttled to 50 ms (phase boundaries and the final `verified` event are always delivered) and cancellation checks are throttled to 20 ms. Payload bytes never enter Python: only bounded progress dictionaries and the final outcome cross the boundary. Native `CopyCancelled` and `CopyVerificationError` map to `turbotransfer.CancelledError` and `turbotransfer.VerificationError`; planning/argument failures surface as `ValueError` through `run_transfer`. Callbacks stored in native structures capture references to Python objects owned by the binding call, so no Python object is decref'd while the GIL is released.

### Tkinter/ttk GUI (`ui/`)

- `ui/controller.py` is Tk-independent: the native `copy` runs on a worker thread, progress callbacks place events in a bounded `queue.Queue`, and the UI drains it on the Tk main thread via `after(100, ...)`. Progress events are dropped rather than blocking when the queue is full; terminal events always replace a pending event.
- The controller runs the read-only `plan` first (on the worker thread), displays the selected strategy, reason and notes, and refuses an obviously insufficient destination before copying when the plan's known `free_bytes` is smaller than the required bytes. A plan that is invalid or a raised exception ends in `failed` with the message.
- State machine: `idle → planning → copying → flushing → publishing → verifying → completed`, plus `paused`, `cancelled` and `failed`. Completion is only reported from a successful outcome; if verification was requested and the outcome is not verified, the state is `failed`.
- `pause()` is only available with `resume` enabled: it requests cancellation and the engine keeps the validated checkpoint. `cancel()` requests cancellation with discard-partial, so staging and the checkpoint are removed. A pause on a tree keeps files already published.
- `ui/app.py` provides source file/folder pickers, destination picker, automatic strategy plus explicit override (`buffered`, `preallocate`, `kernel`, `async`, `pipeline`, `direct`), allow-fallback, verify, resume, preallocate, chunk size (KiB), progress bar/percent, bytes, speed (MiB/s), ETA, current file, strategy/fallback/notes, a status line and an event log. Buttons are enabled only in valid states; strategy and chunk controls are locked during a transfer. All widgets are updated on the main thread only.
- `python -m ui` launches the app; `python -m ui --self-check` runs headless. `ui/__init__.py` imports Tk lazily so controller-only checks work without tkinter or a display.

## Bugs found and fixed

- **Cancellation did not always produce a resumable checkpoint.** The first binding test cancelled before the default 64 MiB checkpoint interval and found no checkpoint: cancellation inside the strategy loops threw immediately, bypassing the post-loop save. Fixed by flushing, closing and saving the confirmed prefix from the `CopyCancelled` handler, with the prefix hash recomputed from the closed staging file.
- **Tree cancellation did not honour discard-partial.** `BatchOptions` forwarded cancellation but not `discard_partial`, so GUI `Cancel` on a tree with resume enabled kept a checkpoint. `BatchOptions.discard_partial` is now forwarded to every per-file `CopyControl`.
- **Callback lifetime under a released GIL.** Native copies of the Python callbacks would have destroyed their `py::object` captures while the GIL was released. The bridges now capture references to objects owned by the binding call; destruction only releases C++ references. A tree cancel+discard binding test exercises the path.
- **Pipeline callbacks raced with the writer.** TSan reported a data race in the pipeline path: the reader recomputed the remaining-byte clamp from `state.copied` while the writer advanced it, and the test's progress and cancellation callables touched the same counter from two threads. Fixed by keeping the clamp in a reader-local counter and serializing user callbacks (progress and cancellation) through one mutex while the pipeline runs.
- **Unpermitted fallback could still publish.** Batch originally checked the fallback after `copy_reliable` had already published. `CopyControl.allow_fallback` now aborts inside the reliability core before publication, and the CLI/engine pass the policy through. The CLI regression asserts an unavailable direct copy without `--allow-fallback` exits 1 and leaves no destination.
- **Unknown strategy/plan errors were clearer as diagnostics than exceptions** in the `plan` binding; tests assert `valid=false` and an explanatory error.

## CLI additions

`turbobatch` gained `--strategy NAME`, `--allow-fallback`, `--preallocate` and `--chunk-kib N`. JSON output now includes `files_resumed`, `strategy_requested`, `strategy_used` and `strategy_fallbacks`.

## Verification

- Windows MSVC (Visual Studio 18 2026) Release: CTest 26/26, including `reliable_unit` strategy/fallback/resume cases, `engine_unit`, `batch_verify` (strategy CLI coverage) and the V1/probe/adaptive suites. Debug: 26/26.
- Linux GCC Release in WSL Ubuntu: CTest 30/30 (adds `engine_unit`).
- ASan + UBSan: 30/30. TSan: 30/30 after the pipeline callback fix.
- Windows Python 3.14.3 + pybind11 3.1.0: binding tests passed (`plan`, copy/verify, no-overwrite, verification mismatch, bounded/monotonic progress, cancel+resume, discard, tree cancel+discard, two concurrent copies). Controller tests passed (planning, insufficient space, completion, pause, cancel, tree errors, verification failure, fallback, speed/ETA, real-engine copy); a Tk end-to-end smoke copied and verified a file and reported `Completed`.
- Linux Python 3.12 controller tests passed with the fake engine; `python -m ui --self-check` works. WSL had no tkinter or Python headers at Phase 6 time, so the GUI and native bindings were not built or run there; Phase 6B later added extracted user-space packages and ran both under WSLg.
- V1 unchanged: `backend/transfer.cpp` `2BD9B0F6…8927CA`, `build/Release/turbocopy.exe` `9E4EF916…F39C2B`.

## Limits

- No benchmark was run in this phase. Phase 6 is an integration/API/GUI checkpoint; it makes no throughput claim, and no strategy is promoted to automatic by default.
- Direct resume requires the checkpoint offset and remaining length to be alignment-sized; otherwise that file continues buffered and the fallback is reported.
- Kernel-assisted copying cannot maintain the rolling hash; a checkpoint (cancel or interval) triggers a bounded re-read of the staging prefix. Prefix hashing remains FNV-1a 64-bit, not cryptographic.
- The GUI performs free-space/file-size sanity checks from the read-only plan and the engine remains the authority; it does not preselect per-device defaults beyond the advisory selector.
- At Phase 6 time, Tk was exercised on Windows only and the UI had no history or benchmark panel; Phase 6B added local history, device pages and WSLg GUI tests. Benchmark panels and packaging remain later work.
- Python bindings require pybind11 and Python development headers; the target is off by default so native builds have no new mandatory dependency.
