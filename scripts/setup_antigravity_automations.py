#!/usr/bin/env python3
"""Create isolated per-agent git worktree workspaces and Antigravity scheduled automations."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Dict, List, Optional, Sequence

from tinyteam_config import TinyTeamConfig, load_config
from tinyteam_roles import AgentRole, AutonomyMode, DISCOVERY_ROLES, DISPATCHER_NAME


DEFAULT_TIMEZONE: str = "America/Los_Angeles"
DEFAULT_PLUGIN_DIR: str = str(Path.home() / ".gemini" / "config" / "plugins" / "tinyteam")
DEFAULT_SIDECARS_DIR: str = str(Path.home() / ".gemini" / "config" / "sidecars")


@dataclass(frozen=True)
class AgentScheduleSpec:
    """Declarative Antigravity schedule, model, and prompt metadata for one TinyTeam role.

    Args:
        agent: Canonical TinyTeam :class:`AgentRole` (e.g., ``AgentRole.CODE_QA``).
        cron: 5-field local cron expression (without ``CRON_TZ=`` prefix).
        model: Antigravity model identifier passed via ``--model=``.
        summary: Short human-readable description shown in the Automations dashboard.
        needs_write: Whether the agent edits code/branches (``developer``) vs. read-only analysis.
    """

    agent: AgentRole
    cron: str
    model: str
    summary: str
    needs_write: bool = False


MODEL_GEMINI_4_HYDROGEN_HIGH: str = "gemini-4-hydrogen-high"
MODEL_GEMINI_4_NEON_HIGH: str = "gemini-4-neon-high"
MODEL_GEMINI_4_CARBON_HIGH: str = "gemini-4-carbon-high"

CRON_MON_WED_FRI_1AM: str = "0 1 * * 1,3,5"
CRON_TUE_THU_2AM: str = "0 2 * * 2,4"
CRON_SUNDAY_3AM: str = "0 3 * * 0"
CRON_DAILY_4AM: str = "0 4 * * *"
CRON_DAILY_5AM: str = "0 5 * * *"
CRON_SUNDAY_6AM: str = "0 6 * * 0"
CRON_EVERY_5_MINUTES: str = "*/5 * * * *"
CRON_TWICE_DAILY_9AM_9PM: str = "0 9,21 * * *"
CRON_EVERY_4_HOURS: str = "0 */4 * * *"
CRON_EVERY_3_HOURS_AT_30: str = "30 */3 * * *"
CRON_HOURLY_3PM_TO_10PM_ELSE_EVERY_2_HOURS: str = "0 0,2,4,6,8,10,12,14,15-22 * * *"

AGENT_SPECS: Sequence[AgentScheduleSpec] = (
    AgentScheduleSpec(
        agent=AgentRole.CODE_QA,
        cron=CRON_MON_WED_FRI_1AM,
        model=MODEL_GEMINI_4_HYDROGEN_HIGH,
        summary="Mon/Wed/Fri 1:00 AM: audits recent commits and source slices for bugs and files GitHub issues.",
    ),
    AgentScheduleSpec(
        agent=AgentRole.UX_QA,
        cron=CRON_TUE_THU_2AM,
        model=MODEL_GEMINI_4_HYDROGEN_HIGH,
        summary="Tue/Thu 2:00 AM: runs UI tests & visual diffs to catch layout, accessibility, and visual defects.",
    ),
    AgentScheduleSpec(
        agent=AgentRole.PM,
        cron=CRON_SUNDAY_3AM,
        model=MODEL_GEMINI_4_NEON_HIGH,
        summary="Sun 3:00 AM: syncs PRD roadmap items and surfaces high-utility feature requests with low noise.",
    ),
    AgentScheduleSpec(
        agent=AgentRole.TRIAGER,
        cron=CRON_DAILY_4AM,
        model=MODEL_GEMINI_4_CARBON_HIGH,
        summary="Daily 4:00 AM: verifies queued and owner-raised issues, assigns P0/P1/P2 priorities, and gates scope.",
    ),
    AgentScheduleSpec(
        agent=AgentRole.STAFF,
        cron=CRON_DAILY_4AM,
        model=MODEL_GEMINI_4_CARBON_HIGH,
        summary="Reviews ready, CI-green PRs and size:M/L design plans with full module context for architecture and quality.",
    ),
    AgentScheduleSpec(
        agent=AgentRole.DEVELOPER,
        cron=CRON_DAILY_5AM,
        model=MODEL_GEMINI_4_HYDROGEN_HIGH,
        summary="Daily 5:00 AM: implements top-priority approved issues in isolated branches with tests & visual diffs.",
        needs_write=True,
    ),
    AgentScheduleSpec(
        agent=AgentRole.TEAM_TUNER,
        cron=CRON_SUNDAY_6AM,
        model=MODEL_GEMINI_4_NEON_HIGH,
        summary="Sun 6:00 AM: reviews human pushbacks & PR comments to tune local .tinyteam/agents/ playbooks (and optional upstream feedback).",
    ),
)

DISPATCHER_CRON: str = CRON_EVERY_5_MINUTES

MODE_SCHEDULE_PRESETS: Dict[AutonomyMode, Dict[str, str]] = {
    AutonomyMode.SUPERVISED: {},
    AutonomyMode.AUTO_ITERATE: {
        AgentRole.PM: CRON_TWICE_DAILY_9AM_9PM,
        AgentRole.TRIAGER: CRON_EVERY_4_HOURS,
        AgentRole.STAFF: CRON_EVERY_4_HOURS,
        AgentRole.DEVELOPER: CRON_EVERY_3_HOURS_AT_30,
    },
    AutonomyMode.AUTONOMOUS: {
        AgentRole.PM: CRON_TWICE_DAILY_9AM_9PM,
        AgentRole.TRIAGER: CRON_EVERY_4_HOURS,
        AgentRole.STAFF: CRON_EVERY_4_HOURS,
        AgentRole.DEVELOPER: CRON_EVERY_3_HOURS_AT_30,
        DISPATCHER_NAME: CRON_HOURLY_3PM_TO_10PM_ELSE_EVERY_2_HOURS,
    },
}


def resolve_agent_cron(spec: AgentScheduleSpec, config: TinyTeamConfig) -> str:
    """Resolve the effective 5-field cron for ``spec.agent`` from config overrides or mode presets.

    Args:
        spec: Default :class:`AgentScheduleSpec` for the role.
        config: Loaded :class:`TinyTeamConfig`.
    """
    if spec.agent in config.schedules:
        return config.schedules[spec.agent]
    preset = MODE_SCHEDULE_PRESETS.get(AutonomyMode(config.autonomy.mode), {})
    return preset.get(spec.agent, spec.cron)


def resolve_dispatcher_cron(config: TinyTeamConfig) -> str:
    """Resolve the effective 5-field cron for ``dispatcher`` from config overrides or mode presets.

    Args:
        config: Loaded :class:`TinyTeamConfig`.
    """
    if DISPATCHER_NAME in config.schedules:
        return config.schedules[DISPATCHER_NAME]
    preset = MODE_SCHEDULE_PRESETS.get(AutonomyMode(config.autonomy.mode), {})
    return preset.get(DISPATCHER_NAME, DISPATCHER_CRON)


def resolve_role_doc_path(workspace_path: Path, plugin_dir: Path, agent: str) -> Path:
    """Resolve a project-local ``.tinyteam/agents/<agent>.md`` override before falling back to plugin defaults.

    Args:
        workspace_path: Agent's repository workspace root.
        plugin_dir: Installed TinyTeam plugin directory.
        agent: Canonical TinyTeam role name.
    """
    local_override = workspace_path / ".tinyteam" / "agents" / f"{agent}.md"
    if local_override.is_file():
        return local_override
    return plugin_dir / "agents" / f"{agent}.md"


def normalize_project_slug(project_name: str) -> str:
    """Convert a project display name into a clean lowercase slug for titles and paths.

    Args:
        project_name: Project display name from ``.tinyteam.yml`` (e.g., ``SimplyFit``).
    """
    cleaned = "".join(ch.lower() if ch.isalnum() else "-" for ch in project_name.strip())
    while "--" in cleaned:
        cleaned = cleaned.replace("--", "-")
    return cleaned.strip("-") or "project"


def build_agent_title(project_slug: str, agent: str, include_project_prefix: bool = False) -> str:
    """Format a concise role title (``<agent>`` inside a project sidebar, or ``<project>:<agent>`` globally).

    Args:
        project_slug: Normalized lowercase project identifier (e.g., ``simplyfit``).
        agent: Canonical TinyTeam role name (e.g., ``code_qa``).
        include_project_prefix: When True, prefixes with ``<project_slug>:`` (for global displays).
    """
    return f"{project_slug}:{agent}" if include_project_prefix else agent


def build_agent_workspace_path(worktree_root: Path, project_slug: str, agent: str) -> Path:
    """Compute the dedicated isolated workspace directory for ``(project_slug, agent)``.

    Args:
        worktree_root: Base directory hosting isolated TinyTeam agent workspaces.
        project_slug: Normalized lowercase project slug.
        agent: Canonical TinyTeam role name.
    """
    return (worktree_root / project_slug / agent).resolve()


def ensure_agent_worktree(repo_root: Path, workspace_path: Path) -> None:
    """Idempotently create a detached git worktree at ``workspace_path`` for an agent.

    Args:
        repo_root: Primary repository root directory containing ``.git``.
        workspace_path: Isolated destination directory for the agent's working copy.
    """
    if (workspace_path / ".git").exists():
        return
    workspace_path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.check_call(
        ["git", "-C", str(repo_root), "worktree", "add", "--detach", str(workspace_path), "HEAD"],
        stdout=subprocess.DEVNULL,
    )


def build_agent_prompt(
    spec: AgentScheduleSpec,
    project_slug: str,
    config: TinyTeamConfig,
    workspace_path: Path,
    plugin_dir: Path,
) -> str:
    """Build a self-contained scheduled prompt pinned to the agent's isolated workspace.

    Args:
        spec: Role schedule metadata.
        project_slug: Normalized lowercase project slug.
        config: Loaded :class:`TinyTeamConfig`.
        workspace_path: Dedicated git worktree directory owned by this agent.
        plugin_dir: Installed TinyTeam plugin directory path.
    """
    title = build_agent_title(project_slug, spec.agent)
    role_doc = resolve_role_doc_path(workspace_path, plugin_dir, spec.agent)
    local_override = workspace_path / ".tinyteam" / "agents" / f"{spec.agent}.md"
    java_hint = (
        ' Use `JAVA_HOME="/Applications/Android Studio.app/Contents/jbr/Contents/Home"` when running `./gradlew`.'
        if config.adapter.startswith("android")
        else ""
    )
    return (
        f"You are TinyTeam agent `{spec.agent}` for `{config.project_name}`.\n"
        f"1. Work strictly inside your isolated workspace: `{workspace_path}`.\n"
        f"2. Refresh from origin first (`git fetch origin && git checkout --detach origin/main`) so you never touch the user's main working copy.\n"
        f"3. Read `{workspace_path / '.tinyteam.yml'}`, `{workspace_path / config.rules_path}`, and your role spec (prefer project-local `{local_override}` if present, else `{role_doc}`).\n"
        f"4. Keep this conversation's descriptive `{spec.agent}: <task>` title and tag it with `[\"tinyteam\", \"{spec.agent}\"]` via `ConversationService/UpdateConversation` if needed.\n"
        f"5. Sign GitHub comments with `<!-- tinyteam-agent:{spec.agent} -->` and honor `/<role>` / `/tt <role>` handoffs + `security:` guardrails (never use `@`-mentions for TinyTeam roles).{java_hint} "
        f"Summarize any created issues, verdicts, PRs, or 0-token skips clearly at the end."
    )


def build_access_grants(
    spec: AgentScheduleSpec,
    workspace_path: Path,
    plugin_dir: Path,
    config: TinyTeamConfig,
) -> List[str]:
    """Build concrete, least-privilege Antigravity ``access_grants`` for ``spec``.

    Args:
        spec: Role schedule metadata.
        workspace_path: Agent's dedicated workspace directory.
        plugin_dir: Installed TinyTeam plugin directory path.
        config: Loaded :class:`TinyTeamConfig`.
    """
    grants: List[str] = [
        f"read_file({plugin_dir})",
        "command(curl)",
        "command(git fetch)",
        "command(git status)",
        "command(git log)",
        "command(git diff)",
        "command(git checkout)",
        "command(gh issue list)",
        "command(gh issue view)",
        "command(gh pr list)",
        "command(gh pr view)",
        "command(python3)",
    ]
    if spec.agent in DISCOVERY_ROLES:
        grants.append("command(gh issue create)")
    if spec.agent == AgentRole.TRIAGER:
        grants.extend(["command(gh issue comment)", "command(gh issue edit)"])
    if spec.agent == AgentRole.PM:
        grants.extend(["command(gh issue comment)", "command(gh pr comment)"])
    if spec.agent == AgentRole.STAFF:
        grants.extend([
            "command(gh issue comment)",
            "command(gh pr comment)",
            "command(gh pr edit)",
            "command(gh pr checks)",
        ])
    if spec.needs_write:
        grants.extend([
            "command(git branch)",
            "command(git switch)",
            "command(git add)",
            "command(git commit)",
            "command(git push)",
            "command(cp)",
            "command(gh pr create)",
            "command(gh pr comment)",
            "command(gh pr checks)",
            "command(gh issue comment)",
            "command(gh issue edit)",
        ])
        if config.autonomy.developer_owns_merge:
            grants.extend([
                "command(gh pr merge)",
                "command(gh pr ready)",
                "command(git rebase)",
            ])
    if config.adapter.startswith("android"):
        grants.append("command(./gradlew)")
    return grants


def build_automation_config(
    spec: AgentScheduleSpec,
    project_slug: str,
    config: TinyTeamConfig,
    repo_root: Path,
    workspace_path: Path,
    worktree_root: Path,
    plugin_dir: Path,
    timezone_iana: str,
    project_id: str = "",
) -> Dict[str, object]:
    """Generate the Antigravity scheduled automation JSON dictionary for one agent.

    Args:
        spec: Role schedule metadata.
        project_slug: Normalized lowercase project slug.
        config: Loaded :class:`TinyTeamConfig`.
        repo_root: Primary repository root directory.
        workspace_path: Agent's dedicated worktree path.
        worktree_root: Base directory holding isolated per-agent worktrees.
        plugin_dir: Installed TinyTeam plugin directory path.
        timezone_iana: IANA timezone name (e.g., ``America/Los_Angeles``).
        project_id: Optional Antigravity sidebar project UUID so conversations appear in the same sidebar.
    """
    title = build_agent_title(project_slug, spec.agent)
    effective_cron = resolve_agent_cron(spec, config)
    dispatcher_script = plugin_dir / "scripts" / "dispatch_events.py"
    grants = build_access_grants(spec, workspace_path, plugin_dir, config)
    if project_id:
        args: List[str] = [
            f"CRON_TZ={timezone_iana} {effective_cron}",
            "python3",
            str(dispatcher_script),
            "--repo-root",
            str(repo_root),
            "--worktree-root",
            str(worktree_root),
            "--plugin-dir",
            str(plugin_dir),
            "--project-id",
            project_id,
            "--launch-agent",
            spec.agent,
            "--check-first",
        ]
        if "command(agentapi)" not in grants:
            grants.append("command(agentapi)")
    else:
        prompt = build_agent_prompt(spec, project_slug, config, workspace_path, plugin_dir)
        args = [
            f"CRON_TZ={timezone_iana} {effective_cron}",
            "agentapi",
            "new-conversation",
            f"--model={spec.model}",
            f"--title={title}",
            "--",
            prompt,
        ]
    return {
        "builtin": "schedule",
        "args": args,
        "restart_policy": "always",
        "display_name": title,
        "description": f"{title} ({timezone_iana}) — {spec.summary}",
        "agent_permissions": {
            "workspace_uris": [f"file://{workspace_path}"],
            "access_grants": grants,
        },
    }


def build_dispatcher_automation_config(
    project_slug: str,
    config: TinyTeamConfig,
    repo_root: Path,
    worktree_root: Path,
    plugin_dir: Path,
    timezone_iana: str,
    project_id: str = "",
) -> Dict[str, object]:
    """Generate the 0-token GitHub event dispatcher automation for ``project_slug``.

    Args:
        project_slug: Normalized lowercase project slug.
        config: Loaded :class:`TinyTeamConfig`.
        repo_root: Primary repository root directory.
        worktree_root: Directory holding isolated per-agent worktrees.
        plugin_dir: Installed TinyTeam plugin directory.
        timezone_iana: IANA timezone for the cron schedule.
        project_id: Optional Antigravity sidebar project UUID for launched conversations.
    """
    title = build_agent_title(project_slug, DISPATCHER_NAME)
    dispatcher_cron = resolve_dispatcher_cron(config)
    dispatcher_script = plugin_dir / "scripts" / "dispatch_events.py"
    args: List[str] = [
        f"CRON_TZ={timezone_iana} {dispatcher_cron}",
        "python3",
        str(dispatcher_script),
        "--repo-root",
        str(repo_root),
        "--worktree-root",
        str(worktree_root),
        "--plugin-dir",
        str(plugin_dir),
        "--launch",
    ]
    if project_id:
        args.extend(["--project-id", project_id])
    return {
        "builtin": "schedule",
        "args": args,
        "restart_policy": "always",
        "display_name": title,
        "description": (
            f"{title} ({timezone_iana}) — 0-token GitHub poller launching "
            f"descriptive `<agent>: <issue/PR title>` conversations for new issues and /<role> slash commands."
        ),
        "agent_permissions": {
            "workspace_uris": [f"file://{repo_root}"],
            "access_grants": [
                f"read_file({plugin_dir})",
                "command(python3)",
                "command(gh issue list)",
                "command(gh pr list)",
                "command(git worktree)",
                "command(agentapi)",
            ],
        },
    }


def setup_project_automations(
    repo_root: Path,
    worktree_root: Path,
    sidecars_dir: Path,
    plugin_dir: Path,
    timezone_iana: str = DEFAULT_TIMEZONE,
    create_worktrees: bool = True,
    project_id: str = "",
) -> List[Dict[str, str]]:
    """Provision isolated per-agent workspaces and Antigravity automations for a repository.

    Args:
        repo_root: Target repository root containing ``.tinyteam.yml``.
        worktree_root: Directory under which per-agent worktrees are created.
        sidecars_dir: Antigravity automations config directory (``~/.gemini/config/sidecars``).
        plugin_dir: Installed TinyTeam plugin directory.
        timezone_iana: IANA timezone for cron schedules.
        create_worktrees: When True, creates actual git worktrees on disk.
        project_id: Optional Antigravity sidebar project UUID so every agent runs in the same sidebar.
    """
    config = load_config(repo_root / ".tinyteam.yml")
    project_slug = normalize_project_slug(config.project_name)
    created: List[Dict[str, str]] = []
    for spec in AGENT_SPECS:
        workspace_path = build_agent_workspace_path(worktree_root, project_slug, spec.agent)
        if create_worktrees:
            ensure_agent_worktree(repo_root, workspace_path)
        slug = f"{project_slug}-{spec.agent.replace('_', '-')}"
        target_dir = sidecars_dir / slug
        target_dir.mkdir(parents=True, exist_ok=True)
        effective_cron = resolve_agent_cron(spec, config)
        payload = build_automation_config(
            spec=spec,
            project_slug=project_slug,
            config=config,
            repo_root=repo_root,
            workspace_path=workspace_path,
            worktree_root=worktree_root,
            plugin_dir=plugin_dir,
            timezone_iana=timezone_iana,
            project_id=project_id,
        )
        (target_dir / "sidecar.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        created.append({
            "id": slug,
            "display_name": build_agent_title(project_slug, spec.agent),
            "workspace": str(workspace_path),
            "cron": f"CRON_TZ={timezone_iana} {effective_cron}",
            "model": spec.model,
            "project_id": project_id,
        })

    # Always create the 0-token event dispatcher (polls new issues & /<role> slash commands).
    disp_slug = f"{project_slug}-{DISPATCHER_NAME}"
    disp_dir = sidecars_dir / disp_slug
    disp_dir.mkdir(parents=True, exist_ok=True)
    dispatcher_cron = resolve_dispatcher_cron(config)
    disp_payload = build_dispatcher_automation_config(
        project_slug=project_slug,
        config=config,
        repo_root=repo_root,
        worktree_root=worktree_root,
        plugin_dir=plugin_dir,
        timezone_iana=timezone_iana,
        project_id=project_id,
    )
    (disp_dir / "sidecar.json").write_text(json.dumps(disp_payload, indent=2) + "\n", encoding="utf-8")
    created.append({
        "id": disp_slug,
        "display_name": build_agent_title(project_slug, DISPATCHER_NAME),
        "workspace": str(repo_root),
        "cron": f"CRON_TZ={timezone_iana} {dispatcher_cron}",
        "model": "0-token-python",
        "project_id": project_id,
    })
    return created


def main(argv: Optional[List[str]] = None) -> int:
    """CLI entrypoint provisioning per-agent workspaces and Antigravity scheduled automations.

    Args:
        argv: Optional CLI arguments (defaults to ``sys.argv[1:]``).
    """
    parser = argparse.ArgumentParser(description="Set up per-agent workspaces and Antigravity automations for TinyTeam.")
    parser.add_argument("--repo-root", default=".", help="Repository root containing .tinyteam.yml.")
    parser.add_argument(
        "--worktree-root",
        default=str(Path.home() / "Desktop" / "Projects" / ".tinyteam-worktrees"),
        help="Base directory for isolated per-agent git worktrees.",
    )
    parser.add_argument("--sidecars-dir", default=DEFAULT_SIDECARS_DIR)
    parser.add_argument("--plugin-dir", default=DEFAULT_PLUGIN_DIR)
    parser.add_argument("--timezone", default=DEFAULT_TIMEZONE)
    parser.add_argument(
        "--project-id",
        default=os.environ.get("ANTIGRAVITY_PROJECT_ID", ""),
        help="Antigravity sidebar project UUID so all agents run inside the same sidebar project.",
    )
    parser.add_argument("--no-worktrees", action="store_true", help="Skip git worktree creation (testing only).")
    args = parser.parse_args(argv)

    created = setup_project_automations(
        repo_root=Path(args.repo_root).resolve(),
        worktree_root=Path(args.worktree_root).resolve(),
        sidecars_dir=Path(args.sidecars_dir).resolve(),
        plugin_dir=Path(args.plugin_dir).resolve(),
        timezone_iana=args.timezone,
        create_worktrees=not args.no_worktrees,
        project_id=args.project_id,
    )
    print(json.dumps(created, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
