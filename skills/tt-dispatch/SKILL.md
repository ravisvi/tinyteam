---
name: tt-dispatch
description: Poll GitHub for new issues and /<role> slash commands at 0 tokens and launch the corresponding TinyTeam agent conversations in the current Antigravity sidebar project.
---

# `/tt-dispatch` — Instant TinyTeam Event Dispatcher (Local & Remote Cloud)

## Remote Cloud Trigger Mode (Recommended — 24/7 Laptop-Off)
1. Run the 0-token planner first:
   ```bash
   python3 scripts/dispatch_events.py --repo-root . --plan-json
   ```
   *(Add `--include-scheduled` during periodic sweep triggers.)*
2. **Instant Early Exit:** If `"dispatched": 0` and `"scheduled_sweeps"` is empty, print `"Idle — 0 actionable items"` and stop immediately.
3. **Execute & Same-Run Chaining:** Run the highest-priority role action directly (or via a role subagent), sign GitHub comments with `<!-- tinyteam-agent:<role> -->` + commit-bound `<!-- tinyteam-verdict:... -->`, then re-run `--plan-json` to chain up to `max_chained_steps` (default `3`) immediate handoffs (e.g., `staff` LGTM on green CI → `developer` squash-merge).

## Local Desktop Mode
Launch pending `<role>: <issue/PR title>` conversations inside your current sidebar project (`$ANTIGRAVITY_PROJECT_ID`):

```bash
python3 ~/.gemini/config/plugins/tinyteam/scripts/dispatch_events.py \
  --repo-root . \
  --project-id "${ANTIGRAVITY_PROJECT_ID:-}" \
  --launch
```

Report which roles ran or were launched (or confirm 0 pending events).
