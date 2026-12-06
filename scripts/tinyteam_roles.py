#!/usr/bin/env python3
"""Shared Python 3.9+ StrEnum-compatible roles, modes, labels, and verdict enums for TinyTeam."""

from __future__ import annotations

from enum import Enum
from typing import Dict, Optional, Tuple


class _StrEnum(str, Enum):
    """Python 3.9+ standard-library string enum whose ``str()`` returns its raw value."""

    def __str__(self) -> str:
        """Return the underlying string value for clean formatting across Python 3.9–3.13+."""
        return str(self.value)


class AgentRole(_StrEnum):
    """Canonical TinyTeam agent roles shared across routing, config, dispatch, and metrics."""

    CODE_QA = "code_qa"
    UX_QA = "ux_qa"
    PM = "pm"
    TRIAGER = "triager"
    STAFF = "staff"
    DEVELOPER = "developer"
    TEAM_TUNER = "team_tuner"


class AutonomyMode(_StrEnum):
    """Supported ``autonomy.mode`` values in ``.tinyteam.yml``."""

    SUPERVISED = "supervised"
    AUTO_ITERATE = "auto_iterate"
    AUTONOMOUS = "autonomous"


class UpstreamMode(_StrEnum):
    """Supported ``upstream_feedback.mode`` values in ``.tinyteam.yml``."""

    ISSUE = "issue"
    ISSUE_AND_DRAFT_PR = "issue_and_draft_pr"


class ModelSlot(_StrEnum):
    """Logical model pool keys configured under ``models:`` in ``.tinyteam.yml``."""

    SCANNER = "scanner"
    PLANNER = "planner"
    TRIAGER = "triager"
    STAFF = "staff"
    CODER = "coder"
    TEAM_TUNER = "team_tuner"


class ReviewVerdict(_StrEnum):
    """Structured review and triage verdicts emitted by TinyTeam agents."""

    APPROVE = "APPROVE"
    LGTM = "LGTM"
    CHANGES_REQUESTED = "CHANGES_REQUESTED"
    PUSHBACK = "PUSHBACK"
    NEEDS_HUMAN_APPROVAL = "NEEDS_HUMAN_APPROVAL"


class TriggerSource(_StrEnum):
    """Canonical event triggers that wake a TinyTeam agent."""

    ISSUE_OPENED = "issue_opened"
    ISSUE_APPROVED = "issue_approved"
    COMMENT_MENTION = "comment_mention"
    HANDOFF = "handoff"
    DIRECT_LAUNCH = "direct_launch"
    PR_STAGE1_REVIEW = "pr_stage1_review"
    PR_STAFF_REVIEW = "pr_staff_review"
    PR_REVISION = "pr_revision"
    PR_MERGE = "pr_merge"
    OWNER_PR_APPROVED = "owner_pr_approved"
    OWNER_PR_COMMENT = "owner_pr_comment"
    OWNER_FAST_TRACK = "owner_fast_track"
    SCHEDULED_SWEEP = "scheduled_sweep"


class PullRequestReviewState(_StrEnum):
    """GitHub Pull Request review states returned by the GraphQL/REST API."""

    APPROVED = "APPROVED"
    CHANGES_REQUESTED = "CHANGES_REQUESTED"
    COMMENTED = "COMMENTED"


class IssueState(_StrEnum):
    """GitHub Issue and Pull Request lifecycle states."""

    OPEN = "OPEN"
    CLOSED = "CLOSED"
    MERGED = "MERGED"


class IssueStateReason(_StrEnum):
    """GitHub Issue close-reason values."""

    COMPLETED = "COMPLETED"
    NOT_PLANNED = "NOT_PLANNED"


class CheckStatus(_StrEnum):
    """GitHub statusCheckRollup execution status values."""

    COMPLETED = "COMPLETED"
    IN_PROGRESS = "IN_PROGRESS"
    QUEUED = "QUEUED"
    PENDING = "PENDING"


class CheckConclusion(_StrEnum):
    """GitHub statusCheckRollup conclusion values."""

    SUCCESS = "SUCCESS"
    NEUTRAL = "NEUTRAL"
    SKIPPED = "SKIPPED"
    FAILURE = "FAILURE"
    CANCELLED = "CANCELLED"
    TIMED_OUT = "TIMED_OUT"
    ACTION_REQUIRED = "ACTION_REQUIRED"
    STARTUP_FAILURE = "STARTUP_FAILURE"


PASSING_CHECK_CONCLUSIONS: Tuple[CheckConclusion, ...] = (
    CheckConclusion.SUCCESS,
    CheckConclusion.NEUTRAL,
    CheckConclusion.SKIPPED,
)


class MergeableState(_StrEnum):
    """GitHub Pull Request mergeability states."""

    MERGEABLE = "MERGEABLE"
    CONFLICTING = "CONFLICTING"
    UNKNOWN = "UNKNOWN"


class CompareStatus(_StrEnum):
    """GitHub Compare API commit-range relationship values."""

    AHEAD = "ahead"
    IDENTICAL = "identical"
    BEHIND = "behind"
    DIVERGED = "diverged"


class WatermarkKey(_StrEnum):
    """Stateless sweep watermark keys persisted on ``tinyteam:dashboard`` and local state."""

    CODE_QA_SHA = "code_qa_sha"
    UX_QA_SHA = "ux_qa_sha"
    PM_SHA = "pm_sha"
    PM_ISO = "pm_iso"
    TEAM_TUNER_ISO = "team_tuner_iso"


class IssueStateLabel(_StrEnum):
    """GitHub lifecycle state labels used by TinyTeam."""

    NEEDS_TRIAGE = "state:needs-triage"
    APPROVED = "state:approved"
    IN_PROGRESS = "state:in-progress"
    PR_OPEN = "state:pr-open"
    PUSHBACK = "state:pushback"
    NEEDS_HUMAN_APPROVAL = "state:needs-human-approval"


class ScopeLabel(_StrEnum):
    """GitHub release-scope labels gating buildable vs. backlog work."""

    CURRENT = "scope:current"
    BACKLOG = "scope:backlog"


class AgentLabel(_StrEnum):
    """GitHub origin/reviewer labels identifying TinyTeam agents."""

    CODE_QA = "agent:code-qa"
    UX_QA = "agent:ux-qa"
    PM = "agent:pm"
    TRIAGER = "agent:triager"
    STAFF = "agent:staff"
    DEVELOPER = "agent:developer"
    TEAM_TUNER = "agent:team-tuner"
    RETRO = "agent:retro"


class TypeLabel(_StrEnum):
    """GitHub issue classification labels."""

    BUG = "type:bug"
    UX = "type:ux"
    FEATURE_REQUEST = "type:feature-request"
    HARNESS_FEEDBACK = "type:harness-feedback"
    TEAM_TUNING = "type:team-tuning"


class HumanLabel(_StrEnum):
    """Human feedback and housekeeping GitHub labels."""

    PUSHBACK = "human:pushback"
    OVERRIDE = "human:override"
    DASHBOARD = "tinyteam:dashboard"


class PriorityLabel(_StrEnum):
    """GitHub issue priority labels."""

    P0 = "priority:P0"
    P1 = "priority:P1"
    P2 = "priority:P2"


class SizeLabel(_StrEnum):
    """GitHub issue effort-sizing labels."""

    SMALL = "size:S"
    MEDIUM = "size:M"
    LARGE = "size:L"


DISPATCHER_NAME: str = "dispatcher"

CORE_AGENT_ROLES: Tuple[AgentRole, ...] = (
    AgentRole.CODE_QA,
    AgentRole.UX_QA,
    AgentRole.PM,
    AgentRole.TRIAGER,
    AgentRole.STAFF,
    AgentRole.DEVELOPER,
    AgentRole.TEAM_TUNER,
)

DISCOVERY_ROLES: Tuple[AgentRole, ...] = (
    AgentRole.CODE_QA,
    AgentRole.UX_QA,
    AgentRole.PM,
    AgentRole.TEAM_TUNER,
)

SENSITIVE_ISSUE_LABELS: Tuple[str, ...] = (
    AgentLabel.TEAM_TUNER,
    AgentLabel.RETRO,
    TypeLabel.HARNESS_FEEDBACK,
    TypeLabel.TEAM_TUNING,
)

TRIAGE_SKIP_LABELS: Tuple[str, ...] = (
    HumanLabel.DASHBOARD,
    ScopeLabel.BACKLOG,
    IssueStateLabel.APPROVED,
    IssueStateLabel.PUSHBACK,
    IssueStateLabel.IN_PROGRESS,
    IssueStateLabel.PR_OPEN,
    IssueStateLabel.NEEDS_HUMAN_APPROVAL,
)

AGENT_LABEL_TO_ROLE: Dict[AgentLabel, AgentRole] = {
    AgentLabel.CODE_QA: AgentRole.CODE_QA,
    AgentLabel.UX_QA: AgentRole.UX_QA,
    AgentLabel.PM: AgentRole.PM,
    AgentLabel.TRIAGER: AgentRole.TRIAGER,
    AgentLabel.STAFF: AgentRole.STAFF,
    AgentLabel.DEVELOPER: AgentRole.DEVELOPER,
    AgentLabel.TEAM_TUNER: AgentRole.TEAM_TUNER,
}

ROLE_ALIASES: Dict[str, AgentRole] = {
    "triager": AgentRole.TRIAGER,
    "staff": AgentRole.STAFF,
    "staff-eng": AgentRole.STAFF,
    "staff_eng": AgentRole.STAFF,
    "developer": AgentRole.DEVELOPER,
    "dev": AgentRole.DEVELOPER,
    "pm": AgentRole.PM,
    "code-qa": AgentRole.CODE_QA,
    "code_qa": AgentRole.CODE_QA,
    "ux-qa": AgentRole.UX_QA,
    "ux_qa": AgentRole.UX_QA,
    "team-tuner": AgentRole.TEAM_TUNER,
    "team_tuner": AgentRole.TEAM_TUNER,
}


def normalize_role(raw: str) -> Optional[AgentRole]:
    """Resolve a role name or slash-command alias to a canonical :class:`AgentRole`.

    Args:
        raw: Role identifier or alias string (case-insensitive).
    """
    return ROLE_ALIASES.get(raw.strip().lower())
