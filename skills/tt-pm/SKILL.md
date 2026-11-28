---
name: tt-pm
description: Run the TinyTeam PM agent directly in this conversation to sync the PRD, review a PR for product/UX fit, or file a deduplicated Feature Request.
---

# `/tt-pm` — Run TinyTeam PM (In This Conversation)

Execute the **`pm`** role **directly inside the current conversation**. Do **NOT** launch a separate sidebar conversation via `dispatch_events.py` unless the user explicitly asks to run it in a background conversation.

## Steps
1. Read `.tinyteam.yml`, the repository PRD (`prd_path`), and the rules file (`rules_path`, usually `AGENTS.md`).
2. Read the `pm` playbook: prefer project-local `.tinyteam/agents/pm.md` if present, otherwise `~/.gemini/config/plugins/tinyteam/agents/pm.md`.
3. Execute the user's request directly—whether syncing untracked PRD items, reviewing a PR (diff + Before/After screenshots) for product/UX fit, or filing a deduplicated `type:feature-request` issue—applying the playbook's 4-point utility bar and `Fingerprint:` deduplication.
4. Sign any GitHub issues or comments with `<!-- tinyteam-agent:pm -->` and ``### 📋 PM (`/pm`)`` (never use `@`-mentions for TinyTeam roles), and summarize actions directly in this conversation.
