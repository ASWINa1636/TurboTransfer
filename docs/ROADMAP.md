# Roadmap

## Current phase · Release Candidate `v1.0.0-rc.2` locally complete (GitHub publication on hold)

Phases 1–9B, OpenSpec `2026-12-18-phase-9b-stabilization-rc2` (archived), Phase 7 local sustained validation (`256 MiB`–`10 GiB` + 2.03 GiB MP4), approved RC1 USB Option A & Confirmation Set 1 (`build/usb-option-a/report.json`, `build/usb-confirm-set1/report.json`), and `v1.0.0-rc.2` Windows/Linux packaging (`build/release-rc2/`, `LICENSE`, `THIRD_PARTY_NOTICES.md`, `.github/workflows/ci.yml`, `docs/RELEASE_CHECKLIST.md`) are complete locally. V1 `backend/transfer.cpp` SHA-256 remains unchanged.

## Next action

Create the reviewed local Git commit and leave GitHub publication on hold until the repository owner resolves historical-commit privacy concerns. Remaining external gaps in [RELEASE_CHECKLIST.md](RELEASE_CHECKLIST.md) are separate clean-machine smoke verification, bare-metal Linux/HDD hardware, and any future approved physical USB validation.

## Deferred hardware validation

USB reverse, physical HDD, native Linux device and sustained workloads remain Phase 7 tasks. Any USB/HDD write matrix needs a fresh volume check, total-write preview and explicit approval. Do not extrapolate the NTFS local screen to USB/exFAT.

## Later isolated experiments

1. Direct I/O and asynchronous modes on approved physical devices, with alignment and fallback recorded.
2. Optional compression only as explicit format or transparent filesystem feature; deferred until workload evidence justifies it. Report logical and physical rates separately and verify restored bytes. Never silently change ordinary copy format.
3. Promote any strategy only after repeatable target-storage throughput/resource results and passing integrity/safety tests.
4. Phase 6B supplies local transfer history, themes, completion statistics and read-only device inspection, with Windows and WSLg GUI tests. Phase 6C supplies branding, the dynamic Pause/Resume control and paused-time accounting. Packaging remains in Phase 8.

Historical decisions and results: [Phase 1](history/phase-1.md), [Phase 2A](history/phase-2a.md), [Phase 2B](history/phase-2b.md), [Phase 2C](history/phase-2c.md), [Phase 2D](history/phase-2d.md), [Phase 3](history/phase-3.md), [Phase 4](history/phase-4.md), [Phase 5](history/phase-5.md), [Phase 6](history/phase-6.md), [Phase 6B](history/phase-6b.md), [Phase 6C](history/phase-6c.md), [Phase 7](history/phase-7.md), [Phase 8](history/phase-8.md).

