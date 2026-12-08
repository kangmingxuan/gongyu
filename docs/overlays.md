# Ownership Model and Layering Overlays

Gongyu separates **upstream orchestration core**, **machine-local Tech Lead bindings**, and **read-only generated Tech Lead configs** by directory boundary under `~/.agents/`. Upstream updates replace only upstream-owned paths and re-compose Tech Lead outputs without overwriting your machine-local Role Matrix or touching your global `AGENTS.md` / `CLAUDE.md`.

## Ownership Layers Under `~/.agents/`

| Layer | Paths | Owner | Update Behavior |
| --- | --- | --- | --- |
| **Upstream Core** | `~/.agents/sources/tech-lead.md`, `~/.agents/scripts/sync.py`, `~/.agents/scripts/audit.py`, `~/.agents/skills/dispatch-brief/SKILL.md` | `gongyu` (public upstream) | Updated deterministically by `install.sh` / `install.ps1` (`--force-core` / `-ForceCore`). Never store private data or machine-specific model IDs here. |
| **Local Herdr GUI Manuals** | `~/.agents/skills/{hc,herdr-app}/SKILL.md` | Local `hc` / `herdr-app` binaries | Optional; generated from locally installed Herdr GUI binaries unless `--skip-herdr` or `--skip-skills-gen` is passed. |
| **Owner / Machine-Local** | `~/.agents/local/tech-lead.md`, `~/.agents/local/dispatch-log.md`, `~/.agents/local/runs/` | Machine owner (never overwritten by Gongyu) | `local/tech-lead.md` holds verified harnesses, `Active Matrix` (`n` counts and Primary Tech Lead), installed Herdr GUI templates, and optional `Delegation override`. |
| **Generated Read-Only Outputs** | `~/.claude/agents/tech-lead.md`, `~/.gemini/config/agents/tech-lead.md`, `<effective Codex home>/tech-lead.config.toml`, `<effective Copilot home>/agents/tech-lead.agent.md` | `~/.agents/scripts/sync.py` | Composed deterministically with a `GENERATED ... by sync.py` header. On POSIX, files use mode `0400` (owner-read-only). On Windows, files set the `ReadOnly` attribute (write-protected; read access follows NTFS ACLs). `sync.py` refuses to overwrite unmanaged files or symlinks. |
| **User-Owned Global Configs & Third-Party Skills** | `~/.agents/AGENTS.md`, `~/.claude/CLAUDE.md`, `~/.gemini/AGENTS.md`, `~/.codex/AGENTS.md`, `~/.copilot/copilot-instructions.md`, and other folders under `~/.agents/skills/` | Machine owner / personal dotfiles (e.g. `chezmoi` / `oh-my-devenv`) | Completely untouched by Gongyu. Manage them directly in your dotfiles or editor with zero conflict. |

## Composition Rule

- Each selected harness's Tech Lead config is composed from `~/.agents/sources/tech-lead.md` + (if present and non-empty) a blank line + `~/.agents/local/tech-lead.md`.
- `sync.py` wraps the composed body in each harness's exact frontmatter or TOML format (`claude`, `agy`, `codex`, `copilot`), keeping generated files outside `~/.agents/agents/` so `agy --agent tech-lead` is never shadowed by workspace discovery when launched from `$HOME`.
- Never symlink `~/.agents/local/tech-lead.md` back to `~/.agents/sources/*` or any current/retired generated output (`install.{sh,ps1}`, `sync.py`, and `audit.py` reject this in preflight).

## Coexistence with Personal Dotfiles & Project Guidance

- **Personal dotfiles (`chezmoi`, `oh-my-devenv`, Stow):** Manage your global `~/.agents/AGENTS.md`, harness global instruction links/imports, and personal skills (such as `maintain-local-ai-tools`) directly. Keep `~/.agents`, `~/.agents/skills`, `~/.claude/skills`, and `~/.gemini/config/skills` as ordinary directories (not whole-directory symlinks) so both your dotfiles and Gongyu manage sibling entries cleanly.
- **Repository rules:** Keep repo-specific build/test/style rules in the repository's own `AGENTS.md` or `CLAUDE.md`, not in `~/.agents/local/tech-lead.md`.
