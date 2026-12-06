"""Unit tests for TinyTeam token spend, human-feedback attribution (#2), and loop-health diagnostics."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from route_comment_event import format_agent_signature, format_verdict_marker  # noqa: E402
from tinyteam_roles import (  # noqa: E402
    AgentLabel,
    AgentRole,
    HumanLabel,
    IssueState,
    IssueStateLabel,
    IssueStateReason,
    ReviewVerdict,
    WatermarkKey,
)
from update_metrics_dashboard import (  # noqa: E402
    aggregate_metrics,
    build_updated_dashboard_body,
    compute_loop_health,
    main as dashboard_main,
    render_dashboard_markdown,
)
from work_eligibility import parse_watermarks_marker, upsert_watermarks_marker  # noqa: E402


class MetricsDashboardTest(unittest.TestCase):
    """Tests per-agent token aggregation, Issue #2 fixes, loop health, and watermark preservation."""

    def test_aggregate_metrics_tracks_human_pushbacks_and_ignores_bot_and_signed_agent_comments(self) -> None:
        """Signed local agent comments under owner login are excluded from human comments (#2)."""
        usage = [
            {"agent": AgentRole.CODE_QA, "input_tokens": 10000, "output_tokens": 1200, "estimated_usd": 0.04},
            {"agent": AgentRole.DEVELOPER, "input_tokens": 25000, "output_tokens": 5000, "estimated_usd": 0.12},
        ]
        signed_local_agent = f"{format_agent_signature(AgentRole.TRIAGER)}\nLooks good; routing to /developer."
        items = [
            {
                "labels": [{"name": AgentLabel.CODE_QA}, {"name": IssueStateLabel.APPROVED}],
                "state": IssueState.CLOSED,
                "stateReason": IssueStateReason.COMPLETED,
                "comments": [
                    {"author": {"login": "github-actions[bot]"}, "body": "Triager approved"},
                    {"author": {"login": "ravisvi"}, "body": "Good catch!"},
                ],
            },
            {
                "labels": [{"name": AgentLabel.CODE_QA}, {"name": HumanLabel.PUSHBACK}],
                "state": IssueState.CLOSED,
                "stateReason": IssueStateReason.NOT_PLANNED,
                "comments": [
                    {"author": {"login": "ravisvi"}, "body": "<!-- tinyteam-telemetry -->"},
                    {"author": {"login": "ravisvi"}, "body": signed_local_agent},
                ],
            },
            {
                # PR shaped like `gh pr list --json ...,mergedAt` (no isPullRequest field).
                "labels": [{"name": AgentLabel.DEVELOPER}],
                "state": IssueState.MERGED,
                "mergedAt": "2026-12-05T10:00:00Z",
                "comments": [
                    {"author": {"login": "ravisvi"}, "body": f"{format_agent_signature(AgentRole.STAFF)}\nLGTM"},
                ],
            },
        ]
        metrics = aggregate_metrics(usage, items)
        self.assertEqual(metrics[AgentRole.CODE_QA].filed_count, 2)
        self.assertEqual(metrics[AgentRole.CODE_QA].triager_approved_count, 1)
        self.assertEqual(metrics[AgentRole.CODE_QA].human_pushback_count, 1)
        self.assertEqual(metrics[AgentRole.CODE_QA].human_commented_count, 1)
        self.assertEqual(metrics[AgentRole.DEVELOPER].pr_merged_count, 1)
        self.assertEqual(metrics[AgentRole.DEVELOPER].human_commented_count, 0)

        md = render_dashboard_markdown(metrics, monthly_budget_usd=5.0)
        self.assertIn("`$0.16` / `$5.00` monthly cap", md)
        self.assertIn("Total Human Pushbacks Tracked:** `1`", md)
        self.assertIn("Total Human-Commented Issues/PRs:** `1`", md)

    def test_multi_label_attribution_prefers_authoring_role_over_reviewer_labels(self) -> None:
        """Authoring agent labels beat reviewer labels regardless of GitHub label order (#2)."""
        sha = "abc1234"
        staff_verdict = (
            f"{format_agent_signature(AgentRole.STAFF)}\n"
            f"{format_verdict_marker(AgentRole.STAFF, sha, ReviewVerdict.LGTM)}\n"
            "LGTM"
        )
        items = [
            {
                # Reviewer label appears BEFORE authoring label!
                "labels": [{"name": AgentLabel.TRIAGER}, {"name": AgentLabel.CODE_QA}, {"name": IssueStateLabel.APPROVED}],
                "state": IssueState.OPEN,
                "comments": [],
            },
            {
                "isPullRequest": True,
                "headRefOid": sha,
                "labels": [{"name": AgentLabel.STAFF}, {"name": AgentLabel.DEVELOPER}],
                "state": IssueState.MERGED,
                "mergedAt": "2026-12-05T11:00:00Z",
                "comments": [{"author": {"login": "ravisvi"}, "body": staff_verdict}],
            },
            {
                "isPullRequest": True,
                "labels": [{"name": AgentLabel.DEVELOPER}],
                "state": IssueState.CLOSED,
                "mergedAt": None,
                "comments": [],
            },
        ]
        metrics = aggregate_metrics([], items)
        self.assertEqual(metrics[AgentRole.CODE_QA].filed_count, 1)
        self.assertEqual(metrics[AgentRole.TRIAGER].filed_count, 0)
        self.assertEqual(metrics[AgentRole.TRIAGER].reviewed_count, 1)
        self.assertEqual(metrics[AgentRole.DEVELOPER].filed_count, 2)
        self.assertEqual(metrics[AgentRole.DEVELOPER].pr_merged_count, 1)
        self.assertEqual(metrics[AgentRole.DEVELOPER].human_pushback_count, 1)
        self.assertEqual(metrics[AgentRole.STAFF].filed_count, 0)
        self.assertEqual(metrics[AgentRole.STAFF].reviewed_count, 1)

    def test_compute_loop_health_and_render_section(self) -> None:
        """Loop-health diagnostics measure stalled approved PRs, cap hits, false-positive escalations, and revision avg."""
        now = datetime(2026, 12, 5, 18, 0, tzinfo=timezone.utc)
        sha_stalled = "111aaaa"
        sha_stale_lgtm = "222bbbb"
        changes_comment = (
            f"{format_agent_signature(AgentRole.STAFF)}\n"
            f"{format_verdict_marker(AgentRole.STAFF, '999ffff', ReviewVerdict.CHANGES_REQUESTED)}\n"
            "Fix enum."
        )
        items = [
            # Stalled open PR with matching staff LGTM (>24h old) -> counts as stalled.
            {
                "isPullRequest": True,
                "state": IssueState.OPEN,
                "headRefOid": sha_stalled,
                "updatedAt": "2026-12-04T10:00:00Z",
                "labels": [{"name": AgentLabel.DEVELOPER}],
                "comments": [
                    {
                        "author": {"login": "ravisvi"},
                        "body": f"{format_agent_signature(AgentRole.STAFF)}\n{format_verdict_marker(AgentRole.STAFF, sha_stalled, ReviewVerdict.LGTM)}",
                    }
                ],
            },
            # Open PR whose staff LGTM was for an OLD sha -> NOT stalled!
            {
                "isPullRequest": True,
                "state": IssueState.OPEN,
                "headRefOid": sha_stale_lgtm,
                "updatedAt": "2026-12-03T10:00:00Z",
                "labels": [{"name": AgentLabel.DEVELOPER}],
                "comments": [
                    {
                        "author": {"login": "ravisvi"},
                        "body": f"{format_agent_signature(AgentRole.STAFF)}\n{format_verdict_marker(AgentRole.STAFF, 'oldsha', ReviewVerdict.LGTM)}",
                    }
                ],
            },
            # Merged PR with 3 revision cycles (cap hit) + needs-human-approval without pushback (false-positive escalation).
            {
                "isPullRequest": True,
                "state": IssueState.MERGED,
                "mergedAt": "2026-12-05T12:00:00Z",
                "labels": [{"name": AgentLabel.DEVELOPER}, {"name": IssueStateLabel.NEEDS_HUMAN_APPROVAL}],
                "comments": [
                    {"author": {"login": "ravisvi"}, "body": changes_comment},
                    {"author": {"login": "ravisvi"}, "body": changes_comment},
                    {"author": {"login": "ravisvi"}, "body": changes_comment},
                ],
            },
            # Clean merged PR with 1 revision cycle.
            {
                "isPullRequest": True,
                "state": IssueState.MERGED,
                "mergedAt": "2026-12-05T14:00:00Z",
                "labels": [{"name": AgentLabel.DEVELOPER}],
                "comments": [{"author": {"login": "ravisvi"}, "body": changes_comment}],
            },
        ]
        health = compute_loop_health(items, max_review_cycles=3, stall_hours=24, now_utc=now)
        self.assertEqual(health.stalled_approved_prs, 1)
        self.assertEqual(health.review_cycle_cap_hits, 1)
        self.assertEqual(health.false_positive_escalations, 1)
        self.assertEqual(health.total_merged_prs, 2)
        self.assertEqual(health.avg_revision_cycles_per_merged_pr, 2.0)

        md = render_dashboard_markdown(aggregate_metrics([], items), monthly_budget_usd=0.0, loop_health=health)
        self.assertIn("### Loop Health Diagnostics", md)
        self.assertIn("Stalled Approved PRs (> 24h):** `1`", md)
        self.assertIn("Avg Revision Cycles / Merged PR:** `2.00` (`2` merged)", md)

    def test_dashboard_refresh_preserves_stateless_watermarks_and_cli_merges_prs(self) -> None:
        """Refreshing pinned dashboard body preserves existing watermarks and CLI combines --github-prs."""
        existing = upsert_watermarks_marker(
            "## Old Dashboard",
            {WatermarkKey.CODE_QA_SHA: "abc1234", WatermarkKey.TEAM_TUNER_ISO: "2026-12-05T09:00:00Z"},
        )
        updated = build_updated_dashboard_body(existing, "## New Dashboard\n")
        self.assertIn("## New Dashboard", updated)
        self.assertEqual(
            parse_watermarks_marker(updated),
            {"code_qa_sha": "abc1234", "team_tuner_iso": "2026-12-05T09:00:00Z"},
        )

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            issues_p = tmp_path / "issues.json"
            prs_p = tmp_path / "prs.json"
            out_p = tmp_path / "dash.md"
            issues_p.write_text(json.dumps([]), encoding="utf-8")
            prs_p.write_text(
                json.dumps([{"labels": [{"name": AgentLabel.DEVELOPER}], "state": IssueState.MERGED, "mergedAt": "2026-12-05T10:00:00Z", "comments": []}]),
                encoding="utf-8",
            )
            rc = dashboard_main(
                [
                    "--usage-jsonl", str(tmp_path / "missing.jsonl"),
                    "--github-items", str(issues_p),
                    "--github-prs", str(prs_p),
                    "--budget-usd", "0.0",
                    "--out", str(out_p),
                ]
            )
            self.assertEqual(rc, 0)
            rendered = out_p.read_text(encoding="utf-8")
            self.assertIn("Avg Revision Cycles / Merged PR:** `0.00` (`1` merged)", rendered)

            # Passing --config loads budget & max_review_cycles directly from .tinyteam.yml.
            cfg_p = tmp_path / ".tinyteam.yml"
            cfg_p.write_text(
                "project:\n"
                "  name: demo\n"
                "commands:\n"
                "  test: python3 -m unittest\n"
                "token_budgets:\n"
                "  monthly_budget_usd: 4.5\n"
                "autonomy:\n"
                "  max_review_cycles: 2\n",
                encoding="utf-8",
            )
            out_cfg = tmp_path / "dash_cfg.md"
            rc_cfg = dashboard_main(
                [
                    "--config", str(cfg_p),
                    "--usage-jsonl", str(tmp_path / "missing.jsonl"),
                    "--github-items", str(issues_p),
                    "--github-prs", str(prs_p),
                    "--out", str(out_cfg),
                ]
            )
            self.assertEqual(rc_cfg, 0)
            self.assertIn("/ `$4.50` monthly cap", out_cfg.read_text(encoding="utf-8"))

        # Guard: max_review_cycles <= 0 is clamped to 1 so 0-revision PRs never count as cap hits.
        clean_pr = [{"isPullRequest": True, "state": IssueState.MERGED, "mergedAt": "2026-12-05T10:00:00Z", "labels": [], "comments": []}]
        self.assertEqual(compute_loop_health(clean_pr, max_review_cycles=0).review_cycle_cap_hits, 0)

        # Updating or seeding watermarks via build_updated_dashboard_body & _parse_watermark_updates.
        merged_wm = build_updated_dashboard_body(
            existing,
            "## Refreshed\n",
            watermark_updates={WatermarkKey.CODE_QA_SHA: "def5678", WatermarkKey.PM_ISO: "2026-12-05T15:00:00Z"},
        )
        self.assertEqual(
            parse_watermarks_marker(merged_wm),
            {
                "code_qa_sha": "def5678",
                "pm_iso": "2026-12-05T15:00:00Z",
                "team_tuner_iso": "2026-12-05T09:00:00Z",
            },
        )
        seeded = build_updated_dashboard_body("", "## Fresh\n", watermark_updates={WatermarkKey.CODE_QA_SHA: "999abcd"})
        self.assertEqual(parse_watermarks_marker(seeded), {"code_qa_sha": "999abcd"})
        from update_metrics_dashboard import _parse_watermark_updates  # noqa: PLC0415

        self.assertEqual(_parse_watermark_updates(["code_qa_sha=111", "team_tuner_iso=2026-12-05T00:00:00Z"]), {
            "code_qa_sha": "111",
            "team_tuner_iso": "2026-12-05T00:00:00Z",
        })
        with self.assertRaises(ValueError):
            _parse_watermark_updates(["invalid_without_equals"])
        with self.assertRaises(ValueError):
            _parse_watermark_updates(["typo_key=abc"])


if __name__ == "__main__":
    unittest.main()
