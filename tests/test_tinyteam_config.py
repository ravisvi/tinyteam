"""Unit tests for TinyTeam zero-dependency `.tinyteam.yml` config parser & validator."""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tinyteam_config import (  # noqa: E402
    SecurityConfig,
    evaluate_pr_risk,
    filter_production_files,
    load_config,
    matches_any_glob,
    parse_simple_yaml,
)
from tinyteam_roles import AutonomyMode  # noqa: E402


class TinyTeamConfigTest(unittest.TestCase):
    """Tests parsing, defaults, and validation of `.tinyteam.yml` files."""

    def test_load_template_config_enforces_zero_dollar_and_opt_out_defaults(self) -> None:
        """Template `.tinyteam.yml` defaults to $0 budget, supervised mode, 1000 LOC cap, and team_tuner opt-out."""
        repo_root = Path(__file__).resolve().parents[1]
        cfg = load_config(repo_root / "templates" / "tinyteam.yml")
        self.assertEqual(cfg.monthly_budget_usd, 0.0)
        self.assertEqual(cfg.max_net_loc, 1000)
        self.assertFalse(cfg.upstream_feedback_enabled)
        self.assertEqual(cfg.active_scope_label, "scope:current")
        self.assertEqual(cfg.backlog_scope_label, "scope:backlog")
        self.assertEqual(cfg.autonomy.mode, AutonomyMode.SUPERVISED)
        self.assertFalse(cfg.autonomy.developer_owns_merge)
        self.assertFalse(cfg.autonomy.owner_issues_skip_pre_triage)
        self.assertEqual(cfg.autonomy.max_review_cycles, 3)
        self.assertIn("**/snapshots/**", cfg.security.pr_limit_exclude_globs)
        self.assertEqual(cfg.schedules, {})

    def test_load_dogfood_config_parses_lists_and_protected_paths(self) -> None:
        """Dogfooding `.tinyteam.yml` enables autonomous loop without PM/UX QA, keeping $0 budget and protected paths."""
        repo_root = Path(__file__).resolve().parents[1]
        cfg = load_config(repo_root / ".tinyteam.yml")
        self.assertEqual(cfg.project_name, "tinyteam")
        self.assertEqual(cfg.autonomy.mode, AutonomyMode.AUTONOMOUS)
        self.assertTrue(cfg.autonomy.developer_owns_merge)
        self.assertTrue(cfg.autonomy.owner_issues_skip_pre_triage)
        self.assertTrue(cfg.autonomy.continue_queue_after_merge)
        self.assertFalse(cfg.pr_review.pm_on_user_facing)
        self.assertEqual(cfg.pr_review.ux_qa_paths, ())
        self.assertEqual(cfg.security.max_handoffs_per_thread, 12)
        self.assertEqual(cfg.monthly_budget_usd, 0.0)
        self.assertIn("scripts/run_agent.py", cfg.protected_paths)
        self.assertIn("tests/**", cfg.security.pr_limit_exclude_globs)
        self.assertEqual(
            cfg.failover_chain,
            ("gemini-4-carbon", "gemini-4-neon", "gemini-4-argon", "gemini-4-hydrogen", "gemini-3.8-flash"),
        )

    def test_parse_simple_yaml_handles_comments_quotes_and_empty_collections(self) -> None:
        """Parser strips inline comments outside quotes and preserves empty lists and dicts."""
        parsed = parse_simple_yaml(
            'name: "SimplyFit #1" # trailing comment\n'
            "budget: 5.0\n"
            "enabled: true\n"
            "items: []\n"
            "schedules: {}\n"
        )
        self.assertEqual(parsed["name"], "SimplyFit #1")
        self.assertEqual(parsed["budget"], 5.0)
        self.assertTrue(parsed["enabled"])
        self.assertEqual(parsed["items"], [])
        self.assertEqual(parsed["schedules"], {})

    def test_security_section_parses_all_knobs_and_rejects_invalid_handoff_limit(self) -> None:
        """Consolidated security: block populates SecurityConfig and validates positive handoff limits."""
        repo_root = Path(__file__).resolve().parents[1]
        cfg = load_config(repo_root / "templates" / "tinyteam.yml")
        self.assertEqual(cfg.security.max_handoffs_per_thread, 4)
        self.assertTrue(cfg.security.owner_only_comment_triggers)
        self.assertTrue(cfg.security.require_owner_approval_for_tuner_and_external)
        self.assertEqual(cfg.security.max_pr_files, 6)
        self.assertEqual(cfg.security.max_pr_net_loc, 1000)

        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / ".tinyteam.yml"
            bad.write_text(
                "project:\n  name: BadSec\ncommands:\n  test: echo ok\n"
                "security:\n  max_handoffs_per_thread: 0\n",
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                load_config(bad)

    def test_invalid_negative_budget_raises_value_error(self) -> None:
        """Negative monthly budget fails validation cleanly."""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".tinyteam.yml"
            path.write_text(
                "project:\n  name: BadApp\ncommands:\n  test: echo ok\ntoken_budgets:\n  monthly_budget_usd: -1.0\n",
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                load_config(path)

    def test_autonomy_pr_review_and_schedules_parse_and_validate(self) -> None:
        """Autonomous mode applies safe mode defaults, parses pr_review/schedules, and rejects invalid configs."""
        with tempfile.TemporaryDirectory() as tmp:
            ok_path = Path(tmp) / ".tinyteam.yml"
            ok_path.write_text(
                "project:\n  name: Fit\ncommands:\n  test: ./gradlew test\n"
                "autonomy:\n  mode: autonomous\n  max_review_cycles: 4\n"
                "pr_review:\n  pm_paths:\n    - '**/ui/**'\n  ux_qa_paths:\n    - '**/snapshots/**'\n"
                "schedules:\n  developer: '30 */3 * * *'\n",
                encoding="utf-8",
            )
            cfg = load_config(ok_path)
            self.assertEqual(cfg.autonomy.mode, "autonomous")
            self.assertTrue(cfg.autonomy.developer_owns_merge)
            self.assertTrue(cfg.autonomy.owner_issues_skip_pre_triage)
            self.assertTrue(cfg.autonomy.continue_queue_after_merge)
            self.assertEqual(cfg.autonomy.max_review_cycles, 4)
            self.assertEqual(cfg.pr_review.pm_paths, ("**/ui/**",))
            self.assertEqual(cfg.pr_review.ux_qa_paths, ("**/snapshots/**",))
            self.assertEqual(cfg.schedules["developer"], "30 */3 * * *")

            bad_mode = Path(tmp) / "bad_mode.yml"
            bad_mode.write_text(
                "project:\n  name: Fit\ncommands:\n  test: echo ok\nautonomy:\n  mode: yolo\n",
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                load_config(bad_mode)

            bad_supervised_merge = Path(tmp) / "bad_merge.yml"
            bad_supervised_merge.write_text(
                "project:\n  name: Fit\ncommands:\n  test: echo ok\n"
                "autonomy:\n  mode: supervised\n  developer_owns_merge: true\n",
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                load_config(bad_supervised_merge)

            bad_cron = Path(tmp) / "bad_cron.yml"
            bad_cron.write_text(
                "project:\n  name: Fit\ncommands:\n  test: echo ok\n"
                "schedules:\n  developer: '0 5 * ? * *'\n",
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                load_config(bad_cron)

    def test_evaluate_pr_risk_excludes_tests_and_pngs_but_always_enforces_protected_paths(self) -> None:
        """Production-only file counting ignores test/snapshot globs while still catching protected files."""
        sec = SecurityConfig(
            max_pr_files=6,
            max_pr_net_loc=1000,
            pr_limit_exclude_globs=("**/test/**", "**/tests/**", "**/snapshots/**", "**/*.png"),
            protected_paths=("app/src/main/AndroidManifest.xml",),
        )
        files = [
            "app/src/main/ui/TopBar.kt",
            "app/src/main/ui/FeedbackButton.kt",
            "app/src/main/ui/HomeScreen.kt",
            "app/src/main/ui/RunsScreen.kt",
            "app/src/test/TopBarTest.kt",
            "app/src/test/FeedbackTest.kt",
            "app/src/test/snapshots/home.png",
            "app/src/test/snapshots/runs.png",
            "tests/test_ui.py",
        ]
        prod, excl = filter_production_files(files, sec.pr_limit_exclude_globs)
        self.assertEqual(len(prod), 4)
        self.assertEqual(len(excl), 5)
        self.assertTrue(matches_any_glob("home.png", ("**/*.png",)))
        self.assertFalse(matches_any_glob("app/src/main/testing/Foo.kt", ("**/test/**",)))

        ok = evaluate_pr_risk(files, net_loc=282, security=sec)
        self.assertFalse(ok.requires_human_approval)
        self.assertEqual(ok.reasons, ())

        protected = evaluate_pr_risk(files + ["app/src/main/AndroidManifest.xml"], net_loc=290, security=sec)
        self.assertTrue(protected.requires_human_approval)
        self.assertEqual(protected.protected_hits, ("app/src/main/AndroidManifest.xml",))

    def test_agent_role_and_autonomy_mode_str_enum_behavior(self) -> None:
        """Shared AgentRole and AutonomyMode enums serialize cleanly as strings across Python 3.9+."""
        import json
        from tinyteam_roles import AgentRole, AutonomyMode, normalize_role

        self.assertEqual(AgentRole.PM, "pm")
        self.assertEqual(str(AgentRole.DEVELOPER), "developer")
        self.assertEqual(f"{AgentRole.CODE_QA}", "code_qa")
        self.assertEqual(json.dumps({"role": AgentRole.TRIAGER, "mode": AutonomyMode.AUTONOMOUS}), '{"role": "triager", "mode": "autonomous"}')
        self.assertEqual(normalize_role("dev"), AgentRole.DEVELOPER)
        self.assertEqual(normalize_role("code-qa"), AgentRole.CODE_QA)
        self.assertIsNone(normalize_role("unknown"))


if __name__ == "__main__":
    unittest.main()
