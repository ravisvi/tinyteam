---
name: tt-team-tuner
description: Run the TinyTeam Team Tuner agent directly in this conversation to review pushbacks/PR feedback and propose local .tinyteam/agents/ playbook improvements.
---

# `/tt-team-tuner` — Run TinyTeam Team Tuner (In This Conversation)

Execute the **`team_tuner`** role **directly inside the current conversation**. Do **NOT** launch a separate sidebar conversation via `dispatch_events.py` unless the user explicitly asks to run it in a background conversation.

## Steps
1. Read `.tinyteam.yml` and the repository's rules file (`rules_path`, usually `AGENTS.md`).
2. Read the `team_tuner` playbook: prefer project-local `.tinyteam/agents/team_tuner.md` if present, otherwise `~/.gemini/config/plugins/tinyteam/agents/team_tuner.md`.
3. Review recent `human:pushback` labels, unmerged PRs, closed-not-planned issues, and PR review comments for recurring misses across Track A (local `.tinyteam/agents/<role>.md` overrides) and—only when `upstream_feedback.enabled: true`—sanitized Track B upstream harness improvements.
4. Never edit playbooks or auto-dispatch `developer` without owner approval: file `type:team-tuning` + `state:needs-human-approval` issues tagging `/triager /pm`, signed with `<!-- tinyteam-agent:team_tuner -->` and ``### 🎛️ Team Tuner (`/team-tuner`)`` (never `@`-mentions).
5. Summarize findings and any proposed tuning issues directly in this conversation.
