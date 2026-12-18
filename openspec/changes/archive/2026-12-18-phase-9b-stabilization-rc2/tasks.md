# Tasks

## 1. Recover implementation and API compatibility

- [x] 1.1 Record recovered BUG-001 through BUG-008 status and build identities in the verification ledger, verified by evidence paths.
- [x] 1.2 Verify API_VERSION=2, automatic/manual planning, cancellation and stale extension diagnostics with the Phase 9B contract tests.

## 2. Native reliability and performance

- [x] 2.1 Verify BUG-005 staging visibility and BUG-006 destination name rejection with targeted native tests.
- [x] 2.2 Verify read, write, checkpoint, flush, verification and publication timing fields using local fixtures.
- [x] 2.3 Benchmark resume hashing and completed transfers on local storage with independent SHA-256 checks, recording evidence.

## 3. Desktop behavior

- [x] 3.1 Verify BUG-001 through BUG-004 and BUG-007 with targeted GUI tests including 2, 10, 30 and 60 second stalls.
- [x] 3.2 Verify packaged GUI planning errors, graph, speed, ETA and responsiveness with desktop automation and screenshots.

## 4. Integrated RC2 gate

- [x] 4.1 Run one integrated Windows Debug and Release native, Python binding and controller campaign and record results.
- [x] 4.2 Run Linux native and relevant sanitizer tests and record results.
- [x] 4.3 Verify supported strategies, fallback, pause/resume, cancellation, verification and final local performance with SHA-256.
- [x] 4.4 Build and smoke-test Windows and Linux RC2 packages, prove native API compatibility, and generate SHA256SUMS.txt.
- [x] 4.5 Update PLAN.md, PROJECT_STATUS.md, CHANGELOG.md, release checklist, QA and benchmark reports with measured results and external limitations.

## Workflow follow-up

- Archive this change only after all acceptance criteria pass.
