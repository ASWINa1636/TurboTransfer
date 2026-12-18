#!/usr/bin/env python3
"""Aggregate QA suite outputs into build/qa/{results.json,junit.xml,report.html}."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import html
import json
from pathlib import Path
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
QA_DIR = ROOT / "build" / "qa"


def load_json_if_exists(path: Path) -> dict | None:
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def parse_junit(junit_path: Path) -> list[dict[str, object]]:
    if not junit_path.is_file():
        return []
    tree = ET.parse(junit_path)
    cases: list[dict[str, object]] = []
    for tc in tree.getroot().iter("testcase"):
        status = "passed"
        message = ""
        detail = ""
        failure = tc.find("failure")
        error = tc.find("error")
        skipped = tc.find("skipped")
        if failure is not None:
            status = "failed"
            message = failure.attrib.get("message", "")
            detail = failure.text or ""
        elif error is not None:
            status = "error"
            message = error.attrib.get("message", "")
            detail = error.text or ""
        elif skipped is not None:
            status = "skipped"
            message = skipped.attrib.get("message", "")
        cases.append(
            {
                "classname": tc.attrib.get("classname", ""),
                "name": tc.attrib.get("name", ""),
                "time_s": float(tc.attrib.get("time", "0") or 0),
                "status": status,
                "message": message,
                "detail": detail,
            }
        )
    return cases


def build_combined_junit(cases: list[dict[str, object]], out_path: Path) -> None:
    total = len(cases)
    failures = sum(1 for c in cases if c["status"] == "failed")
    errors = sum(1 for c in cases if c["status"] == "error")
    skipped = sum(1 for c in cases if c["status"] == "skipped")
    total_time = sum(float(c.get("time_s", 0.0)) for c in cases)

    suite = ET.Element(
        "testsuite",
        name="TurboTransfer-QA",
        tests=str(total),
        failures=str(failures),
        errors=str(errors),
        skipped=str(skipped),
        time=f"{total_time:.3f}",
    )
    for case in cases:
        tc = ET.SubElement(
            suite,
            "testcase",
            classname=str(case.get("classname", "qa")),
            name=str(case.get("name", "unknown")),
            time=f"{float(case.get('time_s', 0.0)):.3f}",
        )
        if case["status"] == "failed":
            node = ET.SubElement(tc, "failure", message=str(case.get("message", "")))
            node.text = str(case.get("detail", ""))
        elif case["status"] == "error":
            node = ET.SubElement(tc, "error", message=str(case.get("message", "")))
            node.text = str(case.get("detail", ""))
        elif case["status"] == "skipped":
            ET.SubElement(tc, "skipped", message=str(case.get("message", "")))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(suite).write(out_path, encoding="utf-8", xml_declaration=True)


def render_html(summary: dict[str, object], out_path: Path) -> None:
    counts = summary["counts"]
    defects = summary["defects"]
    cases = summary["cases"]
    screenshots = summary["screenshots"]
    logs = summary["logs"]

    defect_rows = "".join(
        f"<tr><td>{html.escape(str(d.get('id', '')))}</td>"
        f"<td>{html.escape(str(d.get('severity', '')))}</td>"
        f"<td>{html.escape(str(d.get('title', '')))}</td>"
        f"<td><pre>{html.escape(str(d.get('details', '')))}</pre></td></tr>"
        for d in defects
    ) or "<tr><td colspan='4'>No defects recorded.</td></tr>"

    case_rows = "".join(
        f"<tr class='{html.escape(str(c['status']))}'>"
        f"<td>{html.escape(str(c.get('suite', '')))}</td>"
        f"<td>{html.escape(str(c.get('name', '')))}</td>"
        f"<td>{html.escape(str(c.get('status', '')))}</td>"
        f"<td>{float(c.get('time_s', 0.0)):.3f}s</td>"
        f"<td>{html.escape(str(c.get('message', ''))[:240])}</td></tr>"
        for c in cases
    )

    shot_items = "".join(
        f"<li><a href='screenshots/{html.escape(s)}'>{html.escape(s)}</a></li>"
        for s in screenshots
    ) or "<li>None</li>"

    log_items = "".join(
        f"<li><a href='logs/{html.escape(l)}'>{html.escape(l)}</a></li>"
        for l in logs
    ) or "<li>None</li>"

    doc = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>TurboTransfer QA Report</title>
<style>
  body {{ font-family: Segoe UI, sans-serif; margin: 24px; background: #0f172a; color: #e2e8f0; }}
  h1, h2 {{ color: #7dd3fc; }}
  .cards {{ display: flex; gap: 16px; margin: 16px 0; flex-wrap: wrap; }}
  .card {{ background: #1e293b; padding: 12px 18px; border-radius: 8px; border: 1px solid #334155; }}
  table {{ width: 100%; border-collapse: collapse; margin: 12px 0 24px; background: #1e293b; }}
  th, td {{ border: 1px solid #334155; padding: 8px; text-align: left; vertical-align: top; }}
  th {{ background: #0b1322; }}
  tr.passed td:nth-child(3) {{ color: #4ade80; font-weight: 600; }}
  tr.failed td:nth-child(3), tr.error td:nth-child(3) {{ color: #f87171; font-weight: 600; }}
  tr.skipped td:nth-child(3) {{ color: #fbbf24; font-weight: 600; }}
  a {{ color: #38bdf8; }}
  pre {{ white-space: pre-wrap; margin: 0; font-size: 12px; }}
</style>
</head>
<body>
  <h1>TurboTransfer QA Execution Report</h1>
  <p>Generated UTC: {html.escape(str(summary['generated_utc']))}</p>
  <div class="cards">
    <div class="card">Total: <strong>{counts['total']}</strong></div>
    <div class="card">Passed: <strong>{counts['passed']}</strong></div>
    <div class="card">Failed: <strong>{counts['failed']}</strong></div>
    <div class="card">Errors: <strong>{counts['error']}</strong></div>
    <div class="card">Skipped: <strong>{counts['skipped']}</strong></div>
    <div class="card">Defects: <strong>{len(defects)}</strong></div>
  </div>
  <h2>Discovered Defects</h2>
  <table>
    <thead><tr><th>ID</th><th>Severity</th><th>Title</th><th>Details</th></tr></thead>
    <tbody>{defect_rows}</tbody>
  </table>
  <h2>Test Cases</h2>
  <table>
    <thead><tr><th>Suite</th><th>Test</th><th>Status</th><th>Duration</th><th>Message</th></tr></thead>
    <tbody>{case_rows}</tbody>
  </table>
  <h2>Screenshots</h2>
  <ul>{shot_items}</ul>
  <h2>Logs</h2>
  <ul>{log_items}</ul>
</body>
</html>
"""
    out_path.write_text(doc, encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qa-dir", type=Path, default=QA_DIR)
    args = parser.parse_args()

    qa_dir = args.qa_dir.resolve()
    qa_dir.mkdir(parents=True, exist_ok=True)

    sources = {
        "packaging": load_json_if_exists(qa_dir / "packaging_results.json"),
        "native": load_json_if_exists(qa_dir / "native_results.json"),
        "desktop": load_json_if_exists(qa_dir / "desktop_results.json"),
        "rc2_repairs": load_json_if_exists(qa_dir / "rc2_repairs_results.json"),
    }
    junits = {
        "packaging": parse_junit(qa_dir / "packaging_junit.xml"),
        "native": parse_junit(qa_dir / "native_junit.xml"),
        "desktop": parse_junit(qa_dir / "desktop_junit.xml"),
        "rc2_repairs": parse_junit(qa_dir / "rc2_repairs_junit.xml"),
    }

    cases: list[dict[str, object]] = []
    defects: list[dict[str, object]] = []
    for suite_name in ("packaging", "native", "desktop", "rc2_repairs"):
        for item in junits[suite_name]:
            item["suite"] = suite_name
            cases.append(item)
        data = sources[suite_name]
        if data:
            raw_defects = list(data.get("defects", [])) + list(data.get("findings", []))
            for d in raw_defects:
                detail_parts = []
                for field in ("details", "detail", "confirmed_cause", "repro", "evidence"):
                    val = d.get(field)
                    if val:
                        detail_parts.append(f"{field}: {val}" if field in ("repro", "evidence") else str(val))
                defects.append({
                    "suite": suite_name,
                    "id": d.get("id", ""),
                    "severity": d.get("severity", ""),
                    "title": d.get("title", ""),
                    "details": "\n".join(detail_parts),
                })
            if not junits[suite_name]:
                for t in data.get("tests", []):
                    cases.append({"suite": suite_name, **t})

    counts = {
        "total": len(cases),
        "passed": sum(1 for c in cases if c["status"] == "passed"),
        "failed": sum(1 for c in cases if c["status"] == "failed"),
        "error": sum(1 for c in cases if c["status"] == "error"),
        "skipped": sum(1 for c in cases if c["status"] == "skipped"),
    }

    screenshots = sorted(p.name for p in (qa_dir / "screenshots").iterdir()) if (qa_dir / "screenshots").is_dir() else []
    logs = sorted(p.name for p in (qa_dir / "logs").iterdir()) if (qa_dir / "logs").is_dir() else []

    summary = {
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "counts": counts,
        "defects": defects,
        "suites": {k: v for k, v in sources.items() if v is not None},
        "cases": cases,
        "screenshots": screenshots,
        "logs": logs,
    }
    (qa_dir / "results.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    build_combined_junit(cases, qa_dir / "junit.xml")
    render_html(summary, qa_dir / "report.html")
    print(json.dumps({"counts": counts, "defects": len(defects), "report": str(qa_dir / "report.html")}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
