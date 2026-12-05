#!/usr/bin/env python3
"""Shared Python 3.9+ StrEnum-compatible role and autonomy-mode enums for TinyTeam scripts."""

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


DISPATCHER_NAME: str = "dispatcher"

CORE_AGENT_ROLES: Tuple[AgentRole, ...] = (
    AgentRole.CODE_QA,
    AgentRole.UX_QA,
    AgentRole.PM,
    AgentRole.TRIAGER,
    AgentRole.DEVELOPER,
    AgentRole.TEAM_TUNER,
)

DISCOVERY_ROLES: Tuple[AgentRole, ...] = (
    AgentRole.CODE_QA,
    AgentRole.UX_QA,
    AgentRole.PM,
    AgentRole.TEAM_TUNER,
)

ROLE_ALIASES: Dict[str, AgentRole] = {
    "triager": AgentRole.TRIAGER,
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
