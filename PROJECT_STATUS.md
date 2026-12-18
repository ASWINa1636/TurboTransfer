# TurboTransfer project status

## Current phase: `v1.0.0-rc.2` locally complete and committed (GitHub publication on hold)

Updated 2026-12-18. Phase 9B stabilization, OpenSpec change `phase-9b-stabilization-rc2` (archived under `openspec/changes/archive/2026-12-18-phase-9b-stabilization-rc2/`), `v1.0.0-rc.2` Windows/Linux packaging, privacy audit of current files, and final local acceptance verification are complete. Public GitHub push/release remains on hold pending repository-owner review of personal email/paths/USB identifiers embedded in historical commits (`5aa554a`..`965b2b2`).

Index: [README](README.md), [CHANGELOG](CHANGELOG.md), [INSTALL](docs/INSTALL.md), [RELEASE_NOTES_v1.0.0-rc.2](docs/RELEASE_NOTES_v1.0.0-rc.2.md), [RELEASE_CHECKLIST](docs/RELEASE_CHECKLIST.md), [ARCHITECTURE](docs/ARCHITECTURE.md), [BENCHMARKS](docs/BENCHMARKS.md), [ROADMAP](docs/ROADMAP.md), [Phase 9B history](docs/history/phase-9b.md), [Verification ledger](docs/qa/PHASE9B_VERIFICATION_LEDGER.md).

## Verified `v1.0.0-rc.2` acceptance evidence

- **V1 reference**: `backend/transfer.cpp` SHA-256 unchanged (`2BD9B0F6E3761DC02D8ED642C232C8D0E2F9A8768D03F4E5B7EC46BFDA8927CA`).
- **Windows Release (`build/phase9b-native`)**: CTest **31/31 passed** (`35.30s`), including native engine, `reliable_unit`, `engine_unit`, `adaptive_unit`, `smart_unit`, `python_bindings`, `python_controller`, `python_dashboard`, and `python_gui`. Extension `turbotransfer.cp314-win_amd64.pyd` SHA-256: `B5C7D9FA2D07433C75D8DD9C5D6F5E946C681CF8FD656B72C4A66209AFDF878D`.
- **Phase 9B & RC2 QA suites (`tests/qa/`)**: **33 passed, 1 skipped** (`test_phase9b_contract.py` 7/7, `test_qa_rc2_repairs.py` 4/4, `test_qa_packaging.py` 8/8, `test_qa_native_and_controller.py` 14 passed / 1 expected RC1-probe skip). Packaged Windows desktop automation (`test_01`–`test_05`, including controlled 10 s storage stall telemetry in `build/qa-rc2-final-junit.xml`) passed on `TurboTransfer-1.0.0-rc.2-win-x64.exe`.
- **Prior unchanged-code RC2 matrix (`docs/qa/PHASE9B_VERIFICATION_LEDGER.md`)**: Windows Debug **27/27**, Linux native **31/31**, Linux Python extension **33 passed / 1 headless skip** (+ focused controller rerun), ASan+UBSan **31/31**, TSan **31/31**.
- **OpenSpec**: `openspec validate --all --strict` passed **4/4** (`desktop-transfer-status`, `release-compatibility`, `transfer-planning`, `transfer-reliability`).

## Release artifacts (`build/release-rc2/`)

- `TurboTransfer-1.0.0-rc.2-win-x64.exe`: `14,883,574` bytes, SHA-256 `6B7E83F489F9660EDA5BB05A5BF3A66167BA34B1C2D1F3131DA0CDBE8B208518` (external-dir `--self-check` passed).
- `turbotransfer-1.0.0-rc.2-linux-x86_64.tar.gz`: `621,214` bytes, SHA-256 `0490073C97C0D9DA07505796BBF9CC233C592760D1A846EDF3E078E6CE24B979` (`33` staged files, Linux stage smoke passed; bare-metal Linux desktop remains unverified).

## Remaining external gaps & next action

- **Open external coverage**: Separate clean-machine smoke execution, bare-metal Linux desktop/storage, physical HDD/external SSD, and any future approved physical USB campaign.
- **Next action**: Repository is committed locally and ready; obtain explicit owner authorization on historical-commit privacy before creating a remote, pushing, tagging `v1.0.0-rc.2`, or publishing.
