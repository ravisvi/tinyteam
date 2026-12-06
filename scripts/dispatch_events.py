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
from pr_state_machine import (
    DEFAULT_TRUSTED_BOT_ACTORS,
    MAX_CHAINED_STEPS_PER_TRIGGER,
    evaluate_pr_state_machine,
    is_trusted_agent_actor,
    select_stage1_pr_reviewers,
)
from tinyteam_cli import detect_repo_slug, needs_owner_or_queue_triage
from tinyteam_config import SecurityConfig, TinyTeamConfig, load_config
from tinyteam_roles import (
    AgentLabel,
    AgentRole,
    IssueState,
    IssueStateLabel,
    SENSITIVE_ISSUE_LABELS,
    ScopeLabel,
    TRIAGE_SKIP_LABELS,
    TriggerSource,
    WatermarkKey,
    normalize_role,
)
from work_eligibility import (
    EligibilityResult,
    SCHEDULED_SWEEP_ROLES,
    check_sweep_role_eligibility,
    extract_watermarks_from_threads,
    fetch_compare_changed_files,
    list_changed_files_since,
)


MAX_STORED_EVENT_IDS: int = 500
MAX_TITLE_LENGTH: int = 72
DEFAULT_WORKTREE_ROOT: Path = Path.home() / "Desktop" / "Projects" / ".tinyteam-worktrees"

AGENT_PR_HANDOFF_TRIGGERS: Tuple[TriggerSource, ...] = (TriggerSource.HANDOFF,)

NON_SENSITIVE_AUTHOR_LABELS: Tuple[str, ...] = (
    AgentLabel.CODE_QA,
    AgentLabel.UX_QA,
    AgentLabel.PM,
    AgentLabel.DEVELOPER,
)

DEVELOPER_QUEUE_BLOCK_LABELS: Tuple[str, ...] = (
    ScopeLabel.BACKLOG,
    IssueStateLabel.IN_PROGRESS,
    IssueStateLabel.PR_OPEN,
    IssueStateLabel.NEEDS_HUMAN_APPROVAL,
    *SENSITIVE_ISSUE_LABELS,
)

DEFAULT_ROLE_TASK_TITLES: Dict[AgentRole, str] = {
    AgentRole.CODE_QA: "Scheduled code audit",
    AgentRole.UX_QA: "Scheduled UI & visual diff audit",
    AgentRole.PM: "Weekly PRD sync",
    AgentRole.TRIAGER: "Daily issue triage",
    AgentRole.STAFF: "PR & architecture review",
    AgentRole.DEVELOPER: "Approved queue run",
    AgentRole.TEAM_TUNER: "Weekly team tuning",
}

SWEEP_WATERMARK_SHA_KEY: Dict[AgentRole, WatermarkKey] = {
    AgentRole.CODE_QA: WatermarkKey.CODE_QA_SHA,
    AgentRole.UX_QA: WatermarkKey.UX_QA_SHA,
    AgentRole.PM: WatermarkKey.PM_SHA,
}


def load_dispatcher_state(state_path: Path) -> Dict[str, Any]:
    """Load persisted dispatcher cursor, PR SHA dedup map, and watermarks from ``state_path``.

    Args:
        state_path: Path to ``.tinyteam-metrics/dispatcher_state.json``.
    """
    if not state_path.is_file():
        return {"processed_ids": [], "recent_pr_dispatches": {}, "watermarks": {}, "last_checked_iso": ""}
    data = json.loads(state_path.read_text(encoding="utf-8"))
    data.setdefault("processed_ids", [])
    data.setdefault("recent_pr_dispatches", {})
    data.setdefault("watermarks", {})
    return data


def save_dispatcher_state(
    state_path: Path,
    processed_ids: Sequence[str],
    recent_pr_dispatches: Optional[Dict[str, str]] = None,
    watermarks: Optional[Dict[str, str]] = None,
) -> None:
    """Persist trimmed processed event IDs, PR SHA dedup entries, and watermarks to ``state_path``.

    Args:
        state_path: Destination JSON file path.
        processed_ids: Ordered list of already-dispatched event keys.
        recent_pr_dispatches: Optional map of ``<agent>:<pr_number>`` to last dispatched ``headRefOid``.
        watermarks: Optional persisted sweep watermarks dictionary.
    """
    state_path.parent.mkdir(parents=True, exist_ok=True)
    deduped = list(dict.fromkeys(processed_ids))
    pr_map = dict(list((recent_pr_dispatches or {}).items())[-MAX_STORED_EVENT_IDS:])
    payload = {
        "last_checked_iso": datetime.now(timezone.utc).isoformat(),
        "processed_ids": deduped[-MAX_STORED_EVENT_IDS:],
        "recent_pr_dispatches": pr_map,
        "watermarks": dict(watermarks or {}),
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
        agent: Canonical TinyTeam role name (e.g., ``triager``, ``staff``, ``developer``).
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


def _is_duplicate_pr_handoff(
    target: DispatchTarget,
    head_sha: str,
    recent_pr_dispatches: Dict[str, str],
) -> bool:
    """Return True if an agent PR handoff was already dispatched for ``(agent, pr, head_sha)``.

    Direct human owner triggers and new commits advancing ``head_sha`` are never suppressed.

    Args:
        target: Candidate :class:`DispatchTarget`.
        head_sha: Current PR head commit SHA (``headRefOid``).
        recent_pr_dispatches: Map of ``<agent>:<pr_number>`` to last dispatched commit SHA.
    """
    if not target.is_pull_request or not head_sha:
        return False
    if target.trigger not in AGENT_PR_HANDOFF_TRIGGERS:
        return False
    return recent_pr_dispatches.get(f"{target.agent}:{target.issue_number}") == head_sha


def _should_fast_track_owner_issue(
    item: Dict[str, Any],
    labels: Sequence[str],
    repo_owner: str,
    config: Optional[TinyTeamConfig],
) -> bool:
    """Return True when an owner-authored non-backlog issue should skip pre-triage to ``developer``.

    Args:
        item: Open GitHub issue JSON dictionary.
        labels: Extracted label names on the issue.
        repo_owner: Repository owner GitHub login.
        config: Optional loaded :class:`TinyTeamConfig`.
    """
    if config is None or not config.autonomy.owner_issues_skip_pre_triage:
        return False
    author = str(item.get("author", {}).get("login", "")).lower()
    if author != repo_owner.lower():
        return False
    if any(lbl in TRIAGE_SKIP_LABELS or lbl in SENSITIVE_ISSUE_LABELS for lbl in labels):
        return False
    return True


def _with_head_sha(target: DispatchTarget, head_sha: str) -> DispatchTarget:
    """Attach ``head_sha`` to ``target`` when missing.

    Args:
        target: Candidate :class:`DispatchTarget`.
        head_sha: PR head commit SHA string.
    """
    if not head_sha or target.head_sha:
        return target
    return DispatchTarget(
        agent=target.agent,
        issue_number=target.issue_number,
        is_pull_request=target.is_pull_request,
        trigger=target.trigger,
        actor=target.actor,
        instruction=target.instruction,
        issue_title=target.issue_title,
        absorbed_event_keys=target.absorbed_event_keys,
        head_sha=head_sha,
    )


def _is_buildable_approved_issue(item: Dict[str, Any]) -> bool:
    """Return True when ``item`` is an open approved issue not blocked by queue/security labels.

    Args:
        item: GitHub issue or pull request dictionary.
    """
    if item.get("isPullRequest"):
        return False
    labels = {lbl["name"] if isinstance(lbl, dict) else str(lbl) for lbl in item.get("labels", [])}
    return IssueStateLabel.APPROVED in labels and not any(lbl in DEVELOPER_QUEUE_BLOCK_LABELS for lbl in labels)


def _is_safe_approved_queue_issue(
    item: Dict[str, Any],
    repo_owner: str,
    trusted_bot_actors: Sequence[str] = DEFAULT_TRUSTED_BOT_ACTORS,
) -> bool:
    """Return True when an approved issue is safe from external prompt injection to wake ``developer``.

    Args:
        item: Open GitHub issue dictionary.
        repo_owner: Repository owner GitHub login.
        trusted_bot_actors: Authorized TinyTeam bot logins permitted to file QA/PM issues.
    """
    if not _is_buildable_approved_issue(item):
        return False
    labels = {lbl["name"] if isinstance(lbl, dict) else str(lbl) for lbl in item.get("labels", [])}
    author_lc = str(item.get("author", {}).get("login", "")).strip().lower()
    if author_lc and author_lc == repo_owner.strip().lower():
        return True
    trusted_bots = {b.lower() for b in trusted_bot_actors}
    return author_lc in trusted_bots and any(lbl in NON_SENSITIVE_AUTHOR_LABELS for lbl in labels)


def _collect_issue_open_dispatches(
    item: Dict[str, Any],
    labels: Sequence[str],
    repo_owner: str,
    processed_ids: Set[str],
    config: Optional[TinyTeamConfig],
) -> List[Tuple[str, DispatchTarget]]:
    """Collect intake or owner fast-track dispatch for a newly opened non-PR issue.

    Args:
        item: Open GitHub issue dictionary.
        labels: Extracted label names on the issue.
        repo_owner: Repository owner login.
        processed_ids: Already-handled event keys.
        config: Optional loaded :class:`TinyTeamConfig`.
    """
    number = int(item["number"])
    title = str(item.get("title", ""))
    issue_author = str(item.get("author", {}).get("login", ""))
    fast_key = f"owner-fast-track:{number}"
    issue_key = f"issue-open:{number}"
    if _should_fast_track_owner_issue(item, labels, repo_owner, config):
        if fast_key in processed_ids:
            return []
        return [(
            fast_key,
            DispatchTarget(
                agent=AgentRole.DEVELOPER,
                issue_number=number,
                is_pull_request=False,
                trigger=TriggerSource.OWNER_FAST_TRACK,
                actor=issue_author,
                instruction=f"Implement owner fast-tracked issue #{number}: {title}",
                issue_title=title,
            ),
        )]
    if _is_safe_approved_queue_issue(item, repo_owner):
        approved_key = f"issue-approved:{number}"
        if approved_key in processed_ids:
            return []
        return [(
            approved_key,
            DispatchTarget(
                agent=AgentRole.DEVELOPER,
                issue_number=number,
                is_pull_request=False,
                trigger=TriggerSource.ISSUE_APPROVED,
                actor=issue_author,
                instruction=f"Implement approved issue #{number}: {title}",
                issue_title=title,
            ),
        )]
    if issue_key not in processed_ids and _should_triage_new_issue(item, labels, repo_owner):
        return [(
            issue_key,
            DispatchTarget(
                agent=AgentRole.TRIAGER,
                issue_number=number,
                is_pull_request=False,
                trigger=TriggerSource.ISSUE_OPENED,
                actor=issue_author,
                instruction=f"Triage newly opened issue #{number}: {title}",
                issue_title=title,
            ),
        )]
    return []


def _collect_pr_body_dispatches(
    item: Dict[str, Any],
    labels: Sequence[str],
    repo_owner: str,
    processed_ids: Set[str],
    sec: SecurityConfig,
    pr_dedup: Dict[str, str],
    replied_agents: Set[AgentRole],
) -> List[Tuple[str, DispatchTarget]]:
    """Collect deduplicated slash-command dispatches from a Pull Request body.

    Args:
        item: Open GitHub PR dictionary.
        labels: Extracted label names on the PR.
        repo_owner: Repository owner login.
        processed_ids: Already-handled event keys.
        sec: Consolidated :class:`SecurityConfig`.
        pr_dedup: Cross-poll ``<agent>:<pr> -> head_sha`` dedup map.
        replied_agents: Roles that already posted a signed comment on this PR.
    """
    if not item.get("body"):
        return []
    number = int(item["number"])
    title = str(item.get("title", ""))
    head_sha = str(item.get("headRefOid", "")).strip()
    issue_author = str(item.get("author", {}).get("login", ""))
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
    results: List[Tuple[str, DispatchTarget]] = []
    for target in pr_targets:
        bound = _with_head_sha(target, head_sha)
        key = f"pr-body:{number}:{bound.agent}"
        if (
            key not in processed_ids
            and bound.agent not in replied_agents
            and not _is_duplicate_pr_handoff(bound, head_sha, pr_dedup)
        ):
            results.append((key, bound))
    return results


def _latest_agent_reply_indices(
    comments: Sequence[Dict[str, Any]],
    repo_owner: str,
) -> Dict[AgentRole, int]:
    """Map each trusted :class:`AgentRole` to the newest comment index it authored.

    Args:
        comments: Chronological GitHub comment dictionaries on an issue or PR.
        repo_owner: Repository owner GitHub login (only owner/bot comments count as authentic).
    """
    latest: Dict[AgentRole, int] = {}
    for idx, comment in enumerate(comments):
        author = str(comment.get("author", {}).get("login", ""))
        if not is_trusted_agent_actor(author, repo_owner):
            continue
        sender = detect_sender_agent(str(comment.get("body", "")))
        if sender is not None:
            latest[sender] = idx
    return latest


def _collect_comment_dispatches(
    item: Dict[str, Any],
    labels: Sequence[str],
    repo_owner: str,
    processed_ids: Set[str],
    sec: SecurityConfig,
    pr_dedup: Dict[str, str],
    latest_reply_idx: Optional[Dict[AgentRole, int]] = None,
) -> List[Tuple[str, DispatchTarget]]:
    """Collect deduplicated ``/<role>`` slash-command dispatches from issue or PR comments.

    Args:
        item: Open GitHub issue or PR dictionary.
        labels: Extracted label names.
        repo_owner: Repository owner login.
        processed_ids: Already-handled event keys.
        sec: Consolidated :class:`SecurityConfig`.
        pr_dedup: Cross-poll ``<agent>:<pr> -> head_sha`` dedup map.
        latest_reply_idx: Optional precomputed trusted-agent reply index map.
    """
    number = int(item["number"])
    title = str(item.get("title", ""))
    is_pr = bool(item.get("isPullRequest", False))
    head_sha = str(item.get("headRefOid", "")).strip() if is_pr else ""
    issue_author = str(item.get("author", {}).get("login", ""))
    comments = item.get("comments", [])
    reply_map = latest_reply_idx if latest_reply_idx is not None else _latest_agent_reply_indices(comments, repo_owner)
    seen_bodies: List[str] = []
    results: List[Tuple[str, DispatchTarget]] = []
    for idx, comment in enumerate(comments):
        comment_id = str(comment.get("id") or comment.get("url") or hash(comment.get("body", "")))
        comment_author = str(comment.get("author", {}).get("login", ""))
        comment_body = str(comment.get("body", ""))
        comment_targets = route_comment_event(
            issue_number=number,
            is_pull_request=is_pr,
            comment_body=comment_body,
            comment_author=comment_author,
            issue_author=issue_author,
            issue_labels=labels,
            repository_owner=repo_owner,
            prior_agent_handoffs=count_trailing_agent_handoffs(seen_bodies),
            max_handoffs_per_thread=sec.max_handoffs_per_thread,
            owner_only_comment_triggers=sec.owner_only_comment_triggers,
            require_owner_approval_for_tuner_and_external=sec.require_owner_approval_for_tuner_and_external,
            issue_title=title,
        )
        seen_bodies.append(comment_body)
        for target in comment_targets:
            bound = _with_head_sha(target, head_sha)
            key = f"comment:{comment_id}:{bound.agent}"
            already_answered = reply_map.get(bound.agent, -1) > idx
            if not already_answered and key not in processed_ids and not _is_duplicate_pr_handoff(bound, head_sha, pr_dedup):
                results.append((key, bound))
    return results


def collect_pending_dispatches(
    open_issues_and_prs: Sequence[Dict[str, Any]],
    repo_owner: str,
    processed_ids: Set[str],
    security: Optional[SecurityConfig] = None,
    config: Optional[TinyTeamConfig] = None,
    recent_pr_dispatches: Optional[Dict[str, str]] = None,
    changed_files_between: Optional[Callable[[str, str], Optional[Sequence[str]]]] = None,
) -> List[Tuple[str, DispatchTarget]]:
    """Scan open issues and PRs for untriaged issues, fast-tracked owner issues, PR state transitions, and ``/<role>`` mentions.

    Args:
        open_issues_and_prs: GitHub issue/PR dicts with metadata, comments, and reviews.
        repo_owner: Repository owner GitHub login.
        processed_ids: Set of previously handled event keys.
        security: Optional :class:`SecurityConfig` enforcing handoff caps and comment guards.
        config: Optional :class:`TinyTeamConfig` enabling autonomy state machine & owner fast-track.
        recent_pr_dispatches: Optional persisted ``<agent>:<pr> -> head_sha`` map for cross-poll dedup.
        changed_files_between: Optional compare callback ``(base_sha, head_sha) -> files`` for non-code skip checks.
    """
    sec = security or (config.security if config else SecurityConfig())
    pr_dedup = recent_pr_dispatches or {}
    raw_dispatches: List[Tuple[str, DispatchTarget]] = []
    for item in open_issues_and_prs:
        is_pr = bool(item.get("isPullRequest", False))
        head_sha = str(item.get("headRefOid", "")).strip() if is_pr else ""
        labels = [lbl["name"] if isinstance(lbl, dict) else str(lbl) for lbl in item.get("labels", [])]
        latest_reply_idx = _latest_agent_reply_indices(item.get("comments", []), repo_owner)
        replied_agents = set(latest_reply_idx.keys())
        if not is_pr:
            raw_dispatches.extend(_collect_issue_open_dispatches(item, labels, repo_owner, processed_ids, config))
        else:
            if config is not None:
                pr_events = evaluate_pr_state_machine(
                    item,
                    repo_owner,
                    config,
                    processed_ids=processed_ids,
                    changed_files_between=changed_files_between,
                )
                for key, target in pr_events:
                    if key not in processed_ids and not _is_duplicate_pr_handoff(target, head_sha, pr_dedup):
                        raw_dispatches.append((key, target))
            raw_dispatches.extend(
                _collect_pr_body_dispatches(item, labels, repo_owner, processed_ids, sec, pr_dedup, replied_agents)
            )
        raw_dispatches.extend(
            _collect_comment_dispatches(item, labels, repo_owner, processed_ids, sec, pr_dedup, latest_reply_idx)
        )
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


def _fetch_threads_by_state(
    repo: str,
    state: IssueState,
    issue_limit: int,
    pr_limit: int,
    issue_fields: str,
    pr_fields: str,
) -> List[Dict[str, Any]]:
    """Fetch GitHub issues and PRs for a given lifecycle ``state`` via ``gh`` (0 tokens).

    Args:
        repo: GitHub ``owner/repo`` slug.
        state: Canonical :class:`IssueState` (``OPEN`` or ``CLOSED``).
        issue_limit: Max issues to fetch.
        pr_limit: Max PRs to fetch.
        issue_fields: Comma-separated JSON fields for ``gh issue list``.
        pr_fields: Comma-separated JSON fields for ``gh pr list``.
    """
    state_arg = state.lower()
    issues_raw = subprocess.check_output(
        ["gh", "issue", "list", "--repo", repo, "--state", state_arg, "--limit", str(issue_limit), "--json", issue_fields],
        text=True,
    )
    prs_raw = subprocess.check_output(
        ["gh", "pr", "list", "--repo", repo, "--state", state_arg, "--limit", str(pr_limit), "--json", pr_fields],
        text=True,
    )
    issues = json.loads(issues_raw) if issues_raw.strip() else []
    prs = json.loads(prs_raw) if prs_raw.strip() else []
    for item in issues:
        item["isPullRequest"] = False
    for item in prs:
        item["isPullRequest"] = True
    return issues + prs


def fetch_open_threads(repo: str) -> List[Dict[str, Any]]:
    """Fetch open issues and PRs with comments, reviews, CI checks, and changed files via ``gh`` (0 tokens).

    Args:
        repo: GitHub ``owner/repo`` slug.
    """
    return _fetch_threads_by_state(
        repo=repo,
        state=IssueState.OPEN,
        issue_limit=50,
        pr_limit=30,
        issue_fields="number,title,body,author,labels,comments,state,createdAt,updatedAt",
        pr_fields="number,title,body,author,labels,comments,reviews,files,headRefOid,isDraft,statusCheckRollup,mergeable,state,createdAt,updatedAt,mergedAt",
    )


def fetch_recent_closed_threads(repo: str) -> List[Dict[str, Any]]:
    """Fetch recent closed/merged issues and PRs for 0-token sweep watermark checks.

    Args:
        repo: GitHub ``owner/repo`` slug.
    """
    return _fetch_threads_by_state(
        repo=repo,
        state=IssueState.CLOSED,
        issue_limit=30,
        pr_limit=30,
        issue_fields="number,title,body,author,labels,comments,state,createdAt,updatedAt",
        pr_fields="number,title,body,author,labels,comments,state,createdAt,updatedAt,mergedAt",
    )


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


def collect_scheduled_sweeps(
    repo_root: Path,
    config: TinyTeamConfig,
    threads: Sequence[Dict[str, Any]],
    watermarks: Dict[str, str],
) -> List[Dict[str, Any]]:
    """Evaluate 0-token early-exit eligibility for periodic sweep roles (``code_qa``, ``ux_qa``, ``pm``, ``team_tuner``).

    Args:
        repo_root: Local repository root for git diff checks.
        config: Loaded :class:`TinyTeamConfig`.
        threads: Open/recent GitHub issues and PRs.
        watermarks: Persisted role watermarks dictionary.
    """
    eligible: List[Dict[str, Any]] = []
    for role in SCHEDULED_SWEEP_ROLES:
        sha_key = SWEEP_WATERMARK_SHA_KEY.get(role)
        changed = list_changed_files_since(repo_root, watermarks.get(sha_key, "")) if sha_key else []
        res = check_sweep_role_eligibility(role, config, changed, threads, watermarks)
        if res.should_run:
            eligible.append(asdict(res))
    return eligible


def _build_compare_cache(repo: str) -> Callable[[str, str], Optional[List[str]]]:
    """Build a per-poll memoized GitHub commit-range compare callback for ``repo``.

    Args:
        repo: GitHub ``owner/repo`` slug.
    """
    cache: Dict[Tuple[str, str], Optional[List[str]]] = {}

    def _lookup(base_sha: str, head_sha: str) -> Optional[List[str]]:
        key = (base_sha, head_sha)
        if key not in cache:
            cache[key] = fetch_compare_changed_files(repo, base_sha, head_sha)
        return cache[key]

    return _lookup


def check_role_has_work(
    role: AgentRole,
    repo_root: Path,
    config: TinyTeamConfig,
    threads: Sequence[Dict[str, Any]],
    owner: str,
    state: Dict[str, Any],
    changed_files_between: Optional[Callable[[str, str], Optional[Sequence[str]]]] = None,
) -> EligibilityResult:
    """Deterministically verify whether ``role`` has real work before waking an LLM (0 tokens).

    Args:
        role: Target :class:`AgentRole` to evaluate.
        repo_root: Repository root directory.
        config: Loaded :class:`TinyTeamConfig`.
        threads: Open GitHub issues and PRs.
        owner: Repository owner GitHub login.
        state: Loaded dispatcher state dictionary.
        changed_files_between: Optional compare callback ``(base_sha, head_sha) -> files``.
    """
    watermarks = extract_watermarks_from_threads(threads, state.get("watermarks"))
    processed = set(state.get("processed_ids", []))
    pr_dedup = dict(state.get("recent_pr_dispatches", {}))
    pending = collect_pending_dispatches(
        threads,
        owner,
        processed,
        security=config.security,
        config=config,
        recent_pr_dispatches=pr_dedup,
        changed_files_between=changed_files_between,
    )
    role_events = [t for _, t in pending if t.agent == role]
    if role_events:
        return EligibilityResult(role, True, f"{len(role_events)} pending event(s) for {role}.", len(role_events))
    if role == AgentRole.DEVELOPER:
        approved_count = sum(1 for item in threads if _is_safe_approved_queue_issue(item, owner))
        if approved_count > 0:
            return EligibilityResult(role, True, f"{approved_count} approved issue(s) queued.", approved_count)
    if role in SCHEDULED_SWEEP_ROLES:
        sha_key = SWEEP_WATERMARK_SHA_KEY.get(role)
        changed = list_changed_files_since(repo_root, watermarks.get(sha_key, "")) if sha_key else []
        return check_sweep_role_eligibility(role, config, changed, threads, watermarks)
    return EligibilityResult(role, False, f"0-token skip: no actionable work for {role}.")


def build_dispatch_plan(
    repo_root: Path,
    config: TinyTeamConfig,
    threads: Sequence[Dict[str, Any]],
    owner: str,
    state: Dict[str, Any],
    include_scheduled: bool = False,
    sweep_threads: Optional[Sequence[Dict[str, Any]]] = None,
    changed_files_between: Optional[Callable[[str, str], Optional[Sequence[str]]]] = None,
) -> Tuple[List[Tuple[str, DispatchTarget]], List[Dict[str, Any]], Dict[str, str]]:
    """Build a deterministic 0-token execution plan for Cloud Triggers or local dispatchers.

    Args:
        repo_root: Repository root directory.
        config: Loaded :class:`TinyTeamConfig`.
        threads: Open GitHub issues and PRs.
        owner: Repository owner GitHub login.
        state: Loaded dispatcher state dictionary.
        include_scheduled: When True, also evaluate periodic sweep roles against watermarks.
        sweep_threads: Optional combined open + recent-closed threads passed to periodic sweep checks.
        changed_files_between: Optional compare callback ``(base_sha, head_sha) -> files``.
    """
    processed_set: Set[str] = set(state.get("processed_ids", []))
    pr_dedup: Dict[str, str] = dict(state.get("recent_pr_dispatches", {}))
    watermarks = extract_watermarks_from_threads(threads, state.get("watermarks"))
    pending = collect_pending_dispatches(
        threads,
        owner,
        processed_set,
        security=config.security,
        config=config,
        recent_pr_dispatches=pr_dedup,
        changed_files_between=changed_files_between,
    )
    sweep_source = sweep_threads if sweep_threads is not None else threads
    sweeps = collect_scheduled_sweeps(repo_root, config, sweep_source, watermarks) if include_scheduled else []
    return pending, sweeps, watermarks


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
        pr_dedup: Dict[str, str] = dict(state.get("recent_pr_dispatches", {}))

        include_sched = bool(getattr(args, "include_scheduled", False))
        threads = fetch_open_threads(repo)
        sweep_threads = threads + fetch_recent_closed_threads(repo) if include_sched else None
        pending, sweeps, watermarks = build_dispatch_plan(
            repo_root,
            config,
            threads,
            owner,
            state,
            include_scheduled=include_sched,
            sweep_threads=sweep_threads,
            changed_files_between=_build_compare_cache(repo),
        )
        output_events = []
        for key, target in pending:
            launch_info: Dict[str, Any] = {}
            if args.launch and not args.plan_json:
                launch_info = launch_antigravity_conversation(
                    target=target,
                    config=config,
                    repo_root=repo_root,
                    worktree_root=worktree_root,
                    plugin_dir=plugin_dir,
                    project_id=args.project_id,
                )
            if (args.launch and not args.plan_json) or args.mark_processed:
                processed_list.append(key)
                processed_list.extend(target.absorbed_event_keys)
                if target.is_pull_request and target.head_sha:
                    pr_dedup[f"{target.agent}:{target.issue_number}"] = target.head_sha
            output_events.append({"event_key": key, **asdict(target), **launch_info})

        if (args.launch and not args.plan_json) or args.mark_processed:
            save_dispatcher_state(state_path, processed_list, pr_dedup, watermarks)

        result: Dict[str, Any] = {
            "dispatched": len(output_events),
            "events": output_events,
        }
        if args.plan_json or args.include_scheduled:
            result["scheduled_sweeps"] = sweeps
            result["max_chained_steps"] = MAX_CHAINED_STEPS_PER_TRIGGER
        print(json.dumps(result, indent=2))
        return 0


def main(argv: Optional[List[str]] = None) -> int:
    """CLI entrypoint polling GitHub events, outputting Cloud Trigger plans, or launching one role.

    Args:
        argv: Optional CLI arguments (defaults to ``sys.argv[1:]``).
    """
    parser = argparse.ArgumentParser(description="0-token GitHub issue/comment dispatcher and agent launcher.")
    parser.add_argument("--repo-root", default=".")
    parser.add_argument("--worktree-root", default=str(DEFAULT_WORKTREE_ROOT))
    parser.add_argument("--plugin-dir", default=DEFAULT_PLUGIN_DIR)
    parser.add_argument("--project-id", default=os.environ.get("ANTIGRAVITY_PROJECT_ID", ""))
    parser.add_argument("--launch", action="store_true", help="Launch Antigravity conversations for pending events.")
    parser.add_argument("--plan-json", action="store_true", help="Emit 0-token JSON action plan for Remote Cloud Triggers without launching local windows.")
    parser.add_argument("--include-scheduled", action="store_true", help="Include 0-token watermark-checked periodic sweep roles in the plan.")
    parser.add_argument("--mark-processed", action="store_true", help="Record dispatched events in state cursor.")
    parser.add_argument("--launch-agent", default="", help="Directly launch one role (code_qa, ux_qa, pm, triager, staff, developer, team_tuner).")
    parser.add_argument("--check-first", action="store_true", help="Run 0-token work eligibility check before launching --launch-agent.")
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
        if args.check_first and issue_num == 0:
            repo = detect_repo_slug(repo_root)
            owner = repo.split("/", 1)[0]
            state = load_dispatcher_state(repo_root / ".tinyteam-metrics" / "dispatcher_state.json")
            elig = check_role_has_work(
                role,
                repo_root,
                config,
                fetch_open_threads(repo),
                owner,
                state,
                changed_files_between=_build_compare_cache(repo),
            )
            if not elig.should_run:
                print(json.dumps({"skipped": True, **asdict(elig)}))
                return 0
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
