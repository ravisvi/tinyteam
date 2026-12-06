<p align="center">
  <img src="assets/logo.svg" alt="TinyTeam logo" width="96" />
</p>

# TinyTeam

> **Drop a tiny autonomous product & engineering team into any GitHub repository.**

TinyTeam is an open-source **Antigravity Plugin** and **GitHub Actions harness** that wires a 7-agent product & engineering team—plus a **0-token event dispatcher**—directly onto your GitHub Issues and Pull Requests. Every agent runs natively inside **Antigravity** (either 24/7 via Remote Cloud Triggers or locally in isolated per-agent git worktrees), with serverless GitHub Actions handling clean-room CI, visual diffs, and security gates.

---

## Meet Your Tiny Team

| Role | GitHub Comment Command | Antigravity Slash Command | Native Plugin Agent | Default Cadence | Model Tier (Configurable) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`code_qa`** | `/code-qa` · `/tt code-qa` | `/tt-code-qa` | `tt-code-qa` | 3×/week (0-token skip if no source changes) | Coding / Fast failover pool |
| **`ux_qa`** | `/ux-qa` · `/tt ux-qa` | `/tt-ux-qa` | `tt-ux-qa` | Conditional UI PRs + 2×/week sweep | Coding / Fast failover pool |
| **`pm`** | `/pm` · `/tt pm` | `/tt-pm` | `tt-pm` | Conditional user-facing PRs + weekly PRD sync | Planning / Reasoning pool |
| **`triager`** | `/triager` · `/tt triager` | `/tt-triager` | `tt-triager` | Issue intake & prioritization ONLY (never PR reviews) | Planning / Reasoning pool |
| **`staff`** | `/staff` · `/tt staff` | `/tt-staff` | `tt-staff` | Ready, CI-green PRs + `size:M/L` design plans | Staff / Reasoning pool |
| **`developer`** | `/developer` · `/tt developer` | `/tt-developer` | `tt-developer` | Event-driven on approval, review feedback, or merge | Plan: Reasoning · Code: Coding pool |
| **`team_tuner`** | `/team-tuner` · `/tt team-tuner` | `/tt-team-tuner` | `tt-team-tuner` | Weekly (learns from owner reviews, 0-token skip if idle) | Planning / Reasoning pool |
| **`dispatcher`** | *(polls GitHub automatically)* | `/tt-dispatch` | *(0-token Python)* | Configurable cron (0-token early exit when idle) | **0 LLM tokens** |

---

## How the Team Collaborates

```mermaid
flowchart LR
    I["New Issue (Owner or QA)"] --> T["triager (/triager — intake only)"]
    T -->|"APPROVE + /developer"| D["developer (/developer)"]
    T -->|"PUSHBACK / NEEDS_HUMAN_APPROVAL"| H["Repository Owner"]
    D -->|"PR + Green CI"| S1["Conditional Stage 1: pm & ux_qa (UI/user-facing only)"]
    S1 --> ST["Stage 2: staff (/staff — architecture LGTM)"]
    ST -->|"LGTM + Green CI"| D
    H -->|"Approve PR or comment /<role>"| DISP["0-token dispatcher"]
    DISP --> D
    H -->|"Merge or human:pushback"| TT["team_tuner (Weekly — trains staff/dev)"]
    TT -->|"Track A: type:team-tuning"| T
    TT -.->|"Track B (opt-in): sanitized upstream issue"| UP["ravisvi/tinyteam"]
```

### Slash Commands on GitHub (Zero `@username` Collisions)
- **Invoke any role in any GitHub Issue or PR comment** using `/developer`, `/staff`, `/triager`, `/pm`, `/code-qa`, `/ux-qa`, `/team-tuner` (or `/tt <role>`). TinyTeam intentionally **never** uses `@`-mentions so GitHub never autocompletes or notifies unrelated user profiles.
- Every agent signs its GitHub comments with a hidden loop-guard marker and a readable persona header (`🧭 Triager`, `🏛️ Staff`, `🛠️ Developer`, `📋 PM`, `🔍 Code QA`, `🎨 UX QA`, `🎛️ Team Tuner`).
- PR reviewers (`staff`, `pm`, `ux_qa`) also emit a commit-bound verdict marker (`<!-- tinyteam-verdict:{"agent":"staff","sha":"...","verdict":"LGTM"} -->`) tied to the latest PR commit SHA.
- Mention parsing ignores persona headers, telemetry footers, fenced code blocks, `@`-mentions, and Unix paths (e.g., `` `/dev/null` ``).

### Native Calls Inside Antigravity
You never need to type long CLI commands inside Antigravity:
1. **Direct Slash Commands (Same Conversation):** Type `/tt-developer #11`, `/tt-staff`, `/tt-triager`, `/tt-pm`, `/tt-code-qa`, `/tt-ux-qa`, or `/tt-team-tuner` in any Antigravity chat to run that agent **directly in your current conversation** so you can iterate interactively without switching chats. (Type `/tt-dispatch` to run the 0-token GitHub event dispatcher on demand.)
2. **Native Plugin Agents:** All 7 roles (`tt-developer`, `tt-staff`, `tt-triager`, `tt-pm`, `tt-code-qa`, `tt-ux-qa`, `tt-team-tuner`) register natively as Antigravity plugin agents and subagents.
3. **Unified Project Sidebar + Descriptive Titles + Isolated Git Worktrees (Background & Scheduled Runs):** Every asynchronous agent conversation launched by the dispatcher, `/tt-dispatch`, or scheduled automations is created inside **the same Antigravity sidebar project** with a clean, role-first title showing exactly what it is working on (e.g., `staff: PR #12 — docs: add README`, `developer: #11 — Add README`, `pm: Weekly PRD sync`), while executing file edits and builds inside its own isolated git worktree.
4. **Hands-Free Deduplicated Dispatcher:** Commenting `/developer`, `/staff`, or `/pm` on GitHub (even from mobile) wakes the full Antigravity agent at **0 LLM tokens** when idle. Multiple triggers targeting the same `(agent, issue_number)` in one poll are automatically coalesced and lockfile-serialized so an agent never double-runs on the same thread.

---

## Per-Project Team Personalization (`.tinyteam/agents/`)

Every repository has its own architecture, conventions, and review style. `team_tuner` improves your team across **two tracks**:

1. **Track A — Local Playbook Personalization (Always Active):**
   - Each project can override any role's instructions by adding `.tinyteam/agents/<role>.md` (e.g., `.tinyteam/agents/developer.md`). Both the Antigravity automations and dispatcher check `.tinyteam/agents/<role>.md` before falling back to TinyTeam's shared defaults in [`agents/`](agents/).
   - Weekly, `team_tuner` inspects real human pushbacks and PR review comments in your repo and opens a `type:team-tuning` + `state:needs-human-approval` issue tagging `/triager /pm`.
   - `triager` and `pm` evaluate whether the proposed playbook tweak is sound.
   - Only after **you (the repository owner)** explicitly approve (`state:approved` or replying `/developer`) does `developer` open a PR updating `.tinyteam/agents/<role>.md`.
2. **Track B — Opt-In Upstream Harness Feedback (`upstream_feedback.enabled: true`):**
   - Disabled by default (`false`). When enabled, `team_tuner` strips all private code, secrets, and repo-specific details and files at most 2 sanitized harness improvement issues/week on `upstream_feedback.target_repo` (strictly owner-gated upstream as well).

---

## Autonomy Modes, Security & Cost Controls

Configure how autonomous your repo is via `autonomy:`, `pr_review:`, `schedules:`, and `security:` in `.tinyteam.yml`:

```yaml
autonomy:
  # supervised (default) | auto_iterate | autonomous
  mode: supervised
  owner_issues_skip_pre_triage: false
  developer_owns_merge: false
  continue_queue_after_merge: false
  max_review_cycles: 3

pr_review:
  pm_on_user_facing: true
  pm_paths: ["**/ui/**", "**/res/**", "docs/PRD.md"]
  ux_qa_paths: ["**/ui/**", "**/res/**", "**/snapshots/**"]
  code_qa_on_pr_paths: []
  require_staff_lgtm_before_merge: true

security:
  max_handoffs_per_thread: 4                     # Round-based cap (parallel distinct reviewers = 1 round)
  owner_only_comment_triggers: true              # Ignore /<role> slash commands from non-owners on public repos
  require_owner_approval_for_tuner_and_external: true  # Developer NEVER auto-runs on tuner, team-tuning, or external issues without owner approval
  max_pr_files: 6                                # Production-only file limit (excludes pr_limit_exclude_globs)
  max_pr_net_loc: 1000                           # Open Draft PR + explicit human approval banner if exceeded
  pr_limit_exclude_globs:                        # Tests & golden PNGs never trigger false-positive Draft PRs
    - "**/test/**"
    - "**/tests/**"
    - "**/snapshots/**"
    - "**/*.png"
  protected_paths:                               # Always require Draft PR + explicit human approval when touched
    - app/src/main/AndroidManifest.xml

schedules: {}                                    # Optional per-role 5-field cron overrides
```

| Mode | Issue Intake | Review Loop | Merge Ownership | Human Gate |
| :--- | :--- | :--- | :--- | :--- |
| **`supervised`** *(default)* | `triager` gates all issues | Single-pass review | Human merges every PR | Every PR |
| **`auto_iterate`** | `triager` gates (owner fast-tracked) | Multi-round revision loop | Human merges after LGTM | Merge + risk triggers |
| **`autonomous`** | Owner non-backlog issues skip pre-triage | Multi-round conditional review loop | `developer` owns merge after LGTM + green CI | Risk-only (`protected_paths`, oversized production diff, `team_tuner`/external issues, `> max_review_cycles`) |

### Built-In Safety & Signal Invariants
- **Prompt-Injection Safe by Default:** Any issue labeled `agent:team-tuner`, `type:harness-feedback`, `type:team-tuning`, `scope:backlog`, or authored by an external user **never** auto-triggers `developer` or auto-merges—even in `autonomous` mode.
- **Production-Only PR Limits:** `security.pr_limit_exclude_globs` excludes tests and snapshot PNGs from `max_pr_files`, while `security.protected_paths` is always enforced against every changed file.
- **Round-Based Loop Breaker:** Parallel reviews from distinct roles (`pm` + `ux_qa`) count as one round instead of prematurely hitting `max_handoffs_per_thread`.
- **Scannable, High-Signal Output:** Every agent playbook enforces a 1-line TL;DR/Verdict followed by 3–5 short bullets (zero prose walls; verbose logs go inside `<details>`).
- **Zero-Token Telemetry & Loop-Health Dashboard:** `update_metrics_dashboard.py --update-dashboard-issue` refreshes the pinned `tinyteam:dashboard` issue across both issues and PRs (ignoring signed `<!-- tinyteam-agent:* -->` comments as human comments, crediting authoring roles ahead of reviewer labels, reporting Loop Health diagnostics, and preserving stateless `<!-- tinyteam-watermarks:... -->`).
- **Explicit Budget Opt-In (`$0/mo` Default):** [`templates/tinyteam.yml`](templates/tinyteam.yml) defaults to `token_budgets.monthly_budget_usd: 0.0` so no cloud REST LLM calls run until you explicitly raise it.
- **Zero-Dependency Python 3.9+ Core:** Every script in [`scripts/`](scripts/) runs on standard-library Python only—zero `pip install` fragility.

---

## Quick Start (Any Repository)

### 1. Install the Antigravity Plugin
Clone this repository into your Antigravity plugins folder:
```bash
git clone https://github.com/ravisvi/tinyteam.git ~/.gemini/config/plugins/tinyteam
```
Then open your target repository in Antigravity and run `/tinyteam-setup` (or ask *"Set up tinyteam for this repository"*).

### 2. Provision Unified-Sidebar Antigravity Automations
Provision isolated git worktrees and scheduled role automations (`code_qa`, `ux_qa`, `pm`, `triager`, `staff`, `developer`, `team_tuner`)—all targeting the same Antigravity sidebar project with descriptive `<role>: <task>` conversation titles—plus the 0-token `dispatcher`:
```bash
python3 ~/.gemini/config/plugins/tinyteam/scripts/setup_antigravity_automations.py \
  --repo-root /path/to/your-repo \
  --project-id "$ANTIGRAVITY_PROJECT_ID" \
  --timezone America/Los_Angeles
```
Then enable the automations you want in the Antigravity **Automations Dashboard**.

#### On-Demand CLI Commands
```bash
# Check prioritized issue queues, model routing, and monthly spend
python3 ~/.gemini/config/plugins/tinyteam/scripts/tinyteam_cli.py status --repo-root .

# 0-token poll for new issues & /<role> slash commands (add --launch to wake Antigravity conversations in your sidebar)
python3 ~/.gemini/config/plugins/tinyteam/scripts/tinyteam_cli.py dispatch --repo-root . --launch

# Directly launch any agent conversation in your current Antigravity sidebar project
python3 ~/.gemini/config/plugins/tinyteam/scripts/dispatch_events.py --repo-root . --launch-agent developer --issue 11
```

### 3. Enable Serverless Cloud CI & Gates (GitHub Actions)
1. Copy [`templates/caller-workflow.yml`](templates/caller-workflow.yml) to `.github/workflows/tinyteam.yml` (calls TinyTeam's reusable workflows pinned to `@v0`).
2. Add GitHub Secrets in **Settings → Secrets and variables → Actions**:
   - `GEMINI_API_KEY` — Gemini API key for cloud runs.
   - `TINYTEAM_PAT` — Fine-grained PAT (`Issues`, `Pull Requests`, `Contents`, `Workflows`) so label transitions & comments trigger downstream workflows and CI checks.
   - `ANTHROPIC_API_KEY` *(optional)* — Claude failover models.
   - `TINYTEAM_UPSTREAM_PAT` *(optional, opt-in only)* — Only if `upstream_feedback.enabled: true`.
3. Bootstrap GitHub labels & starter milestones:
   ```bash
   bash ~/.gemini/config/plugins/tinyteam/scripts/bootstrap_github.sh <owner>/<repo>
   ```

---

## Stack Adapters

- **[`adapters/android-compose-robolectric/`](adapters/android-compose-robolectric/README.md)** *(shipped in `v0.1`)*: Hardware-accelerated JVM Robolectric Compose golden screenshots + semantics checks on free Linux GitHub Actions runners (JDK 21, zero Android Emulator or KVM required).
- **[`adapters/python-unittest/`](adapters/python-unittest/README.md)** *(shipped in `v0.1`)*: Pure stdlib Python unit testing (dogfooded on `ravisvi/tinyteam` itself).
- **Coming next (PRs welcome!):** `web-playwright`, `ios-xcuitest`, `node-vitest`.

---

## Repository Layout

| Path | Purpose |
| :--- | :--- |
| [`agents/`](agents/) | Native Antigravity plugin agent specs & default playbooks |
| [`skills/`](skills/) | Antigravity slash commands (`/tinyteam-setup`, `/tinyteam-run`, `/tt-dispatch`, `/tt-*`) |
| [`scripts/`](scripts/) | Zero-dependency Python core (routing, dispatching, visual diffs, metrics, CLI, automation setup) |
| [`.github/workflows/`](.github/workflows/) | Reusable GitHub Actions workflows & self-dogfooding CI |
| [`templates/`](templates/) | Starter [`tinyteam.yml`](templates/tinyteam.yml) and [`caller-workflow.yml`](templates/caller-workflow.yml) for consumer repos |
| [`adapters/`](adapters/) | Stack-specific test & screenshot verification guides |
| [`tests/`](tests/) | Pure-stdlib unit test suite |

---

## Local Verification (Developers & Contributors)

See [`AGENTS.md`](AGENTS.md) for repository engineering rules. Run the full syntax check, config validation, and unit test suite with zero external dependencies:

```bash
python3 -m py_compile scripts/*.py
python3 scripts/tinyteam_config.py --check .tinyteam.yml
python3 scripts/tinyteam_config.py --check templates/tinyteam.yml
python3 -m unittest discover -s tests -v
```

---

## License & Disclaimer

[MIT](LICENSE)

*This is a personal project. The views, code, and opinions expressed here are my own and do not represent those of my current or past employers.*
