---
name: tt-team-tuner
description: Launch the TinyTeam Team Tuner agent in the current Antigravity sidebar project to review pushbacks/PR feedback and propose local .tinyteam/agents/ playbook improvements.
---

# `/tt-team-tuner` — Launch TinyTeam Team Tuner

Launch a dedicated `<project>:team_tuner` conversation inside the current Antigravity sidebar project (`$ANTIGRAVITY_PROJECT_ID`):

```bash
python3 ~/.gemini/config/plugins/tinyteam/scripts/dispatch_events.py \
  --repo-root . \
  --project-id "${ANTIGRAVITY_PROJECT_ID:-}" \
  --launch-agent team_tuner \
  --issue "<ISSUE_OR_PR_OR_EMPTY>" \
  --instruction "<USER_INSTRUCTION_OR_EMPTY>"
```
