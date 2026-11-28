---
name: tt-ux-qa
description: Launch the TinyTeam UX QA agent in the current Antigravity sidebar project to audit rendered UI screenshots, visual diffs, and accessibility semantics.
---

# `/tt-ux-qa` — Launch TinyTeam UX QA

Launch a dedicated `<project>:ux_qa` conversation inside the current Antigravity sidebar project (`$ANTIGRAVITY_PROJECT_ID`):

```bash
python3 ~/.gemini/config/plugins/tinyteam/scripts/dispatch_events.py \
  --repo-root . \
  --project-id "${ANTIGRAVITY_PROJECT_ID:-}" \
  --launch-agent ux_qa \
  --issue "<ISSUE_OR_PR_OR_EMPTY>" \
  --instruction "<USER_INSTRUCTION_OR_EMPTY>"
```
