#!/usr/bin/env python3
"""Parse JUnit XML test results and visual diff summaries into PR Markdown."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional
import xml.etree.ElementTree as ET


@dataclass(frozen=True)
class JUnitSummary:
    """Aggregated counts across all JUnit XML test suite files.

    Args:
        suites: Total XML test suite files parsed.
        tests: Total test cases executed.
        failures: Count of assertion failures.
        errors: Count of unhandled test errors.
        skipped: Count of skipped tests.
    """

    suites: int
    tests: int
    failures: int
    errors: int
    skipped: int


def parse_junit_directory(junit_dir: Path) -> JUnitSummary:
    """Aggregate ``TEST-*.xml`` files inside ``junit_dir``.

    Args:
        junit_dir: Directory containing JUnit XML output files.
    """
    if not junit_dir.exists():
        return JUnitSummary(0, 0, 0, 0, 0)
    xml_files = sorted(junit_dir.glob("TEST-*.xml"))
    tests = failures = errors = skipped = 0
    for xml_file in xml_files:
        root = ET.parse(xml_file).getroot()
        tests += int(root.attrib.get("tests", 0))
        failures += int(root.attrib.get("failures", 0))
        errors += int(root.attrib.get("errors", 0))
        skipped += int(root.attrib.get("skipped", 0))
    return JUnitSummary(len(xml_files), tests, failures, errors, skipped)


def load_visual_diff_summary(diff_summary_path: Optional[Path]) -> Optional[Dict[str, Any]]:
    """Load ``summary.json`` emitted by ``visual_diff.py``, if present.

    Args:
        diff_summary_path: Optional path to ``summary.json``.
    """
    if diff_summary_path is None or not diff_summary_path.is_file():
        return None
    return json.loads(diff_summary_path.read_text(encoding="utf-8"))


def format_pr_report(
    junit: JUnitSummary,
    visual_diff: Optional[Dict[str, Any]] = None,
    artifact_base_url: str = "",
) -> str:
    """Render a clean GitHub-flavored Markdown test & visual-diff report for PR bodies.

    Args:
        junit: Aggregated :class:`JUnitSummary`.
        visual_diff: Optional parsed ``summary.json`` dictionary from ``visual_diff.py``.
        artifact_base_url: Optional raw GitHub URL prefix on ``tinyteam-artifacts`` for inline PNGs.
    """
    status_badge = "PASS" if (junit.failures == 0 and junit.errors == 0 and junit.tests > 0) else "FAIL"
    lines: List[str] = [
        "### Automated Verification Report",
        "",
        "| Metric | Value |",
        "| :--- | :--- |",
        f"| **Test Status** | `{status_badge}` |",
        f"| **Suites / Tests** | {junit.suites} suites / {junit.tests} tests |",
        f"| **Failures / Errors / Skipped** | {junit.failures} / {junit.errors} / {junit.skipped} |",
    ]
    if visual_diff is not None:
        lines.extend(_format_visual_diff_section(visual_diff, artifact_base_url))
    return "\n".join(lines) + "\n"


def _format_visual_diff_section(
    visual_diff: Dict[str, Any],
    artifact_base_url: str,
) -> List[str]:
    """Build Markdown table and inline Before|After|Diff image links from ``visual_diff``.

    Args:
        visual_diff: Parsed ``summary.json`` dictionary.
        artifact_base_url: Optional raw URL prefix hosting generated composite PNGs.
    """
    screens = visual_diff.get("screens", [])
    total = visual_diff.get("total_screens", len(screens))
    changed = visual_diff.get("changed_screens", 0)
    lines = [
        f"| **UI Visual Diffs** | {changed} changed / {total} checked |",
        "",
    ]
    changed_screens = [s for s in screens if s.get("status") != "matched"]
    if not changed_screens:
        lines.append("All rendered UI screens matched golden snapshots.")
        return lines
    lines.extend([
        "#### UI Visual Changes (Before | After | Pixel Diff)",
        "",
        "| Screen | Status | Pixel Diff % |",
        "| :--- | :--- | :--- |",
    ])
    base = artifact_base_url.rstrip("/")
    for screen in changed_screens:
        lines.append(f"| `{screen['screen']}` | `{screen['status']}` | {screen['diff_percent']}% |")
    if base:
        lines.append("")
        for screen in changed_screens:
            composite = screen.get("composite_file")
            if composite:
                lines.append(f"![{screen['screen']} diff]({base}/{composite})")
    return lines


def main(argv: Optional[List[str]] = None) -> int:
    """CLI entrypoint generating a Markdown PR verification report.

    Args:
        argv: Optional command-line arguments (defaults to ``sys.argv[1:]``).
    """
    parser = argparse.ArgumentParser(description="Generate PR Markdown from JUnit XML and UI diffs.")
    parser.add_argument("--junit-dir", required=True, help="Directory with TEST-*.xml files.")
    parser.add_argument("--diff-summary", default="", help="Optional path to visual_diff summary.json.")
    parser.add_argument("--artifact-base-url", default="", help="Optional URL prefix for inline diff PNGs.")
    parser.add_argument("--out", default="", help="Optional output Markdown path (prints to stdout if empty).")
    args = parser.parse_args(argv)

    junit = parse_junit_directory(Path(args.junit_dir))
    diff_path = Path(args.diff_summary) if args.diff_summary else None
    report = format_pr_report(junit, load_visual_diff_summary(diff_path), args.artifact_base_url)
    if args.out:
        Path(args.out).write_text(report, encoding="utf-8")
    else:
        print(report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
