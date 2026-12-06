#!/usr/bin/env python3
"""Deterministic per-commit PR state machine, conditional Stage 1 routing, and owner PR reactivity."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from route_comment_event import (
    DispatchTarget,
    StructuredVerdict,
    count_trailing_agent_handoffs,
    detect_sender_agent,
    extract_mentioned_agents,
    parse_verdict_marker,
)
from tinyteam_config import (
    PrReviewConfig,
    TinyTeamConfig,
    evaluate_pr_risk,
    matches_any_glob,
)
from tinyteam_roles import (
    AgentRole,
    IssueStateLabel,
    MergeableState,
    PullRequestReviewState,
    ReviewVerdict,
    SENSITIVE_ISSUE_LABELS,
    TriggerSource,
    TypeLabel,
)
from work_eligibility import are_pr_checks_green, parse_iso_utc


USER_FACING_TYPE_LABELS: Tuple[TypeLabel, ...] = (TypeLabel.FEATURE_REQUEST, TypeLabel.UX)
PASSING_REVIEW_VERDICTS: Tuple[ReviewVerdict, ...] = (ReviewVerdict.APPROVE, ReviewVerdict.LGTM)
CARRY_FORWARD_STAFF_VERDICTS: Tuple[ReviewVerdict, ...] = (
    ReviewVerdict.LGTM,
    ReviewVerdict.NEEDS_HUMAN_APPROVAL,
)
NON_CODE_RE_REVIEW_GLOBS: Tuple[str, ...] = (
    ".gitignore",
    ".gitattributes",
    ".editorconfig",
    "LICENSE",
    "LICENSE.*",
    "README.md",
    "CHANGELOG.md",
    "docs/**",
    "**/*.png",
    "**/*.jpg",
    "**/*.jpeg",
    "**/*.svg",
    "**/*.gif",
)
DEFAULT_TRUSTED_BOT_ACTORS: Tuple[str, ...] = ("github-actions[bot]", "tinyteam-bot")
MAX_CHAINED_STEPS_PER_TRIGGER: int = 3
HANDOFF_ROUNDS_PER_REVIEW_CYCLE: int = 2


def select_stage1_pr_reviewers(
    changed_files: Sequence[str],
    pr_labels: Sequence[str],
    pr_review: PrReviewConfig,
) -> List[AgentRole]:
    """Select conditional Stage 1 PR reviewers based on changed paths and ``pr_review:`` rules.

    Skips ``pm`` on non-user-facing PRs, skips ``ux_qa`` on non-UI PRs, keeps ``code_qa``
    off routine PRs unless opted in via ``code_qa_on_pr_paths``, and never returns ``triager``.

    Args:
        changed_files: Repo-relative file paths modified in the pull request.
        pr_labels: GitHub labels currently applied to the pull request.
        pr_review: Loaded :class:`PrReviewConfig` policy.
    """
    reviewers: List[AgentRole] = []
    if pr_review.pm_on_user_facing:
        pm_path_match = bool(pr_review.pm_paths) and any(
            matches_any_glob(path, pr_review.pm_paths) for path in changed_files
        )
        pm_label_match = not pr_review.pm_paths and any(lbl in USER_FACING_TYPE_LABELS for lbl in pr_labels)
        if pm_path_match or pm_label_match:
            reviewers.append(AgentRole.PM)
    if pr_review.ux_qa_paths and any(matches_any_glob(path, pr_review.ux_qa_paths) for path in changed_files):
        reviewers.append(AgentRole.UX_QA)
    if pr_review.code_qa_on_pr_paths and any(
        matches_any_glob(path, pr_review.code_qa_on_pr_paths) for path in changed_files
    ):
        reviewers.append(AgentRole.CODE_QA)
    return reviewers


def extract_pr_changed_files(pr: Dict[str, Any]) -> Tuple[List[str], int]:
    """Extract repo-relative file paths and net LOC from a GitHub PR JSON object.

    Args:
        pr: GitHub PR dictionary containing optional ``files`` list.
    """
    paths: List[str] = []
    net_loc = 0
    for entry in pr.get("files", []):
        if isinstance(entry, dict):
            path = str(entry.get("path", "")).strip()
            if path:
                paths.append(path)
            net_loc += int(entry.get("additions", 0)) + int(entry.get("deletions", 0))
        elif str(entry).strip():
            paths.append(str(entry).strip())
    return paths, net_loc


def extract_pr_production_loc(pr: Dict[str, Any], exclude_globs: Sequence[str]) -> int:
    """Sum net additions and deletions across PR files not matching ``exclude_globs``.

    Args:
        pr: GitHub PR dictionary containing optional ``files`` list.
        exclude_globs: Globs excluded from production-only PR size checks (e.g., tests and snapshots).
    """
    prod_loc = 0
    for entry in pr.get("files", []):
        if not isinstance(entry, dict):
            continue
        path = str(entry.get("path", "")).strip()
        if path and exclude_globs and matches_any_glob(path, exclude_globs):
            continue
        prod_loc += int(entry.get("additions", 0)) + int(entry.get("deletions", 0))
    return prod_loc


def is_trusted_agent_actor(
    author: str,
    repo_owner: str,
    trusted_bot_actors: Sequence[str] = DEFAULT_TRUSTED_BOT_ACTORS,
) -> bool:
    """Return True if ``author`` is ``repo_owner`` or an authorized TinyTeam bot actor.

    Args:
        author: GitHub login that authored the thread or signed comment.
        repo_owner: Repository owner GitHub login.
        trusted_bot_actors: Authorized bot logins.
    """
    author_lc = author.strip().lower()
    if not author_lc:
        return False
    allowed = {repo_owner.strip().lower(), *(b.lower() for b in trusted_bot_actors)}
    return author_lc in allowed


def collect_verdicts_for_sha(
    comments: Sequence[Dict[str, Any]],
    head_sha: str,
    repo_owner: str,
    trusted_bot_actors: Sequence[str] = DEFAULT_TRUSTED_BOT_ACTORS,
) -> Dict[AgentRole, Tuple[int, ReviewVerdict]]:
    """Map each trusted reviewer :class:`AgentRole` to its latest ``(comment_index, ReviewVerdict)`` for ``head_sha``.

    Rejects spoofed verdict markers posted by untrusted external authors or mismatched agent signatures.

    Args:
        comments: Chronological PR comment dicts.
        head_sha: Current PR head commit SHA (``headRefOid``).
        repo_owner: Repository owner GitHub login.
        trusted_bot_actors: Authorized bot logins permitted to emit agent verdicts.
    """
    if not head_sha:
        return {}
    verdicts: Dict[AgentRole, Tuple[int, ReviewVerdict]] = {}
    for idx, comment in enumerate(comments):
        author = str(comment.get("author", {}).get("login", ""))
        body = str(comment.get("body", ""))
        if not is_trusted_agent_actor(author, repo_owner, trusted_bot_actors):
            continue
        parsed = parse_verdict_marker(body)
        if parsed and parsed.sha == head_sha and detect_sender_agent(body) == parsed.agent:
            verdicts[parsed.agent] = (idx, parsed.verdict)
    return verdicts


def is_non_code_only_change(changed_files: Sequence[str], protected_paths: Sequence[str] = ()) -> bool:
    """Return True when every file in ``changed_files`` is passive non-code and not protected.

    Args:
        changed_files: Repo-relative file paths changed between two PR commits.
        protected_paths: Glob patterns that must always force a fresh ``staff`` re-review.
    """
    for path in changed_files:
        if protected_paths and matches_any_glob(path, protected_paths):
            return False
        if not matches_any_glob(path, NON_CODE_RE_REVIEW_GLOBS):
            return False
    return True


def find_latest_prior_verdict(
    comments: Sequence[Dict[str, Any]],
    role: AgentRole,
    head_sha: str,
    repo_owner: str,
    trusted_bot_actors: Sequence[str] = DEFAULT_TRUSTED_BOT_ACTORS,
) -> Optional[Tuple[int, StructuredVerdict]]:
    """Find the newest trusted ``role`` verdict comment targeting an earlier SHA than ``head_sha``.

    Args:
        comments: Chronological PR comment dicts.
        role: Reviewer :class:`AgentRole` to inspect (e.g., ``AgentRole.STAFF``).
        head_sha: Current PR head commit SHA (excluded so prior commits are matched).
        repo_owner: Repository owner GitHub login.
        trusted_bot_actors: Authorized bot logins permitted to emit agent verdicts.
    """
    for idx in range(len(comments) - 1, -1, -1):
        author = str(comments[idx].get("author", {}).get("login", ""))
        body = str(comments[idx].get("body", ""))
        if not is_trusted_agent_actor(author, repo_owner, trusted_bot_actors):
            continue
        parsed = parse_verdict_marker(body)
        if parsed and parsed.agent == role and detect_sender_agent(body) == role and parsed.sha != head_sha:
            return idx, parsed
    return None


def resolve_effective_staff_verdict(
    comments: Sequence[Dict[str, Any]],
    head_sha: str,
    repo_owner: str,
    config: TinyTeamConfig,
    changed_files_between: Optional[Callable[[str, str], Optional[Sequence[str]]]] = None,
) -> Optional[Tuple[int, ReviewVerdict]]:
    """Carry forward a prior ``staff`` verdict when the incremental push touched only non-code files.

    Args:
        comments: Chronological PR comment dicts.
        head_sha: Current PR head commit SHA (``headRefOid``).
        repo_owner: Repository owner GitHub login.
        config: Loaded :class:`TinyTeamConfig`.
        changed_files_between: Callback returning changed paths between ``(base_sha, head_sha)``, or ``None``.
    """
    if changed_files_between is None:
        return None
    prior = find_latest_prior_verdict(comments, AgentRole.STAFF, head_sha, repo_owner)
    if prior is None or prior[1].verdict not in CARRY_FORWARD_STAFF_VERDICTS:
        return None
    delta = changed_files_between(prior[1].sha, head_sha)
    if delta is None:
        return None
    if is_non_code_only_change(delta, config.security.protected_paths):
        return prior[0], prior[1].verdict
    return None


def _latest_developer_comment(comments: Sequence[Dict[str, Any]]) -> Tuple[int, Optional[datetime]]:
    """Return ``(index, created_at)`` of the newest signed ``developer`` comment, or ``(-1, None)``.

    Args:
        comments: Chronological PR comment dicts.
    """
    for idx in range(len(comments) - 1, -1, -1):
        if detect_sender_agent(str(comments[idx].get("body", ""))) == AgentRole.DEVELOPER:
            return idx, parse_iso_utc(str(comments[idx].get("createdAt", "")))
    return -1, None


def _owner_review_signal(
    pr: Dict[str, Any],
    repo_owner: str,
    last_dev_time: Optional[datetime],
    processed_ids: Set[str],
) -> Optional[Tuple[str, DispatchTarget]]:
    """Return an unhandled owner PR review signal (approval or review comment), if any.

    Args:
        pr: GitHub PR JSON dictionary.
        repo_owner: Repository owner GitHub login.
        last_dev_time: Timestamp of the latest ``developer`` comment, if present.
        processed_ids: Already-handled event keys.
    """
    owner_lc = repo_owner.lower()
    owner_reviews = [r for r in pr.get("reviews", []) if str(r.get("author", {}).get("login", "")).lower() == owner_lc]
    if not owner_reviews:
        return None
    latest = owner_reviews[-1]
    state = str(latest.get("state", "")).upper()
    head_sha = str(pr.get("headRefOid", "")).strip()
    number = int(pr["number"])
    title = str(pr.get("title", ""))
    review_id = str(latest.get("id") or latest.get("submittedAt") or head_sha or number)
    submitted_at = parse_iso_utc(str(latest.get("submittedAt", "")))
    if state == PullRequestReviewState.APPROVED:
        key = f"owner-approve:{number}:{review_id}"
        if key in processed_ids:
            return None
        conflict_note = (
            " Rebase onto origin/main to resolve merge conflicts first."
            if str(pr.get("mergeable", "")).upper() == MergeableState.CONFLICTING
            else ""
        )
        return (
            key,
            DispatchTarget(
                agent=AgentRole.DEVELOPER,
                issue_number=number,
                is_pull_request=True,
                trigger=TriggerSource.OWNER_PR_APPROVED,
                actor=repo_owner,
                instruction=f"Owner approved PR #{number}.{conflict_note} Verify green CI and squash-merge (`gh pr merge --squash --delete-branch`).",
                issue_title=title,
                head_sha=head_sha,
            ),
        )
    body = str(latest.get("body", "")).strip()
    if state in (PullRequestReviewState.CHANGES_REQUESTED, PullRequestReviewState.COMMENTED) and body:
        key = f"owner-review:{number}:{review_id}"
        if key in processed_ids or (last_dev_time and submitted_at and last_dev_time >= submitted_at):
            return None
        return (
            key,
            DispatchTarget(
                agent=AgentRole.DEVELOPER,
                issue_number=number,
                is_pull_request=True,
                trigger=TriggerSource.OWNER_PR_COMMENT,
                actor=repo_owner,
                instruction=f"Respond concisely to owner review on PR #{number} and push fixes if needed: {body}",
                issue_title=title,
                head_sha=head_sha,
            ),
        )
    return None


def _owner_comment_signal(
    pr: Dict[str, Any],
    repo_owner: str,
    last_dev_idx: int,
    processed_ids: Set[str],
) -> Optional[Tuple[str, DispatchTarget]]:
    """Return an unaddressed non-agent owner comment on ``pr`` newer than ``last_dev_idx``.

    Args:
        pr: GitHub PR JSON dictionary.
        repo_owner: Repository owner GitHub login.
        last_dev_idx: Index of the newest ``developer`` comment in ``pr['comments']``.
        processed_ids: Already-handled event keys.
    """
    owner_lc = repo_owner.lower()
    comments = pr.get("comments", [])
    number = int(pr["number"])
    title = str(pr.get("title", ""))
    head_sha = str(pr.get("headRefOid", "")).strip()
    for idx in range(len(comments) - 1, last_dev_idx, -1):
        comment = comments[idx]
        author = str(comment.get("author", {}).get("login", ""))
        body = str(comment.get("body", "")).strip()
        if author.lower() != owner_lc or not body or detect_sender_agent(body) is not None:
            continue
        mentioned = extract_mentioned_agents(body)
        if mentioned and AgentRole.DEVELOPER not in mentioned:
            continue
        comment_id = str(comment.get("id") or comment.get("url") or idx)
        key = f"owner-comment:{number}:{comment_id}"
        if key in processed_ids:
            continue
        return (
            key,
            DispatchTarget(
                agent=AgentRole.DEVELOPER,
                issue_number=number,
                is_pull_request=True,
                trigger=TriggerSource.OWNER_PR_COMMENT,
                actor=author,
                instruction=f"Owner commented on PR #{number} (reply concisely or address requested changes): {body}",
                issue_title=title,
                head_sha=head_sha,
            ),
        )
    return None


def detect_owner_pr_signals(
    pr: Dict[str, Any],
    repo_owner: str,
    processed_ids: Optional[Set[str]] = None,
) -> List[Tuple[str, DispatchTarget]]:
    """Detect unhandled GitHub owner PR approvals or unaddressed owner questions/review comments.

    Args:
        pr: GitHub PR JSON dictionary with ``reviews`` and ``comments``.
        repo_owner: Repository owner GitHub login.
        processed_ids: Optional set of already-processed event keys to avoid deadlocking the PR loop.
    """
    seen = processed_ids or set()
    last_dev_idx, last_dev_time = _latest_developer_comment(pr.get("comments", []))
    signals: List[Tuple[str, DispatchTarget]] = []
    review_sig = _owner_review_signal(pr, repo_owner, last_dev_time, seen)
    if review_sig:
        signals.append(review_sig)
    comment_sig = _owner_comment_signal(pr, repo_owner, last_dev_idx, seen)
    if comment_sig:
        signals.append(comment_sig)
    return signals


def _pr_has_human_gate(
    labels: Sequence[str],
    changed_files: Sequence[str],
    net_loc: int,
    config: TinyTeamConfig,
    production_net_loc: Optional[int] = None,
) -> bool:
    """Return True if ``pr`` requires explicit human approval before merge.

    Args:
        labels: GitHub label names applied to the PR.
        changed_files: Repo-relative modified file paths.
        net_loc: Total net lines changed.
        config: Loaded :class:`TinyTeamConfig`.
        production_net_loc: Optional production-only net LOC (excluding ``pr_limit_exclude_globs``).
    """
    risk = evaluate_pr_risk(changed_files, net_loc, config.security, production_net_loc=production_net_loc)
    return (
        IssueStateLabel.NEEDS_HUMAN_APPROVAL in labels
        or any(lbl in SENSITIVE_ISSUE_LABELS for lbl in labels)
        or risk.requires_human_approval
    )


def _revision_dispatch(
    pr: Dict[str, Any],
    verdicts: Dict[AgentRole, Tuple[int, ReviewVerdict]],
    last_dev_idx: int,
    config: TinyTeamConfig,
) -> Optional[Tuple[str, DispatchTarget]]:
    """Return a ``developer`` revision dispatch when active ``CHANGES_REQUESTED`` awaits reply.

    Args:
        pr: GitHub PR JSON dictionary.
        verdicts: Commit-bound verdicts for the current ``headRefOid``.
        last_dev_idx: Index of the newest signed ``developer`` comment.
        config: Loaded :class:`TinyTeamConfig`.
    """
    unanswered = [
        role for role, (idx, verdict) in verdicts.items()
        if verdict == ReviewVerdict.CHANGES_REQUESTED and last_dev_idx < idx
    ]
    if not unanswered:
        return None
    bodies = [str(c.get("body", "")) for c in pr.get("comments", [])]
    if count_trailing_agent_handoffs(bodies) >= config.autonomy.max_review_cycles * HANDOFF_ROUNDS_PER_REVIEW_CYCLE:
        return None
    number = int(pr["number"])
    head_sha = str(pr.get("headRefOid", "")).strip()
    roles_text = ", ".join(r.value for r in unanswered)
    return (
        f"pr-revision:{number}:{head_sha}:{roles_text}",
        DispatchTarget(
            agent=AgentRole.DEVELOPER,
            issue_number=number,
            is_pull_request=True,
            trigger=TriggerSource.PR_REVISION,
            actor=unanswered[0],
            instruction=f"Address or push back concisely on CHANGES_REQUESTED from {roles_text} on PR #{number} ({head_sha[:7]}).",
            issue_title=str(pr.get("title", "")),
            head_sha=head_sha,
        ),
    )


def _stage1_dispatches(
    pr: Dict[str, Any],
    stage1_roles: Sequence[AgentRole],
    verdicts: Dict[AgentRole, Tuple[int, ReviewVerdict]],
    last_dev_idx: int,
) -> List[Tuple[str, DispatchTarget]]:
    """Return Stage 1 review dispatches for roles missing a verdict or awaiting re-review after developer reply.

    Args:
        pr: GitHub PR JSON dictionary.
        stage1_roles: Conditional Stage 1 roles required for this PR.
        verdicts: Commit-bound verdicts for current ``headRefOid``.
        last_dev_idx: Index of the newest signed ``developer`` comment.
    """
    number = int(pr["number"])
    title = str(pr.get("title", ""))
    head_sha = str(pr.get("headRefOid", "")).strip()
    dispatches: List[Tuple[str, DispatchTarget]] = []
    for role in stage1_roles:
        entry = verdicts.get(role)
        needs_review = entry is None or (
            entry[1] == ReviewVerdict.CHANGES_REQUESTED and last_dev_idx > entry[0]
        )
        if needs_review:
            dispatches.append((
                f"pr-stage1:{number}:{head_sha}:{role}:{last_dev_idx}",
                DispatchTarget(
                    agent=role,
                    issue_number=number,
                    is_pull_request=True,
                    trigger=TriggerSource.PR_STAGE1_REVIEW,
                    actor=AgentRole.DEVELOPER,
                    instruction=f"Review PR #{number} ({head_sha[:7]}) and emit commit-bound verdict marker.",
                    issue_title=title,
                    head_sha=head_sha,
                ),
            ))
    return dispatches


def _stage2_or_merge_dispatch(
    pr: Dict[str, Any],
    verdicts: Dict[AgentRole, Tuple[int, ReviewVerdict]],
    last_dev_idx: int,
    has_human_gate: bool,
    config: TinyTeamConfig,
) -> List[Tuple[str, DispatchTarget]]:
    """Evaluate Stage 2 (`staff` on green CI) and Stage 3 (`developer` merge after LGTM + green CI).

    Args:
        pr: GitHub PR JSON dictionary.
        verdicts: Commit-bound verdicts for current ``headRefOid``.
        last_dev_idx: Index of the newest signed ``developer`` comment.
        has_human_gate: True when risk/protected/sensitive gates block autonomous merge.
        config: Loaded :class:`TinyTeamConfig`.
    """
    if not are_pr_checks_green(pr):
        return []
    number = int(pr["number"])
    title = str(pr.get("title", ""))
    head_sha = str(pr.get("headRefOid", "")).strip()
    staff_entry = verdicts.get(AgentRole.STAFF)
    staff_needs_review = staff_entry is None or (
        staff_entry[1] == ReviewVerdict.CHANGES_REQUESTED and last_dev_idx > staff_entry[0]
    )
    if config.pr_review.require_staff_lgtm_before_merge and staff_needs_review:
        return [(
            f"pr-staff:{number}:{head_sha}:{last_dev_idx}",
            DispatchTarget(
                agent=AgentRole.STAFF,
                issue_number=number,
                is_pull_request=True,
                trigger=TriggerSource.PR_STAFF_REVIEW,
                actor=AgentRole.DEVELOPER,
                instruction=f"CI is green on PR #{number} ({head_sha[:7]}). Review full module context and emit commit-bound LGTM / CHANGES_REQUESTED / NEEDS_HUMAN_APPROVAL.",
                issue_title=title,
                head_sha=head_sha,
            ),
        )]
    staff_approved = not config.pr_review.require_staff_lgtm_before_merge or (
        staff_entry is not None and staff_entry[1] in PASSING_REVIEW_VERDICTS
    )
    if config.autonomy.developer_owns_merge and staff_approved and not has_human_gate:
        conflict_note = (
            " Rebase onto origin/main to resolve merge conflicts and re-verify green CI first."
            if str(pr.get("mergeable", "")).upper() == MergeableState.CONFLICTING
            else ""
        )
        queue_note = " Then continue to the next prioritized queued issue." if config.autonomy.continue_queue_after_merge else ""
        return [(
            f"pr-merge:{number}:{head_sha}",
            DispatchTarget(
                agent=AgentRole.DEVELOPER,
                issue_number=number,
                is_pull_request=True,
                trigger=TriggerSource.PR_MERGE,
                actor=AgentRole.STAFF,
                instruction=f"PR #{number} ({head_sha[:7]}) has staff LGTM + green CI.{conflict_note} Run `gh pr merge --squash --delete-branch`.{queue_note}",
                issue_title=title,
                head_sha=head_sha,
            ),
        )]
    return []


def evaluate_pr_state_machine(
    pr: Dict[str, Any],
    repo_owner: str,
    config: TinyTeamConfig,
    processed_ids: Optional[Set[str]] = None,
    changed_files_between: Optional[Callable[[str, str], Optional[Sequence[str]]]] = None,
) -> List[Tuple[str, DispatchTarget]]:
    """Evaluate deterministic Stage 1 -> Stage 2 (`staff`) -> Stage 3 (`developer` merge) transitions.

    Args:
        pr: GitHub PR JSON dictionary (with ``headRefOid``, ``files``, ``statusCheckRollup``, ``reviews``, ``comments``).
        repo_owner: Repository owner GitHub login.
        config: Loaded :class:`TinyTeamConfig`.
        processed_ids: Optional set of already-processed event keys.
        changed_files_between: Optional callback returning changed paths between ``(base_sha, head_sha)``, or ``None``.
    """
    owner_signals = detect_owner_pr_signals(pr, repo_owner, processed_ids=processed_ids)
    if owner_signals or bool(pr.get("isDraft", False)):
        return owner_signals
    head_sha = str(pr.get("headRefOid", "")).strip()
    if not head_sha:
        return []
    labels = [lbl["name"] if isinstance(lbl, dict) else str(lbl) for lbl in pr.get("labels", [])]
    comments = pr.get("comments", [])
    changed_files, net_loc = extract_pr_changed_files(pr)
    prod_loc = extract_pr_production_loc(pr, config.security.pr_limit_exclude_globs)
    verdicts = collect_verdicts_for_sha(comments, head_sha, repo_owner)
    if AgentRole.STAFF not in verdicts:
        carried = resolve_effective_staff_verdict(
            comments, head_sha, repo_owner, config, changed_files_between=changed_files_between
        )
        if carried is not None:
            verdicts[AgentRole.STAFF] = carried
    last_dev_idx, _ = _latest_developer_comment(comments)

    revision = _revision_dispatch(pr, verdicts, last_dev_idx, config)
    if revision:
        return [revision]
    stage1_roles = select_stage1_pr_reviewers(changed_files, labels, config.pr_review)
    stage1 = _stage1_dispatches(pr, stage1_roles, verdicts, last_dev_idx)
    if stage1:
        return stage1
    if any(verdicts[role][1] not in PASSING_REVIEW_VERDICTS for role in stage1_roles):
        return []
    has_human_gate = _pr_has_human_gate(labels, changed_files, net_loc, config, production_net_loc=prod_loc)
    return _stage2_or_merge_dispatch(pr, verdicts, last_dev_idx, has_human_gate, config)
