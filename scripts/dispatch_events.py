#!/usr/bin/env python3
"""Zero-token local/5-min GitHub event dispatcher and Antigravity conversation launcher."""

from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple
import urllib.request

from route_comment_event import (
    DispatchTarget,
    count_trailing_agent_handoffs,
    detect_sender_agent,
    route_comment_event,
)
from setup_antigravity_automations import (
    AGENT_SPECS,
    DEFAULT_PLUGIN_DIR,
    MODEL_GEMINI_4_CARBON_HIGH,
    build_agent_workspace_path,
    ensure_agent_worktree,
    normalize_project_slug,
    resolve_role_doc_path,
)
from tinyteam_cli import detect_repo_slug, needs_owner_or_queue_triage
from tinyteam_config import (
    PrReviewConfig,
    SecurityConfig,
    TinyTeamConfig,
    load_config,
    matches_any_glob,
)
from tinyteam_roles import (
    AgentRole,
    TRIAGE_SKIP_LABELS,
    TriggerSource,
    TypeLabel,
    normalize_role,
)


MAX_STORED_EVENT_IDS: int = 500
MAX_TITLE_LENGTH: int = 72
DEFAULT_WORKTREE_ROOT: Path = Path.home() / "Desktop" / "Projects" / ".tinyteam-worktrees"

USER_FACING_TYPE_LABELS: Tuple[TypeLabel, ...] = (TypeLabel.FEATURE_REQUEST, TypeLabel.UX)

DEFAULT_ROLE_TASK_TITLES: Dict[AgentRole, str] = {
    AgentRole.CODE_QA: "Scheduled code audit",
    AgentRole.UX_QA: "Scheduled UI & visual diff audit",
    AgentRole.PM: "Weekly PRD sync",
    AgentRole.TRIAGER: "Daily issue triage",
    AgentRole.STAFF: "PR & architecture review",
    AgentRole.DEVELOPER: "Approved queue run",
    AgentRole.TEAM_TUNER: "Weekly team tuning",
}


def select_stage1_pr_reviewers(
    changed_files: Sequence[str],
    pr_labels: Sequence[str],
    pr_review: PrReviewConfig,
) -> List[AgentRole]:
    """Select conditional Stage 1 PR reviewers based on changed paths and ``pr_review:`` rules.

    Skips ``pm`` on non-user-facing PRs, skips ``ux_qa`` on non-UI PRs, keeps ``code_qa``
    off routine PRs unless opted in via ``code_qa_on_pr_paths``, and never returns ``triager``.

    Args:
        changed_files: Repo-relative file paths modified in the pull request.
        pr_labels: GitHub labels currently applied to the pull request.
        pr_review: Loaded :class:`PrReviewConfig` policy.
    """
    reviewers: List[AgentRole] = []
    if pr_review.pm_on_user_facing:
        pm_path_match = bool(pr_review.pm_paths) and any(
            matches_any_glob(path, pr_review.pm_paths) for path in changed_files
        )
        pm_label_match = not pr_review.pm_paths and any(lbl in USER_FACING_TYPE_LABELS for lbl in pr_labels)
        if pm_path_match or pm_label_match:
            reviewers.append(AgentRole.PM)
    if pr_review.ux_qa_paths and any(matches_any_glob(path, pr_review.ux_qa_paths) for path in changed_files):
        reviewers.append(AgentRole.UX_QA)
    if pr_review.code_qa_on_pr_paths and any(
        matches_any_glob(path, pr_review.code_qa_on_pr_paths) for path in changed_files
    ):
        reviewers.append(AgentRole.CODE_QA)
    return reviewers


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
    deduped = list(dict.fromkeys(processed_ids))
    payload = {
        "last_checked_iso": datetime.now(timezone.utc).isoformat(),
        "processed_ids": deduped[-MAX_STORED_EVENT_IDS:],
    }
    state_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def build_conversation_title(
    agent: str,
    issue_number: int = 0,
    is_pull_request: bool = False,
    issue_title: str = "",
    instruction: str = "",
) -> str:
    """Format a concise, role-first sidebar conversation title without redundant project prefixes.

    Args:
        agent: Canonical TinyTeam role name (e.g., ``triager``, ``pm``, ``developer``).
        issue_number: GitHub issue or pull request number (``0`` for scheduled passes).
        is_pull_request: True when targeting a Pull Request rather than an Issue.
        issue_title: GitHub issue or PR title if known.
        instruction: Optional custom directive text when no issue title is available.
    """
    clean_title = " ".join(issue_title.strip().split())
    if issue_number > 0:
        ref = f"PR #{issue_number}" if is_pull_request else f"#{issue_number}"
        raw = f"{agent}: {ref} — {clean_title}" if clean_title else f"{agent}: {ref}"
    else:
        fallback = DEFAULT_ROLE_TASK_TITLES.get(agent, "On-demand run")
        first_line = " ".join(instruction.strip().splitlines()[0].split()) if instruction.strip() else ""
        label = first_line if first_line and len(first_line) <= 50 else fallback
        raw = f"{agent}: {label}"
    if len(raw) <= MAX_TITLE_LENGTH:
        return raw
    return raw[: MAX_TITLE_LENGTH - 1].rstrip() + "…"


def _coalesce_dispatches(
    raw_dispatches: Sequence[Tuple[str, DispatchTarget]],
) -> List[Tuple[str, DispatchTarget]]:
    """Deduplicate multiple pending triggers targeting the same ``(agent, issue_number)`` in one poll.

    Args:
        raw_dispatches: Unmerged ``(event_key, DispatchTarget)`` pairs from a single GitHub poll.
    """
    grouped: Dict[Tuple[str, int], List[Tuple[str, DispatchTarget]]] = {}
    order: List[Tuple[str, int]] = []
    for key, target in raw_dispatches:
        bucket_key = (target.agent, target.issue_number)
        if bucket_key not in grouped:
            grouped[bucket_key] = []
            order.append(bucket_key)
        grouped[bucket_key].append((key, target))

    coalesced: List[Tuple[str, DispatchTarget]] = []
    for bucket_key in order:
        entries = grouped[bucket_key]
        if len(entries) == 1:
            coalesced.append(entries[0])
            continue
        primary_key, primary_target = entries[-1]
        absorbed = tuple(k for k, _ in entries[:-1])
        merged_instr = "\n\n---\n\n".join(
            dict.fromkeys(t.instruction.strip() for _, t in entries if t.instruction.strip())
        )
        merged_target = DispatchTarget(
            agent=primary_target.agent,
            issue_number=primary_target.issue_number,
            is_pull_request=primary_target.is_pull_request,
            trigger=primary_target.trigger,
            actor=primary_target.actor,
            instruction=merged_instr or primary_target.instruction,
            issue_title=primary_target.issue_title or entries[0][1].issue_title,
            absorbed_event_keys=absorbed,
            head_sha=primary_target.head_sha or next((t.head_sha for _, t in entries if t.head_sha), ""),
        )
        coalesced.append((primary_key, merged_target))
    return coalesced


def collect_pending_dispatches(
    open_issues_and_prs: Sequence[Dict[str, Any]],
    repo_owner: str,
    processed_ids: Set[str],
    security: Optional[SecurityConfig] = None,
) -> List[Tuple[str, DispatchTarget]]:
    """Scan open issues and PRs for untriaged new issues and unprocessed ``/<role>`` comments.

    Multiple triggers targeting the same ``(agent, issue_number)`` within one poll (e.g., PR body
    plus a comment on the same PR) are coalesced into a single launch so agents never double-run.

    Args:
        open_issues_and_prs: GitHub issue/PR dicts containing ``number``, ``title``, ``author``, ``labels``, ``comments``, and ``isPullRequest``.
        repo_owner: Repository owner GitHub login.
        processed_ids: Set of previously handled event keys.
        security: Optional :class:`SecurityConfig` enforcing handoff caps and comment guards.
    """
    sec = security or SecurityConfig()
    raw_dispatches: List[Tuple[str, DispatchTarget]] = []
    for item in open_issues_and_prs:
        number = int(item["number"])
        title = str(item.get("title", ""))
        is_pr = bool(item.get("isPullRequest", False))
        issue_author = str(item.get("author", {}).get("login", ""))
        labels = [lbl["name"] if isinstance(lbl, dict) else str(lbl) for lbl in item.get("labels", [])]
        comments = item.get("comments", [])
        comment_agents_already_replied = {
            agent
            for c in comments
            for agent in (detect_sender_agent(str(c.get("body", ""))),)
            if agent is not None
        }

        # 1. Newly opened untriaged issue -> auto-dispatch triager
        issue_key = f"issue-open:{number}"
        if not is_pr and issue_key not in processed_ids and _should_triage_new_issue(item, labels, repo_owner):
            target = DispatchTarget(
                agent=AgentRole.TRIAGER,
                issue_number=number,
                is_pull_request=False,
                trigger=TriggerSource.ISSUE_OPENED,
                actor=issue_author,
                instruction=f"Triage newly opened issue #{number}: {title}",
                issue_title=title,
            )
            raw_dispatches.append((issue_key, target))

        # 2. PR body slash commands (skip if that agent already posted a signed review comment on this PR)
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
                issue_title=title,
            )
            for target in pr_targets:
                key = f"pr-body:{number}:{target.agent}"
                if key not in processed_ids and target.agent not in comment_agents_already_replied:
                    raw_dispatches.append((key, target))

        # 3. Issue & PR comments containing /<role> or /tt <role>
        seen_bodies: List[str] = []
        for comment in comments:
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
                issue_title=title,
            )
            seen_bodies.append(comment_body)
            for target in comment_targets:
                key = f"comment:{comment_id}:{target.agent}"
                if key not in processed_ids:
                    raw_dispatches.append((key, target))
    return _coalesce_dispatches(raw_dispatches)


def _should_triage_new_issue(item: Dict[str, Any], labels: Sequence[str], repo_owner: str) -> bool:
    """Return True if an open issue has not been triaged yet and is not a dashboard/backlog item.

    Args:
        item: GitHub issue JSON dictionary.
        labels: Extracted GitHub label names.
        repo_owner: Repository owner login.
    """
    if needs_owner_or_queue_triage(item, repo_owner):
        return True
    if any(lbl in TRIAGE_SKIP_LABELS for lbl in labels):
        return False
    return not any(
        detect_sender_agent(str(c.get("body", ""))) == AgentRole.TRIAGER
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


def fetch_thread_metadata(repo: str, number: int) -> Tuple[bool, str]:
    """Best-effort lookup of ``(is_pull_request, title)`` for a direct ``--issue`` launch.

    Args:
        repo: GitHub ``owner/repo`` slug.
        number: GitHub issue or pull request number.
    """
    for kind, is_pr in (("pr", True), ("issue", False)):
        try:
            raw = subprocess.check_output(
                ["gh", kind, "view", str(number), "--repo", repo, "--json", "title"],
                stderr=subprocess.DEVNULL,
                text=True,
            )
            data = json.loads(raw)
            if data.get("title"):
                return is_pr, str(data["title"])
        except Exception:
            continue
    return False, ""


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
        title: Descriptive sidebar conversation title (e.g., ``triager: PR #12 — Add README``).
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
        title: Descriptive sidebar conversation title.
    """
    java_hint = (
        ' Use `JAVA_HOME="/Applications/Android Studio.app/Contents/jbr/Contents/Home"` when running `./gradlew`.'
        if config.adapter.startswith("android")
        else ""
    )
    if target.issue_number > 0:
        kind = "PR" if target.is_pull_request else "Issue"
        heading = f" ({target.issue_title})" if target.issue_title else ""
        task_line = (
            f"3. Handle {kind} #{target.issue_number}{heading} (trigger: `{target.trigger}`, actor: `{target.actor}`):\n"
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
        f"   - If `developer` opens/updates a PR, tag `/staff` (plus conditional `/pm` or `/ux-qa` only when `pr_review:` paths apply; never tag `/triager` on PRs).{java_hint}\n"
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
    """Start a fresh conversation inside ``project_id`` with a descriptive role-first title.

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
    title = build_conversation_title(
        agent=target.agent,
        issue_number=target.issue_number,
        is_pull_request=target.is_pull_request,
        issue_title=target.issue_title,
        instruction=target.instruction,
    )
    spec_map = {s.agent: s for s in AGENT_SPECS}
    model = spec_map[target.agent].model if target.agent in spec_map else MODEL_GEMINI_4_CARBON_HIGH
    role_doc = resolve_role_doc_path(workspace, plugin_dir, target.agent)
    prompt = build_agent_launch_prompt(target, config, workspace, role_doc, title)
    tags = ["tinyteam", target.agent]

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


def _run_serialized_poll(
    args: argparse.Namespace,
    config: TinyTeamConfig,
    repo_root: Path,
    worktree_root: Path,
    plugin_dir: Path,
) -> int:
    """Execute a file-locked GitHub poll pass so concurrent runs never double-dispatch agents.

    Args:
        args: Parsed CLI namespace.
        config: Loaded :class:`TinyTeamConfig`.
        repo_root: Primary repository root directory.
        worktree_root: Base directory holding per-agent git worktrees.
        plugin_dir: Installed TinyTeam plugin directory.
    """
    metrics_dir = repo_root / ".tinyteam-metrics"
    metrics_dir.mkdir(parents=True, exist_ok=True)
    lock_path = metrics_dir / "dispatcher.lock"
    state_path = metrics_dir / "dispatcher_state.json"

    with lock_path.open("w", encoding="utf-8") as lock_fh:
        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
        repo = detect_repo_slug(repo_root)
        owner = repo.split("/", 1)[0]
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
                processed_list.extend(target.absorbed_event_keys)
            output_events.append({"event_key": key, **asdict(target), **launch_info})

        if args.launch or args.mark_processed:
            save_dispatcher_state(state_path, processed_list)
        print(json.dumps({"dispatched": len(output_events), "events": output_events}, indent=2))
        return 0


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
    parser.add_argument("--launch-agent", default="", help="Directly launch one role (code_qa, ux_qa, pm, triager, staff, developer, team_tuner).")
    parser.add_argument("--issue", default="", help="Optional issue/PR number for --launch-agent.")
    parser.add_argument("--instruction", default="", help="Optional directive text for --launch-agent.")
    args = parser.parse_args(argv)

    repo_root = Path(args.repo_root).resolve()
    config = load_config(repo_root / ".tinyteam.yml")
    worktree_root = Path(args.worktree_root).resolve()
    plugin_dir = Path(args.plugin_dir).resolve()

    if args.launch_agent:
        role = normalize_role(args.launch_agent)
        if role is None:
            raise SystemExit(f"Unknown TinyTeam role for --launch-agent: '{args.launch_agent}'")
        issue_num = int(str(args.issue).lstrip("#")) if str(args.issue).lstrip("#").isdigit() else 0
        is_pr, issue_title = (False, "")
        if issue_num > 0:
            is_pr, issue_title = fetch_thread_metadata(detect_repo_slug(repo_root), issue_num)
        default_instr = (
            f"Inspect and act on #{issue_num} following your role playbook."
            if issue_num > 0
            else f"Run your scheduled/on-demand {role} pass on {config.project_name}."
        )
        target = DispatchTarget(
            agent=role,
            issue_number=issue_num,
            is_pull_request=is_pr,
            trigger=TriggerSource.DIRECT_LAUNCH,
            actor=os.environ.get("USER", "owner"),
            instruction=args.instruction or default_instr,
            issue_title=issue_title,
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

    return _run_serialized_poll(args, config, repo_root, worktree_root, plugin_dir)


if __name__ == "__main__":
    sys.exit(main())
