---
name: tt-pm
description: Launch the TinyTeam PM agent in the current Antigravity sidebar project to sync the PRD, review a PR for product/UX fit, or file a deduplicated Feature Request.
---

# `/tt-pm` — Launch TinyTeam PM

Launch a dedicated `pm: <issue/PR title>` conversation inside the current Antigravity sidebar project (`$ANTIGRAVITY_PROJECT_ID`):

```bash
python3 ~/.gemini/config/plugins/tinyteam/scripts/dispatch_events.py \
  --repo-root . \
  --project-id "${ANTIGRAVITY_PROJECT_ID:-}" \
  --launch-agent pm \
  --issue "<ISSUE_OR_PR_OR_EMPTY>" \
  --instruction "<USER_INSTRUCTION_OR_EMPTY>"
```

Pass any issue/PR number or FR request the user provided after `/tt-pm`.
