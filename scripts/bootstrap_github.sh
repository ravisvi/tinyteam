#!/usr/bin/env bash
# Idempotently bootstrap TinyTeam labels and milestones on any GitHub repository.
# Usage: bash scripts/bootstrap_github.sh <owner/repo>

set -euo pipefail

if [[ $# -lt 1 ]]; then
  echo "Usage: $0 <owner/repo>" >&2
  exit 1
fi

REPO="$1"

create_label() {
  local name="$1"
  local color="$2"
  local desc="$3"
  gh label create "$name" --repo "$REPO" --color "$color" --description "$desc" --force >/dev/null
  echo "  ✓ label: $name"
}

echo "Bootstrapping TinyTeam labels on $REPO..."

# Origin labels
create_label "agent:code-qa" "1D76DB" "Filed by TinyTeam code_qa agent"
create_label "agent:ux-qa" "5319E7" "Filed by TinyTeam ux_qa agent"
create_label "agent:pm" "0E8A16" "Filed by TinyTeam pm agent"
create_label "agent:triager" "FBCA04" "Triaged by TinyTeam triager agent"
create_label "agent:staff" "6F42C1" "Architecture-reviewed by TinyTeam staff agent"
create_label "agent:developer" "0052CC" "Implemented by TinyTeam developer agent"
create_label "agent:team-tuner" "D93F0B" "Weekly sanitized harness feedback from TinyTeam team_tuner agent"

# Type labels
create_label "type:bug" "B60205" "Verified software bug"
create_label "type:ux" "A2EEEF" "UI, visual, or accessibility defect"
create_label "type:feature-request" "1D76DB" "PRD feature or high-utility usability request"
create_label "type:team-tuning" "F97316" "Local .tinyteam/agents/ team personalization proposal (requires owner approval)"
create_label "type:harness-feedback" "E99695" "Upstream TinyTeam harness improvement (requires owner approval)"

# Scope labels
create_label "scope:current" "0E8A16" "Active release scope eligible for developer PRs"
create_label "scope:backlog" "CFD3D7" "Future roadmap item tracked on board (held out of developer)"

# Lifecycle state machine labels
create_label "state:needs-triage" "FBCA04" "Awaiting TinyTeam triager verification"
create_label "state:approved" "0E8A16" "Approved for TinyTeam developer implementation"
create_label "state:pushback" "D93F0B" "Pushed back by triager (open 7d for human override)"
create_label "state:needs-human-approval" "B60205" "Oversized, protected, or retro/external change needing owner approval"
create_label "state:in-progress" "5319E7" "Currently being implemented by developer agent"
create_label "state:pr-open" "006B75" "Pull request opened and awaiting human merge"

# Human feedback & size labels
create_label "human:pushback" "E11D48" "Human rejected or pushed back on agent output"
create_label "human:override" "F59E0B" "Human overruled triager verdict"
create_label "size:S" "C2E0C6" "Small scoped change (skips Stage 1 planning)"
create_label "size:M" "FEF2C0" "Medium scoped change (uses 2-stage Plan -> Code)"
create_label "size:L" "F9D0C4" "Large change (uses 2-stage Plan -> Code; check approval limits)"

# Priority & housekeeping labels
create_label "priority:P0" "B60205" "Critical / owner-blocking priority (worked first)"
create_label "priority:P1" "D93F0B" "High priority (owner-raised features & important bugs)"
create_label "priority:P2" "FBCA04" "Normal priority (improvements & minor fixes)"
create_label "tinyteam:dashboard" "1D76DB" "Pinned TinyTeam telemetry & effectiveness dashboard (skipped by triager)"

echo "Bootstrapping milestones on $REPO..."
EXISTING_MILESTONES=$(gh api "repos/$REPO/milestones?state=all" --jq '.[].title')
for title in "v0-polish" "v1-roadmap" "v2-future"; do
  if ! grep -Fqx "$title" <<< "$EXISTING_MILESTONES"; then
    gh api "repos/$REPO/milestones" -f title="$title" >/dev/null
    echo "  ✓ milestone: $title"
  else
    echo "  • milestone exists: $title"
  fi
done

echo "Done! TinyTeam labels and milestones are ready on $REPO."
