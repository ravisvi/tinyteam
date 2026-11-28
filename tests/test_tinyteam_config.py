"""Unit tests for TinyTeam zero-dependency `.tinyteam.yml` config parser & validator."""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tinyteam_config import load_config, parse_simple_yaml  # noqa: E402


class TinyTeamConfigTest(unittest.TestCase):
    """Tests parsing, defaults, and validation of `.tinyteam.yml` files."""

    def test_load_template_config_enforces_zero_dollar_and_opt_out_defaults(self) -> None:
        """Template `.tinyteam.yml` defaults to $0 budget, 1000 LOC cap, and team_tuner opt-out."""
        repo_root = Path(__file__).resolve().parents[1]
        cfg = load_config(repo_root / "templates" / "tinyteam.yml")
        self.assertEqual(cfg.monthly_budget_usd, 0.0)
        self.assertEqual(cfg.max_net_loc, 1000)
        self.assertFalse(cfg.upstream_feedback_enabled)
        self.assertEqual(cfg.active_scope_label, "scope:current")
        self.assertEqual(cfg.backlog_scope_label, "scope:backlog")

    def test_load_dogfood_config_parses_lists_and_protected_paths(self) -> None:
        """Dogfooding `.tinyteam.yml` loads failover chain and protected workflow paths."""
        repo_root = Path(__file__).resolve().parents[1]
        cfg = load_config(repo_root / ".tinyteam.yml")
        self.assertEqual(cfg.project_name, "tinyteam")
        self.assertIn("scripts/run_agent.py", cfg.protected_paths)
        self.assertEqual(
            cfg.failover_chain,
            ("gemini-4-carbon", "gemini-4-neon", "gemini-4-argon", "gemini-4-hydrogen", "gemini-3.8-flash"),
        )

    def test_parse_simple_yaml_handles_comments_quotes_and_empty_lists(self) -> None:
        """Parser strips inline comments outside quotes and preserves empty lists."""
        parsed = parse_simple_yaml(
            'name: "SimplyFit #1" # trailing comment\n'
            "budget: 5.0\n"
            "enabled: true\n"
            "items: []\n"
        )
        self.assertEqual(parsed["name"], "SimplyFit #1")
        self.assertEqual(parsed["budget"], 5.0)
        self.assertTrue(parsed["enabled"])
        self.assertEqual(parsed["items"], [])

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


if __name__ == "__main__":
    unittest.main()
