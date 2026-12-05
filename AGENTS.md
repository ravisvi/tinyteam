# TinyTeam Repository Engineering Rules

These guardrails apply whenever humans or TinyTeam agents modify `ravisvi/tinyteam`:

1. **Zero External Python Dependencies:** All scripts under `scripts/` must run on Python 3.9+ standard library only so any repository can execute TinyTeam with zero `pip install` steps.
2. **Strict Prompt-Injection & Anti-Loop Safety:** Never allow `agent:team-tuner`, `type:harness-feedback`, `type:team-tuning`, or external-user issues to trigger `developer` automatically. Explicit repository-owner approval (`github.actor == github.repository_owner` or a direct owner comment) is mandatory, and all security/handoff knobs must stay consolidated under `.tinyteam.yml`'s `security:` block.
3. **KISS & Small Modular Functions:** Keep functions focused (`5–25` lines) with clear docstrings covering every class and parameter.
4. **Mandatory Verification:** Run `python3 -m unittest discover -s tests -v` and `python3 -m py_compile scripts/*.py` before opening any PR.
5. **Zero Committed Secrets:** Never commit API keys, tokens, or private repository details into `tinyteam`.
6. **Readable, Typed Code & Inclusive Docs:** Prefer shared typed enums (e.g., `StrEnum`-compatible enums in `scripts/tinyteam_roles.py`) over raw string matching for roles/modes/states; extract opaque literals (cron expressions, regexes, magic thresholds) into descriptive static constants that explain what they represent; keep docs and comments respectful and inclusive.
