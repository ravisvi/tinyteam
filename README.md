<p align="center">
  <img src="assets/logo.svg" alt="TinyTeam logo" width="96" />
</p>

# TinyTeam

> **Drop a tiny autonomous product & engineering team into any GitHub repository.**

TinyTeam is an open-source **Antigravity / Jetski Plugin** and **GitHub Actions harness** that wires a 6-agent product & engineering team—plus a **5-minute 0-token event dispatcher**—directly onto your GitHub Issues and Pull Requests. Every agent runs natively inside **Antigravity** (all appearing in the same project sidebar while editing inside isolated per-agent git worktrees), with serverless GitHub Actions handling CI, visual diffs, and security gates.

---

## Meet Your Tiny Team

| Role | GitHub Comment Command | Jetski Slash Command | Native Plugin Agent | Default Cadence | Model Pool |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`code_qa`** | `/code-qa` · `/tt code-qa` | `/tt-code-qa` | `tt-code-qa` | 3×/week (0-token skip if no source changes) | `Gemini Hydrogen` → `Flash` |
| **`ux_qa`** | `/ux-qa` · `/tt ux-qa` | `/tt-ux-qa` | `tt-ux-qa` | 2×/week (0-token skip if no UI changes) | `Gemini Hydrogen` → `Flash` |
| **`pm`** | `/pm` · `/tt pm` | `/tt-pm` | `tt-pm` | Weekly + on PR/slash command | `Gemini Neon High` → `Carbon` |
| **`triager`** | `/triager` · `/tt triager` | `/tt-triager` | `tt-triager` | Instant on new issues + daily sweep | `Gemini Carbon High` → `Argon` |
| **`developer`** | `/developer` · `/tt developer` | `/tt-developer` | `tt-developer` | Event-driven on approval / `/developer` | Plan: `Neon High` · Code: `Hydrogen High` |
| **`team_tuner`** | `/team-tuner` · `/tt team-tuner` | `/tt-team-tuner` | `tt-team-tuner` | Weekly (0-token skip if idle) | `Gemini Neon High` → `Carbon High` |
| **`dispatcher`** | *(polls GitHub automatically)* | `/tt-dispatch` | *(0-token Python)* | **Every 5 min (`*/5 * * * *`)** + on-demand | **0 LLM tokens** |

---

## How the Team Collaborates

```mermaid
flowchart LR
    I["New Issue (Owner or QA)"] --> T["triager (/triager)"]
    T -->|"APPROVE + /developer"| D["developer (/developer)"]
    T -->|"PUSHBACK / NEEDS_HUMAN_APPROVAL"| H["Repository Owner"]
    D -->|"PR + JUnit Report + Visual Diffs + /triager /pm"| R["triager & pm Review"]
    R --> H
    H -->|"Comment /developer, /pm, /triager on GitHub"| DISP["5-min 0-token dispatcher"]
    DISP -->|"Opens <role>: PR #N — <title> in sidebar"| R
    H -->|"Merge or human:pushback"| TT["team_tuner (Weekly)"]
    TT -->|"Track A: type:team-tuning"| T
    TT -.->|"Track B (opt-in): sanitized upstream issue"| UP["ravisvi/tinyteam"]
```

### Slash Commands on GitHub (Zero `@username` Collisions)
- **Invoke any role in any GitHub Issue or PR comment** using `/developer`, `/triager`, `/pm`, `/code-qa`, `/ux-qa`, `/team-tuner` (or `/tt <role>`). TinyTeam intentionally **never** uses `@`-mentions so GitHub never autocompletes or notifies unrelated user profiles.
- Every agent signs its GitHub comments with a hidden loop-guard marker (`<!-- tinyteam-agent:<role> -->`) and a readable persona header (`🧭 Triager`, `🛠️ Developer`, `📋 PM`, `🔍 Code QA`, `🎨 UX QA`, `🎛️ Team Tuner`).
- Mention parsing ignores persona headers, telemetry footers, fenced code blocks, `@`-mentions, and Unix paths (e.g., `` `/dev/null` ``).

### Native Calls Inside Jetski / Antigravity
You never need to type long CLI commands inside Jetski:
1. **Direct Slash Commands (Same Conversation):** Type `/tt-developer #11`, `/tt-triager`, `/tt-pm`, `/tt-code-qa`, `/tt-ux-qa`, or `/tt-team-tuner` in any Jetski chat to run that agent **directly in your current conversation** so you can iterate interactively without switching chats. (Type `/tt-dispatch` to run the 0-token GitHub event dispatcher on demand.)
2. **Native Plugin Agents:** All 6 roles (`tt-developer`, `tt-triager`, `tt-pm`, `tt-code-qa`, `tt-ux-qa`, `tt-team-tuner`) register natively as Antigravity plugin agents and subagents.
3. **Unified Project Sidebar + Descriptive Titles + Isolated Git Worktrees (Background & Scheduled Runs):** Every asynchronous agent conversation launched by the 5-minute dispatcher, `/tt-dispatch`, or scheduled automations is created inside **the same Antigravity sidebar project** (`--project-id $ANTIGRAVITY_PROJECT_ID`) with a clean, role-first title showing exactly what it is working on—no redundant project prefix (e.g., `triager: PR #12 — docs: add README`, `developer: #11 — Add README`, `pm: Weekly PRD sync`)—while executing file edits and builds inside its own isolated git worktree (`~/Desktop/Projects/.tinyteam-worktrees/<project>/<agent>`).
4. **Hands-Free 5-Minute Deduplicated Dispatcher:** Once `dispatcher` is enabled in the Antigravity **Automations** dashboard, commenting `/developer` or `/pm` on GitHub (even from mobile) wakes the full Antigravity agent inside your sidebar within ≤5 minutes at **0 LLM tokens** when idle. Multiple triggers targeting the same `(agent, issue_number)` in one poll are automatically coalesced and lockfile-serialized so an agent never double-runs on the same thread.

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

## Security, Anti-Loop & Cost Controls

All security and PR-size knobs live in a single **`security:`** block in `.tinyteam.yml`:

```yaml
security:
  max_handoffs_per_thread: 4                     # Pause agent-to-agent handoffs after 4 consecutive agent replies until a human comments
  owner_only_comment_triggers: true              # Ignore /<role> slash commands from non-owners on public repos
  require_owner_approval_for_tuner_and_external: true  # Developer NEVER auto-runs on tuner, team-tuning, or external issues without owner approval
  max_pr_files: 6                                # Open Draft PR + explicit human approval banner if exceeded
  max_pr_net_loc: 1000                           # Open Draft PR + explicit human approval banner if exceeded
  protected_paths:                               # Always require Draft PR + explicit human approval when touched
    - app/src/main/AndroidManifest.xml
```

### Built-In Safety Invariants
- **Prompt-Injection Safe by Default:** Any issue labeled `agent:team-tuner`, `type:harness-feedback`, `type:team-tuning`, or authored by an external user **never** auto-triggers `developer`—neither via label transitions nor via `/developer` agent handoffs. Explicit repository-owner approval (`github.actor == github.repository_owner` or a direct owner comment) is enforced in [`scripts/run_agent.py`](scripts/run_agent.py) and [`scripts/route_comment_event.py`](scripts/route_comment_event.py).
- **Never Auto-Merges:** `developer` always works on feature branches and opens Pull Requests (`Closes #<N>`). Oversized or protected-path changes open as **Draft PRs** with a warning banner.
- **Explicit Budget Opt-In (`$0/mo` Default):** [`templates/tinyteam.yml`](templates/tinyteam.yml) defaults to `token_budgets.monthly_budget_usd: 0.0` so no cloud LLM calls run until you explicitly set a soft monthly ceiling (e.g., `5.0`).
- **Zero-Dependency Python 3.9+ Core:** Every script in [`scripts/`](scripts/) runs on standard-library Python only—zero `pip install` fragility.

---

## Quick Start (Any Repository)

### 1. Install the Antigravity / Jetski Plugin
Clone this repository into your Antigravity plugins folder:
```bash
git clone https://github.com/ravisvi/tinyteam.git ~/.gemini/config/plugins/tinyteam
```
Then open your target repository in Antigravity and run `/tinyteam-setup` (or ask *"Set up tinyteam for this repository"*).

### 2. Provision Unified-Sidebar Antigravity Automations
Provision isolated git worktrees (`~/Desktop/Projects/.tinyteam-worktrees/<project>/<agent>`) and scheduled role automations (`code_qa`, `ux_qa`, `pm`, `triager`, `developer`, `team_tuner`)—all targeting the same Antigravity sidebar project (`$ANTIGRAVITY_PROJECT_ID`) with descriptive `<role>: <task>` conversation titles—plus the 5-minute 0-token `dispatcher`:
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
1. Copy [`templates/caller-workflow.yml`](templates/caller-workflow.yml) to `.github/workflows/tinyteam.yml` (calls TinyTeam's reusable workflows pinned to `@v0`: `reusable-ci.yml`, `reusable-agent.yml`, `reusable-router.yml`, `reusable-developer.yml`).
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
| [`agents/`](agents/) | Native Antigravity plugin agent specs & default playbooks (`code_qa.md`, `ux_qa.md`, `pm.md`, `triager.md`, `developer.md`, `team_tuner.md`) |
| [`skills/`](skills/) | Jetski slash commands (`/tinyteam-setup`, `/tinyteam-run`, `/tt-dispatch`, `/tt-developer`, `/tt-triager`, `/tt-pm`, `/tt-code-qa`, `/tt-ux-qa`, `/tt-team-tuner`) |
| [`scripts/`](scripts/) | Zero-dependency Python core (`tinyteam_config.py`, `run_agent.py`, `route_comment_event.py`, `dispatch_events.py`, `tinyteam_cli.py`, `setup_antigravity_automations.py`, `visual_diff.py`, `summarize_test_report.py`, `update_metrics_dashboard.py`, `bootstrap_github.sh`) |
| [`.github/workflows/`](.github/workflows/) | Reusable GitHub Actions workflows (`reusable-ci.yml`, `reusable-agent.yml`, `reusable-router.yml`, `reusable-developer.yml`) + self-dogfooding CI |
| [`templates/`](templates/) | Starter [`tinyteam.yml`](templates/tinyteam.yml) and [`caller-workflow.yml`](templates/caller-workflow.yml) for consumer repos |
| [`adapters/`](adapters/) | Stack-specific test & screenshot verification guides |
| [`tests/`](tests/) | Pure-stdlib unit test suite covering config, routing, security gates, visual diffs, metrics, CLI, and Antigravity setup |

---

## Local Verification (Developers & Contributors)

See [`AGENTS.md`](AGENTS.md) for repository engineering rules. Run the full syntax check, config validation, and unit test suite with zero external dependencies:

```bash
python3 -m py_compile scripts/*.py
python3 scripts/tinyteam_config.py --check .tinyteam.yml
python3 scripts/tinyteam_config.py --check templates/tinyteam.yml
python3 -m unittest discover -s tests -v
```

## License & Disclaimer

[MIT](LICENSE)

*Disclaimer: TinyTeam is a personal open-source project. All code and opinions here are my own and unrelated to my employer (Google).*
