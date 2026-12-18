# release-compatibility Specification

## Purpose

Defines native extension provenance and startup compatibility for locally assembled release packages.

## Requirements

### Requirement: Matching packaged native extension
RC2 packages SHALL include one compatible native extension and pass an isolated startup and planning check.

#### Scenario: Windows package
- **WHEN** the Windows executable is assembled
- **THEN** its embedded extension hash matches the selected build module and the GUI self-check passes

#### Scenario: Linux package
- **WHEN** the Linux package is staged
- **THEN** its extension matches the Python ABI and supports the required planning API
