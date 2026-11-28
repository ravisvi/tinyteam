---
name: tt-triager
description: Launch the TinyTeam Triager agent in the current Antigravity sidebar project to triage untriaged/owner issues or review a Pull Request.
---

# `/tt-triager` — Launch TinyTeam Triager

Launch a dedicated `triager: <issue/PR title>` conversation inside the current Antigravity sidebar project (`$ANTIGRAVITY_PROJECT_ID`):

```bash
python3 ~/.gemini/config/plugins/tinyteam/scripts/dispatch_events.py \
  --repo-root . \
  --project-id "${ANTIGRAVITY_PROJECT_ID:-}" \
  --launch-agent triager \
  --issue "<ISSUE_OR_PR_OR_EMPTY>" \
  --instruction "<USER_INSTRUCTION_OR_EMPTY>"
```

Pass any issue/PR number or instructions the user provided after `/tt-triager`.
