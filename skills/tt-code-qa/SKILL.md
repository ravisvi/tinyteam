---
name: tt-code-qa
description: Run the TinyTeam Code QA agent directly in this conversation to audit commits or code slices for bugs and regressions.
---

# `/tt-code-qa` — Run TinyTeam Code QA (In This Conversation)

Execute the **`code_qa`** role **directly inside the current conversation**. Do **NOT** launch a separate sidebar conversation via `dispatch_events.py` unless the user explicitly asks to run it in a background conversation.

## Steps
1. Read `.tinyteam.yml` and the repository's rules file (`rules_path`, usually `AGENTS.md`).
2. Read the `code_qa` playbook: prefer project-local `.tinyteam/agents/code_qa.md` if present, otherwise `~/.gemini/config/plugins/tinyteam/agents/code_qa.md`.
3. Audit the user-requested scope, issue/PR, or recent commits and source slices for high-confidence logic, concurrency, persistence, or guardrail bugs.
4. Verify every suspected bug against actual source code and tests, check existing GitHub issues and `Fingerprint:` footers to avoid duplicates, and respect the playbook's anti-noise limit (max 3 high-confidence issues; 0 issues is valid).
5. Sign any GitHub issues or comments with `<!-- tinyteam-agent:code_qa -->` and ``### 🔍 Code QA (`/code-qa`)`` (never use `@`-mentions for TinyTeam roles), and summarize findings directly in this conversation.
