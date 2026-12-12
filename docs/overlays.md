# Installation Ownership

Gongyu separates upstream portable assets, static owner bindings, and dynamic local routing state:

| Path | Layer | Owner and behavior |
| --- | --- | --- |
| `~/.agents/sources/tech-lead.md` and `~/.agents/skills/dispatch-brief/SKILL.md` | Upstream core | Installed by Gongyu from `roles/` and `skills/`. Review differences before running `gongyu apply --update-core`; removed by `gongyu uninstall` when frontmatter ownership matches. |
| `~/.agents/local/tech-lead.md` | **Static** local bindings | Owner-maintained `Harnesses & Capabilities`, `Active Matrix` (Primary Tech Lead with `assigned`, `qualified`, or `primary` status), installed Herdr templates, and `Delegation override`. Created trimmed to `--harnesses` across both tables when absent; never overwritten by `apply` or removed by `uninstall`. |
| `~/.agents/local/ledger.db` | **Warm** dynamic state | Local SQLite WAL database recording `assignments`, `assessments`, and `decisions`. Created by `gongyu apply` or the first `gongyu ledger` command that writes data. Later applies preserve it. Uninstall leaves it in place. |
| `~/.agents/local/matrix.md` | **Hot** dynamic state | Compact Markdown routing view (`<= 6,000 UTF-8 bytes`) deterministically regenerated from `ledger.db` on `assess`, `decide`, and `matrix --refresh`. By default, `matrix`, `open`, and `log` are read-only. The `--role` filter affects output only. Initialized by `apply` if missing; never removed by `uninstall`. |
| `~/.agents/local/runs/` | **Cold** dynamic state | Raw run directories (`YYYY/MM/YYYY-MM-DD-<topic>/`) holding dispatch briefs, worker result files, and verification outputs. Never removed by `uninstall`. |
| `~/.agents/local/dispatch-log.md` | Legacy / narrative notes | Created if absent and preserved untouched for backward compatibility and optional human notes; never overwritten or removed. |
| `~/.agents/skills/hc/SKILL.md` and `~/.agents/skills/herdr-app/SKILL.md` | Runtime manuals | Under `--runtime herdr`, `generate` populates absent/empty manuals from each local binary (`--update-core` refreshes them) and marks them managed for `uninstall` (even if non-empty on initial `apply`); `existing` leaves owner-managed manuals untouched on both `apply` and `uninstall`. |
| `~/.agents/gongyu.json` | Installation scope | Stores logical scope (`harnesses`, `runtime`, `manuals`). Custom home paths resolve live on every invocation. |

## Generated Role Outputs & Skill Links

Run `gongyu apply` only after static edits to `~/.agents/local/tech-lead.md` or upstream upgrades (dynamic `gongyu ledger` updates write to `ledger.db` and `matrix.md` directly without recompiling role files). `gongyu apply` renders read-only (`0400` on POSIX, `ReadOnly` on Windows) role files for selected harnesses:

- **Claude Code:** `~/.claude/agents/tech-lead.md`
- **Antigravity (`agy`):** `~/.gemini/config/agents/tech-lead.md`
- **Codex CLI:** `<effective Codex home>/tech-lead.config.toml`
- **GitHub Copilot CLI:** `<effective Copilot home>/agents/tech-lead.agent.md`

Use `gongyu apply --check` to detect pending role writes and `gongyu doctor --strict` to validate static bindings and print the Primary Tech Lead launch command.

For Claude (`~/.claude/skills/<name>`) and Antigravity (`~/.gemini/config/skills/<name>`), Gongyu links each managed skill directory to `~/.agents/skills/<name>`. On Windows, when Developer Mode or `SeCreateSymbolicLinkPrivilege` is unavailable, `gongyu apply` automatically creates an **NTFS Directory Junction** (`mklink /J`) instead of failing. `apply`, `doctor`, and `uninstall` verify link targets across both symlinks and NTFS junctions.

## Safe Uninstall

Pass the same custom `--home`, `--codex-home`, and `--copilot-home` flags on both `gongyu uninstall --dry-run` and `gongyu uninstall`. `uninstall` verifies generated headers on role files, frontmatter ownership on managed core files (`sources/tech-lead.md` and `skills/dispatch-brief/SKILL.md`), and exact targets on skill symlinks and Windows NTFS junctions (deleting the link or junction itself via directory/link removal without traversing into target contents, while separate `core` and `manual` actions remove managed files under `~/.agents/skills/`). When `~/.agents/gongyu.json` records `runtime: "herdr"` and `manuals: "generate"`, `uninstall` also removes `~/.agents/skills/hc/SKILL.md` and `~/.agents/skills/herdr-app/SKILL.md`; owners with hand-maintained manuals at those paths should use `--manuals existing` or review `manual` actions in `--dry-run` first. Personal global instructions (`AGENTS.md`, `CLAUDE.md`), independent custom agents, Herdr configuration, and the entire `~/.agents/local/` directory remain untouched.
