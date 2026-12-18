# transfer-reliability Specification

## Purpose

Defines safe transfer publication and observability of native work across supported storage strategies.

## Requirements

### Requirement: Safe Windows staging and destination names
The engine SHALL reject invalid Windows destination names and keep temporary transfer artifacts hidden while preserving visibility of published files.

#### Scenario: Reserved name
- **WHEN** a destination uses a reserved or invalid Windows filename
- **THEN** planning rejects the destination before transfer

#### Scenario: Publication
- **WHEN** a transfer completes
- **THEN** the final file is visible and staging artifacts are removed

### Requirement: Measured native transfer phases
The engine SHALL report available read, write, checkpoint, flush, verification and publication durations without charging one phase to another.

#### Scenario: Resume transfer
- **WHEN** a resume-enabled transfer completes
- **THEN** checkpoint and hashing durations are separately available and destination bytes match the source
