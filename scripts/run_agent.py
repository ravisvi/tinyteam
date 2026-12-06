#!/usr/bin/env python3
"""Headless TinyTeam cloud runner with budget guards, diff short-circuits, failover, and security gates."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
import urllib.error
import urllib.request

from tinyteam_config import TinyTeamConfig, load_config
from tinyteam_roles import (
    AgentRole,
    DISCOVERY_ROLES,
    IssueStateLabel,
    ModelSlot,
    SENSITIVE_ISSUE_LABELS,
    ScopeLabel,
    SizeLabel,
    TypeLabel,
)
from update_metrics_dashboard import load_usage_records


SENSITIVE_TUNER_LABELS: Tuple[str, ...] = SENSITIVE_ISSUE_LABELS
DISCOVERY_AGENTS: Tuple[AgentRole, ...] = DISCOVERY_ROLES

# Approximate USD per 1M tokens (input, output) for soft budget accounting.
MODEL_RATES_PER_MILLION: Dict[str, Tuple[float, float]] = {
    "gemini-4-neon": (2.00, 12.0),
    "gemini-4-carbon": (1.50, 10.0),
    "gemini-4-argon": (1.25, 10.0),
    "gemini-4-hydrogen": (0.50, 3.00),
    "gemini-3.8-flash": (0.15, 0.60),
    "gemini-2.5-pro": (1.25, 10.0),
    "gemini-2.5-flash": (0.15, 0.60),
    "claude-sonnet": (3.00, 15.0),
    "claude-opus": (15.00, 75.0),
}


@dataclass(frozen=True)
class RunDecision:
    """Pre-flight decision determining whether an agent invocation should proceed.

    Args:
        allowed: True when the agent is permitted to invoke an LLM.
        reason: Human-readable explanation for proceeding or short-circuiting.
    """

    allowed: bool
    reason: str


@dataclass(frozen=True)
class ModelInvocationResult:
    """Result and token telemetry returned from a model call.

    Args:
        model: Model identifier that fulfilled the request.
        text: Generated response text.
        input_tokens: Prompt tokens consumed.
        output_tokens: Completion tokens generated.
        estimated_usd: Estimated USD cost of this call.
    """

    model: str
    text: str
    input_tokens: int
    output_tokens: int
    estimated_usd: float


def estimate_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    """Estimate USD cost for a single LLM invocation using conservative table rates.

    Args:
        model: Model identifier string.
        input_tokens: Prompt token count.
        output_tokens: Output token count.
    """
    lowered = model.lower()
    in_rate, out_rate = (1.25, 10.0)
    for prefix, rates in MODEL_RATES_PER_MILLION.items():
        if prefix in lowered:
            in_rate, out_rate = rates
            break
    return round((input_tokens / 1_000_000.0) * in_rate + (output_tokens / 1_000_000.0) * out_rate, 6)


def can_developer_run_on_issue(
    issue_labels: Sequence[str],
    issue_author: str,
    approving_actor: str,
    repository_owner: str,
) -> RunDecision:
    """Enforce prompt-injection safety before ``developer`` can act on any issue.

    Args:
        issue_labels: GitHub labels currently applied to the target issue.
        issue_author: GitHub login of the user who created the issue.
        approving_actor: GitHub login of the actor who added ``state:approved``.
        repository_owner: GitHub login of the repository owner/maintainer.
    """
    if IssueStateLabel.APPROVED not in issue_labels:
        return RunDecision(False, f"Issue is missing required '{IssueStateLabel.APPROVED}' label.")
    if ScopeLabel.BACKLOG in issue_labels:
        return RunDecision(False, "Backlog issues cannot trigger developer until moved to active scope.")

    owner_lc = repository_owner.lower()
    actor_lc = approving_actor.lower()
    author_lc = issue_author.lower()
    is_tuner_issue = any(label in SENSITIVE_TUNER_LABELS for label in issue_labels)
    if is_tuner_issue and actor_lc != owner_lc:
        return RunDecision(
            False,
            "Prompt-injection guard: team_tuner/harness-feedback issues require explicit repository owner approval.",
        )
    if author_lc != owner_lc and actor_lc != owner_lc:
        return RunDecision(
            False,
            "Prompt-injection guard: external-author issues require explicit repository owner approval.",
        )
    return RunDecision(True, "Approved and passed prompt-injection security checks.")


def check_monthly_budget(
    agent: str,
    config: TinyTeamConfig,
    usage_records: Sequence[Dict[str, Any]],
    current_month_prefix: Optional[str] = None,
) -> RunDecision:
    """Verify whether ``agent`` is within the configured monthly soft budget cap.

    Args:
        agent: Agent identifier being launched.
        config: Loaded :class:`TinyTeamConfig`.
        usage_records: Existing records from ``usage.jsonl``.
        current_month_prefix: Optional ``YYYY-MM`` string (defaults to current UTC month).
    """
    month = current_month_prefix or datetime.now(timezone.utc).strftime("%Y-%m")
    spent = sum(
        float(rec.get("estimated_usd", 0.0))
        for rec in usage_records
        if str(rec.get("timestamp", "")).startswith(month)
    )
    if config.monthly_budget_usd <= 0.0:
        return RunDecision(
            False,
            "Monthly budget cap is $0.00 (opt-in safety default). Raise token_budgets.monthly_budget_usd in .tinyteam.yml to enable cloud LLM calls.",
        )
    if agent in DISCOVERY_AGENTS and spent >= config.monthly_budget_usd:
        return RunDecision(
            False,
            f"Monthly soft cap reached (${spent:.2f} / ${config.monthly_budget_usd:.2f}); pausing discovery agent '{agent}'.",
        )
    return RunDecision(True, f"Within budget (${spent:.2f} / ${config.monthly_budget_usd:.2f}).")


def has_relevant_changes(changed_files: Sequence[str], prefixes: Sequence[str]) -> bool:
    """Return True if any path in ``changed_files`` matches one of ``prefixes``.

    Args:
        changed_files: Repo-relative file paths changed since last audited SHA.
        prefixes: Path prefixes owned by the agent (empty list means any file qualifies).
    """
    if not changed_files:
        return False
    if not prefixes:
        return True
    return any(any(path.startswith(prefix) for prefix in prefixes) for path in changed_files)


def should_use_two_stage_planning(issue_labels: Sequence[str]) -> bool:
    """Return True when ``developer`` should run Stage 1 planning before coding.

    Args:
        issue_labels: GitHub labels attached to the approved issue.
    """
    planning_labels = (SizeLabel.MEDIUM, SizeLabel.LARGE, TypeLabel.FEATURE_REQUEST)
    return any(lbl in planning_labels for lbl in issue_labels)


def resolve_model_pool(agent: str, config: TinyTeamConfig, stage: str = "primary") -> List[str]:
    """Resolve the ordered primary + failover model list for ``agent`` and ``stage``.

    Args:
        agent: Agent identifier (``code_qa``, ``ux_qa``, ``pm``, ``triager``, ``staff``, ``developer``, ``team_tuner``).
        config: Loaded :class:`TinyTeamConfig`.
        stage: ``primary`` or ``plan`` (for ``developer`` Stage 1 planning).
    """
    role_map: Dict[AgentRole, ModelSlot] = {
        AgentRole.CODE_QA: ModelSlot.SCANNER,
        AgentRole.UX_QA: ModelSlot.SCANNER,
        AgentRole.PM: ModelSlot.PLANNER,
        AgentRole.TRIAGER: ModelSlot.TRIAGER,
        AgentRole.STAFF: ModelSlot.STAFF,
        AgentRole.TEAM_TUNER: ModelSlot.TEAM_TUNER,
        AgentRole.DEVELOPER: ModelSlot.PLANNER if stage == "plan" else ModelSlot.CODER,
    }
    role_key = role_map.get(agent, ModelSlot.CODER)
    primary = config.models.get(role_key) or config.models.get(ModelSlot.TRIAGER) or "gemini-2.5-pro"
    ordered: List[str] = [primary]
    for fallback in config.failover_chain:
        if fallback not in ordered:
            ordered.append(fallback)
    return ordered


def invoke_with_failover(
    models: Sequence[str],
    prompt: str,
    caller: Callable[[str, str], Tuple[str, int, int]],
) -> ModelInvocationResult:
    """Try each model in ``models`` in order, rotating immediately on quota/429 errors.

    Args:
        models: Ordered sequence of model identifiers.
        prompt: Fully assembled prompt payload.
        caller: Transport callable accepting ``(model, prompt)`` and returning ``(text, in_tok, out_tok)``.
    """
    last_error: Optional[Exception] = None
    for model in models:
        try:
            text, in_tok, out_tok = caller(model, prompt)
            return ModelInvocationResult(
                model=model,
                text=text,
                input_tokens=in_tok,
                output_tokens=out_tok,
                estimated_usd=estimate_cost_usd(model, in_tok, out_tok),
            )
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            msg = str(exc).lower()
            if any(tok in msg for tok in ("429", "404", "503", "resource_exhausted", "quota", "not found")):
                continue
            raise
    raise RuntimeError(f"All models in failover pool exhausted: {last_error}")


def call_gemini_rest(model: str, prompt: str, api_key: Optional[str] = None) -> Tuple[str, int, int]:
    """Call Google's Gemini REST API using Python stdlib ``urllib`` (zero external deps).

    Args:
        model: Gemini API model identifier (e.g., ``gemini-2.5-pro``).
        prompt: Prompt text to send.
        api_key: Optional API key (defaults to ``GEMINI_API_KEY`` environment variable).
    """
    token = api_key or os.environ.get("GEMINI_API_KEY", "").strip()
    if not token:
        raise RuntimeError("GEMINI_API_KEY environment variable is not set.")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    payload = json.dumps({"contents": [{"parts": [{"text": prompt}]}]}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json", "x-goog-api-key": token},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        raise RuntimeError(f"HTTP {err.code} from Gemini API for {model}: {err.reason}") from err
    text = body["candidates"][0]["content"]["parts"][0]["text"]
    usage = body.get("usageMetadata", {})
    return text, int(usage.get("promptTokenCount", 0)), int(usage.get("candidatesTokenCount", 0))


def append_usage_record(
    usage_jsonl_path: Path,
    agent: str,
    result: ModelInvocationResult,
    outcome: str,
    ref: str = "",
) -> None:
    """Append one token telemetry entry to ``usage.jsonl``.

    Args:
        usage_jsonl_path: Target ``usage.jsonl`` file path.
        agent: Agent identifier.
        result: :class:`ModelInvocationResult` containing model and token counts.
        outcome: Short outcome label (e.g., ``filed``, ``approved``, ``pr_opened``).
        ref: Optional issue or PR reference string.
    """
    usage_jsonl_path.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "agent": agent,
        "model": result.model,
        "input_tokens": result.input_tokens,
        "output_tokens": result.output_tokens,
        "estimated_usd": result.estimated_usd,
        "outcome": outcome,
        "ref": ref,
    }
    with usage_jsonl_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record) + "\n")


def format_telemetry_footer(agent: str, result: ModelInvocationResult) -> str:
    """Format a compact collapsible Markdown telemetry footer for issues and PRs.

    Args:
        agent: Agent identifier.
        result: Completed :class:`ModelInvocationResult`.
    """
    return (
        "\n<!-- tinyteam-telemetry -->\n"
        f"<details><summary>TinyTeam Telemetry ({agent} · {result.model} · "
        f"{result.input_tokens:,} in / {result.output_tokens:,} out · ~${result.estimated_usd:.4f})</summary>\n\n"
        f"- Agent: `{agent}`\n- Model: `{result.model}`\n"
        f"- Tokens: `{result.input_tokens:,}` input / `{result.output_tokens:,}` output\n"
        f"- Estimated Cost: `${result.estimated_usd:.4f}`\n</details>\n"
    )


def _git_changed_files(base_sha: str) -> List[str]:
    """List files changed between ``base_sha`` and ``HEAD``.

    Args:
        base_sha: Previous audited commit SHA (empty string skips git diff).
    """
    if not base_sha:
        return []
    proc = subprocess.run(
        ["git", "diff", "--name-only", f"{base_sha}..HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


def main(argv: Optional[List[str]] = None) -> int:
    """CLI entrypoint for pre-flight checks (`--preflight`) used by GitHub Actions workflows.

    Args:
        argv: Optional command-line arguments (defaults to ``sys.argv[1:]``).
    """
    parser = argparse.ArgumentParser(description="TinyTeam agent pre-flight and runner CLI.")
    parser.add_argument("--config", default=".tinyteam.yml", help="Path to .tinyteam.yml.")
    parser.add_argument("--agent", required=True, help="Agent name.")
    parser.add_argument("--usage-jsonl", default=".tinyteam-metrics/usage.jsonl")
    parser.add_argument("--last-sha", default="", help="Optional previous audited SHA for 0-token diff skip.")
    parser.add_argument("--preflight", action="store_true", help="Run budget/diff/security checks and print JSON.")
    parser.add_argument("--issue-labels", default="", help="Comma-separated issue labels (for developer guard).")
    parser.add_argument("--issue-author", default="")
    parser.add_argument("--approving-actor", default="")
    parser.add_argument("--repo-owner", default="")
    args = parser.parse_args(argv)

    config = load_config(Path(args.config))
    usage = load_usage_records(Path(args.usage_jsonl))
    budget = check_monthly_budget(args.agent, config, usage)
    decision = budget
    if decision.allowed and args.agent == AgentRole.DEVELOPER:
        labels = [lbl.strip() for lbl in args.issue_labels.split(",") if lbl.strip()]
        decision = can_developer_run_on_issue(labels, args.issue_author, args.approving_actor, args.repo_owner)
    if decision.allowed and args.last_sha and args.agent in (AgentRole.CODE_QA, AgentRole.UX_QA):
        changed = _git_changed_files(args.last_sha)
        if not changed:
            decision = RunDecision(False, f"0-token skip: no files changed since {args.last_sha[:8]}.")
    print(json.dumps({"allowed": decision.allowed, "reason": decision.reason, "models": resolve_model_pool(args.agent, config)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
