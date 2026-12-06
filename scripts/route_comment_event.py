#!/usr/bin/env python3
"""Parse /<role> and /tt <role> slash commands in GitHub issue/PR comments with loop and security guards."""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import re
import sys
from typing import Dict, List, Optional, Sequence, Tuple

from tinyteam_config import load_config
from tinyteam_roles import (
    ROLE_ALIASES,
    SENSITIVE_ISSUE_LABELS,
    AgentRole,
    ReviewVerdict,
    ScopeLabel,
    TriggerSource,
    normalize_role,
)


ROLE_BANNERS: Dict[AgentRole, str] = {
    AgentRole.TRIAGER: "🧭 Triager (`/triager`)",
    AgentRole.STAFF: "🏛️ Staff (`/staff`)",
    AgentRole.DEVELOPER: "🛠️ Developer (`/developer`)",
    AgentRole.PM: "📋 PM (`/pm`)",
    AgentRole.CODE_QA: "🔍 Code QA (`/code-qa`)",
    AgentRole.UX_QA: "🎨 UX QA (`/ux-qa`)",
    AgentRole.TEAM_TUNER: "🎛️ Team Tuner (`/team-tuner`)",
}

# Matches `/role`, `/tt role`, or `/tt-role` outside paths, URLs, backticks, and fenced code.
MENTION_PATTERN = re.compile(
    r"(?:(?<=^)|(?<=[\s(\[]))/(?:tt[\s-]+)?"
    r"(?P<role>code[-_]qa|ux[-_]qa|team[-_]tuner|staff[-_]eng|staff|triager|developer|dev|pm)\b",
    re.IGNORECASE,
)

SIGNATURE_MARKER = re.compile(r"<!--\s*tinyteam-agent:(?P<agent>[a-z_]+)\s*-->", re.IGNORECASE)
VERDICT_MARKER_PATTERN = re.compile(r"<!--\s*tinyteam-verdict:(?P<payload>\{.*?\})\s*-->", re.IGNORECASE)
TELEMETRY_SPLIT: str = "<!-- tinyteam-telemetry -->"
SENSITIVE_LABELS: Tuple[str, ...] = SENSITIVE_ISSUE_LABELS
DEFAULT_MAX_HANDOFFS_PER_THREAD: int = 4


@dataclass(frozen=True)
class StructuredVerdict:
    """Commit-bound structured verdict parsed from a TinyTeam review comment.

    Args:
        agent: Canonical :class:`AgentRole` that authored the verdict.
        sha: Git commit SHA (``headRefOid``) that the verdict applies to.
        verdict: Structured :class:`ReviewVerdict` value.
    """

    agent: AgentRole
    sha: str
    verdict: ReviewVerdict


@dataclass(frozen=True)
class DispatchTarget:
    """Single authorized agent invocation derived from a GitHub issue or comment event.

    Args:
        agent: Canonical TinyTeam :class:`AgentRole` (e.g., ``triager``, ``staff``, ``developer``).
        issue_number: GitHub issue or pull request number.
        is_pull_request: True when the event occurred on a Pull Request.
        trigger: Canonical :class:`TriggerSource` describing what woke the agent.
        actor: GitHub login that authored the triggering issue or comment.
        instruction: Sanitized directive text for the agent to act on.
        issue_title: Optional GitHub issue or PR title for descriptive sidebar conversation titles.
        absorbed_event_keys: Additional deduplicated event keys merged into this single dispatch.
        head_sha: Optional PR head commit SHA bound to this dispatch.
    """

    agent: str
    issue_number: int
    is_pull_request: bool
    trigger: str
    actor: str
    instruction: str
    issue_title: str = ""
    absorbed_event_keys: Tuple[str, ...] = ()
    head_sha: str = ""


def strip_non_directive_sections(body: str) -> str:
    """Remove telemetry footers, persona header lines, and fenced code blocks before mention parsing.

    Args:
        body: Raw GitHub issue or comment Markdown body.
    """
    head = body.split(TELEMETRY_SPLIT, 1)[0]
    lines: List[str] = []
    in_fence = False
    for line in head.splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if stripped.startswith("### ") and ("(`/" in stripped or "(`@tt-" in stripped):
            continue
        lines.append(line)
    return "\n".join(lines)


def detect_sender_agent(body: str) -> Optional[AgentRole]:
    """Return the canonical :class:`AgentRole` if ``body`` carries a TinyTeam signature comment.

    Args:
        body: Raw GitHub comment body.
    """
    match = SIGNATURE_MARKER.search(body)
    if not match:
        return None
    return normalize_role(match.group("agent"))


def format_verdict_marker(agent: AgentRole, sha: str, verdict: ReviewVerdict) -> str:
    """Format a machine-parseable commit-bound HTML verdict marker for PR reviews.

    Args:
        agent: Reviewing :class:`AgentRole`.
        sha: PR head commit SHA (``headRefOid``) reviewed.
        verdict: Structured :class:`ReviewVerdict`.
    """
    payload = json.dumps(
        {"agent": agent.value, "sha": sha.strip(), "verdict": verdict.value},
        separators=(",", ":"),
    )
    return f"<!-- tinyteam-verdict:{payload} -->"


def parse_verdict_marker(body: str) -> Optional[StructuredVerdict]:
    """Extract a commit-bound :class:`StructuredVerdict` from ``body`` outside fenced code blocks.

    Args:
        body: Raw GitHub PR comment body.
    """
    directive_text = strip_non_directive_sections(body)
    match = VERDICT_MARKER_PATTERN.search(directive_text)
    if not match:
        return None
    try:
        data = json.loads(match.group("payload"))
        role = normalize_role(str(data.get("agent", "")))
        verdict = ReviewVerdict(str(data.get("verdict", "")).upper())
        sha = str(data.get("sha", "")).strip()
    except (ValueError, TypeError, json.JSONDecodeError):
        return None
    if role is None or not sha:
        return None
    return StructuredVerdict(agent=role, sha=sha, verdict=verdict)


def extract_mentioned_agents(body: str) -> List[AgentRole]:
    """Extract ordered, deduplicated canonical :class:`AgentRole` values tagged via ``/<role>``.

    Args:
        body: Raw GitHub comment or PR body text.
    """
    directive_text = strip_non_directive_sections(body)
    sender = detect_sender_agent(body)
    found: List[AgentRole] = []
    for match in MENTION_PATTERN.finditer(directive_text):
        canonical = normalize_role(match.group("role"))
        if canonical and canonical != sender and canonical not in found:
            found.append(canonical)
    return found


def count_trailing_agent_handoffs(comment_bodies: Sequence[str], round_based: bool = True) -> int:
    """Count trailing TinyTeam handoff rounds since the last human comment in a thread.

    When ``round_based`` is True (default), consecutive reviews by distinct non-developer roles
    (e.g., parallel ``pm`` + ``ux_qa`` reviews) count as one round instead of burning multiple
    handoffs, while repeated messages from the same role or ``developer`` turns start a new round.

    Args:
        comment_bodies: Chronological sequence of comment bodies in the issue/PR thread.
        round_based: When True, collapse parallel distinct reviewer replies into one round.
    """
    trailing_senders: List[AgentRole] = []
    for body in reversed(comment_bodies):
        sender = detect_sender_agent(body)
        if sender is not None:
            trailing_senders.append(sender)
        else:
            break
    if not round_based:
        return len(trailing_senders)
    trailing_senders.reverse()
    rounds = 0
    active_reviewers: set[AgentRole] = set()
    for sender in trailing_senders:
        if sender == AgentRole.DEVELOPER:
            rounds += 1
            active_reviewers.clear()
        elif not active_reviewers or sender in active_reviewers:
            rounds += 1
            active_reviewers = {sender}
        else:
            active_reviewers.add(sender)
    return rounds


def route_comment_event(
    issue_number: int,
    is_pull_request: bool,
    comment_body: str,
    comment_author: str,
    issue_author: str,
    issue_labels: Sequence[str],
    repository_owner: str,
    trusted_bot_actors: Sequence[str] = ("github-actions[bot]", "tinyteam-bot"),
    prior_agent_handoffs: int = 0,
    max_handoffs_per_thread: int = DEFAULT_MAX_HANDOFFS_PER_THREAD,
    owner_only_comment_triggers: bool = True,
    require_owner_approval_for_tuner_and_external: bool = True,
    issue_title: str = "",
) -> List[DispatchTarget]:
    """Determine which TinyTeam agents are authorized to wake for a GitHub comment event.

    Args:
        issue_number: GitHub issue or PR number.
        is_pull_request: True if the thread is a Pull Request.
        comment_body: Markdown text of the comment.
        comment_author: GitHub login of the comment author.
        issue_author: GitHub login of the original issue/PR creator.
        issue_labels: Labels currently attached to the issue/PR.
        repository_owner: Repository owner GitHub login.
        trusted_bot_actors: Bot logins permitted for internal agent-to-agent handoffs.
        prior_agent_handoffs: Count of consecutive agent handoff rounds since the last human message.
        max_handoffs_per_thread: Configured ``security.max_handoffs_per_thread`` loop breaker.
        owner_only_comment_triggers: Configured ``security.owner_only_comment_triggers`` guard.
        require_owner_approval_for_tuner_and_external: Configured owner gate for tuner/external issues.
        issue_title: Optional GitHub issue or PR title for sidebar conversation naming.
    """
    owner_lc = repository_owner.lower()
    author_lc = comment_author.lower()
    is_owner_comment = author_lc == owner_lc
    sender_agent = detect_sender_agent(comment_body)
    is_trusted_handoff = sender_agent is not None and (
        is_owner_comment or author_lc in {b.lower() for b in trusted_bot_actors}
    )

    # Anti-loop breaker: pause chained agent-to-agent handoffs once the thread cap is reached.
    if sender_agent is not None and prior_agent_handoffs >= max_handoffs_per_thread:
        return []

    # Strict public-repo guard: strangers cannot trigger any agent via comments when enabled.
    if owner_only_comment_triggers and not is_owner_comment and not is_trusted_handoff:
        return []

    mentioned = extract_mentioned_agents(comment_body)
    if not mentioned:
        return []

    is_sensitive_issue = any(lbl in SENSITIVE_LABELS for lbl in issue_labels)
    is_external_issue = issue_author.lower() != owner_lc
    instruction = strip_non_directive_sections(comment_body).strip()
    trigger = TriggerSource.HANDOFF if sender_agent else TriggerSource.COMMENT_MENTION

    targets: List[DispatchTarget] = []
    for agent in mentioned:
        # Role separation: triager handles issue intake only and never performs PR/code reviews.
        if is_pull_request and agent == AgentRole.TRIAGER:
            continue
        # Prompt-injection guard: developer NEVER auto-runs on team_tuner, team-tuning, or external
        # issues via an agent handoff; only a direct human comment from repository_owner can dispatch it.
        if (
            require_owner_approval_for_tuner_and_external
            and agent == AgentRole.DEVELOPER
            and (is_sensitive_issue or is_external_issue)
        ):
            if not (is_owner_comment and sender_agent is None):
                continue
        if (
            agent == AgentRole.DEVELOPER
            and ScopeLabel.BACKLOG in issue_labels
            and not (is_owner_comment and sender_agent is None)
        ):
            continue
        targets.append(
            DispatchTarget(
                agent=agent,
                issue_number=issue_number,
                is_pull_request=is_pull_request,
                trigger=trigger,
                actor=comment_author,
                instruction=instruction,
                issue_title=issue_title,
            )
        )
    return targets


def format_agent_signature(agent: str) -> str:
    """Build the standardized Markdown persona header and hidden self-loop marker for ``agent``.

    Args:
        agent: Canonical TinyTeam role name.
    """
    banner = ROLE_BANNERS.get(agent, f"TinyTeam `{agent}`")
    return f"<!-- tinyteam-agent:{agent} -->\n### {banner}\n"


def main(argv: Optional[List[str]] = None) -> int:
    """CLI entrypoint parsing a GitHub comment event and emitting authorized JSON targets.

    Args:
        argv: Optional CLI arguments (defaults to ``sys.argv[1:]``).
    """
    parser = argparse.ArgumentParser(description="Route @tt-<role> and /<role> GitHub comment mentions.")
    parser.add_argument("--issue-number", type=int, required=True)
    parser.add_argument("--is-pr", action="store_true")
    parser.add_argument("--body", default="", help="Comment body text (reads stdin if empty).")
    parser.add_argument("--comment-author", required=True)
    parser.add_argument("--issue-author", required=True)
    parser.add_argument("--issue-labels", default="")
    parser.add_argument("--repo-owner", required=True)
    parser.add_argument("--prior-handoffs", type=int, default=0)
    parser.add_argument("--config", default="", help="Optional path to .tinyteam.yml for security settings.")
    args = parser.parse_args(argv)

    max_handoffs = DEFAULT_MAX_HANDOFFS_PER_THREAD
    owner_only = True
    require_owner_approval = True
    if args.config and Path(args.config).is_file():
        sec = load_config(Path(args.config)).security
        max_handoffs = sec.max_handoffs_per_thread
        owner_only = sec.owner_only_comment_triggers
        require_owner_approval = sec.require_owner_approval_for_tuner_and_external

    body = args.body if args.body else sys.stdin.read()
    labels = [lbl.strip() for lbl in args.issue_labels.split(",") if lbl.strip()]
    targets = route_comment_event(
        issue_number=args.issue_number,
        is_pull_request=args.is_pr,
        comment_body=body,
        comment_author=args.comment_author,
        issue_author=args.issue_author,
        issue_labels=labels,
        repository_owner=args.repo_owner,
        prior_agent_handoffs=args.prior_handoffs,
        max_handoffs_per_thread=max_handoffs,
        owner_only_comment_triggers=owner_only,
        require_owner_approval_for_tuner_and_external=require_owner_approval,
    )
    print(json.dumps([asdict(t) for t in targets]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
