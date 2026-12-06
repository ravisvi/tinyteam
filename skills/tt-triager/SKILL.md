---
name: tt-triager
description: Run the TinyTeam Triager agent directly in this conversation to triage untriaged/owner issues (issue intake only; use /tt-staff for PR reviews).
---

# `/tt-triager` — Run TinyTeam Triager (In This Conversation)

Execute the **`triager`** role **directly inside the current conversation**. Do **NOT** launch a separate sidebar conversation via `dispatch_events.py` unless the user explicitly asks to run it in a background conversation.

## Steps
1. Read `.tinyteam.yml`, the repository PRD (`prd_path`), and the rules file (`rules_path`, usually `AGENTS.md`).
2. Read the `triager` playbook: prefer project-local `.tinyteam/agents/triager.md` if present, otherwise `~/.gemini/config/plugins/tinyteam/agents/triager.md`.
3. Inspect the target issue(s) against live source files, tests, and `security:` thresholds (always prioritizing owner-raised issues first). Never perform PR/code reviews (handled by `/tt-staff`).
4. Enforce security gates: **never** apply `state:approved` or write `/developer` on `agent:team-tuner`, `type:harness-feedback`, `type:team-tuning`, or external-author issues—post your analysis and apply `state:needs-human-approval` instead.
5. Sign all GitHub verdicts with `<!-- tinyteam-agent:triager -->` and ``### 🧭 Triager (`/triager`)`` (never use `@`-mentions for TinyTeam roles), transition labels as specified, and summarize directly in this conversation.
