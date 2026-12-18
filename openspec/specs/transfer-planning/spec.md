# transfer-planning Specification

## Purpose

Defines reliable native transfer planning and the compatibility contract used by the desktop application.

## Requirements

### Requirement: Compatible cancellable planning
The application SHALL identify its native planning API version and support automatic planning with a cancellation callback.

#### Scenario: Automatic planning
- **WHEN** a valid source and destination are supplied with automatic chunk selection
- **THEN** planning returns a valid plan with a positive effective chunk size and an actual strategy

#### Scenario: Planning cancellation
- **WHEN** cancellation is requested during planning
- **THEN** planning stops safely without starting a transfer

#### Scenario: Incompatible extension
- **WHEN** an older native extension is loaded
- **THEN** the GUI shows a concise diagnostic including module path and required API version
