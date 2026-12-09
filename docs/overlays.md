# Installation ownership

| Path | Owner and behavior |
| --- | --- |
| `~/.agents/sources/tech-lead.md` and `~/.agents/skills/dispatch-brief/SKILL.md` | Gongyu installs these assets from `roles/` and `skills/`. Review differences before `gongyu apply --update-core`. |
| `~/.agents/local/tech-lead.md` | The owner maintains harness capabilities, the Active Matrix, model evidence, and delegation limits. Inspect the starter with `gongyu show roles/local-tech-lead.md.template`. |
| `~/.agents/local/dispatch-log.md` and `~/.agents/local/runs/` | Gongyu creates the initial scaffold. The owner and approved sessions maintain its contents. |
| `~/.agents/skills/hc/SKILL.md` and `~/.agents/skills/herdr-app/SKILL.md` | In Herdr mode, `generate` uses each local binary's manual when the file is absent or empty. `--update-core` refreshes generated manuals. `existing` uses only manuals already present. |
| `~/.agents/gongyu.json` | Gongyu saves the successful installation scope. Custom paths resolve on every invocation. |

Run `gongyu apply` after editing bindings. It combines the upstream role body and the local overlay. It writes the following outputs for selected harnesses:

- Claude uses `~/.claude/agents/tech-lead.md`.
- Antigravity uses `~/.gemini/config/agents/tech-lead.md`.
- Codex uses `tech-lead.config.toml` in its effective home.
- Copilot uses `agents/tech-lead.agent.md` in its effective home.

Role files use mode `0400` on POSIX and the `ReadOnly` attribute on Windows. Use `gongyu apply --check` to detect pending writes. Use `gongyu doctor --strict` to check the bindings as well. Keep the installation directories ordinary directories. Claude and Antigravity use individual skill directory symlinks. On Windows, new links require Developer Mode or an enabled symbolic-link privilege. Gongyu follows links when reading owner-managed Herdr configuration and templates.

Keep global instructions, third-party skills, and repository guidance in your own dotfiles or project. Store the local overlay separately from every generated role and upstream asset.

`gongyu uninstall --dry-run` lists each managed path and its planned action. `gongyu uninstall` checks all four role destinations for a generated header, checks upstream frontmatter, and verifies each skill link's target. It removes Herdr manuals only when `gongyu.json` records `runtime` as `herdr` and `manuals` as `generate`. Use `--manuals existing` when installing with owner-maintained manuals. Uninstall preserves independent roles, sibling files, global instructions, Herdr configuration, and the entire `~/.agents/local/` directory.
