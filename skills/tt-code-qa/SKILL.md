---
name: tt-code-qa
description: Launch the TinyTeam Code QA agent in the current Antigravity sidebar project to audit recent commits or a code slice for bugs and regressions.
---

# `/tt-code-qa` — Launch TinyTeam Code QA

Launch a dedicated `<project>:code_qa` conversation inside the current Antigravity sidebar project (`$ANTIGRAVITY_PROJECT_ID`):

```bash
python3 ~/.gemini/config/plugins/tinyteam/scripts/dispatch_events.py \
  --repo-root . \
  --project-id "${ANTIGRAVITY_PROJECT_ID:-}" \
  --launch-agent code_qa \
  --issue "<ISSUE_OR_PR_OR_EMPTY>" \
  --instruction "<USER_INSTRUCTION_OR_EMPTY>"
```
