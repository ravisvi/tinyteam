"""Unit tests for JUnit XML and visual diff PR report formatting."""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from summarize_test_report import format_pr_report, parse_junit_directory  # noqa: E402


class SummarizeTestReportTest(unittest.TestCase):
    """Tests JUnit XML parsing and Markdown PR verification report rendering."""

    def test_parse_junit_directory_aggregates_multiple_suites(self) -> None:
        """Aggregates tests, failures, errors, and skipped counts across XML files."""
        with tempfile.TemporaryDirectory() as tmp:
            junit_dir = Path(tmp)
            (junit_dir / "TEST-SuiteA.xml").write_text(
                '<testsuite name="A" tests="12" failures="0" errors="0" skipped="1"/>',
                encoding="utf-8",
            )
            (junit_dir / "TEST-SuiteB.xml").write_text(
                '<testsuite name="B" tests="8" failures="1" errors="0" skipped="0"/>',
                encoding="utf-8",
            )
            summary = parse_junit_directory(junit_dir)
            self.assertEqual(summary.suites, 2)
            self.assertEqual(summary.tests, 20)
            self.assertEqual(summary.failures, 1)
            self.assertEqual(summary.skipped, 1)

    def test_format_pr_report_includes_inline_visual_diff_images(self) -> None:
        """Includes status badge, changed screen table, and artifact URL image markdown."""
        with tempfile.TemporaryDirectory() as tmp:
            junit_dir = Path(tmp)
            (junit_dir / "TEST-Ok.xml").write_text(
                '<testsuite name="Ok" tests="5" failures="0" errors="0" skipped="0"/>',
                encoding="utf-8",
            )
            junit = parse_junit_directory(junit_dir)
            diff_summary = {
                "total_screens": 2,
                "changed_screens": 1,
                "screens": [
                    {"screen": "today", "status": "matched", "diff_percent": 0.0, "composite_file": None},
                    {"screen": "strength", "status": "changed", "diff_percent": 4.2, "composite_file": "strength_diff.png"},
                ],
            }
            md = format_pr_report(junit, diff_summary, "https://raw.githubusercontent.com/ravisvi/fit/tinyteam-artifacts/pr-1")
            self.assertIn("`PASS`", md)
            self.assertIn("`strength`", md)
            self.assertIn("![strength diff](https://raw.githubusercontent.com/ravisvi/fit/tinyteam-artifacts/pr-1/strength_diff.png)", md)


if __name__ == "__main__":
    unittest.main()
