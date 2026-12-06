#!/usr/bin/env python3
"""Zero-token aggregator for TinyTeam token spend, human feedback, and loop-health metrics."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
import sys
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from route_comment_event import TELEMETRY_SPLIT, detect_sender_agent, parse_verdict_marker
from tinyteam_config import load_config
from tinyteam_roles import (
    AGENT_LABEL_TO_ROLE,
    AgentRole,
    CORE_AGENT_ROLES,
    HumanLabel,
    IssueState,
    IssueStateLabel,
    IssueStateReason,
    ReviewVerdict,
    WatermarkKey,
)
from work_eligibility import (
    STALL_THRESHOLD_HOURS,
    is_pr_merged,
    parse_iso_utc,
    parse_watermarks_marker,
    upsert_watermarks_marker,
)


KNOWN_AGENTS: Tuple[AgentRole, ...] = CORE_AGENT_ROLES
AUTHORING_AGENT_ROLES: Tuple[AgentRole, ...] = (
    AgentRole.DEVELOPER,
    AgentRole.CODE_QA,
    AgentRole.UX_QA,
    AgentRole.PM,
    AgentRole.TEAM_TUNER,
)
REVIEWER_AGENT_ROLES: Tuple[AgentRole, ...] = (
    AgentRole.STAFF,
    AgentRole.TRIAGER,
)
BOT_LOGIN_SUFFIX: str = "[bot]"
DEFAULT_BOT_LOGINS: Tuple[str, ...] = ("github-actions[bot]", "tinyteam-bot")
DEFAULT_MAX_REVIEW_CYCLES: int = 3
DEFAULT_DASHBOARD_TITLE: str = "TinyTeam Telemetry & Effectiveness Dashboard"


@dataclass
class AgentMetrics:
    """Aggregated token usage and human-feedback effectiveness metrics for one agent.

    Args:
        agent: Agent identifier (e.g., ``code_qa``).
        runs: Total recorded LLM invocations.
        input_tokens: Total input tokens consumed.
        output_tokens: Total output tokens generated.
        estimated_usd: Estimated USD spend across recorded runs.
        filed_count: GitHub issues or PRs authored by this agent.
        reviewed_count: GitHub issues or PRs reviewed by this agent.
        triager_approved_count: Issues authored by this agent that reached ``state:approved``.
        human_pushback_count: Issues/PRs closed as not-planned, rejected, or labeled ``human:pushback``.
        human_commented_count: Issues/PRs that received at least one non-bot, non-agent human comment.
        pr_merged_count: Pull requests authored by this agent that were merged.
    """

    agent: str
    runs: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    estimated_usd: float = 0.0
    filed_count: int = 0
    reviewed_count: int = 0
    triager_approved_count: int = 0
    human_pushback_count: int = 0
    human_commented_count: int = 0
    pr_merged_count: int = 0


@dataclass(frozen=True)
class LoopHealthMetrics:
    """Deterministic autonomy loop-health diagnostics computed from GitHub issues and PRs.

    Args:
        stalled_approved_prs: Open PRs with ``staff`` LGTM (or ``state:approved``) untouched past stall threshold.
        review_cycle_cap_hits: PRs reaching or exceeding ``max_review_cycles`` ``CHANGES_REQUESTED`` verdicts.
        false_positive_escalations: Merged PRs that carried ``state:needs-human-approval``/``human:override`` without pushback.
        avg_revision_cycles_per_merged_pr: Mean number of ``CHANGES_REQUESTED`` verdicts across merged PRs.
        total_merged_prs: Total merged pull requests included in the sample.
    """

    stalled_approved_prs: int = 0
    review_cycle_cap_hits: int = 0
    false_positive_escalations: int = 0
    avg_revision_cycles_per_merged_pr: float = 0.0
    total_merged_prs: int = 0


def load_usage_records(usage_jsonl_path: Path) -> List[Dict[str, Any]]:
    """Read newline-delimited JSON telemetry records from ``usage_jsonl_path``.

    Args:
        usage_jsonl_path: Path to ``.tinyteam-metrics/usage.jsonl``.
    """
    if not usage_jsonl_path.is_file():
        return []
    records: List[Dict[str, Any]] = []
    for raw_line in usage_jsonl_path.read_text(encoding="utf-8").splitlines():
        stripped = raw_line.strip()
        if stripped:
            records.append(json.loads(stripped))
    return records


def _extract_label_names(item: Dict[str, Any]) -> List[str]:
    """Return normalized GitHub label name strings from ``item``.

    Args:
        item: GitHub issue or pull request JSON dictionary.
    """
    return [lbl["name"] if isinstance(lbl, dict) else str(lbl) for lbl in item.get("labels", [])]


def _is_pull_request(item: Dict[str, Any]) -> bool:
    """Return True when ``item`` represents a GitHub Pull Request.

    Args:
        item: GitHub issue or pull request JSON dictionary.
    """
    return bool(
        item.get("isPullRequest")
        or "mergedAt" in item
        or "merged" in item
        or "headRefOid" in item
        or str(item.get("state", "")).upper() == IssueState.MERGED
    )


def _detect_agent_from_labels(labels: Sequence[str]) -> Optional[AgentRole]:
    """Extract the primary authoring :class:`AgentRole` from ``agent:*`` labels.

    Prefers authoring roles (``developer``, ``code_qa``, ``ux_qa``, ``pm``, ``team_tuner``)
    over reviewer roles (``staff``, ``triager``) so GitHub label ordering never steals credit.

    Args:
        labels: Sequence of GitHub label names attached to an issue or PR.
    """
    matched = [AGENT_LABEL_TO_ROLE[lbl] for lbl in labels if lbl in AGENT_LABEL_TO_ROLE]
    for role in AUTHORING_AGENT_ROLES:
        if role in matched:
            return role
    return matched[0] if matched else None


def _detect_reviewer_roles(item: Dict[str, Any], labels: Sequence[str], author_role: Optional[AgentRole]) -> Set[AgentRole]:
    """Identify distinct agent roles that reviewed ``item`` via labels or signed verdict markers.

    Args:
        item: GitHub issue or pull request JSON dictionary.
        labels: Extracted label name sequence.
        author_role: Primary authoring :class:`AgentRole` (excluded from reviewer self-credit).
    """
    reviewers: Set[AgentRole] = set()
    for lbl in labels:
        role = AGENT_LABEL_TO_ROLE.get(lbl)
        if role in REVIEWER_AGENT_ROLES and role != author_role:
            reviewers.add(role)
    for comment in item.get("comments", []):
        body = str(comment.get("body", ""))
        verdict = parse_verdict_marker(body)
        sender = detect_sender_agent(body)
        if verdict and sender == verdict.agent and verdict.agent != author_role:
            reviewers.add(verdict.agent)
    return reviewers


def _is_human_pushback(item: Dict[str, Any], labels: Sequence[str]) -> bool:
    """Return True if a GitHub issue or PR reflects explicit human pushback.

    Args:
        item: GitHub issue or pull request JSON dictionary.
        labels: Extracted label name sequence.
    """
    if HumanLabel.PUSHBACK in labels or HumanLabel.OVERRIDE in labels:
        return True
    if str(item.get("stateReason", "")).upper() == IssueStateReason.NOT_PLANNED:
        return True
    if _is_pull_request(item) and str(item.get("state", "")).upper() == IssueState.CLOSED and not is_pr_merged(item):
        return True
    return False


def _has_human_comment(item: Dict[str, Any], bot_logins: Sequence[str]) -> bool:
    """Return True if an issue/PR contains at least one genuine non-bot, non-agent human comment.

    Args:
        item: GitHub issue or PR dictionary with optional ``comments`` list.
        bot_logins: Logins treated as automated bots (e.g., ``github-actions[bot]``).
    """
    bot_set = {login.lower() for login in bot_logins}
    for comment in item.get("comments", []):
        author = str(comment.get("author", {}).get("login", "")).lower()
        body = str(comment.get("body", ""))
        if not author or author in bot_set or author.endswith(BOT_LOGIN_SUFFIX):
            continue
        if TELEMETRY_SPLIT in body or detect_sender_agent(body) is not None:
            continue
        return True
    return False


def _count_changes_requested_verdicts(item: Dict[str, Any]) -> int:
    """Count signed ``CHANGES_REQUESTED`` review verdicts posted on ``item``.

    Args:
        item: GitHub pull request dictionary.
    """
    count = 0
    for comment in item.get("comments", []):
        body = str(comment.get("body", ""))
        verdict = parse_verdict_marker(body)
        if verdict and detect_sender_agent(body) == verdict.agent and verdict.verdict == ReviewVerdict.CHANGES_REQUESTED:
            count += 1
    return count


def _has_staff_lgtm_or_approved(item: Dict[str, Any], labels: Sequence[str]) -> bool:
    """Return True when ``item`` carries ``state:approved`` or a signed ``staff`` ``LGTM`` for current SHA.

    Args:
        item: GitHub pull request dictionary.
        labels: Extracted label name sequence.
    """
    if IssueStateLabel.APPROVED in labels:
        return True
    head_sha = str(item.get("headRefOid", "")).strip()
    for comment in reversed(item.get("comments", [])):
        body = str(comment.get("body", ""))
        verdict = parse_verdict_marker(body)
        if verdict and verdict.agent == AgentRole.STAFF and detect_sender_agent(body) == AgentRole.STAFF:
            if head_sha and verdict.sha != head_sha:
                continue
            return verdict.verdict == ReviewVerdict.LGTM
    return False


def _is_stalled_open_pr(item: Dict[str, Any], labels: Sequence[str], stall_cutoff: datetime) -> bool:
    """Return True when an open approved PR has had no activity since ``stall_cutoff``.

    Args:
        item: GitHub pull request dictionary.
        labels: Extracted label name sequence.
        stall_cutoff: UTC timestamp threshold before which inactivity counts as stalled.
    """
    if str(item.get("state", "")).upper() != IssueState.OPEN or not _has_staff_lgtm_or_approved(item, labels):
        return False
    updated = parse_iso_utc(str(item.get("updatedAt") or item.get("createdAt") or ""))
    return updated is not None and updated < stall_cutoff


def compute_loop_health(
    github_items: Sequence[Dict[str, Any]],
    max_review_cycles: int = DEFAULT_MAX_REVIEW_CYCLES,
    stall_hours: int = STALL_THRESHOLD_HOURS,
    now_utc: Optional[datetime] = None,
) -> LoopHealthMetrics:
    """Compute autonomy loop-health diagnostics from GitHub issues and PRs.

    Args:
        github_items: Combined list of GitHub issue and PR JSON objects.
        max_review_cycles: Configured review-cycle cap used to detect cap hits (clamped to ``>= 1``).
        stall_hours: Age threshold in hours before an open approved PR counts as stalled.
        now_utc: Optional UTC clock override for deterministic unit testing.
    """
    effective_cap = max(1, max_review_cycles)
    stall_cutoff = (now_utc or datetime.now(timezone.utc)) - timedelta(hours=stall_hours)
    stalled = cap_hits = false_positives = merged_total = merged_revisions = 0

    for item in github_items:
        if not _is_pull_request(item):
            continue
        labels = _extract_label_names(item)
        changes_count = _count_changes_requested_verdicts(item)
        cap_hits += int(changes_count >= effective_cap)
        if is_pr_merged(item):
            merged_total += 1
            merged_revisions += changes_count
            escalated = IssueStateLabel.NEEDS_HUMAN_APPROVAL in labels or HumanLabel.OVERRIDE in labels
            false_positives += int(escalated and HumanLabel.PUSHBACK not in labels)
        elif _is_stalled_open_pr(item, labels, stall_cutoff):
            stalled += 1

    avg_rev = round(merged_revisions / merged_total, 2) if merged_total else 0.0
    return LoopHealthMetrics(stalled, cap_hits, false_positives, avg_rev, merged_total)


def _apply_usage_records(metrics: Dict[str, AgentMetrics], usage_records: Sequence[Dict[str, Any]]) -> None:
    """Accumulate token and USD spend from ``usage_records`` into ``metrics``.

    Args:
        metrics: Mutable per-agent metrics dictionary.
        usage_records: Parsed entries from ``usage.jsonl``.
    """
    for rec in usage_records:
        agent = str(rec.get("agent", ""))
        entry = metrics.setdefault(agent, AgentMetrics(agent=agent))
        entry.runs += 1
        entry.input_tokens += int(rec.get("input_tokens", 0))
        entry.output_tokens += int(rec.get("output_tokens", 0))
        entry.estimated_usd += float(rec.get("estimated_usd", 0.0))


def aggregate_metrics(
    usage_records: Sequence[Dict[str, Any]],
    github_items: Sequence[Dict[str, Any]],
    bot_logins: Sequence[str] = DEFAULT_BOT_LOGINS,
) -> Dict[str, AgentMetrics]:
    """Combine token telemetry records with GitHub issue/PR human-feedback outcomes.

    Args:
        usage_records: Parsed entries from ``usage.jsonl``.
        github_items: Combined list of GitHub issue and PR JSON objects.
        bot_logins: Account logins excluded when counting human comments.
    """
    metrics: Dict[str, AgentMetrics] = {name: AgentMetrics(agent=name) for name in KNOWN_AGENTS}
    _apply_usage_records(metrics, usage_records)

    for item in github_items:
        labels = _extract_label_names(item)
        agent = _detect_agent_from_labels(labels)
        for reviewer in _detect_reviewer_roles(item, labels, agent):
            metrics.setdefault(reviewer, AgentMetrics(agent=reviewer)).reviewed_count += 1
        if not agent:
            continue
        entry = metrics.setdefault(agent, AgentMetrics(agent=agent))
        entry.filed_count += 1
        merged = is_pr_merged(item)
        if IssueStateLabel.APPROVED in labels or IssueStateLabel.PR_OPEN in labels or merged:
            entry.triager_approved_count += 1
        if _is_human_pushback(item, labels):
            entry.human_pushback_count += 1
        if _has_human_comment(item, bot_logins):
            entry.human_commented_count += 1
        if merged:
            entry.pr_merged_count += 1
    return metrics


def render_dashboard_markdown(
    metrics: Dict[str, AgentMetrics],
    monthly_budget_usd: float,
    loop_health: Optional[LoopHealthMetrics] = None,
) -> str:
    """Format aggregated per-agent token cost, human-feedback, and loop-health stats as Markdown.

    Args:
        metrics: Mapping of agent name to :class:`AgentMetrics`.
        monthly_budget_usd: Configured monthly soft budget cap in USD.
        loop_health: Optional :class:`LoopHealthMetrics` summary rendered below the table.
    """
    total_usd = sum(m.estimated_usd for m in metrics.values())
    total_pushbacks = sum(m.human_pushback_count for m in metrics.values())
    total_commented = sum(m.human_commented_count for m in metrics.values())
    lines = [
        f"## {DEFAULT_DASHBOARD_TITLE}",
        "",
        f"- **Estimated Spend:** `${total_usd:.2f}` / `${monthly_budget_usd:.2f}` monthly cap",
        f"- **Total Human Pushbacks Tracked:** `{total_pushbacks}`",
        f"- **Total Human-Commented Issues/PRs:** `{total_commented}`",
        "",
        "| Agent | Runs | Input / Output Tokens | Est. USD | Filed | Reviewed | Approved | Human Pushbacks | Human Commented | Merged PRs |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name in KNOWN_AGENTS:
        m = metrics.get(name, AgentMetrics(agent=name))
        lines.append(
            f"| `{name}` | {m.runs} | {m.input_tokens:,} / {m.output_tokens:,} | "
            f"${m.estimated_usd:.2f} | {m.filed_count} | {m.reviewed_count} | {m.triager_approved_count} | "
            f"{m.human_pushback_count} | {m.human_commented_count} | {m.pr_merged_count} |"
        )
    if loop_health is not None:
        lines.extend(
            [
                "",
                "### Loop Health Diagnostics",
                f"- **Stalled Approved PRs (> {STALL_THRESHOLD_HOURS}h):** `{loop_health.stalled_approved_prs}`",
                f"- **Review-Cycle Cap Hits:** `{loop_health.review_cycle_cap_hits}`",
                f"- **False-Positive Human Escalations:** `{loop_health.false_positive_escalations}`",
                f"- **Avg Revision Cycles / Merged PR:** `{loop_health.avg_revision_cycles_per_merged_pr:.2f}` (`{loop_health.total_merged_prs}` merged)",
            ]
        )
    return "\n".join(lines) + "\n"


def build_updated_dashboard_body(
    existing_body: str,
    markdown: str,
    watermark_updates: Optional[Dict[str, str]] = None,
) -> str:
    """Merge refreshed dashboard ``markdown`` with persisted and updated watermarks.

    Args:
        existing_body: Current body of the pinned ``tinyteam:dashboard`` GitHub issue.
        markdown: Newly rendered dashboard Markdown content.
        watermark_updates: Optional watermark key/value updates to merge in.
    """
    watermarks = parse_watermarks_marker(existing_body)
    if watermark_updates:
        watermarks.update({str(k): str(v) for k, v in watermark_updates.items() if str(v).strip()})
    if not watermarks:
        return markdown
    return upsert_watermarks_marker(markdown, watermarks)


def _load_combined_github_items(items_path: Path, prs_path: str = "") -> List[Dict[str, Any]]:
    """Load issues JSON and optional PRs JSON (stamping ``isPullRequest=True`` on PR entries).

    Args:
        items_path: Path to JSON array of GitHub issues (or combined items).
        prs_path: Optional path to JSON array of GitHub pull requests from ``gh pr list``.
    """
    items: List[Dict[str, Any]] = json.loads(items_path.read_text(encoding="utf-8"))
    if prs_path and Path(prs_path).is_file():
        prs = json.loads(Path(prs_path).read_text(encoding="utf-8"))
        for pr in prs:
            stamped = dict(pr)
            stamped.setdefault("isPullRequest", True)
            items.append(stamped)
    return items


def update_pinned_dashboard_issue(
    markdown: str,
    repo: str = "",
    watermark_updates: Optional[Dict[str, str]] = None,
) -> Optional[int]:
    """Update (or create) the pinned ``tinyteam:dashboard`` GitHub issue while preserving watermarks.

    Args:
        markdown: Rendered dashboard Markdown content.
        repo: Optional ``owner/repo`` slug passed via ``--repo`` to ``gh``.
        watermark_updates: Optional watermark key/value updates to merge into the hidden marker.
    """
    repo_flags = ["--repo", repo] if repo else []
    raw = subprocess.check_output(
        [
            "gh", "issue", "list", *repo_flags,
            "--label", HumanLabel.DASHBOARD,
            "--state", IssueState.OPEN.lower(),
            "--limit", "1",
            "--json", "number,body",
        ],
        text=True,
    )
    matches = json.loads(raw or "[]")
    if matches:
        issue_num = int(matches[0]["number"])
        merged_body = build_updated_dashboard_body(
            str(matches[0].get("body", "")),
            markdown,
            watermark_updates=watermark_updates,
        )
        subprocess.run(
            ["gh", "issue", "edit", str(issue_num), *repo_flags, "--body-file", "-"],
            input=merged_body,
            text=True,
            check=True,
        )
        return issue_num
    initial_body = build_updated_dashboard_body("", markdown, watermark_updates=watermark_updates)
    subprocess.run(
        [
            "gh", "issue", "create", *repo_flags,
            "--title", DEFAULT_DASHBOARD_TITLE,
            "--label", HumanLabel.DASHBOARD,
            "--body-file", "-",
        ],
        input=initial_body,
        text=True,
        check=True,
    )
    return None


def _parse_watermark_updates(raw_entries: Sequence[str]) -> Dict[str, str]:
    """Parse repeatable ``KEY=VALUE`` CLI arguments into a validated :class:`WatermarkKey` update map.

    Args:
        raw_entries: Sequence of ``KEY=VALUE`` strings from ``--set-watermark``.
    """
    updates: Dict[str, str] = {}
    for entry in raw_entries:
        if "=" not in entry:
            raise ValueError(f"--set-watermark entry must be KEY=VALUE (got '{entry}')")
        key, value = entry.split("=", 1)
        clean_key = key.strip()
        clean_val = value.strip()
        if not clean_key or not clean_val:
            raise ValueError(f"--set-watermark key and value must be non-empty (got '{entry}')")
        canonical = WatermarkKey(clean_key)
        updates[canonical.value] = clean_val
    return updates


def _resolve_dashboard_settings(args: argparse.Namespace) -> Tuple[float, int]:
    """Resolve monthly budget and review-cycle cap from CLI flags or ``--config``.

    Args:
        args: Parsed CLI namespace from :func:`main`.
    """
    budget = 0.0
    max_cycles = DEFAULT_MAX_REVIEW_CYCLES
    if args.config and Path(args.config).is_file():
        cfg = load_config(Path(args.config))
        budget = cfg.monthly_budget_usd
        max_cycles = cfg.autonomy.max_review_cycles
    if args.budget_usd is not None:
        budget = args.budget_usd
    if args.max_review_cycles is not None:
        max_cycles = args.max_review_cycles
    return budget, max_cycles


def main(argv: Optional[List[str]] = None) -> int:
    """CLI entrypoint rendering the TinyTeam telemetry, feedback, and loop-health dashboard.

    Args:
        argv: Optional command-line arguments (defaults to ``sys.argv[1:]``).
    """
    parser = argparse.ArgumentParser(description="Generate TinyTeam token & human-feedback dashboard Markdown.")
    parser.add_argument("--config", default="", help="Optional path to .tinyteam.yml for budget & review-cycle defaults.")
    parser.add_argument("--usage-jsonl", required=True, help="Path to usage.jsonl telemetry log.")
    parser.add_argument("--github-items", required=True, help="Path to JSON array of GitHub issues/PRs.")
    parser.add_argument("--github-prs", default="", help="Optional path to JSON array of GitHub PRs.")
    parser.add_argument("--budget-usd", type=float, default=None, help="Monthly soft budget cap override in USD.")
    parser.add_argument("--max-review-cycles", type=int, default=None, help="Review-cycle cap override for loop health.")
    parser.add_argument("--out", default="", help="Optional output Markdown path.")
    parser.add_argument("--update-dashboard-issue", action="store_true", help="Refresh pinned tinyteam:dashboard GitHub issue.")
    parser.add_argument("--repo", default="", help="Optional owner/repo slug when updating dashboard issue.")
    parser.add_argument("--set-watermark", action="append", default=[], help="Watermark override formatted as KEY=VALUE.")
    args = parser.parse_args(argv)

    budget_usd, max_cycles = _resolve_dashboard_settings(args)
    watermark_updates = _parse_watermark_updates(args.set_watermark)
    usage = load_usage_records(Path(args.usage_jsonl))
    items = _load_combined_github_items(Path(args.github_items), args.github_prs)
    metrics = aggregate_metrics(usage, items)
    loop_health = compute_loop_health(items, max_review_cycles=max_cycles)
    markdown = render_dashboard_markdown(metrics, budget_usd, loop_health=loop_health)
    if args.out:
        Path(args.out).write_text(markdown, encoding="utf-8")
    else:
        print(markdown)
    if args.update_dashboard_issue:
        update_pinned_dashboard_issue(markdown, repo=args.repo, watermark_updates=watermark_updates)
    return 0


if __name__ == "__main__":
    sys.exit(main())
