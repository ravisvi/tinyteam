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
    resolve_role_doc_path,
    setup_project_automations,
)


class AntigravitySetupTest(unittest.TestCase):
    """Tests project:agent_name naming, isolated workspaces, dispatcher, and local agent overrides."""

    def test_setup_creates_project_colon_agent_titles_dispatcher_and_isolated_workspaces(self) -> None:
        """Generates 6 agents (including team_tuner) plus hourly dispatcher with project:agent_name titles."""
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
                project_id="proj-fit-123",
            )
            names = [c["display_name"] for c in created]
            self.assertEqual(
                names,
                [
                    "code_qa",
                    "ux_qa",
                    "pm",
                    "triager",
                    "staff",
                    "developer",
                    "team_tuner",
                    "dispatcher",
                ],
            )
            staff_cfg = json.loads((sidecars / "simplyfit-staff" / "sidecar.json").read_text(encoding="utf-8"))
            self.assertEqual(staff_cfg["display_name"], "staff")
            self.assertIn("command(gh pr comment)", staff_cfg["agent_permissions"]["access_grants"])
            self.assertIn("command(gh pr edit)", staff_cfg["agent_permissions"]["access_grants"])
            self.assertIn("command(gh pr checks)", staff_cfg["agent_permissions"]["access_grants"])
            self.assertNotIn("command(git push)", staff_cfg["agent_permissions"]["access_grants"])

            triager_cfg = json.loads((sidecars / "simplyfit-triager" / "sidecar.json").read_text(encoding="utf-8"))
            self.assertIn("command(gh issue comment)", triager_cfg["agent_permissions"]["access_grants"])
            self.assertNotIn("command(gh pr comment)", triager_cfg["agent_permissions"]["access_grants"])

            dev_cfg = json.loads((sidecars / "simplyfit-developer" / "sidecar.json").read_text(encoding="utf-8"))
            self.assertEqual(dev_cfg["display_name"], "developer")
            self.assertEqual(dev_cfg["restart_policy"], "always")
            self.assertIn("--project-id", dev_cfg["args"])
            self.assertIn("proj-fit-123", dev_cfg["args"])
            self.assertIn("--launch-agent", dev_cfg["args"])
            self.assertTrue(dev_cfg["args"][0].startswith("CRON_TZ=America/Los_Angeles "))
            self.assertEqual(
                dev_cfg["agent_permissions"]["workspace_uris"],
                [f"file://{(worktrees / 'simplyfit' / 'developer').resolve()}"],
            )
            self.assertIn("command(./gradlew)", dev_cfg["agent_permissions"]["access_grants"])
            self.assertIn("command(gh pr comment)", dev_cfg["agent_permissions"]["access_grants"])

            disp_cfg = json.loads((sidecars / "simplyfit-dispatcher" / "sidecar.json").read_text(encoding="utf-8"))
            self.assertEqual(disp_cfg["display_name"], "dispatcher")
            self.assertTrue(disp_cfg["args"][0].startswith("CRON_TZ=America/Los_Angeles */5 * * * *"))
            self.assertIn("proj-fit-123", disp_cfg["args"])

    def test_setup_always_includes_local_team_tuner_and_prefers_local_agent_overrides(self) -> None:
        """Includes team_tuner for local Track A personalization and resolves .tinyteam/agents/<role>.md first."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "demo"
            repo.mkdir()
            (repo / ".tinyteam.yml").write_text(
                "project:\n  name: Demo App\nadapter: python-unittest\ncommands:\n  test: python3 -m unittest\n",
                encoding="utf-8",
            )
            plugin = root / "pl"
            created = setup_project_automations(
                repo_root=repo,
                worktree_root=root / "wt",
                sidecars_dir=root / "sc",
                plugin_dir=plugin,
                create_worktrees=False,
            )
            names = [c["display_name"] for c in created]
            self.assertEqual(len(names), 8)
            self.assertIn("staff", names)
            self.assertIn("team_tuner", names)
            self.assertIn("dispatcher", names)
            self.assertEqual(normalize_project_slug("Demo App"), "demo-app")
            self.assertEqual(build_agent_title("demo-app", "pm"), "pm")
            self.assertEqual(build_agent_title("demo-app", "pm", include_project_prefix=True), "demo-app:pm")

            self.assertEqual(
                resolve_role_doc_path(repo, plugin, "triager"),
                plugin / "agents" / "triager.md",
            )
            local_override = repo / ".tinyteam" / "agents" / "triager.md"
            local_override.parent.mkdir(parents=True, exist_ok=True)
            local_override.write_text("# Custom project triager\n", encoding="utf-8")
            self.assertEqual(resolve_role_doc_path(repo, plugin, "triager"), local_override)

    def test_direct_role_skills_run_in_current_conversation(self) -> None:
        """Direct /tt-* role skills run inline without spawning a separate conversation via --launch-agent."""
        skills_dir = Path(__file__).resolve().parents[1] / "skills"
        role_skills = {
            "tt-code-qa": "code_qa",
            "tt-ux-qa": "ux_qa",
            "tt-pm": "pm",
            "tt-triager": "triager",
            "tt-staff": "staff",
            "tt-developer": "developer",
            "tt-team-tuner": "team_tuner",
        }
        for skill_name, role in role_skills.items():
            content = (skills_dir / skill_name / "SKILL.md").read_text(encoding="utf-8")
            self.assertIn("directly inside the current conversation", content, skill_name)
            self.assertNotIn("--launch-agent", content, skill_name)
            self.assertIn(f".tinyteam/agents/{role}.md", content, skill_name)
            self.assertIn(f"agents/{role}.md", content, skill_name)
            self.assertIn(f"<!-- tinyteam-agent:{role} -->", content, skill_name)

        dispatch_content = (skills_dir / "tt-dispatch" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("dispatch_events.py", dispatch_content)
        self.assertIn("--launch", dispatch_content)

    def test_setup_applies_mode_presets_and_explicit_schedule_overrides(self) -> None:
        """Respects autonomy.mode schedule presets and per-role schedules: overrides in .tinyteam.yml."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "auto"
            repo.mkdir()
            (repo / ".tinyteam.yml").write_text(
                "project:\n  name: AutoApp\nadapter: python-unittest\n"
                "commands:\n  test: python3 -m unittest\n"
                "autonomy:\n  mode: autonomous\n"
                "schedules:\n  pm: '0 8 * * *'\n",
                encoding="utf-8",
            )
            created = setup_project_automations(
                repo_root=repo,
                worktree_root=root / "wt",
                sidecars_dir=root / "sc",
                plugin_dir=root / "pl",
                timezone_iana="America/Los_Angeles",
                create_worktrees=False,
            )
            by_name = {c["display_name"]: c["cron"] for c in created}
            self.assertEqual(by_name["pm"], "CRON_TZ=America/Los_Angeles 0 8 * * *")
            self.assertEqual(by_name["developer"], "CRON_TZ=America/Los_Angeles 30 */3 * * *")
            self.assertEqual(
                by_name["dispatcher"],
                "CRON_TZ=America/Los_Angeles 0 0,2,4,6,8,10,12,14,15-22 * * *",
            )
            dev_cfg = json.loads((root / "sc" / "autoapp-developer" / "sidecar.json").read_text(encoding="utf-8"))
            self.assertIn("command(gh pr merge)", dev_cfg["agent_permissions"]["access_grants"])
            self.assertIn("command(gh pr ready)", dev_cfg["agent_permissions"]["access_grants"])
            self.assertIn("command(git rebase)", dev_cfg["agent_permissions"]["access_grants"])

            created_proj = setup_project_automations(
                repo_root=repo,
                worktree_root=root / "wt",
                sidecars_dir=root / "sc2",
                plugin_dir=root / "pl",
                timezone_iana="America/Los_Angeles",
                create_worktrees=False,
                project_id="proj-auto-1",
            )
            self.assertEqual(len(created_proj), 8)
            dev_proj = json.loads((root / "sc2" / "autoapp-developer" / "sidecar.json").read_text(encoding="utf-8"))
            self.assertIn("--check-first", dev_proj["args"])

    def test_all_agent_playbooks_enforce_concise_bullets_only_style(self) -> None:
        """Every default playbook in agents/*.md includes the mandatory concise bullets-only rule."""
        agents_dir = Path(__file__).resolve().parents[1] / "agents"
        for playbook in sorted(agents_dir.glob("*.md")):
            text = playbook.read_text(encoding="utf-8")
            self.assertIn("Concise Output Style", text, playbook.name)
            self.assertIn("Bullets only", text, playbook.name)


if __name__ == "__main__":
    unittest.main()
