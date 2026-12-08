# Repository Instructions (`gongyu`)

This repository is a public open-source project for cross-family multi-agent orchestration.

## Scope & Hygiene Rules

- Keep all repository files, docs, scripts, tests, commits, and PRs in English (American spelling). The only permitted non-English text is the project name and Chinese proverb in `README.md`.
- Never commit company-internal tool names, private hosts, internal MCP servers, personal emails/aliases, credentials, or unreleased/internal model codenames.
- Use semantic placeholders (such as `<claude-lead-model>`, `<codex-primary-model>`, `<effort>`) in documentation, `core/templates/local-*.md.template`, and `herdr/` templates instead of hardcoding volatile or provider-private model IDs. Keep active upstream policies (`core/sources/global.md`, `core/sources/tech-lead.md`) free of configuration placeholders.
- Keep `scripts/install.sh` and `scripts/install.ps1` behaviorally symmetric across flags (`--dry-run`/`-DryRun`, `--force-core`/`-ForceCore`, `--skip-skills-gen`/`-SkipSkillsGen`, `--skip-herdr`/`-SkipHerdr`, `--all-harnesses`/`-AllHarnesses`, `--harnesses`/`-Harnesses`).

## Verification

Before committing any change, run the repository checks:

- `python tests/check_public_hygiene.py` (public-hygiene, placeholder, and link/manifest checks)
- `python -m unittest tests/test_sync.py tests/test_audit.py` (`sync.py` and `audit.py` unit and filesystem tests)
- `pwsh -NoProfile -File tests/test_install.ps1` (Windows PowerShell installer tests)
- `bash tests/test_install.sh` (POSIX/Bash installer tests on Linux/macOS/Git Bash)
