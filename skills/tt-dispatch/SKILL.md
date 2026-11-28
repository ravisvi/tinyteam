---
name: tt-dispatch
description: Poll GitHub for new issues and /<role> slash commands at 0 tokens and launch the corresponding TinyTeam agent conversations in the current Antigravity sidebar project.
---

# `/tt-dispatch` — Instant TinyTeam Event Dispatcher

Run the 0-token TinyTeam dispatcher immediately and launch any pending `<project>:<agent>` conversations directly inside the current Antigravity sidebar project (`$ANTIGRAVITY_PROJECT_ID`):

```bash
python3 ~/.gemini/config/plugins/tinyteam/scripts/dispatch_events.py \
  --repo-root . \
  --project-id "${ANTIGRAVITY_PROJECT_ID:-}" \
  --launch
```

Report which `<project>:<agent>` conversations were launched (or confirm 0 pending events if nothing needed action).
