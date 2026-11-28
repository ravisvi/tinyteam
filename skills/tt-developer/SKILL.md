---
name: tt-developer
description: Launch the TinyTeam Developer agent in the current Antigravity sidebar project to implement a state:approved GitHub issue (or address PR feedback) inside its isolated git worktree.
---

# `/tt-developer` — Launch TinyTeam Developer

Launch a dedicated `developer: <issue/PR title>` conversation inside the current Antigravity sidebar project (`$ANTIGRAVITY_PROJECT_ID`) backed by its isolated git worktree:

```bash
python3 ~/.gemini/config/plugins/tinyteam/scripts/dispatch_events.py \
  --repo-root . \
  --project-id "${ANTIGRAVITY_PROJECT_ID:-}" \
  --launch-agent developer \
  --issue "<ISSUE_OR_EMPTY>" \
  --instruction "<USER_INSTRUCTION_OR_EMPTY>"
```

- If the user supplied an issue number (e.g., `/tt-developer #11`) or extra instructions, pass them via `--issue` and `--instruction`.
- Never bypass `security:` owner-approval gates for `agent:team-tuner`, `type:harness-feedback`, `type:team-tuning`, or external-author issues without explicit owner confirmation.
