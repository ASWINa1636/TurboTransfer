# Design

## Context

Phase 9B code already contains native, GUI and packaging repairs. RC1's packaged extension accepts the cancellation argument, while older local extensions reject it. Existing Release native evidence covers 31 passing tests for its recorded build.

## Goals / Non-Goals

**Goals:** Preserve existing implementation, verify each defect against its build identity, measure local integrity and resume performance, and package compatible RC2 artifacts.

**Non-Goals:** Physical USB writes, V1 baseline edits, public release or clean-machine certification.

## Decisions

- Use `API_VERSION=2` and an exact planning probe to detect incompatible extensions. A Python exception catch alone would conceal module provenance.
- Preserve the existing checkpoint interval and separately time native phases. Resume hashing optimization requires checksum-verified local benchmarks.
- Use an appendable verification ledger keyed by task, test, artifact and source identity. Reuse passing evidence until relevant code changes invalidate it.
- Keep the desktop agent exclusive and run performance transfers sequentially.

## Risks / Trade-offs

- Windows caching can distort short speed runs. Record final flush and repeated integrity-checked results.
- WSL validates Linux behavior in a virtualized environment. Record external validation as open.
- Source changes after a test may invalidate it. Compare source and build timestamps and rerun only affected checks.
