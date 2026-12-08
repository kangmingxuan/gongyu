# Ownership Model and Layering Overlays

Gongyu separates **upstream core**, **owner/machine-local overlays**, and **read-only generated outputs** by directory boundary under `~/.agents/`. Upstream updates replace only upstream-owned paths and re-compose generated outputs, without overwriting personal rules or machine-local Role Matrix evidence.

## Ownership Layers Under `~/.agents/`

| Layer | Paths | Owner | Update Behavior |
| --- | --- | --- | --- |
| **Upstream Core** | `~/.agents/sources/global.md`, `~/.agents/sources/tech-lead.md`, `~/.agents/scripts/sync.py`, `~/.agents/scripts/audit.py`, `~/.agents/skills/{dispatch-brief,maintain-local-ai-tools}/` | `gongyu` (public upstream) | Updated deterministically by `install.sh` / `install.ps1` (`--force-core` / `-ForceCore`). Never store private data or machine-specific model IDs here. |
| **Local Binary Manuals** | `~/.agents/skills/{hc,herdr-app}/SKILL.md` | Local `hc` / `herdr-app` binaries | Optional; generated from locally installed binaries unless `--skip-herdr` or `--skip-skills-gen` is passed. |
| **Owner / Machine-Local** | `~/.agents/local/global.md`, `~/.agents/local/tech-lead.md`, `~/.agents/local/dispatch-log.md`, `~/.agents/local/runs/` | Machine owner (never overwritten by Gongyu) | `local/global.md` holds personal/team global rules (optional); `local/tech-lead.md` holds verified harnesses, Active Matrix (`n` counts), writing/review bindings, Herdr templates, and optional `Delegation override` (to disable or adjust the default safe in-scope delegation). |
| **Generated Read-Only Outputs** | `~/.agents/AGENTS.md`, `~/.claude/agents/tech-lead.md`, `~/.gemini/config/agents/tech-lead.md`, `<effective Codex home>/tech-lead.config.toml`, `<effective Copilot home>/agents/tech-lead.agent.md` | `~/.agents/scripts/sync.py` | Composed deterministically with a `GENERATED ... by sync.py` header. On POSIX, files use mode `0400` (owner-read-only). On Windows, files set the `ReadOnly` attribute (write-protected; read access follows NTFS directory/file ACLs). `sync.py` refuses to overwrite unmanaged files or symlinks. |

## Composition and Precedence Rules

1. **Global instructions (`~/.agents/AGENTS.md`):**
   - Composed as `GENERATED` header + `~/.agents/sources/global.md` + (if present and non-empty) a blank line + `~/.agents/local/global.md`.
   - Every harness loads `~/.agents/AGENTS.md` through its existing route (`@~/.agents/AGENTS.md` in `~/.claude/CLAUDE.md`, and symlinks in `~/.gemini/AGENTS.md`, `<effective Codex home>/AGENTS.md`, and `<effective Copilot home>/copilot-instructions.md`).
   - Rules in `~/.agents/local/global.md` (`Personal Overlay`) override upstream defaults in `sources/global.md`.
2. **Tech Lead role configs (`claude`, `agy`, `codex`, `copilot`):**
   - Composed from the validated two-field frontmatter (`name`, `description`) and body of `~/.agents/sources/tech-lead.md` + (if present and non-empty) a blank line + `~/.agents/local/tech-lead.md`.
   - Rendered into the four harness-specific read-only targets by `sync.py`. Ordinary worker sessions never load these files.
3. **Zero hidden merge state:**
   - Do not hand-edit generated files or files under `~/.agents/sources/`.
   - After editing `~/.agents/local/global.md`, run `sync.py --only global` (plus `--check`). After editing `~/.agents/local/tech-lead.md`, run your scoped `sync.py --only global,<approved-harnesses>` command (forwarding `--codex-home` / `--copilot-home` whenever custom homes are configured), then verify with `audit.py --repo <gongyu-checkout> --harnesses <approved-harnesses> [--skip-herdr] --strict`.

## Personal Dotfiles and Private Team Packs

- **Personal dotfiles (for example, `oh-my-devenv` / `chezmoi`):** Manage `~/.agents/local/global.md` (and optional shell shortcuts or Herdr settings) in your personal dotfiles repo instead of managing `~/.agents/AGENTS.md` directly. After your dotfiles update `~/.agents/local/global.md`, run `sync.py --only global` to refresh `~/.agents/AGENTS.md`.
- **Private team or enterprise packs:** Keep internal MCP server guides, corporate proxy/routing rules, managed package repository rules, and team-specific skills in a private repository. Append team rules in `~/.agents/local/global.md` (or load private skills alongside `~/.agents/skills/`) without committing private details to `gongyu`.
- **Upgrading Gongyu upstream:**
  1. Pull the latest `gongyu` revision and run `python3 core/scripts/audit.py --harnesses <approved-harnesses> [--skip-herdr] --json` (or `python core\scripts\audit.py ... --json` on Windows) to inspect drift with zero writes.
  2. Preview with `install.sh --harnesses <approved-harnesses> [--skip-herdr] --force-core --dry-run` / `install.ps1 -Harnesses <approved-harnesses> [-SkipHerdr] -ForceCore -DryRun`.
  3. Apply with the same scoped flags (`--force-core` / `-ForceCore`). Upstream `sources/`, `scripts/`, and `skills/` update cleanly while `~/.agents/local/` stays untouched, and `sync.py` regenerates `AGENTS.md` and only your approved Tech Lead configs automatically.
