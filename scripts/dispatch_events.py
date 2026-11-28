#!/usr/bin/env python3
"""Zero-token local/hourly GitHub event dispatcher for Antigravity TinyTeam automations."""

from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
from typing import Any, Dict, List, Optional, Sequence, Set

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
    """Scan open issues and PRs for untriaged new issues and unprocessed ``@tt-*`` / ``/<role>`` comments.

    Args:
        open_issues_and_prs: GitHub issue/PR dicts containing ``number``, ``author``, ``labels``, ``comments``, and ``isPullRequest``.
        repo_owner: Repository owner GitHub login.
        processed_ids: Set of previously handled event keys (``issue:<N>`` or ``comment:<id>:<agent>``).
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

        # 2. PR body mentions (e.g., developer tagging @tt-triager @tt-pm on PR creation)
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

        # 3. Issue & PR comments tagging @tt-<role> or /<role>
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
    # External newly opened issue on public repo also gets read-only triager analysis.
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


def launch_antigravity_conversation(
    target: DispatchTarget,
    config: TinyTeamConfig,
    repo_root: Path,
    worktree_root: Path,
    plugin_dir: Path,
) -> None:
    """Start a fresh Antigravity conversation titled ``<project>:<agent>`` in that agent's worktree.

    Args:
        target: Authorized :class:`DispatchTarget` to execute.
        config: Loaded :class:`TinyTeamConfig`.
        repo_root: Primary repository root directory.
        worktree_root: Base directory holding per-agent git worktrees.
        plugin_dir: Installed TinyTeam plugin directory.
    """
    project_slug = normalize_project_slug(config.project_name)
    workspace = build_agent_workspace_path(worktree_root, project_slug, target.agent)
    ensure_agent_worktree(repo_root, workspace)
    title = build_agent_title(project_slug, target.agent)
    spec_map = {s.agent: s for s in AGENT_SPECS}
    model = spec_map[target.agent].model if target.agent in spec_map else "gemini-4-carbon-high"
    role_doc = resolve_role_doc_path(workspace, plugin_dir, target.agent)
    kind = "PR" if target.is_pull_request else "Issue"
    prompt = (
        f"You are TinyTeam agent `{target.agent}` (`{title}`) for `{config.project_name}`.\n"
        f"1. Work strictly inside your isolated workspace `{workspace}` after `git fetch origin && git checkout --detach origin/main`.\n"
        f"2. Read `{workspace / '.tinyteam.yml'}`, `{workspace / config.rules_path}`, and `{role_doc}`.\n"
        f"3. Handle {kind} #{target.issue_number} (trigger: `{target.trigger}`, actor: `{target.actor}`):\n"
        f"   {target.instruction}\n"
        f"4. Sign every GitHub comment with `<!-- tinyteam-agent:{target.agent} -->` and your persona header.\n"
        f"   - If `triager` approves a valid current-scope issue, tag `@tt-developer` to start implementation.\n"
        f"   - If `developer` opens/updates a PR, tag `@tt-triager @tt-pm` for review.\n"
    )
    subprocess.check_call(
        ["agentapi", "new-conversation", f"--model={model}", f"--title={title}", "--", prompt]
    )


def main(argv: Optional[List[str]] = None) -> int:
    """CLI entrypoint checking for new issues / mentions and optionally launching Antigravity runs.

    Args:
        argv: Optional CLI arguments (defaults to ``sys.argv[1:]``).
    """
    parser = argparse.ArgumentParser(description="0-token GitHub issue/comment event dispatcher for TinyTeam.")
    parser.add_argument("--repo-root", default=".")
    parser.add_argument("--worktree-root", default=str(DEFAULT_WORKTREE_ROOT))
    parser.add_argument("--plugin-dir", default=DEFAULT_PLUGIN_DIR)
    parser.add_argument("--launch", action="store_true", help="Launch Antigravity conversations via agentapi.")
    parser.add_argument("--mark-processed", action="store_true", help="Record dispatched events in state cursor.")
    args = parser.parse_args(argv)

    repo_root = Path(args.repo_root).resolve()
    config = load_config(repo_root / ".tinyteam.yml")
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
        if args.launch:
            launch_antigravity_conversation(
                target=target,
                config=config,
                repo_root=repo_root,
                worktree_root=Path(args.worktree_root).resolve(),
                plugin_dir=Path(args.plugin_dir).resolve(),
            )
        if args.launch or args.mark_processed:
            processed_list.append(key)
        output_events.append({"event_key": key, **asdict(target)})

    if args.launch or args.mark_processed:
        save_dispatcher_state(state_path, processed_list)
    print(json.dumps({"dispatched": len(output_events), "events": output_events}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
