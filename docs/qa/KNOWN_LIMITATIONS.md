# TurboTransfer `v1.0.0-rc.1` — Known Limitations (QA Campaign)

- **Physical USB writes excluded from QA**: No additional physical USB/HDD write tests were performed during this QA campaign; USB stall behavior was reproduced via controlled probes and local fixtures.
- **Single-display scaling**: Desktop QA ran on one Windows 11 display; live multi-monitor mixed-DPI transitions (`100%`/`125%`/`150%`) were not exercised.
- **Host isolation vs clean VM**: Packaged `.exe` tests ran in an isolated temp directory with cleared `PYTHONPATH`/`TURBO_PYTHON_DIR` and isolated `LOCALAPPDATA` on the development host, not on a separate clean Windows machine.
- **Metadata scope**: Copies preserve file bytes and directory structure only (no timestamps, ACLs, ownership, or alternate data streams).
- **Prefix hash vs verification**: Checkpoint prefix hashing uses FNV-1a 64-bit (fast corruption detection, not cryptographic); exact byte verification (`verify=True`) is the integrity gate.
- **Unclaimed staging preservation**: Cleanup intentionally preserves unclaimed legacy V1/probe `.part` files and active/valid checkpoints.
- **Hardware coverage gaps**: Physical spinning HDD, external USB SSD/HDD, and bare-metal non-WSL Linux storage remain unverified.
