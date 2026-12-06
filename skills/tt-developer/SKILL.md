---
name: tt-developer
description: Run the TinyTeam Developer agent directly in this conversation to implement a state:approved GitHub issue (or address PR feedback) in an isolated git branch.
---

# `/tt-developer` — Run TinyTeam Developer (In This Conversation)

Execute the **`developer`** role **directly inside the current conversation**. Do **NOT** launch a separate sidebar conversation via `dispatch_events.py` unless the user explicitly asks to run it in a background conversation.

## Steps
1. Read `.tinyteam.yml` and the repository's rules file (`rules_path`, usually `AGENTS.md`).
2. Read the `developer` playbook: prefer project-local `.tinyteam/agents/developer.md` if present, otherwise `~/.gemini/config/plugins/tinyteam/agents/developer.md`.
3. Enforce `security:` owner-approval gates first: **never** act on `agent:team-tuner`, `type:harness-feedback`, `type:team-tuning`, or external-author issues without explicit owner confirmation.
4. Isolate your changes on a dedicated feature branch (`<prefix>/issue-<N>-<slug>`, or use the isolated agent worktree if the current working tree has unrelated dirty changes). Never push directly to `main` and never auto-merge.
5. Follow 2-stage Plan → Code execution (`size:M`, `size:L`, or `type:feature-request`), add unit + regression + UI tests, run `commands.build` + `commands.test` + `scripts/visual_diff.py` + `scripts/summarize_test_report.py`, and open a **Draft PR** with a human-approval warning banner if `max_pr_files`, `max_pr_net_loc`, `protected_paths`, or `scope:backlog` is triggered.
6. Sign PRs and comments with `<!-- tinyteam-agent:developer -->` and ``### 🛠️ Developer (`/developer`)``, include `/staff` (plus conditional `/pm` or `/ux-qa` when `pr_review:` paths apply; never `/triager` on PRs and never `@`-mentions), and report the branch, test results, and PR link directly in this conversation.
