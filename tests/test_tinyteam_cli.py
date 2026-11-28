"""Unit tests for TinyTeam on-demand CLI priority ranking, owner-issue triage detection, and JSON parsing."""

from __future__ import annotations

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tinyteam_cli import (  # noqa: E402
    issue_priority_rank,
    needs_owner_or_queue_triage,
    parse_triage_json,
)


class TinyTeamCliTest(unittest.TestCase):
    """Tests owner-raised triage pickup, priority sorting, and Gemini JSON verdict parsing."""

    def test_owner_raised_unlabeled_issue_is_picked_up_while_dashboard_and_backlog_skipped(self) -> None:
        """Owner issues without labels enter triage; dashboard and backlog issues are skipped."""
        owner_fr = {"number": 9, "author": {"login": "ravisvi"}, "labels": []}
        dashboard = {"number": 8, "author": {"login": "ravisvi"}, "labels": [{"name": "tinyteam:dashboard"}]}
        backlog = {"number": 1, "author": {"login": "ravisvi"}, "labels": [{"name": "scope:backlog"}]}
        agent_queued = {"number": 10, "author": {"login": "bot"}, "labels": [{"name": "state:needs-triage"}]}
        external_unlabeled = {"number": 11, "author": {"login": "stranger"}, "labels": []}

        self.assertTrue(needs_owner_or_queue_triage(owner_fr, "ravisvi"))
        self.assertFalse(needs_owner_or_queue_triage(dashboard, "ravisvi"))
        self.assertFalse(needs_owner_or_queue_triage(backlog, "ravisvi"))
        self.assertTrue(needs_owner_or_queue_triage(agent_queued, "ravisvi"))
        self.assertFalse(needs_owner_or_queue_triage(external_unlabeled, "ravisvi"))

    def test_issue_priority_rank_orders_p0_before_p1_and_owner_before_agent(self) -> None:
        """P0 ranks ahead of P1; within equal priority, owner issues rank before agent issues."""
        p0_agent = issue_priority_rank(["priority:P0"], "bot", "ravisvi")
        p1_owner = issue_priority_rank(["priority:P1"], "ravisvi", "ravisvi")
        p1_agent = issue_priority_rank(["priority:P1"], "bot", "ravisvi")
        unlabeled = issue_priority_rank([], "bot", "ravisvi")
        self.assertLess(p0_agent, p1_owner)
        self.assertLess(p1_owner, p1_agent)
        self.assertLess(p1_agent, unlabeled)

    def test_parse_triage_json_strips_markdown_fences(self) -> None:
        """Parses JSON verdicts wrapped in ```json fences cleanly."""
        raw = '```json\n{"verdict": "APPROVE", "priority": "priority:P1", "size": "size:M"}\n```'
        parsed = parse_triage_json(raw)
        self.assertEqual(parsed["verdict"], "APPROVE")
        self.assertEqual(parsed["priority"], "priority:P1")


if __name__ == "__main__":
    unittest.main()
