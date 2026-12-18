# Proposal

## Why

Phase 9B repairs eight confirmed defects and prepares RC2 after the USB slowdown investigation. The current implementation needs integrated verification and package provenance before it can be treated as release ready.

## What Changes

- Verify and complete native planning compatibility, cancellation, Windows staging visibility and destination validation.
- Verify and complete GUI layout, icon, scrolling, stall telemetry and planning error handling.
- Validate native operation timings, resume hashing, transfer integrity and packaged Windows and Linux behavior.
- Record evidence in a persistent verification ledger and produce local RC2 artifacts.

## Capabilities

### New Capabilities

- `transfer-planning`: Compatible, cancellable planning with explicit native API identity.
- `transfer-reliability`: Safe staging, destination validation, integrity, and measurable native phases.
- `desktop-transfer-status`: Responsive GUI controls and truthful progress during storage stalls.
- `release-compatibility`: Packages that include the matching native extension and pass isolated startup checks.

### Modified Capabilities

None. The project has no existing OpenSpec capability specs.

## Impact

Affected areas are `backend/`, `ui/`, `tests/`, `packaging/`, local benchmarks and release documentation. Existing Phase 9B implementation is preserved and verified incrementally. Physical USB writes and publication are outside this change.
