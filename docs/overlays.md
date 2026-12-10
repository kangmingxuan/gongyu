# Installation Ownership

Gongyu separates upstream portable assets, static owner bindings, and dynamic local routing state:

| Path | Layer | Owner and behavior |
| --- | --- | --- |
| `~/.agents/sources/tech-lead.md` and `~/.agents/skills/dispatch-brief/SKILL.md` | Upstream core | Installed by Gongyu from `roles/` and `skills/`. Review differences before running `gongyu apply --update-core`. |
| `~/.agents/local/tech-lead.md` | **Static** local bindings | Owner-maintained `Harnesses & Capabilities`, `Active Matrix` (Primary Tech Lead with `assigned`, `qualified`, or `primary` status), installed Herdr templates, and `Delegation override`. Created trimmed to `--harnesses` when absent; never overwritten by `apply` or removed by `uninstall`. |
| `~/.agents/local/ledger.db` | **Warm** dynamic state | Local SQLite WAL database recording `assignments`, `assessments`, and `decisions`. Initialized by `gongyu apply` or first `gongyu ledger` command; never overwritten by `apply` or removed by `uninstall`. |
| `~/.agents/local/matrix.md` | **Hot** dynamic state | Compact Markdown routing view (<= 6 KB) deterministically regenerated from `ledger.db` on `assess`, `decide`, and `matrix`. Initialized by `apply` if missing; never removed by `uninstall`. |
| `~/.agents/local/runs/` | **Cold** dynamic state | Raw run directories (`YYYY/MM/YYYY-MM-DD-<topic>/`) holding dispatch briefs, worker result files, and verification outputs. Never removed by `uninstall`. |
| `~/.agents/local/dispatch-log.md` | Legacy / narrative notes | Preserved untouched for backward compatibility and optional human notes; never overwritten or removed. |
| `~/.agents/skills/hc/SKILL.md` and `~/.agents/skills/herdr-app/SKILL.md` | Runtime manuals | Under `--runtime herdr`, `generate` populates absent/empty manuals from each local binary (`--update-core` refreshes them); `existing` leaves owner-managed manuals untouched. |
| `~/.agents/gongyu.json` | Installation scope | Stores logical scope (`harnesses`, `runtime`, `manuals`). Custom home paths resolve live on every invocation. |

## Generated Role Outputs & Skill Links

Run `gongyu apply` only after static edits to `~/.agents/local/tech-lead.md` or upstream upgrades (dynamic `gongyu ledger` updates write to `ledger.db` and `matrix.md` directly without recompiling role files). `gongyu apply` renders read-only (`0400` on POSIX, `ReadOnly` on Windows) role files for selected harnesses:

- **Claude Code:** `~/.claude/agents/tech-lead.md`
- **Antigravity (`agy`):** `~/.gemini/config/agents/tech-lead.md`
- **Codex CLI:** `<effective Codex home>/tech-lead.config.toml`
- **GitHub Copilot CLI:** `<effective Copilot home>/agents/tech-lead.agent.md`

Use `gongyu apply --check` to detect pending role writes and `gongyu doctor --strict` to validate bindings and print the Primary Tech Lead launch command.

For Claude (`~/.claude/skills/<name>`) and Antigravity (`~/.gemini/config/skills/<name>`), Gongyu links each managed skill directory to `~/.agents/skills/<name>`. On Windows, when Developer Mode or `SeCreateSymbolicLinkPrivilege` is unavailable, `gongyu apply` automatically creates an **NTFS Directory Junction** (`mklink /J`) instead of failing. `apply`, `doctor`, and `uninstall` verify link targets across both symlinks and NTFS junctions.

## Safe Uninstall

`gongyu uninstall --dry-run` previews every planned action, and `gongyu uninstall` verifies generated headers on role files, frontmatter ownership on core assets, and exact targets on skill symlinks and Windows NTFS junctions (removing junctions via directory removal without touching target files). Personal global instructions (`AGENTS.md`, `CLAUDE.md`), independent custom agents, Herdr configuration, and the entire `~/.agents/local/` directory remain untouched.
