---
name: tt-ux-qa
description: Run the TinyTeam UX QA agent directly in this conversation to audit rendered UI screenshots, visual diffs, and accessibility semantics.
---

# `/tt-ux-qa` — Run TinyTeam UX QA (In This Conversation)

Execute the **`ux_qa`** role **directly inside the current conversation**. Do **NOT** launch a separate sidebar conversation via `dispatch_events.py` unless the user explicitly asks to run it in a background conversation.

## Steps
1. Read `.tinyteam.yml` and the repository's rules file (`rules_path`, usually `AGENTS.md`).
2. Read the `ux_qa` playbook: prefer project-local `.tinyteam/agents/ux_qa.md` if present, otherwise `~/.gemini/config/plugins/tinyteam/agents/ux_qa.md`.
3. Run the deterministic UI tests, screenshot renders, and `scripts/visual_diff.py` checks configured in `.tinyteam.yml` (for Android repos, use `JAVA_HOME="/Applications/Android Studio.app/Contents/jbr/Contents/Home"` when running `./gradlew` if needed).
4. Audit concrete visual, layout, overlap, clipping, touch-target (`< 48dp`), contrast, empty/error state, or `1.3x` font-scale defects; check existing issues and `Fingerprint:` footers to avoid duplicates (max 3 defects per run; 0 is valid).
5. Sign any GitHub issues or comments with `<!-- tinyteam-agent:ux_qa -->` and ``### 🎨 UX QA (`/ux-qa`)`` (never use `@`-mentions for TinyTeam roles), and summarize findings directly in this conversation.
