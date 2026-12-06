#!/usr/bin/env python3
"""Zero-dependency YAML-subset parser and validator for `.tinyteam.yml`."""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from pathlib import Path
import re
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple

from tinyteam_roles import AutonomyMode, ScopeLabel, UpstreamMode


DEFAULT_MAX_FILES: int = 6
DEFAULT_MAX_NET_LOC: int = 1000
DEFAULT_MAX_HANDOFFS_PER_THREAD: int = 4
DEFAULT_MONTHLY_BUDGET_USD: float = 0.0
DEFAULT_MAX_TOKENS_PER_RUN: int = 120_000
DEFAULT_AUTONOMY_MODE: str = AutonomyMode.SUPERVISED
DEFAULT_MAX_REVIEW_CYCLES: int = 3
VALID_AUTONOMY_MODES: Tuple[AutonomyMode, ...] = (
    AutonomyMode.SUPERVISED,
    AutonomyMode.AUTO_ITERATE,
    AutonomyMode.AUTONOMOUS,
)
VALID_UPSTREAM_MODES: Tuple[UpstreamMode, ...] = (
    UpstreamMode.ISSUE,
    UpstreamMode.ISSUE_AND_DRAFT_PR,
)


@dataclass(frozen=True)
class AutonomyConfig:
    """Declarative autonomy mode and merge-loop policy loaded from ``autonomy:`` in ``.tinyteam.yml``.

    Args:
        mode: Operating mode (``supervised``, ``auto_iterate``, or ``autonomous``).
        owner_issues_skip_pre_triage: When True, owner-authored non-backlog issues dispatch directly to ``developer``.
        developer_owns_merge: When True, ``developer`` rebases and squash-merges PRs after ``staff`` LGTM + green CI.
        continue_queue_after_merge: When True, ``developer`` picks up the next queued issue immediately after merging.
        max_review_cycles: Maximum review/revision cycles before escalating to ``state:needs-human-approval``.
    """

    mode: str = DEFAULT_AUTONOMY_MODE
    owner_issues_skip_pre_triage: bool = False
    developer_owns_merge: bool = False
    continue_queue_after_merge: bool = False
    max_review_cycles: int = DEFAULT_MAX_REVIEW_CYCLES


@dataclass(frozen=True)
class PrReviewConfig:
    """Path-aware PR review routing rules loaded from ``pr_review:`` in ``.tinyteam.yml``.

    Args:
        pm_on_user_facing: When True, route ``pm`` on PRs matching ``pm_paths`` or user-facing labels.
        pm_paths: Repo-relative globs whose changes require ``pm`` product review.
        ux_qa_paths: Repo-relative globs whose changes require conditional ``ux_qa`` visual/layout review.
        code_qa_on_pr_paths: Optional high-risk globs that opt into ``code_qa`` review on PRs.
        require_staff_lgtm_before_merge: When True, ``staff`` LGTM on the latest PR commit SHA is required before merge.
    """

    pm_on_user_facing: bool = True
    pm_paths: Tuple[str, ...] = field(default_factory=tuple)
    ux_qa_paths: Tuple[str, ...] = field(default_factory=tuple)
    code_qa_on_pr_paths: Tuple[str, ...] = field(default_factory=tuple)
    require_staff_lgtm_before_merge: bool = True


@dataclass(frozen=True)
class PrRiskAssessment:
    """Result of evaluating PR diff paths and LOC against ``security:`` limits.

    Args:
        requires_human_approval: True when protected paths or production-only file/LOC limits are tripped.
        reasons: Human-readable list of triggered risk checks.
        production_files: Changed file paths counted after excluding ``pr_limit_exclude_globs``.
        excluded_files: Changed file paths excluded from file-count limits (e.g., tests and golden PNGs).
        protected_hits: Changed file paths matching ``security.protected_paths``.
    """

    requires_human_approval: bool
    reasons: Tuple[str, ...]
    production_files: Tuple[str, ...]
    excluded_files: Tuple[str, ...]
    protected_hits: Tuple[str, ...]


@dataclass(frozen=True)
class SecurityConfig:
    """Consolidated security & anti-loop guardrails loaded from the ``security:`` section of ``.tinyteam.yml``.

    Args:
        max_handoffs_per_thread: Max chained agent handoff rounds per issue/PR thread before requiring human input.
        owner_only_comment_triggers: When True, only repository owner and trusted handoffs may trigger agents via comments.
        require_owner_approval_for_tuner_and_external: When True, ``developer`` never auto-runs on ``team_tuner``,
            ``type:harness-feedback``, ``type:team-tuning``, or external-author issues without explicit owner approval.
        max_pr_files: Maximum modified production files before flagging an oversized Draft PR.
        max_pr_net_loc: Maximum net lines changed before flagging an oversized Draft PR.
        protected_paths: Repo-relative file paths or globs that always require explicit human approval.
        pr_limit_exclude_globs: Repo-relative globs excluded from ``max_pr_files`` counting (never bypasses ``protected_paths``).
    """

    max_handoffs_per_thread: int = DEFAULT_MAX_HANDOFFS_PER_THREAD
    owner_only_comment_triggers: bool = True
    require_owner_approval_for_tuner_and_external: bool = True
    max_pr_files: int = DEFAULT_MAX_FILES
    max_pr_net_loc: int = DEFAULT_MAX_NET_LOC
    protected_paths: Tuple[str, ...] = field(default_factory=tuple)
    pr_limit_exclude_globs: Tuple[str, ...] = field(default_factory=tuple)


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
        autonomy: Declarative :class:`AutonomyConfig` mode and merge-loop settings.
        pr_review: Path-aware :class:`PrReviewConfig` reviewer routing settings.
        schedules: Optional per-role 5-field cron overrides from ``schedules:``.
        max_files: Alias mirroring ``security.max_pr_files`` for compatibility.
        max_net_loc: Alias mirroring ``security.max_pr_net_loc`` for compatibility.
        protected_paths: Alias mirroring ``security.protected_paths`` for compatibility.
        models: Mapping of logical model roles (``scanner``, ``planner``, ``triager``, ``staff``, ``coder``, ``team_tuner``).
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
    active_scope_label: str = ScopeLabel.CURRENT
    backlog_scope_label: str = ScopeLabel.BACKLOG
    security: SecurityConfig = field(default_factory=SecurityConfig)
    autonomy: AutonomyConfig = field(default_factory=AutonomyConfig)
    pr_review: PrReviewConfig = field(default_factory=PrReviewConfig)
    schedules: Dict[str, str] = field(default_factory=dict)
    max_files: int = DEFAULT_MAX_FILES
    max_net_loc: int = DEFAULT_MAX_NET_LOC
    protected_paths: Tuple[str, ...] = field(default_factory=tuple)
    models: Dict[str, str] = field(default_factory=dict)
    failover_chain: Tuple[str, ...] = field(default_factory=tuple)
    monthly_budget_usd: float = DEFAULT_MONTHLY_BUDGET_USD
    max_tokens_per_run: int = DEFAULT_MAX_TOKENS_PER_RUN
    upstream_feedback_enabled: bool = False
    upstream_target_repo: str = "ravisvi/tinyteam"
    upstream_mode: str = UpstreamMode.ISSUE


def _parse_scalar(raw_value: str) -> Any:
    """Parse a single YAML scalar token into bool, int, float, list, or str.

    Args:
        raw_value: Raw scalar text after the ``:`` delimiter.
    """
    value = raw_value.strip()
    if value == "[]":
        return []
    if value == "{}":
        return {}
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


def _glob_to_regex(pattern: str) -> re.Pattern[str]:
    """Compile a repo-relative glob supporting ``**``, ``*``, and ``?`` into a regex.

    Args:
        pattern: POSIX-style repo-relative path or glob pattern (e.g., ``**/test/**``).
    """
    normalized = pattern.strip().lstrip("./").replace("\\", "/")
    parts: List[str] = ["^"]
    idx = 0
    while idx < len(normalized):
        if normalized[idx : idx + 3] == "**/":
            parts.append("(?:.*/)?")
            idx += 3
        elif normalized[idx : idx + 3] == "/**":
            parts.append("(?:/.*)?")
            idx += 3
        elif normalized[idx : idx + 2] == "**":
            parts.append(".*")
            idx += 2
        elif normalized[idx] == "*":
            parts.append("[^/]*")
            idx += 1
        elif normalized[idx] == "?":
            parts.append("[^/]")
            idx += 1
        else:
            parts.append(re.escape(normalized[idx]))
            idx += 1
    parts.append("$")
    return re.compile("".join(parts))


def matches_any_glob(path: str, patterns: Sequence[str]) -> bool:
    """Return True if repo-relative ``path`` matches any glob in ``patterns``.

    Args:
        path: Repo-relative POSIX file path.
        patterns: Sequence of exact paths or glob patterns.
    """
    normalized = path.strip().lstrip("./").replace("\\", "/")
    return any(_glob_to_regex(pat).match(normalized) is not None for pat in patterns if pat.strip())


def filter_production_files(
    changed_files: Sequence[str],
    exclude_globs: Sequence[str],
) -> Tuple[List[str], List[str]]:
    """Split ``changed_files`` into ``(production_files, excluded_files)`` using ``exclude_globs``.

    Args:
        changed_files: All repo-relative paths modified in a pull request.
        exclude_globs: Globs excluded from file-count limits (e.g., tests and snapshots).
    """
    production: List[str] = []
    excluded: List[str] = []
    for path in changed_files:
        if exclude_globs and matches_any_glob(path, exclude_globs):
            excluded.append(path)
        else:
            production.append(path)
    return production, excluded


def evaluate_pr_risk(
    changed_files: Sequence[str],
    net_loc: int,
    security: SecurityConfig,
    production_net_loc: Optional[int] = None,
) -> PrRiskAssessment:
    """Evaluate PR changed files and LOC against ``security:`` thresholds and protected paths.

    Args:
        changed_files: All repo-relative paths modified in the PR.
        net_loc: Total net lines changed across the PR.
        security: Loaded :class:`SecurityConfig` guardrails.
        production_net_loc: Optional net LOC across production files only (defaults to ``net_loc``).
    """
    production, excluded = filter_production_files(changed_files, security.pr_limit_exclude_globs)
    protected_hits = [p for p in changed_files if matches_any_glob(p, security.protected_paths)]
    counted_loc = net_loc if production_net_loc is None else production_net_loc
    reasons: List[str] = []
    if protected_hits:
        reasons.append(f"Touches protected path(s): {', '.join(protected_hits)}")
    if len(production) > security.max_pr_files:
        reasons.append(f"Production files ({len(production)}) exceed max_pr_files ({security.max_pr_files})")
    if counted_loc > security.max_pr_net_loc:
        reasons.append(f"Production net LOC ({counted_loc}) exceeds max_pr_net_loc ({security.max_pr_net_loc})")
    return PrRiskAssessment(
        requires_human_approval=bool(reasons),
        reasons=tuple(reasons),
        production_files=tuple(production),
        excluded_files=tuple(excluded),
        protected_hits=tuple(protected_hits),
    )


def _parse_autonomy(raw_autonomy: Dict[str, Any]) -> AutonomyConfig:
    """Build :class:`AutonomyConfig` with safe mode-appropriate defaults.

    Args:
        raw_autonomy: Parsed ``autonomy:`` mapping from `.tinyteam.yml`.
    """
    mode = str(raw_autonomy.get("mode", DEFAULT_AUTONOMY_MODE)).strip()
    is_autonomous = mode == AutonomyMode.AUTONOMOUS
    return AutonomyConfig(
        mode=mode,
        owner_issues_skip_pre_triage=bool(raw_autonomy.get("owner_issues_skip_pre_triage", is_autonomous)),
        developer_owns_merge=bool(raw_autonomy.get("developer_owns_merge", is_autonomous)),
        continue_queue_after_merge=bool(raw_autonomy.get("continue_queue_after_merge", is_autonomous)),
        max_review_cycles=int(raw_autonomy.get("max_review_cycles", DEFAULT_MAX_REVIEW_CYCLES)),
    )


def _parse_pr_review(raw_pr_review: Dict[str, Any]) -> PrReviewConfig:
    """Build :class:`PrReviewConfig` from the ``pr_review:`` mapping.

    Args:
        raw_pr_review: Parsed ``pr_review:`` mapping from `.tinyteam.yml`.
    """
    return PrReviewConfig(
        pm_on_user_facing=bool(raw_pr_review.get("pm_on_user_facing", True)),
        pm_paths=tuple(str(item) for item in raw_pr_review.get("pm_paths", [])),
        ux_qa_paths=tuple(str(item) for item in raw_pr_review.get("ux_qa_paths", [])),
        code_qa_on_pr_paths=tuple(str(item) for item in raw_pr_review.get("code_qa_on_pr_paths", [])),
        require_staff_lgtm_before_merge=bool(raw_pr_review.get("require_staff_lgtm_before_merge", True)),
    )


def _parse_schedules(raw_schedules: Dict[str, Any]) -> Dict[str, str]:
    """Normalize optional per-role 5-field cron overrides from ``schedules:``.

    Args:
        raw_schedules: Parsed ``schedules:`` mapping from `.tinyteam.yml`.
    """
    return {
        str(role).strip(): str(expr).strip()
        for role, expr in raw_schedules.items()
        if str(expr).strip()
    }


def _validate_cron_expression(role: str, expr: str) -> None:
    """Ensure ``expr`` is a standard 5-field crontab expression without ``?``.

    Args:
        role: Agent role name owning the schedule entry.
        expr: Cron string from ``schedules:<role>``.
    """
    fields = expr.split()
    if len(fields) != 5 or "?" in expr:
        raise ValueError(f"schedules.{role} must be a valid 5-field cron expression (got '{expr}')")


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
    exclude_globs = tuple(str(item) for item in security_raw.get("pr_limit_exclude_globs", []))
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
        pr_limit_exclude_globs=exclude_globs,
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
        active_scope_label=str(scopes.get("active_label", ScopeLabel.CURRENT)).strip(),
        backlog_scope_label=str(scopes.get("backlog_label", ScopeLabel.BACKLOG)).strip(),
        security=security,
        autonomy=_parse_autonomy(raw.get("autonomy", {})),
        pr_review=_parse_pr_review(raw.get("pr_review", {})),
        schedules=_parse_schedules(raw.get("schedules", {})),
        max_files=max_files,
        max_net_loc=max_net_loc,
        protected_paths=protected,
        models=role_models,
        failover_chain=failover,
        monthly_budget_usd=float(budgets.get("monthly_budget_usd", DEFAULT_MONTHLY_BUDGET_USD)),
        max_tokens_per_run=int(budgets.get("max_tokens_per_run", DEFAULT_MAX_TOKENS_PER_RUN)),
        upstream_feedback_enabled=bool(upstream.get("enabled", False)),
        upstream_target_repo=str(upstream.get("target_repo", "ravisvi/tinyteam")).strip(),
        upstream_mode=str(upstream.get("mode", UpstreamMode.ISSUE)).strip(),
    )
    validate_config(config)
    return config


def validate_config(config: TinyTeamConfig) -> None:
    """Validate required fields, autonomy modes, schedules, and numeric bounds on :class:`TinyTeamConfig`.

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
    if config.autonomy.mode not in VALID_AUTONOMY_MODES:
        raise ValueError(f"autonomy.mode must be one of {', '.join(VALID_AUTONOMY_MODES)}")
    if config.autonomy.mode == AutonomyMode.SUPERVISED and config.autonomy.developer_owns_merge:
        raise ValueError("autonomy.developer_owns_merge cannot be true in supervised mode")
    if config.autonomy.max_review_cycles < 1:
        raise ValueError("autonomy.max_review_cycles must be >= 1")
    for role, expr in config.schedules.items():
        _validate_cron_expression(role, expr)
    if config.monthly_budget_usd < 0.0:
        raise ValueError("token_budgets.monthly_budget_usd must be >= 0.0")
    if config.upstream_mode not in VALID_UPSTREAM_MODES:
        raise ValueError(f"upstream_feedback.mode must be one of {', '.join(VALID_UPSTREAM_MODES)}")


def main(argv: Optional[List[str]] = None) -> int:
    """CLI entrypoint to validate `.tinyteam.yml` files.

    Args:
        argv: Optional command-line arguments (defaults to ``sys.argv[1:]``).
    """
    parser = argparse.ArgumentParser(description="Validate a .tinyteam.yml configuration file.")
    parser.add_argument("--check", required=True, help="Path to .tinyteam.yml to validate.")
    args = parser.parse_args(argv)
    config = load_config(Path(args.check))
    print(
        f"OK: {config.project_name} ({config.adapter}, mode={config.autonomy.mode}, "
        f"budget=${config.monthly_budget_usd:.2f}/mo)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
