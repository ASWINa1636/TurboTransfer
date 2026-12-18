# TurboTransfer `v1.0.0-rc.1` — QA Summary

**Campaign date**: 2026-12-12  
**Baseline tested**: `build/release-rc1/TurboTransfer-1.0.0-rc.1-win-x64.exe` (`14,837,257` bytes, SHA-256 `8483CF6A5216F6B741A9A5471FE470EF07D96B8E6F0F87BC1AB9595CC50B9DA2`)  
**Policy**: Discovery-first QA — zero production files modified, zero physical USB writes performed.

## Executive Verdict & Release Recommendation

**Recommendation: Hold public `v1.0.0-rc.1` release for one targeted UI/telemetry polish pass (`v1.0.0-rc.2`), then re-verify.**

- **Data integrity & stability**: **Strong.** Zero P0 (data loss/corruption/unsafe overwrite) and zero P1 (crash/deadlock/broken core transfer) defects were found across black-box packaged desktop testing, native/controller functional matrices, Hypothesis fuzzing, and 10-transfer/5-transfer leak checks.
- **Usability & telemetry blockers**: Four **P2 Medium** bugs materially affect real user experience on Windows and slow USB transfers (`BUG-001` entry focus scrolling off-screen, `BUG-002` generic Tk title-bar icon, `BUG-003` graph collapsing to a single `~21.4 KiB/s` dot after a long flush stall, `BUG-004` blank current speed/ETA during `>=2 s` stalls). All four have confirmed, small, surgical root causes and should be fixed before public release.

## Test Execution Totals (`build/qa/results.json`, `build/qa/junit.xml`, `build/qa/report.html`)

| Suite | Runner | Passed | Failed | Skipped | Notes |
|---|---|---:|---:|---:|---|
| Packaging & PE/icon inspection (`tests/qa/test_qa_packaging.py`) | `build/qa-venv` pytest | 6 | 1 | 0 | Expected failure reproducing `BUG-002` (`WM_GETICON`) |
| Native, controller, concurrency & Hypothesis (`tests/qa/test_qa_native_and_controller.py`) | `build/qa-venv` pytest + hypothesis | 15 | 0 | 0 | Includes probes reproducing `BUG-002`–`BUG-006` |
| Black-box desktop packaged `.exe` (`tests/qa/test_qa_desktop.py`) | `build/qa-venv` pytest + pyautogui/pywinauto | 5 | 0 | 0 | 14 screenshots captured; confirmed `BUG-001`, `BUG-002`, `BUG-005`, `BUG-007` |
| **Total QA discovery tests** | | **26** | **1** | **0** | **`27` executed** (`build/qa/report.html`, `results.json`, `junit.xml`) |

*(Prior unmodified RC1 regression suites already verified on the same baseline: Windows Release `31/31`, Windows Debug `27/27`, Linux+WSLg `35/35`, ASan+UBSan `31/31`, TSan `31/31`, harness `11/11` Win/Linux.)*

## Confirmed Bugs by Severity

| Severity | Count | Bug IDs |
|---|---:|---|
| P0 Critical | 0 | — |
| P1 High | 0 | — |
| P2 Medium | 4 | `BUG-001` (focus auto-scroll), `BUG-002` (title-bar icon), `BUG-003` (graph stall collapse), `BUG-004` (blank speed/ETA on stall) |
| P3 Low | 3 | `BUG-005` (Explorer visibility of `.part`/`.state`/`.state.lock`), `BUG-006` (native `plan_transfer` reserved names), `BUG-007` (`Smart configuration` below fold) |

Full reproduction steps, root causes, and evidence: [BUG_REPORT.md](BUG_REPORT.md).

## Performance, Resource & Stress Observations

- **Packaged desktop startup & idle (`test_01_startup_icon_bounds_and_idle_cpu`)**: startup `1822.0 ms` (single-file PyInstaller extraction + Tk init), idle CPU `0.0%`, RSS `44.3 MiB`, threads `9`, handles `235`, shutdown `591.0 ms`.
- **Packaged desktop interactivity**: tab switch `268.5–302.9 ms` (including click+focus), compact resize `357.8 ms` (`850x625`), 1.5 GiB live copy average `236.5 MiB/s` (sampled peak `531.3 MiB/s`), Pause `520.5 ms`, Resume `543.8 ms`, Cancel `766.0 ms`.
- **Leak & stress checks**:
  - 10 sequential native/controller transfers: RSS `67.55 -> 67.55 MiB` (`+0.0 MiB`), threads `1 -> 1`, handles `214 -> 214`.
  - 5 sequential packaged desktop transfers: RSS `49.6–53.46 MiB`, threads `[10,10,10,10,10]`, handles `[248,248,248,248,248]`.
  - Hypothesis fuzzing (`@seed(20261212)` 20 filename/size runs, `@seed(20261213)` 20 state-machine runs): 0 failures, 0 data corruption, 0 deadlocks.

## Recommended Bug-Fix Priority Order (for next implementation pass)

1. **`BUG-002` (P2)** — Direct `root.iconbitmap(str(icon_file))` on Windows (`ui/app.py:113-122`). Trivial 2-line fix.
2. **`BUG-001` (P2)** — Restrict `ScrollPage.show_focus` (`ui/widgets.py:131-140`) to leaf focusable widgets clipped outside the viewport. High UX impact.
3. **`BUG-003` + `BUG-004` (P2)** — Show `"Flushing / waiting on device…"` during `>=2 s` stalls instead of blanking speed/ETA (`ui/app.py:1077-1080`), reset rate tracking across checkpoint flushes (`backend/reliable.cpp:1303-1305`, `ui/controller.py:674`), and retain recent graph points across long stall gaps (`ui/widgets.py:248,257`).
4. **`BUG-006` (P3)** — Validate Win32 reserved/invalid destination filenames in `backend/engine.cpp:183` to match `ui/controller.py:destination_path()`.
5. **`BUG-007` (P3)** — Tighten vertical spacing on the `Transfer` tab so `Smart configuration` fits cleanly above the fold at `1090x800`.
6. **`BUG-005` (P3, optional)** — Consider `FILE_ATTRIBUTE_HIDDEN` on `.part`/`.state`/`.state.lock` on Windows, carefully clearing it upon publication.

## Artifact Locations

- Reports: `build/qa/report.html`, `build/qa/results.json`, `build/qa/junit.xml`
- Logs: `build/qa/logs/` (`infra_venv.log`, `infra_pe_archive.log`, `infra_pe_inspect.log`, `infra_packaging_pytest.log`, `native_pytest.log`, `desktop_qa.log`)
- Screenshots: `build/qa/screenshots/` (`01_initial_dark.png` through `13_close_confirm_dialog.png`, `02_titlebar_icon.png`, `probe_titlebar.png`)
- Docs: [BUG_REPORT.md](BUG_REPORT.md), [TEST_MATRIX.md](TEST_MATRIX.md), [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md)
