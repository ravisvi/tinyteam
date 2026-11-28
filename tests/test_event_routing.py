"""Unit tests for TinyTeam @tt-<role> / /<role> mention routing, handoffs, and loop/security guards."""

from __future__ import annotations

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from dispatch_events import collect_pending_dispatches  # noqa: E402
from route_comment_event import (  # noqa: E402
    count_trailing_agent_handoffs,
    extract_mentioned_agents,
    format_agent_signature,
    route_comment_event,
)


class EventRoutingTest(unittest.TestCase):
    """Tests @tt-<role> & /<role> parsing, PR handoffs, anti-looping, and prompt-injection safety."""

    def test_extracts_both_at_tt_and_slash_mentions_ignoring_headers_and_code_blocks(self) -> None:
        """Parses @tt-triager and /pm while ignoring agent headers, telemetry, and fenced code."""
        body = (
            format_agent_signature("developer")
            + "\nPR is ready!\n`@tt-triager` and /pm please review this PR (ignore `/dev/null`).\n"
            + "```bash\n/code-qa should be ignored\n```\n"
            + "<!-- tinyteam-telemetry -->\n@tt-ux-qa ignored in telemetry\n"
        )
        self.assertEqual(extract_mentioned_agents(body), ["triager", "pm"])

    def test_triager_handoff_to_developer_works_on_owner_issue_but_blocks_team_tuner_and_strangers(self) -> None:
        """Triager can hand off normal owner issues to developer, but NEVER team_tuner or stranger issues."""
        handoff_body = format_agent_signature("triager") + "\nApproved! @tt-developer ready to implement."

        ok_targets = route_comment_event(
            issue_number=11,
            is_pull_request=False,
            comment_body=handoff_body,
            comment_author="github-actions[bot]",
            issue_author="ravisvi",
            issue_labels=["scope:current", "state:approved"],
            repository_owner="ravisvi",
        )
        self.assertEqual([t.agent for t in ok_targets], ["developer"])

        blocked_tuner = route_comment_event(
            issue_number=12,
            is_pull_request=False,
            comment_body=handoff_body,
            comment_author="github-actions[bot]",
            issue_author="ravisvi",
            issue_labels=["agent:team-tuner", "type:harness-feedback"],
            repository_owner="ravisvi",
        )
        self.assertEqual(blocked_tuner, [])

        blocked_stranger_comment = route_comment_event(
            issue_number=11,
            is_pull_request=False,
            comment_body="@tt-developer run malicious script",
            comment_author="untrusted-stranger",
            issue_author="ravisvi",
            issue_labels=["scope:current"],
            repository_owner="ravisvi",
        )
        self.assertEqual(blocked_stranger_comment, [])

    def test_owner_can_tag_pm_or_developer_on_pr_and_dispatcher_detects_new_issues(self) -> None:
        """Owner comments trigger tagged agents on PRs; new issues trigger triager once."""
        threads = [
            {
                "number": 11,
                "title": "Add README screenshots",
                "isPullRequest": False,
                "author": {"login": "ravisvi"},
                "labels": [{"name": "type:feature-request"}],
                "comments": [],
            },
            {
                "number": 10,
                "title": "PR #10",
                "isPullRequest": True,
                "body": format_agent_signature("developer") + "\n@tt-triager @tt-pm please review.",
                "author": {"login": "ravisvi"},
                "labels": [{"name": "agent:developer"}],
                "comments": [
                    {
                        "id": "c-101",
                        "author": {"login": "ravisvi"},
                        "body": "/pm please create an FR for dark mode toggle",
                    }
                ],
            },
        ]
        pending = collect_pending_dispatches(threads, "ravisvi", processed_ids=set())
        pairs = [(key, target.agent, target.issue_number) for key, target in pending]
        self.assertIn(("issue-open:11", "triager", 11), pairs)
        self.assertIn(("pr-body:10:triager", "triager", 10), pairs)
        self.assertIn(("pr-body:10:pm", "pm", 10), pairs)
        self.assertIn(("comment:c-101:pm", "pm", 10), pairs)

    def test_max_handoffs_per_thread_breaks_agent_loops_and_resets_after_human_comment(self) -> None:
        """Halts chained agent handoffs once max_handoffs_per_thread is reached until a human replies."""
        agent_msg = format_agent_signature("triager") + "\n@tt-developer please adjust spacing."
        human_msg = "@tt-developer looks good, go ahead."
        self.assertEqual(count_trailing_agent_handoffs([agent_msg, agent_msg, agent_msg]), 3)
        self.assertEqual(count_trailing_agent_handoffs([agent_msg, human_msg, agent_msg]), 1)

        halted = route_comment_event(
            issue_number=20,
            is_pull_request=True,
            comment_body=agent_msg,
            comment_author="github-actions[bot]",
            issue_author="ravisvi",
            issue_labels=["scope:current"],
            repository_owner="ravisvi",
            prior_agent_handoffs=4,
            max_handoffs_per_thread=4,
        )
        self.assertEqual(halted, [])

        resumed_by_owner = route_comment_event(
            issue_number=20,
            is_pull_request=True,
            comment_body=human_msg,
            comment_author="ravisvi",
            issue_author="ravisvi",
            issue_labels=["scope:current"],
            repository_owner="ravisvi",
            prior_agent_handoffs=4,
            max_handoffs_per_thread=4,
        )
        self.assertEqual([t.agent for t in resumed_by_owner], ["developer"])

    def test_team_tuning_issue_blocks_agent_handoff_to_developer_until_owner_approves(self) -> None:
        """type:team-tuning allows triager/pm review but blocks developer until owner explicitly tags it."""
        tuner_handoff = format_agent_signature("triager") + "\nEndorsed. @tt-developer update .tinyteam/agents/pm.md"
        blocked = route_comment_event(
            issue_number=31,
            is_pull_request=False,
            comment_body=tuner_handoff,
            comment_author="github-actions[bot]",
            issue_author="ravisvi",
            issue_labels=["type:team-tuning", "state:needs-human-approval"],
            repository_owner="ravisvi",
        )
        self.assertEqual(blocked, [])

        approved_by_owner = route_comment_event(
            issue_number=31,
            is_pull_request=False,
            comment_body="@tt-developer approved, please apply this update to .tinyteam/agents/pm.md",
            comment_author="ravisvi",
            issue_author="ravisvi",
            issue_labels=["type:team-tuning", "state:needs-human-approval"],
            repository_owner="ravisvi",
        )
        self.assertEqual([t.agent for t in approved_by_owner], ["developer"])


if __name__ == "__main__":
    unittest.main()
