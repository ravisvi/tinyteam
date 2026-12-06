#!/usr/bin/env python3
"""Zero-token deterministic work-eligibility checks and stateless dashboard watermarks."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import subprocess
from typing import Any, Dict, List, Optional, Sequence, Tuple

from route_comment_event import detect_sender_agent
from tinyteam_config import TinyTeamConfig, filter_production_files, matches_any_glob
from tinyteam_roles import (
    AgentRole,
    CheckConclusion,
    CheckStatus,
    CompareStatus,
    HumanLabel,
    IssueState,
    PASSING_CHECK_CONCLUSIONS,
    WatermarkKey,
)


WATERMARK_MARKER_PATTERN = re.compile(
    r"<!--\s*tinyteam-watermarks:(?P<payload>\{.*?\})\s*-->",
    re.IGNORECASE,
)
MAX_COMPARE_FILES: int = 300
CARRY_FORWARD_COMPARE_STATUSES: Tuple[CompareStatus, ...] = (
    CompareStatus.AHEAD,
    CompareStatus.IDENTICAL,
)
DEFAULT_NON_CODE_EXCLUDE_GLOBS: Sequence[str] = (
    "docs/**",
    "**/*.md",
    "**/test/**",
    "**/tests/**",
    "**/snapshots/**",
    "**/*.png",
)
STALL_THRESHOLD_HOURS: int = 24
SCHEDULED_SWEEP_ROLES: Sequence[AgentRole] = (
    AgentRole.CODE_QA,
    AgentRole.UX_QA,
    AgentRole.PM,
    AgentRole.TEAM_TUNER,
)


@dataclass(frozen=True)
class EligibilityResult:
    """Deterministic 0-token decision on whether an agent role has actionable work.

    Args:
        role: Canonical :class:`AgentRole` evaluated.
        should_run: True when real actionable work exists; False for an instant 0-token skip.
        reason: Concise explanation of why the role should run or skip.
        action_count: Number of qualifying commits, issues, PRs, or signals detected.
    """

    role: AgentRole
    should_run: bool
    reason: str
    action_count: int = 0


def parse_watermarks_marker(body: str) -> Dict[str, str]:
    """Extract persisted sweep watermarks from a ``tinyteam:dashboard`` issue body.

    Args:
        body: Raw Markdown body of the pinned dashboard issue.
    """
    match = WATERMARK_MARKER_PATTERN.search(body)
    if not match:
        return {}
    try:
        raw = json.loads(match.group("payload"))
    except json.JSONDecodeError:
        return {}
    if not isinstance(raw, dict):
        return {}
    return {str(k): str(v) for k, v in raw.items() if str(v).strip()}


def format_watermarks_marker(watermarks: Dict[str, str]) -> str:
    """Render a compact hidden HTML watermark comment for ``tinyteam:dashboard``.

    Args:
        watermarks: Mapping of :class:`WatermarkKey` names to SHA or ISO timestamp values.
    """
    ordered = {str(k): str(v) for k, v in sorted(watermarks.items()) if str(v).strip()}
    payload = json.dumps(ordered, separators=(",", ":"))
    return f"<!-- tinyteam-watermarks:{payload} -->"


def upsert_watermarks_marker(body: str, watermarks: Dict[str, str]) -> str:
    """Insert or replace the hidden watermark block inside a dashboard Markdown body.

    Args:
        body: Existing dashboard Markdown text.
        watermarks: Watermark dictionary to persist.
    """
    marker = format_watermarks_marker(watermarks)
    if WATERMARK_MARKER_PATTERN.search(body):
        return WATERMARK_MARKER_PATTERN.sub(marker, body, count=1)
    suffix = "\n" if body.endswith("\n") or not body else "\n\n"
    return f"{body}{suffix}{marker}\n"


def extract_watermarks_from_threads(
    threads: Sequence[Dict[str, Any]],
    fallback: Optional[Dict[str, str]] = None,
) -> Dict[str, str]:
    """Read stateless watermarks from the pinned ``tinyteam:dashboard`` issue, falling back to local state.

    Args:
        threads: Open GitHub issues/PRs returned by ``fetch_open_threads()``.
        fallback: Optional local watermarks dict from ``dispatcher_state.json``.
    """
    merged: Dict[str, str] = dict(fallback or {})
    for item in threads:
        labels = [lbl["name"] if isinstance(lbl, dict) else str(lbl) for lbl in item.get("labels", [])]
        if HumanLabel.DASHBOARD in labels:
            parsed = parse_watermarks_marker(str(item.get("body", "")))
            merged.update(parsed)
            break
    return merged


def list_changed_files_since(repo_root: Path, base_sha: str, target_ref: str = "HEAD") -> Optional[List[str]]:
    """Return repo-relative files changed between ``base_sha`` and ``target_ref``, or ``None`` if unavailable.

    Args:
        repo_root: Local git repository root.
        base_sha: Last audited commit SHA (empty string means never audited).
        target_ref: Target git ref (defaults to ``HEAD``).
    """
    if not base_sha:
        return None
    proc = subprocess.run(
        ["git", "-C", str(repo_root), "diff", "--name-only", f"{base_sha}..{target_ref}"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return None
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


def _extract_compare_paths(data: Any) -> Optional[List[str]]:
    """Extract deduplicated file and rename-source paths from a Compare API JSON payload.

    Args:
        data: Parsed JSON value returned by GitHub Compare API.
    """
    if not isinstance(data, dict):
        return None
    if str(data.get("status", "")).lower() not in CARRY_FORWARD_COMPARE_STATUSES:
        return None
    files = data.get("files")
    if not isinstance(files, list) or len(files) >= MAX_COMPARE_FILES:
        return None
    paths = [
        str(entry.get(field) or "").strip()
        for entry in files
        if isinstance(entry, dict)
        for field in ("filename", "previous_filename")
        if str(entry.get(field) or "").strip()
    ]
    return list(dict.fromkeys(paths))


def fetch_compare_changed_files(repo: str, base_sha: str, head_sha: str) -> Optional[List[str]]:
    """Fetch changed file paths (and rename sources) for ``base_sha...head_sha``, failing closed.

    Args:
        repo: GitHub ``owner/repo`` slug.
        base_sha: Prior commit SHA that already has a review verdict.
        head_sha: Current PR head commit SHA (``headRefOid``).
    """
    if not repo or not base_sha or not head_sha:
        return None
    if base_sha == head_sha:
        return []
    proc = subprocess.run(
        ["gh", "api", f"repos/{repo}/compare/{base_sha}...{head_sha}"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return None
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return None
    return _extract_compare_paths(data)


def are_pr_checks_green(pr: Dict[str, Any]) -> bool:
    """Return True when every check in ``pr['statusCheckRollup']`` completed with a passing conclusion.

    Args:
        pr: GitHub PR JSON dictionary containing ``statusCheckRollup``.
    """
    rollup = pr.get("statusCheckRollup") or []
    if not rollup:
        return False
    for check in rollup:
        status_raw = str(check.get("status", "")).upper()
        conclusion_raw = str(check.get("conclusion", "")).upper()
        state_raw = str(check.get("state", "")).upper()
        if status_raw:
            if status_raw != CheckStatus.COMPLETED:
                return False
            if conclusion_raw not in PASSING_CHECK_CONCLUSIONS:
                return False
        elif state_raw:
            if state_raw != CheckConclusion.SUCCESS:
                return False
        else:
            return False
    return True


def parse_iso_utc(raw_iso: str) -> Optional[datetime]:
    """Parse an ISO-8601 UTC timestamp string into an aware :class:`datetime`.

    Args:
        raw_iso: ISO timestamp string (with ``Z`` or offset).
    """
    cleaned = raw_iso.strip()
    if not cleaned:
        return None
    try:
        return datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
    except ValueError:
        return None


def is_pr_merged(item: Dict[str, Any]) -> bool:
    """Return True when a GitHub Pull Request has been merged.

    Args:
        item: GitHub issue or pull request JSON dictionary.
    """
    return bool(
        item.get("merged")
        or item.get("mergedAt")
        or str(item.get("state", "")).upper() == IssueState.MERGED
    )


def has_new_team_tuner_signals(
    threads: Sequence[Dict[str, Any]],
    last_tuner_iso: str,
    now_utc: Optional[datetime] = None,
) -> int:
    """Count new human feedback or stalled-PR signals since ``last_tuner_iso`` (0 tokens).

    Args:
        threads: GitHub issues and PRs (open or recently closed).
        last_tuner_iso: Last ``team_tuner`` UTC ISO timestamp watermark.
        now_utc: Optional current UTC time for deterministic testing.
    """
    since = parse_iso_utc(last_tuner_iso)
    now = now_utc or datetime.now(timezone.utc)
    stall_cutoff = now - timedelta(hours=STALL_THRESHOLD_HOURS)
    signals = 0
    for item in threads:
        labels = [lbl["name"] if isinstance(lbl, dict) else str(lbl) for lbl in item.get("labels", [])]
        updated = parse_iso_utc(str(item.get("updatedAt", "")))
        if since and updated and updated <= since:
            continue
        if HumanLabel.PUSHBACK in labels or HumanLabel.OVERRIDE in labels:
            signals += 1
            continue
        if item.get("isPullRequest") and str(item.get("state", "")).upper() == IssueState.CLOSED and not is_pr_merged(item):
            signals += 1
            continue
        if _has_recent_human_comment(item, since):
            signals += 1
            continue
        if item.get("isPullRequest") and str(item.get("state", "")).upper() == IssueState.OPEN and updated and updated <= stall_cutoff:
            signals += 1
    return signals


def _has_recent_human_comment(item: Dict[str, Any], since: Optional[datetime]) -> bool:
    """Return True if ``item`` has a non-agent human comment newer than ``since``.

    Args:
        item: GitHub issue or PR JSON dictionary.
        since: Optional cutoff timestamp.
    """
    for comment in item.get("comments", []):
        body = str(comment.get("body", ""))
        author = str(comment.get("author", {}).get("login", "")).lower()
        if not author or author.endswith("[bot]") or detect_sender_agent(body) is not None:
            continue
        created = parse_iso_utc(str(comment.get("createdAt", "")))
        if since is None or created is None or created > since:
            return True
    return False


def check_sweep_role_eligibility(
    role: AgentRole,
    config: TinyTeamConfig,
    changed_files: Optional[Sequence[str]],
    threads: Sequence[Dict[str, Any]],
    watermarks: Dict[str, str],
    now_utc: Optional[datetime] = None,
) -> EligibilityResult:
    """Deterministically decide whether a periodic sweep role has new CLs/signals to audit.

    Args:
        role: Periodic sweep :class:`AgentRole` (``code_qa``, ``ux_qa``, ``pm``, ``team_tuner``).
        config: Loaded :class:`TinyTeamConfig`.
        changed_files: Files changed on ``main`` since the role's watermark SHA (``None`` if never audited).
        threads: GitHub issues and PRs for signal/activity checks.
        watermarks: Persisted role watermarks dictionary.
        now_utc: Optional current UTC timestamp for deterministic testing.
    """
    if role == AgentRole.CODE_QA:
        return _check_code_qa_eligibility(config, changed_files)
    if role == AgentRole.UX_QA:
        return _check_ux_qa_eligibility(config, changed_files)
    if role == AgentRole.PM:
        return _check_pm_eligibility(config, changed_files, threads, watermarks)
    if role == AgentRole.TEAM_TUNER:
        count = has_new_team_tuner_signals(threads, watermarks.get(WatermarkKey.TEAM_TUNER_ISO, ""), now_utc)
        if count > 0:
            return EligibilityResult(role, True, f"{count} new human feedback or stall signal(s).", count)
        return EligibilityResult(role, False, "0-token skip: no new human feedback or loop stalls.")
    return EligibilityResult(role, False, f"0-token skip: {role} is event-driven, not a sweep role.")


def _check_code_qa_eligibility(
    config: TinyTeamConfig,
    changed_files: Optional[Sequence[str]],
) -> EligibilityResult:
    """Check whether any production source files changed since the last ``code_qa`` audit.

    Args:
        config: Loaded :class:`TinyTeamConfig`.
        changed_files: Changed file paths since last SHA, or ``None`` if first run.
    """
    if changed_files is None:
        return EligibilityResult(AgentRole.CODE_QA, True, "Initial code_qa baseline audit needed.", 1)
    exclude = tuple(dict.fromkeys((*DEFAULT_NON_CODE_EXCLUDE_GLOBS, *config.security.pr_limit_exclude_globs)))
    prod, _ = filter_production_files(changed_files, exclude)
    if prod:
        return EligibilityResult(AgentRole.CODE_QA, True, f"{len(prod)} production file(s) changed.", len(prod))
    return EligibilityResult(AgentRole.CODE_QA, False, "0-token skip: no production source changes since last audit.")


def _check_ux_qa_eligibility(
    config: TinyTeamConfig,
    changed_files: Optional[Sequence[str]],
) -> EligibilityResult:
    """Check whether UI/snapshot files changed since the last ``ux_qa`` audit.

    Args:
        config: Loaded :class:`TinyTeamConfig`.
        changed_files: Changed file paths since last SHA, or ``None`` if first run.
    """
    ui_globs = config.pr_review.ux_qa_paths or (
        (f"{config.screenshots_golden_dir.rstrip('/')}/**",) if config.screenshots_golden_dir else ()
    )
    if not ui_globs:
        return EligibilityResult(AgentRole.UX_QA, False, "0-token skip: no UI/snapshot paths configured.")
    if changed_files is None:
        return EligibilityResult(AgentRole.UX_QA, True, "Initial ux_qa baseline audit needed.", 1)
    ui_hits = [p for p in changed_files if matches_any_glob(p, ui_globs)]
    if ui_hits:
        return EligibilityResult(AgentRole.UX_QA, True, f"{len(ui_hits)} UI/snapshot file(s) changed.", len(ui_hits))
    return EligibilityResult(AgentRole.UX_QA, False, "0-token skip: no UI/snapshot changes since last audit.")


def _check_pm_eligibility(
    config: TinyTeamConfig,
    changed_files: Optional[Sequence[str]],
    threads: Sequence[Dict[str, Any]],
    watermarks: Dict[str, str],
) -> EligibilityResult:
    """Check whether PRD or shipped work changed since the last ``pm`` sweep.

    Args:
        config: Loaded :class:`TinyTeamConfig`.
        changed_files: Changed file paths since last SHA, or ``None`` if first run.
        threads: GitHub issues/PRs to check for recently merged PRs.
        watermarks: Persisted watermarks dictionary.
    """
    if not config.pr_review.pm_on_user_facing and not config.pr_review.pm_paths:
        return EligibilityResult(AgentRole.PM, False, "0-token skip: pm disabled for this non-user-facing repo.")
    if changed_files is None:
        return EligibilityResult(AgentRole.PM, True, "Initial pm PRD sync needed.", 1)
    prd_changed = any(matches_any_glob(p, (config.prd_path, *config.pr_review.pm_paths)) for p in changed_files)
    since = parse_iso_utc(watermarks.get(WatermarkKey.PM_ISO, ""))
    merged_since = sum(
        1
        for item in threads
        if is_pr_merged(item)
        and (since is None or (parse_iso_utc(str(item.get("mergedAt", ""))) or datetime.max.replace(tzinfo=timezone.utc)) > since)
    )
    if prd_changed or merged_since > 0:
        return EligibilityResult(AgentRole.PM, True, "PRD or user-facing shipped work changed.", max(1, merged_since))
    return EligibilityResult(AgentRole.PM, False, "0-token skip: no PRD or shipped user-facing changes.")
