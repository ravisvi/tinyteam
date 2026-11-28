#!/usr/bin/env python3
"""Zero-dependency YAML-subset parser and validator for `.tinyteam.yml`."""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional, Tuple


DEFAULT_MAX_FILES: int = 6
DEFAULT_MAX_NET_LOC: int = 1000
DEFAULT_MAX_HANDOFFS_PER_THREAD: int = 4
DEFAULT_MONTHLY_BUDGET_USD: float = 0.0
DEFAULT_MAX_TOKENS_PER_RUN: int = 120_000


@dataclass(frozen=True)
class SecurityConfig:
    """Consolidated security & anti-loop guardrails loaded from the ``security:`` section of ``.tinyteam.yml``.

    Args:
        max_handoffs_per_thread: Max chained agent handoffs per issue/PR thread before requiring human input.
        owner_only_comment_triggers: When True, only repository owner and trusted handoffs may trigger agents via comments.
        require_owner_approval_for_tuner_and_external: When True, ``developer`` never auto-runs on ``team_tuner``,
            ``type:harness-feedback``, ``type:team-tuning``, or external-author issues without explicit owner approval.
        max_pr_files: Maximum modified source files before flagging an oversized Draft PR.
        max_pr_net_loc: Maximum net lines changed before flagging an oversized Draft PR.
        protected_paths: Repo-relative file paths that always require explicit human approval.
    """

    max_handoffs_per_thread: int = DEFAULT_MAX_HANDOFFS_PER_THREAD
    owner_only_comment_triggers: bool = True
    require_owner_approval_for_tuner_and_external: bool = True
    max_pr_files: int = DEFAULT_MAX_FILES
    max_pr_net_loc: int = DEFAULT_MAX_NET_LOC
    protected_paths: Tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class TinyTeamConfig:
    """Typed configuration loaded from a consumer repository's `.tinyteam.yml`.

    Args:
        project_name: Human-readable application name (e.g., ``SimplyFit``).
        project_prefix: Short branch/label prefix (e.g., ``sf``).
        prd_path: Relative path to the Product Requirements Document.
        rules_path: Relative path to repository engineering rules (e.g., ``AGENTS.md``).
        adapter: Stack adapter identifier (e.g., ``android-compose-robolectric``).
        build_command: Shell command to compile the project.
        test_command: Shell command to run unit/regression/UI tests.
        junit_dir: Directory containing JUnit XML ``TEST-*.xml`` files.
        screenshots_golden_dir: Directory storing golden baseline PNG screenshots.
        screenshots_actual_dir: Directory storing freshly rendered PNG screenshots.
        screenshots_diff_dir: Output directory for Before/After/Diff composites and ``summary.json``.
        active_scope_label: Label for buildable current-release issues.
        backlog_scope_label: Label for future roadmap issues excluded from ``developer``.
        security: Consolidated :class:`SecurityConfig` guardrails.
        max_files: Alias mirroring ``security.max_pr_files`` for compatibility.
        max_net_loc: Alias mirroring ``security.max_pr_net_loc`` for compatibility.
        protected_paths: Alias mirroring ``security.protected_paths`` for compatibility.
        models: Mapping of logical model roles (``scanner``, ``planner``, ``triager``, ``coder``, ``team_tuner``).
        failover_chain: Ordered list of fallback model identifiers on quota errors.
        monthly_budget_usd: Soft monthly spend ceiling in USD (``0.0`` = opt-in guard).
        max_tokens_per_run: Hard per-run token cap.
        upstream_feedback_enabled: Whether opt-in weekly ``team_tuner`` upstream reporting is active.
        upstream_target_repo: GitHub ``owner/repo`` receiving sanitized ``team_tuner`` feedback.
        upstream_mode: Upstream submission mode (``issue`` or ``issue_and_draft_pr``).
    """

    project_name: str
    project_prefix: str
    prd_path: str
    rules_path: str
    adapter: str
    build_command: str
    test_command: str
    junit_dir: str
    screenshots_golden_dir: str
    screenshots_actual_dir: str
    screenshots_diff_dir: str
    active_scope_label: str = "scope:current"
    backlog_scope_label: str = "scope:backlog"
    security: SecurityConfig = field(default_factory=SecurityConfig)
    max_files: int = DEFAULT_MAX_FILES
    max_net_loc: int = DEFAULT_MAX_NET_LOC
    protected_paths: Tuple[str, ...] = field(default_factory=tuple)
    models: Dict[str, str] = field(default_factory=dict)
    failover_chain: Tuple[str, ...] = field(default_factory=tuple)
    monthly_budget_usd: float = DEFAULT_MONTHLY_BUDGET_USD
    max_tokens_per_run: int = DEFAULT_MAX_TOKENS_PER_RUN
    upstream_feedback_enabled: bool = False
    upstream_target_repo: str = "ravisvi/tinyteam"
    upstream_mode: str = "issue"


def _parse_scalar(raw_value: str) -> Any:
    """Parse a single YAML scalar token into bool, int, float, list, or str.

    Args:
        raw_value: Raw scalar text after the ``:`` delimiter.
    """
    value = raw_value.strip()
    if value == "[]":
        return []
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        return value[1:-1]
    lowered = value.lower()
    if lowered == "true":
        return True
    if lowered == "false":
        return False
    try:
        return int(value)
    except ValueError:
        pass
    try:
        return float(value)
    except ValueError:
        return value


def _strip_inline_comment(line: str) -> str:
    """Remove trailing ``#`` comments outside quoted strings.

    Args:
        line: Single raw line from a YAML file.
    """
    in_quote: Optional[str] = None
    for idx, ch in enumerate(line):
        if ch in ("'", '"'):
            in_quote = None if in_quote == ch else (in_quote or ch)
        elif ch == "#" and in_quote is None:
            return line[:idx]
    return line


def parse_simple_yaml(text: str) -> Dict[str, Any]:
    """Parse the clean indentation-based YAML subset used by `.tinyteam.yml`.

    Args:
        text: Full UTF-8 contents of a `.tinyteam.yml` file.
    """
    root: Dict[str, Any] = {}
    stack: List[Tuple[int, Any]] = [(-1, root)]
    lines = text.splitlines()
    for index, raw_line in enumerate(lines):
        cleaned = _strip_inline_comment(raw_line).rstrip()
        if not cleaned.strip():
            continue
        indent = len(cleaned) - len(cleaned.lstrip(" "))
        content = cleaned.strip()
        while len(stack) > 1 and indent <= stack[-1][0]:
            stack.pop()
        container = stack[-1][1]
        if content.startswith("- "):
            if not isinstance(container, list):
                raise ValueError(f"Unexpected list item at line {index + 1}: {raw_line}")
            container.append(_parse_scalar(content[2:]))
            continue
        if ":" not in content:
            raise ValueError(f"Expected key: value at line {index + 1}: {raw_line}")
        key, rest = content.split(":", 1)
        key = key.strip()
        rest = rest.strip()
        if not rest:
            next_is_list = _next_non_empty_starts_with_dash(lines, index + 1)
            child: Any = [] if next_is_list else {}
            container[key] = child
            stack.append((indent, child))
        else:
            container[key] = _parse_scalar(rest)
    return root


def _next_non_empty_starts_with_dash(lines: List[str], start_index: int) -> bool:
    """Return True if the next non-empty, non-comment line begins a YAML list.

    Args:
        lines: All lines in the YAML document.
        start_index: Line index immediately following a bare key.
    """
    for line in lines[start_index:]:
        stripped = _strip_inline_comment(line).strip()
        if stripped:
            return stripped.startswith("- ")
    return False


def load_config(config_path: Path) -> TinyTeamConfig:
    """Load and validate a `.tinyteam.yml` file into a :class:`TinyTeamConfig`.

    Args:
        config_path: Filesystem path to `.tinyteam.yml`.
    """
    raw = parse_simple_yaml(config_path.read_text(encoding="utf-8"))
    project = raw.get("project", {})
    commands = raw.get("commands", {})
    scopes = raw.get("scopes", {})
    security_raw = raw.get("security", {})
    oversized = raw.get("oversized_pr", {})
    models_raw = raw.get("models", {})
    budgets = raw.get("token_budgets", {})
    upstream = raw.get("upstream_feedback", {})

    role_models = {
        k: str(v)
        for k, v in models_raw.items()
        if k != "failover_chain" and isinstance(v, str)
    }
    failover = tuple(str(item) for item in models_raw.get("failover_chain", []))
    raw_protected = security_raw.get("protected_paths", oversized.get("protected_paths", []))
    protected = tuple(str(item) for item in raw_protected)
    max_files = int(security_raw.get("max_pr_files", oversized.get("max_files", DEFAULT_MAX_FILES)))
    max_net_loc = int(security_raw.get("max_pr_net_loc", oversized.get("max_net_loc", DEFAULT_MAX_NET_LOC)))
    security = SecurityConfig(
        max_handoffs_per_thread=int(security_raw.get("max_handoffs_per_thread", DEFAULT_MAX_HANDOFFS_PER_THREAD)),
        owner_only_comment_triggers=bool(security_raw.get("owner_only_comment_triggers", True)),
        require_owner_approval_for_tuner_and_external=bool(
            security_raw.get("require_owner_approval_for_tuner_and_external", True)
        ),
        max_pr_files=max_files,
        max_pr_net_loc=max_net_loc,
        protected_paths=protected,
    )

    config = TinyTeamConfig(
        project_name=str(project.get("name", "")).strip(),
        project_prefix=str(project.get("prefix", "tt")).strip(),
        prd_path=str(project.get("prd_path", "docs/PRD.md")).strip(),
        rules_path=str(project.get("rules_path", "AGENTS.md")).strip(),
        adapter=str(raw.get("adapter", "")).strip(),
        build_command=str(commands.get("build", "")).strip(),
        test_command=str(commands.get("test", "")).strip(),
        junit_dir=str(commands.get("junit_dir", "")).strip(),
        screenshots_golden_dir=str(commands.get("screenshots_golden_dir", "")).strip(),
        screenshots_actual_dir=str(commands.get("screenshots_actual_dir", "")).strip(),
        screenshots_diff_dir=str(commands.get("screenshots_diff_dir", "build/reports/ui-diffs")).strip(),
        active_scope_label=str(scopes.get("active_label", "scope:current")).strip(),
        backlog_scope_label=str(scopes.get("backlog_label", "scope:backlog")).strip(),
        security=security,
        max_files=max_files,
        max_net_loc=max_net_loc,
        protected_paths=protected,
        models=role_models,
        failover_chain=failover,
        monthly_budget_usd=float(budgets.get("monthly_budget_usd", DEFAULT_MONTHLY_BUDGET_USD)),
        max_tokens_per_run=int(budgets.get("max_tokens_per_run", DEFAULT_MAX_TOKENS_PER_RUN)),
        upstream_feedback_enabled=bool(upstream.get("enabled", False)),
        upstream_target_repo=str(upstream.get("target_repo", "ravisvi/tinyteam")).strip(),
        upstream_mode=str(upstream.get("mode", "issue")).strip(),
    )
    validate_config(config)
    return config


def validate_config(config: TinyTeamConfig) -> None:
    """Validate required fields and numeric bounds on :class:`TinyTeamConfig`.

    Args:
        config: Parsed configuration object to validate.
    """
    if not config.project_name:
        raise ValueError("project.name must be non-empty in .tinyteam.yml")
    if not config.test_command:
        raise ValueError("commands.test must be non-empty in .tinyteam.yml")
    if config.max_files < 1:
        raise ValueError("security.max_pr_files must be >= 1")
    if config.max_net_loc < 1:
        raise ValueError("security.max_pr_net_loc must be >= 1")
    if config.security.max_handoffs_per_thread < 1:
        raise ValueError("security.max_handoffs_per_thread must be >= 1")
    if config.monthly_budget_usd < 0.0:
        raise ValueError("token_budgets.monthly_budget_usd must be >= 0.0")
    if config.upstream_mode not in ("issue", "issue_and_draft_pr"):
        raise ValueError("upstream_feedback.mode must be 'issue' or 'issue_and_draft_pr'")


def main(argv: Optional[List[str]] = None) -> int:
    """CLI entrypoint to validate `.tinyteam.yml` files.

    Args:
        argv: Optional command-line arguments (defaults to ``sys.argv[1:]``).
    """
    parser = argparse.ArgumentParser(description="Validate a .tinyteam.yml configuration file.")
    parser.add_argument("--check", required=True, help="Path to .tinyteam.yml to validate.")
    args = parser.parse_args(argv)
    config = load_config(Path(args.check))
    print(f"OK: {config.project_name} ({config.adapter}, budget=${config.monthly_budget_usd:.2f}/mo)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
