# TurboTransfer — Master Execution Plan

Status snapshot: 2026-12-18 | Active change: OpenSpec `phase-9b-stabilization-rc2` | Next action: packaged desktop QA and final strategy checks

Phase 9B tasks and acceptance scenarios are tracked in `openspec/changes/phase-9b-stabilization-rc2/`; test state and build identities are tracked in `docs/qa/PHASE9B_VERIFICATION_LEDGER.md`. Completed local evidence is summarized in `docs/history/phase-9b.md`. Preserve the earlier phase history below.

## 1. Mission and scope

Build a lightweight Windows/Linux file-transfer application with a Python Tkinter/ttk interface, a C++20 native engine, CMake, and pybind11 integration. Optimize slow USB storage, HDDs and resource-constrained systems first; also support SSD/NVMe. Ordinary copies must produce the original file bytes. Compression/archive modes are explicitly optional and must never silently change normal copy semantics. No AI or internet connection is required at runtime.

Success means maximum useful sustained throughput, low resource usage, robust error handling and repeatable evidence against native utilities, not an arbitrary speed guarantee. Minimal-copy and optional direct I/O are goals; literal bufferless copying is not a requirement. Never sacrifice safety for speed.

## 2. Agent execution contract

- Read AGENTS.md and PROJECT_STATUS.md, then the relevant sections of this plan. Inspect the working tree and existing implementation before changing anything. Reconcile this snapshot with newer repository evidence; do not repeat completed work.
- Work on the earliest actionable incomplete task. Continue through independent, safe local tasks and phases without routine approval after each one. Use relevant installed skills selectively (C++, testing, profiling, debugging, verification, context management).
- Each experimental strategy must be isolated, opt-in until promoted, and compared against a stable reference. Keep the V1 source and reference executable unchanged; verify their recorded hashes as appropriate. Do not overwrite a reference build.
- Prefer targeted edits and tests. Do not dump entire reports or repeatedly read the whole repository. Keep PROJECT_STATUS.md short, with current phase, completed criteria, actual commands/results, decisions, blockers and next action. Archive details in docs/history; summarize metrics in docs/BENCHMARKS.md and link raw reports by path.
- A phase is complete only after its acceptance criteria are verified. Use [x] for verified work, [ ] for open work, and explicit BLOCKED or DEFERRED notes where appropriate. An unsupported platform feature with a tested fallback can be completed as unsupported, not falsely marked as native success.
- Do not silently change scope, remove safety guarantees, run destructive operations, overwrite existing user files, format drives, modify partitions, install system-wide packages or escalate privileges without permission. Do not commit, push, publish or release without authorization; preserve unrelated user edits.
- Before any USB/HDD/external-storage benchmark writes, verify the target identity, filesystem, free space and file-size limits, preview the matrix and total write volume, and obtain explicit approval for that matrix. Stop on unexpected device identity, disconnect, I/O error or integrity failure. Do not automatically repeat failed writes. Use only disposable fixtures and clean only owned files. Local disposable benchmark writes are allowed within agreed project constraints.
- If a hardware task requires approval or unavailable equipment, record the blocker and proceed with independent local work where safe. Do not promote hardware-specific optimizations without target evidence. Stop for decisions that materially change scope or safety, not routine implementation steps.
- At context pressure or session end, persist a concise handoff in PROJECT_STATUS.md. A fresh session must be able to resume using the three primary Markdown files. A full context reset does not reset service usage limits.

## 3. Evidence available at this snapshot

| Workload | Evidence | Interpretation |
|---|---|---|
| Recovered HP USB, exFAT, 2 GiB forward | V1 23.879 MiB/s; Robocopy 23.207; /J 23.430 | Destination path likely near saturation on tested workload |
| USB probe, 1 MiB vs 4 MiB | 23.890 vs 23.894 MiB/s; peak process working set 5.80 vs 8.81 MiB | 1 MiB is a promising low-memory choice; plain-mode confirmation needed |
| USB timed write path | ~99.5% elapsed in writes; 0.347–0.380 s median read time per 2 GiB | Simple read/write overlap offers ~0.4–0.45% theoretical improvement under unchanged timings |
| Laptop NTFS, 1 GiB, 1 MiB requests | Buffered 1012.74; preallocated 1404.95; kernel 667.39 MiB/s | Preallocation promising locally, not a USB speedup claim |
| Same NTFS benchmark controls | V1 1269.65; Robocopy 1437.68; /J 1456.29 MiB/s | Preallocation trails both Robocopy controls |
| Same NTFS benchmark CPU | Buffered 0.609 s; preallocated 0.516 s; kernel 0.297 s | Kernel mode saves process CPU but loses throughput on this path |
| USB exFAT 1 GiB screen, one run | V1 23.508; buffered 23.219; preallocated 22.273; /J 22.603 MiB/s | Preallocation real but no benefit; not promoted |
| Laptop NTFS 256 MiB, 1 MiB strategies | direct 1407.89; pipeline 1206.68; prealloc 1142.38; async 1106.07; buffered 939.61 MiB/s | Same-volume warm-cache screen; opt-in only |
| 200-file tree, Windows/Linux | turbobatch 249 files/s vs Robocopy 177; 303 vs cp 471 | Verified local trees; no cross-platform speed claim |

Phase 2C reported 87/87 laptop SHA-256 matches; Windows 20 native + 11 harness tests, Linux 23 native + 11 harness tests. Phase 2D adds async/pipeline/direct with the same 20+11 and 23+11 counts, plus TSan 23/23 and ASan/UBSan 23/23. Phase 3 raised the suite to Windows 21 + 11 and Linux 24 + 11. Phase 4 raised it to Windows 23 + 11 and Linux 26, with TSan 26/26 and ASan/UBSan 26/26. Phase 5 raised it to Windows 25 + 11 and Linux 29, with TSan 29/29 and ASan/UBSan 29/29; the Linux suite includes the `reliable_faults` shim. Phase 6 raised native suites to Windows 26 and Linux 30, with TSan 30/30 and ASan/UBSan 30/30, and added Python binding and GUI-controller checks on Windows (pybind11 3.1.0, Python 3.14.3). Phase 6B verified Windows 26/26 Release and Debug plus 30/30 in the Python build (39 Python checks), a fresh Linux build at 34/34, and Python targets re-run 4/4 under WSLg with all six GUI tests executing. Phase 6C re-verified Windows 26/26 Release and Debug, 12 binding checks, 19 controller checks, 8 dashboard tests and 10 Tk tests; clean Linux 34/34 including 10 WSLg Tk tests, ASan+UBSan 30/30 and TSan 30/30. No benchmark was added in 6B/6C; 6B only recorded whole-process resource observations. Linux measurements to date include WSL; do not equate WSL with physical Linux USB/HDD validation. Source caches were warm, and same-volume laptop results do not establish physical disk speed.

Key reports: `build/hardware-bity_3ed/report.json` (USB preallocation screen); `build/hardware-9y_ds_pa/report.json` (Phase 2D local strategies); `build/trees-uwc8pzqt/report.json` and `build/trees-9pns2fcx/report.json` (Phase 3 trees); `build/hardware-pcfeeayy/report.json` (USB timed); `build/hardware-jwbuxj_a/report.json` (NTFS 1 GiB); `build/hardware-o5wl8pay/report.json` (Windows mount to WSL). Earlier reports and the immutable V1 reference hash are in existing project history. Preserve these paths and evidence; archive raw reports outside transient build directories or document how to retain them before cleaning builds.

## 4. Benchmark protocol and promotion gates

- Compare equal bytes, file trees, copy semantics and OS-level completion/durability conditions. Include launch, allocation, transfer, final flush, checked close and publication in wall time. Record external fence separately. Source generation and independent verification are outside copy timing; also report end-to-end verified-mode time when relevant.
- Record median, range, repetitions, throughput (MiB/s), elapsed time, CPU seconds/GiB, peak process memory, filesystem, device/path identity, tool flags, cache conditions, allocation/fallback path and SHA-256 results. Use rotating/interleaved order, random non-sparse fixtures for incompressible tests, and deterministic fixtures for small files. Record process CPU limitations and cache effects. Never label logical throughput as physical device speed without physical measurement.
- Screen with modest payloads before repeated larger trials. For close comparisons, increase repetitions only if useful and within an approved write budget. Report per-run variation. Do not claim a meaningful speed win from a single run or a difference inside control variability.
- Suggested promotion criteria: all correctness tests pass; repeatable gain beyond noise (aim for at least 5% throughput where feasible), or material resource savings (aim for at least 20% in the affected metric) with no material throughput regression (initial tolerance 2%, adjusted transparently for measurement noise). These are project decision thresholds, not proven results. If the device is saturated, retain the simpler reliable option. Never sacrifice durability or integrity. Confirm candidates in plain mode before default promotion.

## 5. Phase roadmap and acceptance criteria

### Phase 1 — Native baseline [COMPLETE, reported]
- [x] C++20 static library and CLI, single 4 MiB reusable buffer, sequential copying.
- [x] Windows/Linux build and automated tests, short writes, safe staging and no-replace publication, checked flush/close, basic errors.
- [x] Establish immutable V1 reference and baseline report.

### Phase 2A — Benchmark harness [COMPLETE for USB forward baseline]
- [x] Cross-volume preview/execute harness; Robocopy, Robocopy /J, Linux cp controls; CSV/JSON, hashes and resource metrics.
- [x] USB forward baseline at 256 MiB, 1 GiB and 2 GiB.
- [ ] USB reverse, physical HDD, native Linux device and longer sustained workloads remain validation tasks in Phase 7; do not rerun forward baseline unnecessarily.

### Phase 2B — Chunk size and bottleneck instrumentation [COMPLETE, optimization not promoted]
- [x] Configurable reusable buffers, plain/timed variants, read/write/flush instrumentation.
- [x] Confirm 1 MiB and 4 MiB timed USB equivalence and identify write-path dominance.
- [ ] Confirm 1 MiB plain mode in Phase 2C/7 before changing defaults; retain per-device choice.

### Phase 2C — Native storage strategies [COMPLETE; USB PREALLOCATION REJECTED]
- [x] Preallocation: Windows FileAllocationInfo, Linux fallocate KEEP_SIZE; preserve staging logical EOF.
- [x] Experimental kernel-assisted copying and safe fallback, including partial-progress recovery; local tests and benchmarks passed. Keep opt-in; throughput regressed on tested larger NTFS and WSL paths.
- [x] Read-only USB preview verified 2026-12-09. Historical E: GUID matched, exFAT with 126686068736 bytes free, five forward transfers and 5120 MiB total. Both V1 hashes matched phase-1.md.
- [x] Execute the approved USB 1 GiB screening on 2026-12-09: 5/5 trials verified, exactly 5 GiB written, report `build/hardware-bity_3ed`. V1 23.508; buffered 23.219; preallocated 22.273; Robocopy 22.230; /J 22.603 MiB/s. Preallocation was real (3.93 ms) but not beneficial, so the larger 30 GiB confirmation is not justified.
- [x] Actual allocation/fallback, allocation duration, throughput, CPU, peak memory and hashes checked. No USB promotion; all experiments remain opt-in. USB cleaned and free space restored.
- Acceptance: met 2026-12-09. Actual allocation is known, approved target evidence is recorded, and no NTFS result is extrapolated to exFAT.

### Phase 2D — Asynchronous pipeline and direct I/O [LOCAL PROTOTYPES COMPLETE; TARGET VALIDATION DEFERRED]
- [x] Native asynchronous ordered writes at depth one, compared with synchronous 1 MiB. Depth two is not justified by the measured wait time. Completion wait, completions, outstanding bytes, CPU and throughput are recorded; every write is drained before the next chunk, EOF, flush and publication. Unsupported, failing and interrupted async paths are tested.
- [x] Bounded two-slot double buffering with one reader and one sequential writer. Writer starvation and reader backpressure are measured; slots are visited in order, so writes stay sequential and memory is bounded at two chunks.
- [x] Direct I/O prototype: Win32 NO_BUFFERING and POSIX O_DIRECT, queried alignment, aligned buffer/offset/request, aligned EOF probe and buffered fallback for unsupported or non-alignment-compatible files. Native direct paths verified on NTFS (4096) and ext4 (512); exact hashes matched. Raw sectors are never written.
- [x] Local tests and controlled laptop benchmark completed (Windows 20/20 + harness 11/11; Linux 23/23 + harness 11/11; TSan 23/23; ASan+UBSan 23/23). Local report `build/hardware-9y_ds_pa`. No physical-device validation was requested because local same-volume data does not justify it.
- Acceptance: met for local prototypes. No races, deadlocks, corruption or leaks found; unsupported modes fall back; all modes remain opt-in. Physical USB/HDD validation is deferred to Phase 7.

### Phase 3 — Multi-file and workload-specific optimization [BATCH + TREE BENCHMARK COMPLETE; COMPRESSION DEFERRED]
- [x] Native `turbobatch` folder/file transfer with deterministic traversal, sequential bounded scheduling, per-file errors and explicit policy: links/reparse points/special files skipped; source links refused; hard links copied independently; no metadata preservation; destination inside source refused; existing destination refused. No process per file; V1 per-file staging/flush/publication retained.
- [x] Deterministic 200-file mixed-size tree benchmark (empty, 4 KiB, 64 KiB, 1 MiB) with every file SHA-256 verified, plus empty/nested directories. Windows: turbobatch 249 vs Robocopy 177 files/s; Linux ext4: 303 vs `cp -a` 471 files/s. Same-volume local screens; controls flush differently, so no cross-platform speed claim.
- [ ] Optional lossless compressed archive mode — DEFERRED. No workload evidence currently justifies changing ordinary copy semantics; ordinary copy keeps original bytes.
- Acceptance: met for batch/tree. Folder trees and counts verified, no path escape or overwrite, no verified benefit claim without target evidence. Compression remains an explicitly deferred optional experiment.

### Phase 4 — Adaptive transfer strategy [COMPLETE LOCALLY; SELECTION ADVISORY]
- [x] Capability/profile layer for source and destination path, filesystem, volume and physical-device identity, same-device relationship where detectable, sector/alignment, free space, direct-I/O support/unknown and fixed/removable/network/memory kind. Unknowns stay unknown with explanatory notes.
- [x] Deterministic selector with a reason for every choice. Buffered is the automatic default; `preallocate`/`kernel` are supported, `async`/`pipeline`/`direct` experimental. Profiles are versioned and invalidated by a capability fingerprint; automatic promotion needs 3 repeatable checksum-verified flush-inclusive runs, at least 64 MiB each and a 5% gain over a same-device buffered baseline. Explicit overrides are validated; unsupported modes error or fall back to buffered with the flag set.
- [x] JSON capability/selection output for future GUI integration; read-only detection performs no timed I/O or write probes. `profile record` is the only write and records caller-supplied evidence.
- [x] Tests: Windows 23/23 + harness 11/11; Linux 26/26; ASan+UBSan 26/26; TSan 26/26. Deterministic unit checks cover unknown devices, unsupported modes, misalignment, stale/foreign/forged profiles, evidence gates and fingerprint invalidation.
- [x] Runtime adaptation remains conditional and not enabled: selection is advisory, no copy path silently changes strategy, and no validated physical profile exists yet. Re-copying is never performed by the planner.
- Acceptance: met locally. No slower unvalidated mode is selected silently; memory is bounded by fixed detection buffers and a 1 MiB profile cap.

### Phase 5 — Reliability and transfer lifecycle [COMPLETE LOCALLY]
- [x] Cancellable single-file and tree copies with safe staging cleanup. Pause/resume via versioned checkpoints with source path/size/mtime/file-identity/volume checks, confirmed durable offsets, staging/source prefix hashes and device equality. Unvalidated or stale checkpoints are discarded, never appended to; a different volume is never resumed onto.
- [x] Optional exact destination verification in bounded passes, progress phases, bounded retries (max 5) for transient failures, explicit error/cancellation state and resume safeguards. Final bytes and length are verified; metadata behavior (contents only, no timestamps/ACLs/ADS) and source-mutation limits are documented in `docs/history/phase-5.md`.
- [x] Checked flush, checked close and no-replace publication; best-effort directory fsync on POSIX. Fault tests cover disk full, access denied, partial/short I/O, collision races, procfs destinations, source growth, cancellation, corrupted checkpoints and simulated device errors. Orphan staging is recovered only by name, age and checkpoint reference; unrelated files are never deleted.
- Acceptance: met locally. Failure tests pass, no incomplete file is published, destinations are never overwritten, the source is preserved and memory stays bounded at one 4 MiB chunk plus bounded checkpoint/prefix buffers. Durability is documented as flush/publication behavior, not a power-loss guarantee.

### Phase 6 — Python integration and Tkinter GUI [COMPLETE LOCALLY]
- [x] Stable C++ transfer API (`TransferRequest`, `TransferPlan`, `TransferProgress`, `TransferCallbacks`, `TransferOutcome`, `plan_transfer`, `run_transfer`) with automatic selection from the capability/profile/selector layer and explicit strategy overrides.
- [x] Adaptive selection drives real execution: every strategy runs inside `copy_reliable`, so cancellation, checkpoints, flush, checked close, no-replace publication and verification are shared. Unavailable modes fall back only with `allow_fallback` and are reported; unpermitted fallback throws before publication.
- [x] pybind11 module `turbotransfer` with `plan`, `copy`, `inspect_checkpoint`, `cleanup_orphans` and `verify`. The GIL is released for native work, reacquired only inside callbacks; progress is throttled to 50 ms, cancellation checks to 20 ms; payload bytes never enter Python. Optional `-DTURBO_BUILD_PYTHON=ON`.
- [x] Tkinter/ttk app (`ui/`) with file/folder and destination selection, automatic strategy plus advanced overrides, allow-fallback, verify/resume/preallocate/chunk controls, live progress/speed/ETA, pause/resume, cancel, clear phase and terminal states, plan reason/notes and an event log. The worker thread communicates through a bounded queue; Tk updates only on the main thread and completion is never shown before flush/publication/verification succeed.
- [x] Tests: Windows CTest 26/26 Release and 26/26 Debug; Linux 30/30; ASan+UBSan 30/30; TSan 30/30. Windows Python binding and controller checks pass, including cancel+resume, fallback policy, bounded progress, two concurrent copies and a Tk end-to-end copy. Linux controller tests and headless self-check passed at Phase 6 time; WSL lacked tkinter and Python headers then, so the Linux GUI and bindings were not run until Phase 6B (details in its history).
- Acceptance: met locally. GUI is responsive under a worker-thread copy, actual copies verified, pause keeps a validated checkpoint, cancel discards staging, fallback is never silent, and errors/verification failures never present as completion. Physical USB/HDD validation remains Phase 7.
- Local transfer history moved into Phase 6B. Device inspection remains read-only.

### Phase 6B — Desktop UI/UX refinement

- [x] Provide responsive Transfer, History, Devices and Settings pages, accessible dark and light appearance controls, file and folder sources, and folder destinations with an optional output name.
- [x] Preview native planning and storage metadata off the Tk thread. Expose the existing selector, verified profile candidates, experimental overrides, retry and fallback policies.
- [x] Preserve final native outcomes, elapsed time, progress, copy-phase average, sampled peak and end-to-end rate. Bound the graph and event stream. Keep metadata-only history across launches.
- [x] Exercise both themes and window sizes, destination collisions, native verification, cancellation, file and folder pause/resume, closing while a folder is paused, fallback reporting and the local history limit. Record local screenshots and three-run whole-process resource observations in the [Phase 6B history](docs/history/phase-6b.md); verified with Windows 26/26 Release and Debug plus 39 Python checks, Linux clean 34/34 including real WSLg Tk tests, ASan+UBSan 30/30 and TSan 30/30.

### Phase 6C — Application branding and Resume UI corrections [COMPLETE LOCALLY]

- [x] Original flat vector brand under `assets/branding/` (`logo.svg`, `logo.png`, `icon.png`, multi-resolution `icon.ico`, dark/light lockups and pre-rendered 32–128 px marks). The mark combines a blue/cyan gradient badge, speed lines and a white lightning bolt; it is readable at 16–32 px and uses no third-party logo or emoji.
- [x] Branding integrated into the header, window title, Windows taskbar identity (`SetCurrentProcessExplicitAppUserModelID`), Linux window icon, Settings About card, README and Windows/Linux packaging stubs. Tk keeps image references alive; `ui/branding.py` resolves development and frozen (`sys._MEIPASS`) paths. Runtime assets are pre-rendered; Pillow is build-time only.
- [x] Root cause of the missing Resume control fixed: the old dashboard hid Pause/Cancel after a pause and repurposed the disabled Start button. A dedicated dynamic control now shows `Pause` → `Pausing…` → `Resume` → `Resuming…`, disables repeated requests, keeps Start disabled while paused, and enables Cancel while paused. Phases that do not support pause expose only safe actions.
- [x] `TransferController.resume()` reuses the exact stored request. Single files resume from the validated durable checkpoint; folder pauses continue the existing native worker in place. Paused single-file cancel removes the validated checkpoint and staging through `discard_checkpoint`. Closing while paused remains safe.
- [x] Elapsed accounting separates active, paused and wall time. Paused intervals are excluded from active throughput and the summary reports active/paused/wall values.
- [x] Tests: Windows native CTest 26/26 Release and 26/26 Debug; Windows Python 12 binding checks, 19 controller checks, 8 dashboard tests and 10 Tk tests. Clean Linux build 34/34 including all 10 Tk tests under WSLg; ASan+UBSan 30/30; TSan 30/30 under `setarch x86_64 -R`. Tests cover pause/resume transitions, repeated cycles, single-file checkpoint resume, folder worker resume, paused cancel, paused close, rapid button presses, exact integrity, both themes and compact layouts.
- [x] Screenshots: [dark](docs/history/phase-6c-dark.png), [light](docs/history/phase-6c-light.png), [active](docs/history/phase-6c-active.png), [paused with Resume](docs/history/phase-6c-paused.png), [completed verified](docs/history/phase-6c-complete.png) and [Settings](docs/history/phase-6c-settings.png). Details: [Phase 6C history](docs/history/phase-6c.md).
- [x] Local checkpoint commit of Phases 6/6B/6C: `0fa7a16` (local only). No push or release.

### Phase 7 — Validation and final benchmarking
- [ ] Compare against V1, Robocopy, /J, Linux cp and other available comparable tools (FastCopy/TeraCopy/rsync only with equivalent settings and permission). Record tool versions, options and workload. (Local 64 MiB–10 GiB comparisons done in `build/phase7-local/report.json`, `build/swarm-val-local-after/report.json`, `build/phase7-sustained/report.json`, `build/phase7-local-1g/report.json`, `build/phase7-trees-*`, plus 256 MiB USB forward/reverse Option A + 3-repeat Confirmation Set 1 in `build/usb-option-a/report.json` + `build/usb-confirm-set1/report.json`; bare-metal physical `cp` target comparison remains open.)
- [ ] Validate USB forward/reverse, physical HDD, SSD and native Linux where equipment is available; distinguish warm and cold reads without unsafe cache tricks. Test 256 MiB, 1–2 GiB and an approved long sustained case (e.g., 10 GiB), plus mixed small-file trees. Limit recovered USB write volume; report verified successes and failures. (Local NVMe 256 MiB, 1 GiB, 2 GiB, 10 GiB sustained + mixed trees and Option A / Confirmation Set 1 256 MiB USB passed; sustained 1–2 GiB+ USB writes require separate approval; HDD/bare-metal Linux unavailable.)
- [x] Run local build/test matrix, sanitizer checks (ASan+UBSan, TSan), fault injection, and GUI smoothness/resource observations (`build/gui-observation-db829015/report.json`); CLI and GUI process memory/CPU measured separately (`build/phase7-local/report.json`, `build/swarm-val-local-after/report.json`, `build/phase7-sustained/report.json`, `build/phase7-local-1g/report.json`).
- [x] Publish truthful benchmark methodology, local/USB results, and coverage gaps in `docs/BENCHMARKS.md` and `docs/history/phase-7.md`.
- Acceptance: local sustained validation, safety gates, and approved 256 MiB USB screening/confirmation pass; sustained multi-GiB USB writes and unavailable hardware remain open.

### Phase 8 — Packaging and release readiness
- [x] Prepare reproducible Windows PyInstaller (`build/release-rc1/TurboTransfer-1.0.0-rc.1-win-x64.exe`), Linux staged archive (`build/release-rc1/turbotransfer-1.0.0-rc.1-linux-x86_64.tar.gz`), checksum manifest (`SHA256SUMS.txt`), and external clean-directory host smoke tests (`packaging/smoke_test.py`) without administrator requirement. External clean-machine smoke execution remains open in `docs/RELEASE_CHECKLIST.md`.
- [x] Add CI builds/tests (`.github/workflows/ci.yml`), README quick start/screenshots/architecture diagram, `CHANGELOG.md`, `docs/INSTALL.md`, `docs/RELEASE_NOTES_v1.0.0-rc.1.md`, `docs/RELEASE_CHECKLIST.md`, Apache-2.0 license (`LICENSE`), and third-party notices (`THIRD_PARTY_NOTICES.md`).
- [ ] Prepare release candidate, version, changelog and Git checkpoint proposal. Obtain approval before committing/pushing/publishing or changing license. No public release or external side effects without authorization. (`v1.0.0-rc.1` artifacts, notes, and commit proposal prepared; commit/tag/publish await authorization.)
- Acceptance: locally complete and `v1.0.0-rc.1` release candidate prepared; external clean-machine smoke test, unavailable hardware coverage, and commit/release authorization remain open.

Phase 4 added a read-only capability detector, a versioned caller-supplied profile store and a deterministic selector (`turboadapt`). Automatic selection remains buffered because no physical device profile is validated. Phase 5 added the reliability core: cancellable and resumable copies with validated checkpoints, exact verification, bounded retries and fault-injection tests. Phase 6 connected planning to execution through `backend/engine.*`, added strategy execution inside the reliability core, the optional `turbotransfer` pybind11 module and the `ui/` Tkinter app. Phase 6B added the themed dashboard and safe shutdown. Phase 6C added original branding, the dynamic Pause/Resume control, checkpoint discard and active/paused timing. No benchmark was run and no strategy was promoted by default.

## 6. Immediate next action — validation and final benchmarking

Phases 2C–2D and the local Phase 3–6C work are complete. The next approved validation work belongs to Phase 7.

1. Re-run the Windows/Linux native suites, Python binding/controller checks and sanitizer builds on the final tree.
2. Validate USB forward/reverse, physical HDD/SSD and native Linux where equipment is available; any USB/HDD write matrix needs a fresh volume identity check, a total-write preview and explicit approval.
3. Compare the CLI and GUI against V1, Robocopy, /J and `cp` with documented settings; keep backend and whole-app CPU/memory separate.
4. Publish methodology, limitations and coverage gaps in `docs/BENCHMARKS.md`; do not extrapolate local or WSL results.

Local disposable tests are allowed. USB/HDD write matrices remain deferred until approved and require a fresh volume check, total-write preview and explicit approval. If hardware validation is blocked, continue only independent local work.

## 7. PROJECT_STATUS.md update contract

Keep one concise live status (preferably 50–100 lines), separate from historical details:

- Current phase and task; last verified checkpoint and working-tree state.
- Completed checklist criteria and link to PLAN.md section; remaining tasks and blockers.
- Latest test results (actual counts/commands) and benchmark medians/ranges/report paths.
- Decisions and rejected strategies with evidence; known safety and platform limitations.
- Exact next action, required user approval if any, and handoff notes for a fresh session.

Update after every meaningful checkpoint, not every file edit. Mark PLAN.md checkboxes only for verified criteria. If the plan changes, record why. Keep raw evidence and historical decisions available without loading them in every session.
