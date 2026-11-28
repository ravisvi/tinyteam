"""Unit tests for TinyTeam Antigravity per-agent workspace and automation generator."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from setup_antigravity_automations import (  # noqa: E402
    build_agent_title,
    normalize_project_slug,
    setup_project_automations,
)


class AntigravitySetupTest(unittest.TestCase):
    """Tests project:agent_name naming, isolated workspaces, and team_tuner opt-in gating."""

    def test_setup_creates_project_colon_agent_titles_and_isolated_workspaces(self) -> None:
        """Generates all 6 automations with project:agent_name titles when upstream feedback is enabled."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "fit"
            repo.mkdir()
            (repo / ".tinyteam.yml").write_text(
                "project:\n  name: SimplyFit\n  prefix: sf\nadapter: android-compose-robolectric\n"
                "commands:\n  test: ./gradlew testDebugUnitTest\nupstream_feedback:\n  enabled: true\n",
                encoding="utf-8",
            )
            worktrees = root / "worktrees"
            sidecars = root / "sidecars"
            plugin = root / "plugin"

            created = setup_project_automations(
                repo_root=repo,
                worktree_root=worktrees,
                sidecars_dir=sidecars,
                plugin_dir=plugin,
                timezone_iana="America/Los_Angeles",
                create_worktrees=False,
            )
            names = [c["display_name"] for c in created]
            self.assertEqual(
                names,
                [
                    "simplyfit:code_qa",
                    "simplyfit:ux_qa",
                    "simplyfit:pm",
                    "simplyfit:triager",
                    "simplyfit:developer",
                    "simplyfit:team_tuner",
                ],
            )
            dev_cfg = json.loads((sidecars / "simplyfit-developer" / "sidecar.json").read_text(encoding="utf-8"))
            self.assertEqual(dev_cfg["display_name"], "simplyfit:developer")
            self.assertEqual(dev_cfg["restart_policy"], "always")
            self.assertIn("--title=simplyfit:developer", dev_cfg["args"])
            self.assertTrue(dev_cfg["args"][0].startswith("CRON_TZ=America/Los_Angeles "))
            self.assertEqual(
                dev_cfg["agent_permissions"]["workspace_uris"],
                [f"file://{(worktrees / 'simplyfit' / 'developer').resolve()}"],
            )
            self.assertIn("command(./gradlew)", dev_cfg["agent_permissions"]["access_grants"])

    def test_setup_omits_team_tuner_when_upstream_feedback_disabled(self) -> None:
        """Skips team_tuner automation when upstream_feedback.enabled is false."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "demo"
            repo.mkdir()
            (repo / ".tinyteam.yml").write_text(
                "project:\n  name: Demo App\nadapter: python-unittest\ncommands:\n  test: python3 -m unittest\n",
                encoding="utf-8",
            )
            created = setup_project_automations(
                repo_root=repo,
                worktree_root=root / "wt",
                sidecars_dir=root / "sc",
                plugin_dir=root / "pl",
                create_worktrees=False,
            )
            names = [c["display_name"] for c in created]
            self.assertEqual(len(names), 5)
            self.assertNotIn("demo-app:team_tuner", names)
            self.assertEqual(normalize_project_slug("Demo App"), "demo-app")
            self.assertEqual(build_agent_title("demo-app", "pm"), "demo-app:pm")


if __name__ == "__main__":
    unittest.main()
