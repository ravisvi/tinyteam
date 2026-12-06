"""Unit tests for TinyTeam runner security gates, budgets, 2-stage planning, and failover."""

from __future__ import annotations

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from run_agent import (  # noqa: E402
    can_developer_run_on_issue,
    check_monthly_budget,
    format_telemetry_footer,
    has_relevant_changes,
    invoke_with_failover,
    resolve_model_pool,
    should_use_two_stage_planning,
)
from tinyteam_config import TinyTeamConfig  # noqa: E402


def _sample_config(budget_usd: float = 5.0) -> TinyTeamConfig:
    """Create a minimal valid :class:`TinyTeamConfig` fixture.

    Args:
        budget_usd: Monthly soft budget cap in USD.
    """
    return TinyTeamConfig(
        project_name="SimplyFit",
        project_prefix="sf",
        prd_path="docs/PRD.md",
        rules_path="AGENTS.md",
        adapter="android-compose-robolectric",
        build_command="./gradlew assembleDebug",
        test_command="./gradlew testDebugUnitTest",
        junit_dir="app/build/test-results/testDebugUnitTest",
        screenshots_golden_dir="app/src/test/snapshots",
        screenshots_actual_dir="app/build/outputs/snapshots",
        screenshots_diff_dir="app/build/reports/ui-diffs",
        models={"scanner": "gemini-2.5-flash", "planner": "gemini-2.5-pro", "coder": "gemini-2.5-pro"},
        failover_chain=("gemini-2.5-pro", "gemini-2.5-flash"),
        monthly_budget_usd=budget_usd,
    )


class RunAgentTest(unittest.TestCase):
    """Tests prompt-injection safety, budget limits, diff skipping, and failover."""

    def test_team_tuner_issue_is_blocked_without_explicit_owner_approval(self) -> None:
        """team_tuner / harness-feedback issues NEVER auto-trigger developer via triager bot."""
        blocked = can_developer_run_on_issue(
            issue_labels=["agent:team-tuner", "type:harness-feedback", "state:approved"],
            issue_author="ravisvi",
            approving_actor="github-actions[bot]",
            repository_owner="ravisvi",
        )
        self.assertFalse(blocked.allowed)
        self.assertIn("Prompt-injection guard", blocked.reason)

        local_tuning_blocked = can_developer_run_on_issue(
            issue_labels=["type:team-tuning", "state:approved"],
            issue_author="ravisvi",
            approving_actor="github-actions[bot]",
            repository_owner="ravisvi",
        )
        self.assertFalse(local_tuning_blocked.allowed)

        allowed = can_developer_run_on_issue(
            issue_labels=["agent:team-tuner", "type:harness-feedback", "state:approved"],
            issue_author="external-user",
            approving_actor="ravisvi",
            repository_owner="ravisvi",
        )
        self.assertTrue(allowed.allowed)

    def test_external_issue_requires_owner_approval_and_backlog_is_blocked(self) -> None:
        """External author issues cannot trigger developer via bot; backlog is always blocked."""
        ext_blocked = can_developer_run_on_issue(
            issue_labels=["type:bug", "state:approved"],
            issue_author="stranger",
            approving_actor="tinyteam-bot",
            repository_owner="ravisvi",
        )
        self.assertFalse(ext_blocked.allowed)

        backlog_blocked = can_developer_run_on_issue(
            issue_labels=["type:feature-request", "scope:backlog", "state:approved"],
            issue_author="ravisvi",
            approving_actor="ravisvi",
            repository_owner="ravisvi",
        )
        self.assertFalse(backlog_blocked.allowed)

    def test_zero_dollar_default_blocks_and_monthly_cap_pauses_scanners(self) -> None:
        """$0 budget blocks by default; hitting $5 cap pauses discovery scanners only."""
        zero_res = check_monthly_budget("code_qa", _sample_config(0.0), [], "2026-11")
        self.assertFalse(zero_res.allowed)

        usage = [{"timestamp": "2026-11-10T01:00:00Z", "estimated_usd": 5.10}]
        scanner_paused = check_monthly_budget("code_qa", _sample_config(5.0), usage, "2026-11")
        self.assertFalse(scanner_paused.allowed)

        dev_still_ok = check_monthly_budget("developer", _sample_config(5.0), usage, "2026-11")
        self.assertTrue(dev_still_ok.allowed)

    def test_two_stage_planning_and_diff_short_circuit(self) -> None:
        """size:S skips planning; size:M and FRs enable Stage 1 planner model."""
        self.assertFalse(should_use_two_stage_planning(["type:bug", "size:S"]))
        self.assertTrue(should_use_two_stage_planning(["type:bug", "size:M"]))
        self.assertTrue(should_use_two_stage_planning(["type:feature-request", "size:S"]))
        self.assertFalse(has_relevant_changes([], ["app/src/"]))
        self.assertTrue(has_relevant_changes(["app/src/Main.kt"], ["app/src/"]))
        self.assertEqual(resolve_model_pool("code_qa", _sample_config())[0], "gemini-2.5-flash")
        cfg_with_staff = _sample_config()
        cfg_with_staff.models["staff"] = "gemini-4-carbon"
        self.assertEqual(resolve_model_pool("staff", cfg_with_staff)[0], "gemini-4-carbon")
        self.assertEqual(resolve_model_pool("staff", _sample_config())[0], "gemini-2.5-pro")

    def test_invoke_with_failover_rotates_on_429_and_formats_telemetry(self) -> None:
        """Rotates immediately to fallback model on 429 RESOURCE_EXHAUSTED."""
        attempts = []

        def fake_caller(model: str, prompt: str):
            attempts.append(model)
            if model == "gemini-2.5-pro":
                raise RuntimeError("HTTP 429 RESOURCE_EXHAUSTED")
            return f"ok:{prompt}", 1000, 200

        res = invoke_with_failover(["gemini-2.5-pro", "gemini-2.5-flash"], "ping", fake_caller)
        self.assertEqual(attempts, ["gemini-2.5-pro", "gemini-2.5-flash"])
        self.assertEqual(res.model, "gemini-2.5-flash")
        footer = format_telemetry_footer("code_qa", res)
        self.assertIn("<!-- tinyteam-telemetry -->", footer)
        self.assertIn("gemini-2.5-flash", footer)


if __name__ == "__main__":
    unittest.main()
