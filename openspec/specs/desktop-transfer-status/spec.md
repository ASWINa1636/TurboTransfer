# desktop-transfer-status Specification

## Purpose

Defines accessible transfer controls and truthful progress feedback during planning and prolonged storage operations.

## Requirements

### Requirement: Responsive transfer status
The desktop application SHALL keep controls responsive and show elapsed waiting time during prolonged storage operations without inventing throughput samples.

#### Scenario: Prolonged stall
- **WHEN** native storage work stops reporting progress for at least two seconds
- **THEN** the GUI retains useful graph history, shows a waiting state and marks ETA unavailable or recalculating

#### Scenario: Planning failure
- **WHEN** planning fails
- **THEN** the GUI leaves inspecting state, explains the failure and disables transfer start

### Requirement: Accessible controls and identity
The desktop application SHALL retain accessible configuration controls, appropriate focus scrolling and its application icon in Windows desktop chrome.

#### Scenario: Default window size
- **WHEN** the application opens at its default size
- **THEN** Smart Configuration controls remain reachable
