<p align="center">
  <img src="assets/logo.svg" alt="TinyTeam logo" width="96" />
</p>

# TinyTeam

> **Drop a tiny autonomous product & engineering team into any GitHub repository.**

TinyTeam is an open-source **Antigravity / Jetski Plugin** and **GitHub Actions harness** that wires a 6-agent product & engineering team—plus a **0-token hourly event dispatcher**—directly onto your GitHub Issues and Pull Requests. Run it unattended on serverless GitHub Actions, inside isolated per-agent Antigravity workspaces, or on demand from the CLI.

---

## Meet Your Tiny Team

| Role | Mention / Slash Tag | Responsibility | Default Cadence | Model Pool |
| :--- | :--- | :--- | :--- | :--- |
| **`code_qa`** | `@tt-code-qa` · `/code-qa` | Audits commits & code slices for logic, concurrency, persistence, and guardrail bugs with repro steps | 3×/week (0-token skip if no source changes) | `Gemini Hydrogen` → `Flash` |
| **`ux_qa`** | `@tt-ux-qa` · `/ux-qa` | Inspects rendered UI screenshots, pixel diffs, and semantics assertions for layout & accessibility defects | 2×/week (0-token skip if no UI changes) | `Gemini Hydrogen` → `Flash` |
| **`pm`** | `@tt-pm` · `/pm` | Syncs your PRD into GitHub Feature Requests, reviews PRs for product/UX fit, and handles interactive `@tt-pm` requests | Weekly + on PR/mention | `Gemini Neon High` → `Carbon` |
| **`triager`** | `@tt-triager` · `/triager` | Skeptical Staff Engineer + PM gatekeeper: verifies new/owner issues, assigns `P0`/`P1`/`P2`, filters false positives, and reviews PRs | Instant on new issues + daily sweep | `Gemini Carbon High` → `Argon` |
| **`developer`** | `@tt-developer` · `/developer` | 2-stage Plan → Code engineer: implements `state:approved` issues in isolated branches with tests & Before/After visual diffs, then opens PRs | Event-driven on approval / `@tt-developer` | Plan: `Neon High` · Code: `Hydrogen High` |
| **`team_tuner`** | `@tt-team-tuner` · `/team-tuner` | Reviews human pushbacks & PR feedback weekly to personalize local `.tinyteam/agents/` playbooks (plus opt-in upstream harness feedback) | Weekly (0-token skip if idle) | `Gemini Neon High` → `Carbon High` |
| **`dispatcher`** | *(local automation)* | 0-token GitHub poller that wakes the right `<project>:<agent>` Antigravity workspace for new issues & `@tt-<role>` / `/<role>` comments | Hourly (`:00`) + on-demand | **0 LLM tokens** (pure Python) |

---

## How the Team Collaborates

```mermaid
flowchart LR
    I["New Issue (Owner or QA)"] --> T["triager (@tt-triager)"]
    T -->|"APPROVE + @tt-developer"| D["developer (@tt-developer)"]
    T -->|"PUSHBACK / NEEDS_HUMAN_APPROVAL"| H["Repository Owner"]
    D -->|"PR + JUnit Report + Visual Diffs + @tt-triager @tt-pm"| R["triager & pm Review"]
    R --> H
    H -->|"Reply @tt-developer / @tt-pm / etc."| R
    H -->|"Merge or human:pushback"| TT["team_tuner (Weekly)"]
    TT -->|"Track A: type:team-tuning"| T
    TT -.->|"Track B (opt-in): sanitized upstream issue"| UP["ravisvi/tinyteam"]
```

### Role Tagging & Signed Personas
- **Mention any agent on any Issue or PR** with `@tt-triager`, `@tt-developer`, `@tt-pm`, `@tt-code-qa`, `@tt-ux-qa`, or `@tt-team-tuner` (or slash aliases `/triager`, `/developer`, `/dev`, `/pm`, `/code-qa`, `/ux-qa`, `/team-tuner`).
- Every agent signs its GitHub comments with a machine-readable loop-guard marker (`<!-- tinyteam-agent:<role> -->`) and a clear persona banner (`🧭 Triager`, `🛠️ Developer`, `📋 PM`, `🔍 Code QA`, `🎨 UX QA`, `🎛️ Team Tuner`) so threads stay easy to scan even when posting through one PAT or bot identity.
- Mention parsing automatically ignores persona headers, telemetry footers, fenced code blocks, and Unix paths (e.g., `` `/dev/null` ``).

---

## Per-Project Team Personalization (`.tinyteam/agents/`)

Every repository has its own architecture, conventions, and review style. `team_tuner` improves your team across **two tracks**:

1. **Track A — Local Playbook Personalization (Always Active):**
   - Each project can override any role's instructions by adding `.tinyteam/agents/<role>.md` (e.g., `.tinyteam/agents/developer.md`). Both the Antigravity automations and local dispatcher check `.tinyteam/agents/<role>.md` before falling back to TinyTeam's shared defaults in [`agents/`](agents/).
   - Weekly, `team_tuner` inspects real human pushbacks and PR review comments in your repo and opens a `type:team-tuning` + `state:needs-human-approval` issue tagging `@tt-triager @tt-pm`.
   - `triager` and `pm` evaluate whether the proposed playbook tweak is sound.
   - Only after **you (the repository owner)** explicitly approve (`state:approved` or replying `@tt-developer`) does `developer` open a PR updating `.tinyteam/agents/<role>.md`.
2. **Track B — Opt-In Upstream Harness Feedback (`upstream_feedback.enabled: true`):**
   - Disabled by default (`false`). When enabled, `team_tuner` strips all private code, secrets, and repo-specific details and files at most 2 sanitized harness improvement issues/week on `upstream_feedback.target_repo` (strictly owner-gated upstream as well).

---

## Security, Anti-Loop & Cost Controls

All security and PR-size knobs live in a single **`security:`** block in `.tinyteam.yml`:

```yaml
security:
  max_handoffs_per_thread: 4                     # Pause agent-to-agent handoffs after 4 consecutive agent replies until a human comments
  owner_only_comment_triggers: true              # Ignore @tt-* / /<role> mentions from non-owners on public repos
  require_owner_approval_for_tuner_and_external: true  # Developer NEVER auto-runs on tuner, team-tuning, or external issues without owner approval
  max_pr_files: 6                                # Open Draft PR + explicit human approval banner if exceeded
  max_pr_net_loc: 1000                           # Open Draft PR + explicit human approval banner if exceeded
  protected_paths:                               # Always require Draft PR + explicit human approval when touched
    - app/src/main/AndroidManifest.xml
```

### Built-In Safety Invariants
- **Prompt-Injection Safe by Default:** Any issue labeled `agent:team-tuner`, `type:harness-feedback`, `type:team-tuning`, or authored by an external user **never** auto-triggers `developer`—neither via label transitions nor via `@tt-developer` agent handoffs. Explicit repository-owner approval (`github.actor == github.repository_owner` or a direct owner comment) is enforced in [`scripts/run_agent.py`](scripts/run_agent.py) and [`scripts/route_comment_event.py`](scripts/route_comment_event.py).
- **Never Auto-Merges:** `developer` always works on feature branches and opens Pull Requests (`Closes #<N>`). Oversized or protected-path changes open as **Draft PRs** with a warning banner.
- **Explicit Budget Opt-In (`$0/mo` Default):** [`templates/tinyteam.yml`](templates/tinyteam.yml) defaults to `token_budgets.monthly_budget_usd: 0.0` so no cloud LLM calls run until you explicitly set a soft monthly ceiling (e.g., `5.0`).
- **Zero-Dependency Python 3.9+ Core:** Every script in [`scripts/`](scripts/) (YAML config parser, pure-Python PNG pixel diffing, JUnit summarizer, mention router, dispatcher, and metrics dashboard) runs on standard-library Python only—zero `pip install` fragility.

---

## Quick Start (Any Repository)

### 1. Install the Antigravity / Jetski Plugin
Clone this repository into your Antigravity plugins folder:
```bash
git clone https://github.com/ravisvi/tinyteam.git ~/.gemini/config/plugins/tinyteam
```
Then open your target repository in Antigravity and ask:
> *"Set up tinyteam for this repository."*

The bundled [`tinyteam-setup`](skills/tinyteam-setup/SKILL.md) skill detects your stack, generates `.tinyteam.yml`, wires `.github/workflows/tinyteam.yml`, bootstraps GitHub labels & milestones, and provisions isolated per-agent workspaces.

### 2. Run Locally & in Antigravity IDE (Isolated Per-Agent Workspaces)
Provision isolated git worktrees (`~/Desktop/Projects/.tinyteam-worktrees/<project>/<agent>`) and scheduled `<project>:<agent_name>` automations—including the hourly 0-token `<project>:dispatcher`:
```bash
python3 ~/.gemini/config/plugins/tinyteam/scripts/setup_antigravity_automations.py \
  --repo-root /path/to/your-repo \
  --timezone America/Los_Angeles
```
Then toggle the automations you want on in the Antigravity **Automations Dashboard**.

#### On-Demand CLI Commands
```bash
# Check prioritized issue queues, model routing, and monthly spend
python3 ~/.gemini/config/plugins/tinyteam/scripts/tinyteam_cli.py status --repo-root .

# 0-token check for untriaged issues & @tt-<role> / /<role> mentions (add --launch to wake Antigravity conversations)
python3 ~/.gemini/config/plugins/tinyteam/scripts/tinyteam_cli.py dispatch --repo-root .

# Immediately triage untriaged and owner-raised issues (P0 -> P1 -> P2)
python3 ~/.gemini/config/plugins/tinyteam/scripts/tinyteam_cli.py run triager --repo-root .
```

### 3. Enable Serverless Cloud Automation (GitHub Actions)
1. Copy [`templates/caller-workflow.yml`](templates/caller-workflow.yml) to `.github/workflows/tinyteam.yml` (calls TinyTeam's reusable workflows pinned to `@v0`: `reusable-ci.yml`, `reusable-agent.yml`, `reusable-router.yml`, `reusable-developer.yml`).
2. Add GitHub Secrets in **Settings → Secrets and variables → Actions**:
   - `GEMINI_API_KEY` — Gemini API key for cloud runs.
   - `TINYTEAM_PAT` — Fine-grained PAT (`Issues`, `Pull Requests`, `Contents`, `Workflows`) so agent label transitions & comments trigger downstream workflows and CI checks.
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
| [`agents/`](agents/) | Default role playbooks (`code_qa.md`, `ux_qa.md`, `pm.md`, `triager.md`, `developer.md`, `team_tuner.md`) |
| [`scripts/`](scripts/) | Zero-dependency Python core (`tinyteam_config.py`, `run_agent.py`, `route_comment_event.py`, `dispatch_events.py`, `tinyteam_cli.py`, `setup_antigravity_automations.py`, `visual_diff.py`, `summarize_test_report.py`, `update_metrics_dashboard.py`, `bootstrap_github.sh`) |
| [`.github/workflows/`](.github/workflows/) | Reusable GitHub Actions workflows (`reusable-ci.yml`, `reusable-agent.yml`, `reusable-router.yml`, `reusable-developer.yml`) + self-dogfooding CI |
| [`templates/`](templates/) | Starter [`tinyteam.yml`](templates/tinyteam.yml) and [`caller-workflow.yml`](templates/caller-workflow.yml) for consumer repos |
| [`skills/`](skills/) | Antigravity plugin skills ([`tinyteam-setup`](skills/tinyteam-setup/SKILL.md) and [`tinyteam-run`](skills/tinyteam-run/SKILL.md)) |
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

## License

[MIT](LICENSE)
