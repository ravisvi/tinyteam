"""Unit tests for TinyTeam token spend and human-feedback effectiveness dashboard."""

from __future__ import annotations

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from update_metrics_dashboard import aggregate_metrics, render_dashboard_markdown  # noqa: E402


class MetricsDashboardTest(unittest.TestCase):
    """Tests per-agent token aggregation, human pushbacks, and human comment counting."""

    def test_aggregate_metrics_tracks_human_pushbacks_and_ignores_bot_comments(self) -> None:
        """Distinguishes real human review comments and pushbacks from bot telemetry."""
        usage = [
            {"agent": "code_qa", "input_tokens": 10000, "output_tokens": 1200, "estimated_usd": 0.04},
            {"agent": "developer", "input_tokens": 25000, "output_tokens": 5000, "estimated_usd": 0.12},
        ]
        items = [
            {
                "labels": [{"name": "agent:code-qa"}, {"name": "state:approved"}],
                "state": "CLOSED",
                "stateReason": "COMPLETED",
                "comments": [
                    {"author": {"login": "github-actions[bot]"}, "body": "Triager approved"},
                    {"author": {"login": "ravisvi"}, "body": "Good catch!"},
                ],
            },
            {
                "labels": [{"name": "agent:code-qa"}, {"name": "human:pushback"}],
                "state": "CLOSED",
                "stateReason": "NOT_PLANNED",
                "comments": [
                    {"author": {"login": "ravisvi"}, "body": "<!-- tinyteam-telemetry -->"},
                ],
            },
            {
                "isPullRequest": True,
                "labels": [{"name": "agent:developer"}],
                "state": "MERGED",
                "merged": True,
                "comments": [],
            },
        ]
        metrics = aggregate_metrics(usage, items)
        self.assertEqual(metrics["code_qa"].filed_count, 2)
        self.assertEqual(metrics["code_qa"].triager_approved_count, 1)
        self.assertEqual(metrics["code_qa"].human_pushback_count, 1)
        self.assertEqual(metrics["code_qa"].human_commented_count, 1)
        self.assertEqual(metrics["developer"].pr_merged_count, 1)

        md = render_dashboard_markdown(metrics, monthly_budget_usd=5.0)
        self.assertIn("`$0.16` / `$5.00` monthly cap", md)
        self.assertIn("Total Human Pushbacks Tracked:** `1`", md)
        self.assertIn("Total Human-Commented Issues/PRs:** `1`", md)


if __name__ == "__main__":
    unittest.main()
