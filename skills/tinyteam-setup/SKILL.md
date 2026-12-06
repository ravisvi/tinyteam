---
name: tinyteam-setup
description: Onboard any GitHub repository to TinyTeam — inspects the project stack, creates .tinyteam.yml, bootstraps GitHub labels/milestones, wires reusable GitHub Actions workflows, and configures golden UI visual diffs.
---

# TinyTeam Repository Setup Skill

Use this skill whenever the user wants to set up, configure, or upgrade **TinyTeam** (`code_qa`, `ux_qa`, `pm`, `triager`, `staff`, `developer`, `team_tuner`, plus the 0-token `dispatcher`) on a GitHub repository.

## Step 1: Inspect the Target Repository
1. Detect the GitHub slug (`git remote get-url origin`) and verify `gh auth status`.
2. Inspect the repo layout to identify:
   - Stack & adapter (`android-compose-robolectric` for Gradle/Android, `python-unittest` for Python, or custom commands).
   - Existing PRD / spec path (e.g., `docs/PRD.md`, `README.md`) and engineering rules (`AGENTS.md`).
   - Build command, unit/UI test command, JUnit XML output directory, and UI screenshot directory.
3. Confirm with the user:
   - Monthly soft budget cap in `.tinyteam.yml` (template defaults to `$0.0` so spend is explicit).
   - Whether `upstream_feedback.enabled` (Track B sanitized upstream reporting to `ravisvi/tinyteam`) should stay `false` (default) or `true`. *(Note: Track A local playbook tuning via `.tinyteam/agents/<role>.md` is always available and strictly owner-gated.)*

## Step 2: Generate `.tinyteam.yml`
1. Copy `templates/tinyteam.yml` from this plugin into `<repo>/.tinyteam.yml`.
2. Populate `project`, `adapter`, `commands`, `autonomy`, `pr_review`, the consolidated `security:` section (`max_handoffs_per_thread`, `owner_only_comment_triggers`, `require_owner_approval_for_tuner_and_external`, `max_pr_files`, `max_pr_net_loc`, `pr_limit_exclude_globs`, `protected_paths`), `models`, and `token_budgets`.
3. Validate the config using `scripts/tinyteam_config.py --check <repo>/.tinyteam.yml`.

## Step 3: Wire Thin Reusable GitHub Actions Workflow
1. Copy `templates/caller-workflow.yml` into `<repo>/.github/workflows/tinyteam.yml`.
2. Point `uses:` to `ravisvi/tinyteam/.github/workflows/reusable-*.yml@v0` (including `reusable-router.yml@v0` for `issue_comment` `/<role>` / `/tt <role>` slash-command routing and `issues: [opened, labeled]` for immediate `triager` analysis).
3. Ensure `developer` triggers ONLY on `state:approved` (or direct owner `/developer` comment), and enforce owner-only approval (`github.actor == github.repository_owner`) whenever an issue carries `agent:team-tuner`, `type:harness-feedback`, `type:team-tuning`, or comes from an external untrusted author.

## Step 4: Bootstrap GitHub Labels & Milestones
Run:
```bash
bash <plugin-dir>/scripts/bootstrap_github.sh <owner>/<repo>
```
This idempotently creates all `agent:*` (including `agent:staff`), `type:*` (including `type:team-tuning`), `scope:*`, `state:*`, `priority:*`, `human:*`, and `size:*` labels plus starter milestones (`v0-polish`, `v1-roadmap`, `v2-future`).

## Step 5: Provision Isolated Per-Agent Workspaces & Unified-Sidebar Automations
Create a dedicated git worktree workspace and scheduled automation (`code_qa`, `ux_qa`, `pm`, `triager`, `staff`, `developer`, `team_tuner`) plus the 0-token `dispatcher`—all routed into the same Antigravity sidebar project via `--project-id "$ANTIGRAVITY_PROJECT_ID"` with descriptive `<role>: <issue/PR title>` conversation titles:
```bash
python3 <plugin-dir>/scripts/setup_antigravity_automations.py \
  --repo-root . \
  --project-id "$ANTIGRAVITY_PROJECT_ID" \
  --timezone America/Los_Angeles
```
- Each agent receives its own isolated workspace under `~/Desktop/Projects/.tinyteam-worktrees/<project>/<agent_name>` so runs never interfere with the user's primary working tree, while every conversation appears inside the same Antigravity project sidebar without redundant project prefixes.
- Agents automatically prefer project-local `.tinyteam/agents/<role>.md` overrides over shared plugin defaults when present.
- Never enable automations automatically; direct the user to `[Open Automations Dashboard](sidecar://dashboard)` to toggle the automations and `dispatcher` on.

## Step 6: Configure Visual Diffs & Verify Locally
1. If using `android-compose-robolectric`, follow `adapters/android-compose-robolectric/README.md` to record initial golden PNGs in `app/src/test/snapshots/`.
2. Run the repo's build + test command and test `scripts/visual_diff.py` + `scripts/summarize_test_report.py` locally.
3. Remind the user to add `GEMINI_API_KEY` and `TINYTEAM_PAT` (and optional `ANTHROPIC_API_KEY` / `TINYTEAM_UPSTREAM_PAT`) in GitHub Repository Secrets, and protect `main` with CI required.
