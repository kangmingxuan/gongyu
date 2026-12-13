# Installation Ownership

Gongyu separates upstream portable assets, static owner bindings, and dynamic local routing state:

| Path | Layer | Owner and behavior |
| --- | --- | --- |
| `~/.agents/sources/tech-lead.md` and `~/.agents/skills/dispatch-brief/SKILL.md` | Upstream core | Installed by Gongyu from `roles/` and `skills/`. Review differences before running `gongyu apply --update-core`; removed by `gongyu uninstall` when frontmatter ownership matches. |
| `~/.agents/local/tech-lead.md` | **Static** local bindings | Owner-maintained `Harnesses & Capabilities`, `Active Matrix` (Primary Tech Lead with `assigned`, `qualified`, or `primary` status), installed Herdr templates, and `Delegation override`. Created trimmed to `--harnesses` across both tables when absent; never overwritten by `apply` or removed by `uninstall`. |
| `~/.agents/local/ledger.db` | **Warm** dynamic state | Local SQLite WAL database. Query current roles with `gongyu ledger role list`, default routes and applied capabilities with `gongyu config show`, and routing qualification with `gongyu ledger matrix`. Created by `gongyu apply` or the first ledger or config write. Later applies preserve it. Uninstall leaves it in place. |
| `~/.agents/local/matrix.md` | **Hot** dynamic state | Compact Markdown routing view (`<= 6,000 UTF-8 bytes`) deterministically regenerated from `ledger.db` on `assess`, `decide`, `remove-agent`, and `matrix --refresh`. By default, `matrix`, `open`, and `log` are read-only. The `--role` and `--capability` filters affect only displayed output. Initialized by `apply` if missing; never removed by `uninstall`. |
| `~/.agents/local/runs/` | **Cold** dynamic state | Raw run directories (`YYYY/MM/YYYY-MM-DD-<topic>/`) holding dispatch briefs, worker result files, and verification outputs. Never removed by `uninstall`. |
| `~/.agents/local/dispatch-log.md` | Legacy / narrative notes | Created if absent and preserved untouched for backward compatibility and optional human notes; never overwritten or removed. |
| `~/.agents/skills/hc/SKILL.md` and `~/.agents/skills/herdr-app/SKILL.md` | Legacy Herdr skills | Owner-managed. Gongyu leaves both files and their links untouched, including during `apply --update-core` and `uninstall`. |
| `~/.agents/gongyu.json` | Installation scope | Schema 2 stores `harnesses` and `runtime` with the schema and Gongyu versions. Custom home paths resolve live on every invocation. |

The overlay can explain when an agent is appropriate, which permissions to verify, and how to review its work. Query current database facts during dispatch. If the overlay disagrees with a database-owned value, use the database value and report the drift. Doctor still reads the Primary Tech Lead launch declaration from the overlay.

## Generated Role Outputs & Skill Links

Run `gongyu apply` only after static edits to `~/.agents/local/tech-lead.md` or upstream upgrades (dynamic `gongyu ledger` updates write to `ledger.db` and `matrix.md` directly without recompiling role files). `gongyu apply` renders read-only (`0400` on POSIX, `ReadOnly` on Windows) role files for selected harnesses:

- **Claude Code:** `~/.claude/agents/tech-lead.md`
- **Antigravity (`agy`):** `~/.gemini/config/agents/tech-lead.md`
- **Codex CLI:** `<effective Codex home>/tech-lead.config.toml`
- **GitHub Copilot CLI:** `<effective Copilot home>/agents/tech-lead.agent.md`

Use `gongyu apply --check` to detect pending role writes and `gongyu doctor --strict` to validate static bindings and print the Primary Tech Lead launch command.

Gongyu links only `~/.agents/skills/dispatch-brief` into `~/.claude/skills/` for Claude and `~/.gemini/config/skills/` for Antigravity. On Windows, when Developer Mode or `SeCreateSymbolicLinkPrivilege` is unavailable, `gongyu apply` automatically creates an **NTFS Directory Junction** (`mklink /J`) instead of failing. `apply`, `doctor`, and `uninstall` verify link targets across both symlinks and NTFS junctions.

## Safe Uninstall

Pass the same custom `--home`, `--codex-home`, and `--copilot-home` flags on both `gongyu uninstall --dry-run` and `gongyu uninstall`. Uninstall checks generated role headers, core file frontmatter, and exact `dispatch-brief` link targets. It removes verified links without traversing them. It removes managed core files separately. It accepts both installation record schemas and preserves personal global instructions, independent custom agents, Herdr configuration, and all of `~/.agents/local/`.

For either runtime, `doctor` and `apply` report any detected legacy skill files above in `legacy_manuals`. They also list `hc` and `herdr-app` directory links or junctions in the Claude and Antigravity skill directories only when they point to the corresponding `~/.agents/skills/` directory. Review these paths before any optional manual cleanup. The list does not establish ownership.
