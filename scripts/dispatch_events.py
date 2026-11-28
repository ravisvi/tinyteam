#!/usr/bin/env python3
"""Zero-token local/5-min GitHub event dispatcher and Antigravity conversation launcher."""

from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any, Callable, Dict, List, Optional, Sequence, Set
import urllib.request

from route_comment_event import DispatchTarget, count_trailing_agent_handoffs, route_comment_event
from setup_antigravity_automations import (
    AGENT_SPECS,
    DEFAULT_PLUGIN_DIR,
    build_agent_title,
    build_agent_workspace_path,
    ensure_agent_worktree,
    normalize_project_slug,
    resolve_role_doc_path,
)
from tinyteam_cli import detect_repo_slug, needs_owner_or_queue_triage
from tinyteam_config import SecurityConfig, TinyTeamConfig, load_config


MAX_STORED_EVENT_IDS: int = 500
DEFAULT_WORKTREE_ROOT: Path = Path.home() / "Desktop" / "Projects" / ".tinyteam-worktrees"


def load_dispatcher_state(state_path: Path) -> Dict[str, Any]:
    """Load persisted dispatcher cursor and processed event IDs from ``state_path``.

    Args:
        state_path: Path to ``.tinyteam-metrics/dispatcher_state.json``.
    """
    if not state_path.is_file():
        return {"processed_ids": [], "last_checked_iso": ""}
    return json.loads(state_path.read_text(encoding="utf-8"))


def save_dispatcher_state(state_path: Path, processed_ids: Sequence[str]) -> None:
    """Persist trimmed processed event IDs and current UTC timestamp to ``state_path``.

    Args:
        state_path: Destination JSON file path.
        processed_ids: Ordered list of already-dispatched event keys.
    """
    state_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "last_checked_iso": datetime.now(timezone.utc).isoformat(),
        "processed_ids": list(processed_ids)[-MAX_STORED_EVENT_IDS:],
    }
    state_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def collect_pending_dispatches(
    open_issues_and_prs: Sequence[Dict[str, Any]],
    repo_owner: str,
    processed_ids: Set[str],
    security: Optional[SecurityConfig] = None,
) -> List[tuple]:
    """Scan open issues and PRs for untriaged new issues and unprocessed ``/<role>`` comments.

    Args:
        open_issues_and_prs: GitHub issue/PR dicts containing ``number``, ``author``, ``labels``, ``comments``, and ``isPullRequest``.
        repo_owner: Repository owner GitHub login.
        processed_ids: Set of previously handled event keys (``issue-open:<N>`` or ``comment:<id>:<agent>``).
        security: Optional :class:`SecurityConfig` enforcing handoff caps and comment guards.
    """
    sec = security or SecurityConfig()
    dispatches: List[tuple] = []
    for item in open_issues_and_prs:
        number = int(item["number"])
        is_pr = bool(item.get("isPullRequest", False))
        issue_author = str(item.get("author", {}).get("login", ""))
        labels = [lbl["name"] if isinstance(lbl, dict) else str(lbl) for lbl in item.get("labels", [])]

        # 1. Newly opened untriaged issue -> auto-dispatch triager
        issue_key = f"issue-open:{number}"
        if not is_pr and issue_key not in processed_ids and _should_triage_new_issue(item, labels, repo_owner):
            target = DispatchTarget(
                agent="triager",
                issue_number=number,
                is_pull_request=False,
                trigger="issue_opened",
                actor=issue_author,
                instruction=f"Triage newly opened issue #{number}: {item.get('title', '')}",
            )
            dispatches.append((issue_key, target))

        # 2. PR body slash commands (e.g., developer tagging /triager /pm on PR creation)
        if is_pr and item.get("body"):
            pr_targets = route_comment_event(
                issue_number=number,
                is_pull_request=True,
                comment_body=str(item.get("body", "")),
                comment_author=issue_author,
                issue_author=issue_author,
                issue_labels=labels,
                repository_owner=repo_owner,
                max_handoffs_per_thread=sec.max_handoffs_per_thread,
                owner_only_comment_triggers=sec.owner_only_comment_triggers,
                require_owner_approval_for_tuner_and_external=sec.require_owner_approval_for_tuner_and_external,
            )
            for target in pr_targets:
                key = f"pr-body:{number}:{target.agent}"
                if key not in processed_ids:
                    dispatches.append((key, target))

        # 3. Issue & PR comments containing /<role> or /tt <role>
        seen_bodies: List[str] = []
        for comment in item.get("comments", []):
            comment_id = str(comment.get("id") or comment.get("url") or hash(comment.get("body", "")))
            comment_author = str(comment.get("author", {}).get("login", ""))
            comment_body = str(comment.get("body", ""))
            prior_handoffs = count_trailing_agent_handoffs(seen_bodies)
            comment_targets = route_comment_event(
                issue_number=number,
                is_pull_request=is_pr,
                comment_body=comment_body,
                comment_author=comment_author,
                issue_author=issue_author,
                issue_labels=labels,
                repository_owner=repo_owner,
                prior_agent_handoffs=prior_handoffs,
                max_handoffs_per_thread=sec.max_handoffs_per_thread,
                owner_only_comment_triggers=sec.owner_only_comment_triggers,
                require_owner_approval_for_tuner_and_external=sec.require_owner_approval_for_tuner_and_external,
            )
            seen_bodies.append(comment_body)
            for target in comment_targets:
                key = f"comment:{comment_id}:{target.agent}"
                if key not in processed_ids:
                    dispatches.append((key, target))
    return dispatches


def _should_triage_new_issue(item: Dict[str, Any], labels: Sequence[str], repo_owner: str) -> bool:
    """Return True if an open issue has not been triaged yet and is not a dashboard/backlog item.

    Args:
        item: GitHub issue JSON dictionary.
        labels: Extracted GitHub label names.
        repo_owner: Repository owner login.
    """
    if needs_owner_or_queue_triage(item, repo_owner):
        return True
    skip = (
        "tinyteam:dashboard",
        "scope:backlog",
        "state:approved",
        "state:pushback",
        "state:in-progress",
        "state:pr-open",
        "state:needs-human-approval",
    )
    if any(lbl in skip for lbl in labels):
        return False
    return not any(
        "<!-- tinyteam-agent:triager -->" in str(c.get("body", ""))
        for c in item.get("comments", [])
    )


def fetch_open_threads(repo: str) -> List[Dict[str, Any]]:
    """Fetch open issues and PRs with comments from GitHub via ``gh`` CLI (0 LLM tokens).

    Args:
        repo: GitHub ``owner/repo`` slug.
    """
    issues_raw = subprocess.check_output(
        [
            "gh", "issue", "list", "--repo", repo, "--state", "open", "--limit", "50",
            "--json", "number,title,body,author,labels,comments",
        ],
        text=True,
    )
    prs_raw = subprocess.check_output(
        [
            "gh", "pr", "list", "--repo", repo, "--state", "open", "--limit", "30",
            "--json", "number,title,body,author,labels,comments",
        ],
        text=True,
    )
    issues = json.loads(issues_raw) if issues_raw.strip() else []
    prs = json.loads(prs_raw) if prs_raw.strip() else []
    for item in issues:
        item["isPullRequest"] = False
    for item in prs:
        item["isPullRequest"] = True
    return issues + prs


def resolve_agentapi_bin() -> str:
    """Resolve the absolute ``agentapi`` binary path for headless automation fallbacks."""
    found = shutil.which("agentapi")
    if found:
        return found
    return str(Path.home() / ".gemini" / "antigravity" / "bin" / "agentapi")


def create_conversation_via_ls(
    title: str,
    model: str,
    prompt: str,
    project_id: str,
    tags: Sequence[str],
    ls_address: str,
    csrf_token: str,
) -> Dict[str, Any]:
    """Create and start a conversation directly inside ``project_id`` via Antigravity ``ConversationService``.

    Args:
        title: Conversation title shown in the sidebar (e.g., ``simplyfit:developer``).
        model: Model identifier or tier alias.
        prompt: Initial task prompt sent to start the agent immediately.
        project_id: Target Antigravity sidebar project UUID.
        tags: Metadata tags attached to the conversation.
        ls_address: Local Antigravity language server ``host:port``.
        csrf_token: CSRF token from ``ANTIGRAVITY_CSRF_TOKEN``.
    """
    payload: Dict[str, Any] = {
        "title": title,
        "model": model,
        "tags": list(tags),
        "prompt": [{"text": prompt}],
    }
    if project_id:
        payload["projectId"] = project_id
    req = urllib.request.Request(
        f"http://{ls_address}/product.v1.ConversationService/CreateConversation",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "x-antigravity-csrf-token": csrf_token,
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def build_agent_launch_prompt(
    target: DispatchTarget,
    config: TinyTeamConfig,
    workspace: Path,
    role_doc: Path,
    title: str,
) -> str:
    """Build a self-contained Antigravity prompt for ``target`` pinned to its isolated worktree.

    Args:
        target: Authorized :class:`DispatchTarget` describing the agent and task.
        config: Loaded :class:`TinyTeamConfig`.
        workspace: Dedicated git worktree directory owned by this agent.
        role_doc: Resolved path to ``.tinyteam/agents/<role>.md`` or plugin default playbook.
        title: Conversation title (``<project>:<agent>``).
    """
    java_hint = (
        ' Use `JAVA_HOME="/Applications/Android Studio.app/Contents/jbr/Contents/Home"` when running `./gradlew`.'
        if config.adapter.startswith("android")
        else ""
    )
    if target.issue_number > 0:
        kind = "PR" if target.is_pull_request else "Issue"
        task_line = (
            f"3. Handle {kind} #{target.issue_number} (trigger: `{target.trigger}`, actor: `{target.actor}`):\n"
            f"   {target.instruction}\n"
        )
    else:
        task_line = f"3. Execute your standard `{target.agent}` pass: {target.instruction}\n"

    return (
        f"You are TinyTeam agent `{target.agent}` (`{title}`) for `{config.project_name}`.\n"
        f"1. Work strictly inside your isolated workspace `{workspace}` after `git fetch origin && git checkout --detach origin/main`.\n"
        f"2. Read `{workspace / '.tinyteam.yml'}`, `{workspace / config.rules_path}`, and `{role_doc}`.\n"
        f"{task_line}"
        f"4. Sign every GitHub comment with `<!-- tinyteam-agent:{target.agent} -->` and your slash-command persona header (never use `@`-mentions for TinyTeam roles).\n"
        f"   - If `triager` approves a valid current-scope issue, include `/developer` to hand off implementation.\n"
        f"   - If `developer` opens/updates a PR, include `/triager /pm` for code and product review.{java_hint}\n"
    )


def launch_antigravity_conversation(
    target: DispatchTarget,
    config: TinyTeamConfig,
    repo_root: Path,
    worktree_root: Path,
    plugin_dir: Path,
    project_id: str = "",
    ls_launcher: Optional[Callable[..., Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Start a fresh ``<project>:<agent>`` conversation inside ``project_id`` (falling back to ``agentapi``).

    Args:
        target: Authorized :class:`DispatchTarget` to execute.
        config: Loaded :class:`TinyTeamConfig`.
        repo_root: Primary repository root directory.
        worktree_root: Base directory holding per-agent git worktrees.
        plugin_dir: Installed TinyTeam plugin directory.
        project_id: Optional Antigravity sidebar project UUID (defaults to ``ANTIGRAVITY_PROJECT_ID``).
        ls_launcher: Optional injectable launcher callable for unit testing.
    """
    project_slug = normalize_project_slug(config.project_name)
    workspace = build_agent_workspace_path(worktree_root, project_slug, target.agent)
    ensure_agent_worktree(repo_root, workspace)
    title = build_agent_title(project_slug, target.agent)
    spec_map = {s.agent: s for s in AGENT_SPECS}
    model = spec_map[target.agent].model if target.agent in spec_map else "gemini-4-carbon-high"
    role_doc = resolve_role_doc_path(workspace, plugin_dir, target.agent)
    prompt = build_agent_launch_prompt(target, config, workspace, role_doc, title)
    tags = ["tinyteam", project_slug, title]

    resolved_project_id = project_id or os.environ.get("ANTIGRAVITY_PROJECT_ID", "")
    ls_address = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "")
    csrf_token = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "")
    if ls_address and csrf_token:
        launcher = ls_launcher or create_conversation_via_ls
        resp = launcher(
            title=title,
            model=model,
            prompt=prompt,
            project_id=resolved_project_id,
            tags=tags,
            ls_address=ls_address,
            csrf_token=csrf_token,
        )
        conv = resp.get("conversation", {})
        return {
            "transport": "ConversationService",
            "conversation_id": conv.get("id", ""),
            "project_id": resolved_project_id,
            "title": title,
        }

    subprocess.check_call(
        [resolve_agentapi_bin(), "new-conversation", f"--model={model}", f"--title={title}", "--", prompt]
    )
    return {
        "transport": "agentapi",
        "conversation_id": "",
        "project_id": resolved_project_id,
        "title": title,
    }


def main(argv: Optional[List[str]] = None) -> int:
    """CLI entrypoint polling GitHub events or directly launching a single TinyTeam agent in the sidebar.

    Args:
        argv: Optional CLI arguments (defaults to ``sys.argv[1:]``).
    """
    parser = argparse.ArgumentParser(description="0-token GitHub issue/comment dispatcher and agent launcher.")
    parser.add_argument("--repo-root", default=".")
    parser.add_argument("--worktree-root", default=str(DEFAULT_WORKTREE_ROOT))
    parser.add_argument("--plugin-dir", default=DEFAULT_PLUGIN_DIR)
    parser.add_argument("--project-id", default=os.environ.get("ANTIGRAVITY_PROJECT_ID", ""))
    parser.add_argument("--launch", action="store_true", help="Launch Antigravity conversations for pending events.")
    parser.add_argument("--mark-processed", action="store_true", help="Record dispatched events in state cursor.")
    parser.add_argument("--launch-agent", default="", help="Directly launch one role (code_qa, ux_qa, pm, triager, developer, team_tuner).")
    parser.add_argument("--issue", default="", help="Optional issue/PR number for --launch-agent.")
    parser.add_argument("--instruction", default="", help="Optional directive text for --launch-agent.")
    args = parser.parse_args(argv)

    repo_root = Path(args.repo_root).resolve()
    config = load_config(repo_root / ".tinyteam.yml")
    worktree_root = Path(args.worktree_root).resolve()
    plugin_dir = Path(args.plugin_dir).resolve()

    if args.launch_agent:
        issue_num = int(str(args.issue).lstrip("#")) if str(args.issue).lstrip("#").isdigit() else 0
        default_instr = (
            f"Inspect and act on #{issue_num} following your role playbook."
            if issue_num > 0
            else f"Run your scheduled/on-demand {args.launch_agent} pass on {config.project_name}."
        )
        target = DispatchTarget(
            agent=args.launch_agent,
            issue_number=issue_num,
            is_pull_request=False,
            trigger="direct_launch",
            actor=os.environ.get("USER", "owner"),
            instruction=args.instruction or default_instr,
        )
        launch_info = launch_antigravity_conversation(
            target=target,
            config=config,
            repo_root=repo_root,
            worktree_root=worktree_root,
            plugin_dir=plugin_dir,
            project_id=args.project_id,
        )
        print(json.dumps({"launched": target.agent, **launch_info}, indent=2))
        return 0

    repo = detect_repo_slug(repo_root)
    owner = repo.split("/", 1)[0]
    state_path = repo_root / ".tinyteam-metrics" / "dispatcher_state.json"
    state = load_dispatcher_state(state_path)
    processed_list: List[str] = list(state.get("processed_ids", []))
    processed_set: Set[str] = set(processed_list)

    threads = fetch_open_threads(repo)
    pending = collect_pending_dispatches(threads, owner, processed_set, security=config.security)
    if not pending:
        print(json.dumps({"dispatched": 0, "events": []}))
        return 0

    output_events = []
    for key, target in pending:
        launch_info: Dict[str, Any] = {}
        if args.launch:
            launch_info = launch_antigravity_conversation(
                target=target,
                config=config,
                repo_root=repo_root,
                worktree_root=worktree_root,
                plugin_dir=plugin_dir,
                project_id=args.project_id,
            )
        if args.launch or args.mark_processed:
            processed_list.append(key)
        output_events.append({"event_key": key, **asdict(target), **launch_info})

    if args.launch or args.mark_processed:
        save_dispatcher_state(state_path, processed_list)
    print(json.dumps({"dispatched": len(output_events), "events": output_events}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
