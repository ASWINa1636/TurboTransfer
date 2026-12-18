# Phase 2A · Cross-volume benchmark suite

## Harness

`benchmarks/hardware.py` supports separate directories, both directions, configurable sizes/runs, preview-only preflight, Windows Robocopy and /J, and Linux cp. It generates one random source per size on the origin volume, flushes and verifies it, then reuses it. Timing includes process startup, copy, final file flush/close and publication. Hash verification and cleanup are outside timing. JSON, trial CSV and summary CSV include median/min/max. Preflight checks volume identity, writability, free space and FAT size limits. Private run directories and exclusive names constrain cleanup to generated data.

## USB identification

Observed removable USB as exFAT, disk size 126,694,195,200 bytes, model `<redacted-usb-model>`, volume ID `\\?\Volume{<redacted-usb-guid>}\`. Identity can change after reconnect. Confirm physical device before writes. No USB data was written during harness development.

## Reports and verification

- Windows laptop smoke: `build/hardware-mweochqi`, 12 verified 4 MiB trials.
- Linux WSL smoke: `build/hardware-a05bbkpk`, 8 verified 4 MiB trials.
- Windows engine 9/9, Linux engine 10/10, harness 8/8 on each OS.
- USB, HDD and 10 GiB suites remain unrun.

## Measurement limits

Source preparation/hash warms caches. Later buffered reads may come from RAM. OS/device caches affect flush; thermal, firmware and background I/O affect throughput. A run-level rate does not establish cold physical reads or power-loss survival. USB writes need explicit approval.
