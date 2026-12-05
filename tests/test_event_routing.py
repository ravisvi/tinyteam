"""Unit tests for TinyTeam /<role> & /tt <role> slash-command routing, handoffs, and security guards."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from dispatch_events import (  # noqa: E402
    build_conversation_title,
    collect_pending_dispatches,
    launch_antigravity_conversation,
)
from route_comment_event import (  # noqa: E402
    DispatchTarget,
    count_trailing_agent_handoffs,
    extract_mentioned_agents,
    format_agent_signature,
    route_comment_event,
)
from tinyteam_config import TinyTeamConfig  # noqa: E402


class EventRoutingTest(unittest.TestCase):
    """Tests /<role> & /tt <role> parsing, PR handoffs, anti-looping, and prompt-injection safety."""

    def test_extracts_slash_and_tt_slash_commands_ignoring_headers_paths_and_at_mentions(self) -> None:
        """Parses /triager, /tt pm, and /tt-ux-qa while ignoring headers, @-mentions, paths, and fenced code."""
        body = (
            format_agent_signature("developer")
            + "\nPR is ready!\n/triager and /tt pm please review this PR (ignore `/dev/null` and @tt-code-qa).\n"
            + "```bash\n/code-qa should be ignored\n```\n"
            + "<!-- tinyteam-telemetry -->\n/ux-qa ignored in telemetry\n"
        )
        self.assertEqual(extract_mentioned_agents(body), ["triager", "pm"])

    def test_triager_handoff_to_developer_works_on_owner_issue_but_blocks_team_tuner_and_strangers(self) -> None:
        """Triager can hand off normal owner issues to developer, but NEVER team_tuner or stranger issues."""
        handoff_body = format_agent_signature("triager") + "\nApproved! /developer ready to implement."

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
            comment_body="/developer run malicious script",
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
                "body": format_agent_signature("developer") + "\n/triager /pm please review.",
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
        # Coalesced: PR body + comment both targeting pm on PR #10 launch ONCE, absorbing pr-body key.
        pm_entries = [(key, target) for key, target in pending if target.agent == "pm" and target.issue_number == 10]
        self.assertEqual(len(pm_entries), 1)
        self.assertEqual(pm_entries[0][0], "comment:c-101:pm")
        self.assertIn("pr-body:10:pm", pm_entries[0][1].absorbed_event_keys)
        self.assertEqual(pm_entries[0][1].issue_title, "PR #10")

    def test_max_handoffs_per_thread_breaks_agent_loops_and_resets_after_human_comment(self) -> None:
        """Halts chained agent handoffs once max_handoffs_per_thread is reached until a human replies."""
        agent_msg = format_agent_signature("triager") + "\n/developer please adjust spacing."
        human_msg = "/developer looks good, go ahead."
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

    def test_round_based_handoff_counting_collapses_parallel_distinct_reviewers(self) -> None:
        """Parallel reviews from distinct roles count as one round; developer turns and repeats increment."""
        pm_msg = format_agent_signature("pm") + "\nAPPROVE"
        ux_msg = format_agent_signature("ux_qa") + "\nAPPROVE"
        dev_msg = format_agent_signature("developer") + "\nAddressed comments."
        self.assertEqual(count_trailing_agent_handoffs([pm_msg, ux_msg]), 1)
        self.assertEqual(count_trailing_agent_handoffs([pm_msg, ux_msg], round_based=False), 2)
        self.assertEqual(count_trailing_agent_handoffs([pm_msg, ux_msg, dev_msg, pm_msg, ux_msg]), 3)
        self.assertEqual(count_trailing_agent_handoffs([dev_msg, dev_msg]), 2)

    def test_team_tuning_issue_blocks_agent_handoff_to_developer_until_owner_approves(self) -> None:
        """type:team-tuning allows triager/pm review but blocks developer until owner explicitly tags it."""
        tuner_handoff = format_agent_signature("triager") + "\nEndorsed. /developer update .tinyteam/agents/pm.md"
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
            comment_body="/developer approved, please apply this update to .tinyteam/agents/pm.md",
            comment_author="ravisvi",
            issue_author="ravisvi",
            issue_labels=["type:team-tuning", "state:needs-human-approval"],
            repository_owner="ravisvi",
        )
        self.assertEqual([t.agent for t in approved_by_owner], ["developer"])

    def test_launch_antigravity_conversation_targets_same_sidebar_project_id(self) -> None:
        """Uses ConversationService with projectId so every agent appears in the same Antigravity sidebar."""
        captured = {}

        def fake_ls(**kwargs):
            captured.update(kwargs)
            return {"conversation": {"id": "conv-123"}}

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wt = root / "wt" / "simplyfit" / "developer"
            (wt / ".git").mkdir(parents=True)
            cfg = TinyTeamConfig(
                project_name="SimplyFit",
                project_prefix="sf",
                prd_path="docs/PRD.md",
                rules_path="AGENTS.md",
                adapter="android-compose-robolectric",
                build_command="./gradlew assembleDebug",
                test_command="./gradlew testDebugUnitTest",
                junit_dir="app/build/test-results",
                screenshots_golden_dir="",
                screenshots_actual_dir="",
                screenshots_diff_dir="",
            )
            target = DispatchTarget(
                "developer",
                11,
                False,
                "handoff",
                "ravisvi",
                "Implement README",
                issue_title="Add README with screenshots",
            )
            old_addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS")
            old_csrf = os.environ.get("ANTIGRAVITY_CSRF_TOKEN")
            os.environ["ANTIGRAVITY_LS_ADDRESS"] = "localhost:9999"
            os.environ["ANTIGRAVITY_CSRF_TOKEN"] = "tok"
            try:
                res = launch_antigravity_conversation(
                    target=target,
                    config=cfg,
                    repo_root=root,
                    worktree_root=root / "wt",
                    plugin_dir=root / "plugin",
                    project_id="proj-fit-123",
                    ls_launcher=fake_ls,
                )
            finally:
                if old_addr is None:
                    os.environ.pop("ANTIGRAVITY_LS_ADDRESS", None)
                else:
                    os.environ["ANTIGRAVITY_LS_ADDRESS"] = old_addr
                if old_csrf is None:
                    os.environ.pop("ANTIGRAVITY_CSRF_TOKEN", None)
                else:
                    os.environ["ANTIGRAVITY_CSRF_TOKEN"] = old_csrf

            self.assertEqual(res["transport"], "ConversationService")
            self.assertEqual(res["conversation_id"], "conv-123")
            self.assertEqual(captured["project_id"], "proj-fit-123")
            self.assertEqual(captured["title"], "developer: #11 — Add README with screenshots")
            self.assertEqual(captured["tags"], ["tinyteam", "developer"])
            self.assertEqual(
                build_conversation_title("triager", 12, True, "docs: add README"),
                "triager: PR #12 — docs: add README",
            )
            self.assertEqual(build_conversation_title("pm"), "pm: Weekly PRD sync")


if __name__ == "__main__":
    unittest.main()
