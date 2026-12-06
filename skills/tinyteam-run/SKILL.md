---
name: tinyteam-run
description: Run TinyTeam agents on demand (status, triager on owner-raised & queued issues, developer implementation, or full team pass) in any onboarded repository.
---

# TinyTeam On-Demand Runner Skill

Use this skill whenever the developer wants to run **TinyTeam** on demand right now (or use the shorter direct Jetski slash commands: `/tt-dispatch`, `/tt-developer`, `/tt-staff`, `/tt-triager`, `/tt-pm`, `/tt-code-qa`, `/tt-ux-qa`, `/tt-team-tuner`).

## Commands
1. **Inspect prioritized queues & budget:**
   ```bash
   python3 ~/.gemini/config/plugins/tinyteam/scripts/tinyteam_cli.py status --repo-root .
   ```
2. **Poll new issues & `/<role>` slash commands (0-token check; add `--launch` to open agent conversations in the current sidebar project):**
   ```bash
   python3 ~/.gemini/config/plugins/tinyteam/scripts/tinyteam_cli.py dispatch --repo-root . --project-id "${ANTIGRAVITY_PROJECT_ID:-}" --launch
   ```
3. **Run any specific role directly in this conversation (default):**
   - Follow the role's playbook directly in the current conversation (prefer `.tinyteam/agents/<role>.md` if present, else `~/.gemini/config/plugins/tinyteam/agents/<role>.md`), or invoke `/tt-code-qa`, `/tt-ux-qa`, `/tt-pm`, `/tt-triager`, `/tt-staff`, `/tt-developer`, or `/tt-team-tuner`.
   - Only spawn a separate background sidebar conversation via `dispatch_events.py --launch-agent` if the user explicitly asks to launch one in the background:
   ```bash
   python3 ~/.gemini/config/plugins/tinyteam/scripts/dispatch_events.py --repo-root . --project-id "${ANTIGRAVITY_PROJECT_ID:-}" --launch-agent developer --issue 11
   ```
4. **Implement top-priority `state:approved` issue (`developer` role):**
   - Check `security:` rules in `.tinyteam.yml` and `can_developer_run_on_issue` first (never act on `agent:team-tuner`, `type:harness-feedback`, `type:team-tuning`, or external issues without explicit owner approval).
   - Prefer project-local `.tinyteam/agents/<role>.md` overrides over plugin defaults when present.
   - For `size:M` / `size:L` / `type:feature-request`: create a concise Stage 1 plan before editing.
   - Work in an isolated branch (`<prefix>/issue-<N>-<slug>`), add unit + regression + UI tests, run `commands.build` + `commands.test` + `visual_diff.py` + `summarize_test_report.py`, host changed screenshots on orphan branch `tinyteam-artifacts`, and open a PR (`Closes #<N>`) tagging `/staff` (plus conditional `/pm` or `/ux-qa` when `pr_review:` paths apply; never `/triager`).
   - If the diff exceeds `.tinyteam.yml` `security.max_pr_files` / `security.max_pr_net_loc` / `security.protected_paths`, open as a **Draft PR** with an explicit human approval banner.
