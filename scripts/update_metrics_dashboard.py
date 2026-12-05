#!/usr/bin/env python3
"""Zero-token aggregator for TinyTeam token spend and human feedback effectiveness metrics."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple

from tinyteam_roles import AgentRole, CORE_AGENT_ROLES


KNOWN_AGENTS: Tuple[AgentRole, ...] = CORE_AGENT_ROLES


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
        triager_approved_count: Issues authored by this agent that reached ``state:approved``.
        human_pushback_count: Issues/PRs closed as not-planned, rejected, or labeled ``human:pushback``.
        human_commented_count: Issues/PRs that received at least one non-bot human comment.
        pr_merged_count: Pull requests authored by this agent that were merged.
    """

    agent: str
    runs: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    estimated_usd: float = 0.0
    filed_count: int = 0
    triager_approved_count: int = 0
    human_pushback_count: int = 0
    human_commented_count: int = 0
    pr_merged_count: int = 0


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


def _detect_agent_from_labels(labels: Sequence[str]) -> Optional[AgentRole]:
    """Extract canonical :class:`AgentRole` from ``agent:*`` GitHub labels.

    Args:
        labels: Sequence of GitHub label names attached to an issue or PR.
    """
    mapping: Dict[str, AgentRole] = {
        "agent:code-qa": AgentRole.CODE_QA,
        "agent:ux-qa": AgentRole.UX_QA,
        "agent:pm": AgentRole.PM,
        "agent:triager": AgentRole.TRIAGER,
        "agent:developer": AgentRole.DEVELOPER,
        "agent:team-tuner": AgentRole.TEAM_TUNER,
    }
    for label in labels:
        if label in mapping:
            return mapping[label]
    return None


def _is_human_pushback(item: Dict[str, Any], labels: Sequence[str]) -> bool:
    """Return True if a GitHub issue or PR reflects explicit human pushback.

    Args:
        item: GitHub issue or pull request JSON dictionary.
        labels: Extracted label name sequence.
    """
    if "human:pushback" in labels or "human:override" in labels:
        return True
    if str(item.get("stateReason", "")).upper() == "NOT_PLANNED":
        return True
    if item.get("isPullRequest") and str(item.get("state", "")).upper() == "CLOSED" and not item.get("merged"):
        return True
    return False


def _has_human_comment(item: Dict[str, Any], bot_logins: Sequence[str]) -> bool:
    """Return True if an issue/PR contains at least one comment by a non-bot author.

    Args:
        item: GitHub issue or PR dictionary with optional ``comments`` list.
        bot_logins: Logins treated as automated bots (e.g., ``github-actions[bot]``).
    """
    bot_set = {login.lower() for login in bot_logins}
    for comment in item.get("comments", []):
        author = str(comment.get("author", {}).get("login", "")).lower()
        body = str(comment.get("body", ""))
        if not author or author in bot_set or author.endswith("[bot]"):
            continue
        if "<!-- tinyteam-telemetry -->" in body:
            continue
        return True
    return False


def aggregate_metrics(
    usage_records: Sequence[Dict[str, Any]],
    github_items: Sequence[Dict[str, Any]],
    bot_logins: Sequence[str] = ("github-actions[bot]", "tinyteam-bot"),
) -> Dict[str, AgentMetrics]:
    """Combine token telemetry records with GitHub issue/PR human-feedback outcomes.

    Args:
        usage_records: Parsed entries from ``usage.jsonl``.
        github_items: Combined list of GitHub issue and PR JSON objects.
        bot_logins: Account logins excluded when counting human comments.
    """
    metrics: Dict[str, AgentMetrics] = {name: AgentMetrics(agent=name) for name in KNOWN_AGENTS}
    for rec in usage_records:
        agent = str(rec.get("agent", ""))
        if agent not in metrics:
            metrics[agent] = AgentMetrics(agent=agent)
        entry = metrics[agent]
        entry.runs += 1
        entry.input_tokens += int(rec.get("input_tokens", 0))
        entry.output_tokens += int(rec.get("output_tokens", 0))
        entry.estimated_usd += float(rec.get("estimated_usd", 0.0))

    for item in github_items:
        labels = [
            lbl["name"] if isinstance(lbl, dict) else str(lbl)
            for lbl in item.get("labels", [])
        ]
        agent = _detect_agent_from_labels(labels)
        if not agent:
            continue
        entry = metrics.setdefault(agent, AgentMetrics(agent=agent))
        entry.filed_count += 1
        if "state:approved" in labels or "state:pr-open" in labels or item.get("merged"):
            entry.triager_approved_count += 1
        if _is_human_pushback(item, labels):
            entry.human_pushback_count += 1
        if _has_human_comment(item, bot_logins):
            entry.human_commented_count += 1
        if item.get("merged"):
            entry.pr_merged_count += 1
    return metrics


def render_dashboard_markdown(
    metrics: Dict[str, AgentMetrics],
    monthly_budget_usd: float,
) -> str:
    """Format aggregated per-agent token cost and human-feedback stats as Markdown.

    Args:
        metrics: Mapping of agent name to :class:`AgentMetrics`.
        monthly_budget_usd: Configured monthly soft budget cap in USD.
    """
    total_usd = sum(m.estimated_usd for m in metrics.values())
    total_pushbacks = sum(m.human_pushback_count for m in metrics.values())
    total_commented = sum(m.human_commented_count for m in metrics.values())
    lines = [
        "## TinyTeam Telemetry & Effectiveness Dashboard",
        "",
        f"- **Estimated Spend:** `${total_usd:.2f}` / `${monthly_budget_usd:.2f}` monthly cap",
        f"- **Total Human Pushbacks Tracked:** `{total_pushbacks}`",
        f"- **Total Human-Commented Issues/PRs:** `{total_commented}`",
        "",
        "| Agent | Runs | Input / Output Tokens | Est. USD | Filed | Approved | Human Pushbacks | Human Commented | Merged PRs |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name in KNOWN_AGENTS:
        m = metrics.get(name, AgentMetrics(agent=name))
        lines.append(
            f"| `{name}` | {m.runs} | {m.input_tokens:,} / {m.output_tokens:,} | "
            f"${m.estimated_usd:.2f} | {m.filed_count} | {m.triager_approved_count} | "
            f"{m.human_pushback_count} | {m.human_commented_count} | {m.pr_merged_count} |"
        )
    return "\n".join(lines) + "\n"


def main(argv: Optional[List[str]] = None) -> int:
    """CLI entrypoint rendering the TinyTeam telemetry & human-feedback dashboard.

    Args:
        argv: Optional command-line arguments (defaults to ``sys.argv[1:]``).
    """
    parser = argparse.ArgumentParser(description="Generate TinyTeam token & human-feedback dashboard Markdown.")
    parser.add_argument("--usage-jsonl", required=True, help="Path to usage.jsonl telemetry log.")
    parser.add_argument("--github-items", required=True, help="Path to JSON array of GitHub issues/PRs.")
    parser.add_argument("--budget-usd", type=float, default=0.0, help="Monthly soft budget cap in USD.")
    parser.add_argument("--out", default="", help="Optional output Markdown path.")
    args = parser.parse_args(argv)

    usage = load_usage_records(Path(args.usage_jsonl))
    items = json.loads(Path(args.github_items).read_text(encoding="utf-8"))
    markdown = render_dashboard_markdown(aggregate_metrics(usage, items), args.budget_usd)
    if args.out:
        Path(args.out).write_text(markdown, encoding="utf-8")
    else:
        print(markdown)
    return 0


if __name__ == "__main__":
    sys.exit(main())
