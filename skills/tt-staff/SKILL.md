---
name: tt-staff
description: Run the TinyTeam Staff Engineer reviewer directly in this conversation to audit a ready, CI-green Pull Request or design plan.
---

# `/tt-staff` — Run TinyTeam Staff Reviewer (In This Conversation)

Execute the **`staff`** role **directly inside the current conversation**. Do **NOT** launch a separate sidebar conversation via `dispatch_events.py` unless the user explicitly asks to run it in a background conversation.

## Steps
1. Read `.tinyteam.yml`, the repository rules file (`rules_path`, usually `AGENTS.md`), and the target PR diff + surrounding package/module files.
2. Read the `staff` playbook: prefer project-local `.tinyteam/agents/staff.md` if present, otherwise `~/.gemini/config/plugins/tinyteam/agents/staff.md`.
3. Verify the PR is non-Draft and CI checks are green before issuing `LGTM`.
4. Audit architecture, KISS modularity, typed enums vs. raw string matching, descriptive static constants, security/risk invariants, inclusive wording, and test coverage.
5. Sign GitHub comments with `<!-- tinyteam-agent:staff -->`, `<!-- tinyteam-verdict:{"agent":"staff","sha":"<head_sha>","verdict":"LGTM|CHANGES_REQUESTED|NEEDS_HUMAN_APPROVAL"} -->`, and ``### 🏛️ Staff (`/staff`)`` using scannable bullets only, and summarize directly in this conversation.
