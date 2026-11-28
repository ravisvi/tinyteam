# TinyTeam

> **Drop a tiny autonomous product & engineering team into any GitHub repository.**

TinyTeam is an open-source **Antigravity / Jetski Plugin** and **GitHub Actions harness** that wires a disciplined 5-agent team (plus an opt-in weekly `team_tuner` agent) directly onto your GitHub Issues and Pull Requests—running unattended on serverless GitHub Actions even when your laptop lid is closed.

---

## Meet Your Tiny Team

| Agent | Role | Default Cadence | Model Tier Strategy |
| :--- | :--- | :--- | :--- |
| **`code_qa`** | Finds software, concurrency, persistence, and guardrail bugs with repro steps | 3×/week (0-token skip if no source changes) | Economical scanner (`Hydrogen Med` / `Flash`) |
| **`ux_qa`** | Audits rendered UI screenshots + semantics trees for layout & UX bugs | 2×/week (0-token skip if no UI changes) | Economical scanner (`Hydrogen Med` / `Flash`) |
| **`pm`** | Syncs your PRD into GitHub Feature Requests & flags high-utility usability gaps | Weekly (low-noise; 0 issues allowed) | Flagship planner (`Neon High` / `Pro`) |
| **`triager`** | Skeptical Staff Engineer + PM gatekeeper that verifies issues & weeds out false positives | Event-driven on `state:needs-triage` | High-reasoning verifier (`Carbon High` / `Pro`) |
| **`developer`** | Plans complex/FR work, implements fixes + unit/regression/UI tests, attaches test reports & Before/After visual diffs, and opens PRs | Event-driven on `state:approved` | 2-Stage: Plan (`Neon High`) → Code (`Hydrogen High` / `Opus Med`) |
| **`team_tuner`** | Reviews human pushbacks & PR feedback to tune your project's `.tinyteam/agents/` playbooks (and optionally reports sanitized harness feedback upstream) | Weekly (0-token skip if idle) | Flagship synthesizer (`Neon High` → `Carbon High`) |

---

## Role Tagging, Handoffs & Project Personalization

- **Tag any agent on any Issue or PR:** Mention `@tt-triager`, `@tt-developer`, `@tt-pm`, `@tt-code-qa`, `@tt-ux-qa`, or `@tt-team-tuner` (or slash commands `/triager`, `/developer`, `/pm`, `/code-qa`, `/ux-qa`, `/team-tuner`). Every agent signs its comments with its role banner (`🧭 Triager`, `🛠️ Developer`, `📋 PM`, etc.).
- **Chained Event Flow:** New issue → `triager` analyzes & tags `@tt-developer` when safe to approve → `developer` opens a PR tagging `@tt-triager @tt-pm` → you reply tagging any role to request changes or new FRs.
- **Per-Project Team Personalization (`.tinyteam/agents/<role>.md`):** `team_tuner` audits your repo's real PR review comments and pushbacks, opening `type:team-tuning` proposals (`state:needs-human-approval`) reviewed by `triager` + `pm`. Once you approve, `developer` updates `.tinyteam/agents/<role>.md` in your repo—overriding TinyTeam's defaults so your team adapts to your codebase over time.
- **Unified `security:` Config:** All guardrails live in one `security:` block in `.tinyteam.yml` (`max_handoffs_per_thread`, `owner_only_comment_triggers`, `require_owner_approval_for_tuner_and_external`, `max_pr_files`, `max_pr_net_loc`, `protected_paths`).

---

## Core Design Principles

- **GitHub Labels as the State Machine:** No custom database or always-on VM. Issues move cleanly through `state:needs-triage` → `state:approved` / `state:pushback` / `state:needs-human-approval` → `state:pr-open`.
- **Zero-Dependency Python Core:** All diffing, JUnit reporting, token accounting, and cloud orchestration scripts (`scripts/`) run on pure Python 3.9+ stdlib—zero `pip install` fragility.
- **Cost & Noise Controls Built In:**
  - **Diff-aware 0-token skips** when nothing changed.
  - **Monthly soft budget cap** (defaults to `\$0/mo` so adopters explicitly opt into spend).
  - **Built-in Token & Human-Effectiveness Dashboard** tracking per-agent tokens, estimated USD, `triager` precision, human pushbacks, and human-commented PR rates.
- **Prompt-Injection Safe by Default:**
  - `developer` never auto-merges PRs and opens a **Draft PR + Explicit Approval Banner** when a change exceeds your `.tinyteam.yml` thresholds (default: `> 6 files`, `> 1,000 net LOC`, or protected paths).
  - Any `type:harness-feedback`, `agent:team-tuner`, or external-user issue **never** triggers `developer` automatically—explicit repository-owner approval (`github.actor == github.repository_owner`) is enforced at the workflow level.

---

## Quick Start (Any Repository)

### 1. Install the Antigravity / Jetski Plugin
Clone or symlink this repo into your Antigravity plugins folder:
```bash
git clone https://github.com/ravisvi/tinyteam.git ~/.gemini/config/plugins/tinyteam
```
Then open any repository in Antigravity and ask:
> *"Set up tinyteam for this repository."*

The bundled `tinyteam-setup` skill detects your stack, generates `.tinyteam.yml`, bootstraps GitHub labels & milestones, and adds a thin `.github/workflows/tinyteam.yml` calling TinyTeam's reusable GitHub Actions workflows.

### 2. Add GitHub Secrets in Your Repo
In **Settings → Secrets and variables → Actions**:
- `GEMINI_API_KEY` — Gemini API key for cloud runs.
- `TINYTEAM_PAT` — Fine-grained PAT scoped to your repo (`Issues`, `Pull Requests`, `Contents`, `Workflows`) so agent label transitions trigger downstream workflows and CI checks.
- `ANTHROPIC_API_KEY` *(optional)* — For Claude failover models.
- `TINYTEAM_UPSTREAM_PAT` *(optional, opt-in only)* — Only if you enable `upstream_feedback.enabled: true` for `team_tuner`.

### 3. Bootstrap GitHub Labels & Milestones
```bash
bash ~/.gemini/config/plugins/tinyteam/scripts/bootstrap_github.sh <owner>/<repo>
```

---

## Stack Adapters

- **`adapters/android-compose-robolectric/`** *(shipped in `v0.1`)*: Hardware-accelerated JVM Robolectric Compose golden screenshots + semantics checks—runs on free Linux GitHub Actions runners with zero Android Emulator or KVM!
- **`adapters/python-unittest/`** *(shipped in `v0.1`)*: Pure stdlib Python unit testing (dogfooded on `tinyteam` itself).
- **Coming next (PRs welcome!):** `web-playwright`, `ios-xcuitest`, `node-vitest`.

---

## Local Verification (Developers & Contributors)

Run TinyTeam's full unit test suite with zero external dependencies:
```bash
python3 -m unittest discover -s tests -v
```

## License

[MIT](LICENSE)
