# Advanced Setup (Herdr GUI Templates, Shortcuts, Custom Homes & Cleanup)

Gongyu runs worker dispatch through **Herdr GUI** (`herdr-app` + `hc`) with direct `hc run --bg` launches out of the box. Use this guide for optional Herdr GUI worker templates, `programs.json` launcher entries, shell shortcuts, custom harness homes, live troubleshooting drills, or clean manual removal.

## 1. Herdr GUI Integration (`herdr-app` + `hc`)

Gongyu targets the **Herdr GUI** app (`herdr-app` together with its bundled `hc` terminal core; legacy CLI-only `herdr` is not targeted).

| OS | `herdr-core` config directory | `herdr-app` config directory |
| --- | --- | --- |
| macOS / Linux | `~/.config/herdr-core/` | `~/.config/herdr-app/` (or `$HERDR_APP_HOME`) |
| Windows | `%APPDATA%\herdr-core\` | `~/.config/herdr-app/` (or `$HERDR_APP_HOME`) |

1. Read `gongyu show herdr/config.toml`. Copy the setting (`restore_screen = true`) into `<herdr-core-dir>/config.toml` (only if not already present or after owner-approved merge).
2. In `<herdr-app-dir>/settings.json`, leave `worktrees.directory` unset (defaults to `~/.herdr/worktrees`) or set a machine-appropriate absolute path.
3. **Optional GUI launcher menu (`programs.json`):** read `gongyu show herdr/programs.json.template` and stage a local copy, adapt each `"run"` array to its approved row in `~/.agents/local/tech-lead.md` (fill verified model IDs; include `"--effort", "<value>"` on Claude/`agy`, `"--reasoning-effort", "<value>"` on Copilot, or `"-c", "model_reasoning_effort=<value>"` on Codex when that row specifies an effort, and remove the entire effort flag+value pair whenever the approved row leaves effort unset), verify every `"run"` array against [docs/permissions-and-safety.md](permissions-and-safety.md#pre-launch-effective-permission-gate) and your approved row, validate JSON syntax, and merge approved entries into `<herdr-app-dir>/programs.json`.
4. **Optional reusable worker templates:** generate `<harness>-<model ID>-<effort>.md` files in `<herdr-core-dir>/templates/` from the corresponding asset listed by `gongyu show` (matching each file's `name:` frontmatter to its filename stem, replacing `/` and `:` in `<model ID>` with `-`, and filling verified model/effort values).
   - Never add `--allow-tool="shell(hc send:*)"` to a template; pass `--allow-tool="shell(hc send <parent_id>:*)"` per dispatch on direct Copilot launches.
   - Verify `herdr/templates/` and `programs.json` with `gongyu doctor --runtime herdr --strict`.

## 2. Optional Shell Shortcuts (`cltl` / `atl` / `ctl` / `cxtl`)

Add shortcuts only for approved harnesses if the owner wants quick Tech Lead launch commands. Replace `<...>` placeholders with verified local values from `~/.agents/local/tech-lead.md`; include the effort option whenever the approved row specifies an effort, and omit it when that row leaves effort unset. Always verify effective harness permission settings per **[docs/permissions-and-safety.md](permissions-and-safety.md#pre-launch-effective-permission-gate)** first: omitting `--permission-mode` (`claude`), `--mode` (`agy`), or a prompt-based `defaultPermissionMode` (`copilot`) can inherit `auto` or `assisted` depending on local settings, so add explicit prompt-based flags (e.g., `--permission-mode manual` on `claude`) under stricter prompts and add lower-friction modes only with explicit owner opt-in.

**Zsh / Bash (`~/.zshrc` or shell overlay):**

```bash
# Claude Code Tech Lead (verify permissions.defaultMode first; add --effort "<effort>" if set on the approved row)
cltl() { claude --agent tech-lead --model "<claude-lead-model>" "$@"; }

# Antigravity Tech Lead (verify agentMode/toolPermission first; add --effort "<effort>" if set on the approved row)
atl()  { agy --agent tech-lead --model "<agy-lead-model>" "$@"; }

# Copilot CLI Tech Lead (explicit --model avoids org default drift; omit --reasoning-effort if unset on the approved row)
ctl()  { copilot --agent tech-lead --model "<copilot-lead-model>" --reasoning-effort "<effort>" "$@"; }

# Codex CLI Tech Lead (Profile V2 reads <effective Codex home>/tech-lead.config.toml; omit -c model_reasoning_effort if unset on the approved row)
cxtl() { codex --no-daemon -p tech-lead -m "<codex-primary-model>" -c model_reasoning_effort="<effort>" "$@"; }
```

**Windows PowerShell 7 (`$PROFILE`):**

```powershell
# Verify effective harness permission settings per docs/permissions-and-safety.md; match each row's verified effort flag (omit if unset).
function cltl { claude --agent tech-lead --model '<claude-lead-model>' @args }
function atl  { agy --agent tech-lead --model '<agy-lead-model>' @args }
function ctl  { copilot --agent tech-lead --model '<copilot-lead-model>' --reasoning-effort '<effort>' @args }
function cxtl { codex --no-daemon -p tech-lead -m '<codex-primary-model>' -c model_reasoning_effort='<effort>' @args }
```

## 3. Custom `CODEX_HOME` and `COPILOT_HOME`

- `CODEX_HOME` and `COPILOT_HOME` must be absolute paths outside `~/.agents/`. `COPILOT_HOME` must not contain a literal `~` (Copilot CLI does not expand `~`).
- `--home` ignores ambient harness homes. Supply custom paths with `--codex-home` or `--copilot-home` on each invocation. `~/.agents/gongyu.json` records only the logical selection.

## 4. Optional Live Verification Drills

Run these live drills after `gongyu doctor --strict` passes when troubleshooting or validating a new harness setup:

- **Role isolation check:** confirm a plain worker session does not load `tech-lead` instructions, while explicit `--agent tech-lead` / `codex -p tech-lead` loads your composed role.
- **Antigravity (`agy`) tool boundary check:** launch `agy --agent tech-lead` from `$HOME` and from a repo checkout; confirm it resolves `~/.gemini/config/agents/tech-lead.md` with only the 9 allowlisted built-in tools (no built-in `invoke_subagent` / `swarm` tools).
- **End-to-end handoff smoke (Herdr GUI):** follow the 2-step smoke test in **[docs/first-run.md](first-run.md)**.

## 5. Manual Cleanup / Uninstall

Because Gongyu never modifies your global `AGENTS.md` / `CLAUDE.md` or third-party skills, verify ownership before changing any attribute or deleting any file (keep `~/.agents/local/` if you want to retain your `tech-lead.md`, `dispatch-log.md`, and run history):

1. **Remove verified Gongyu-generated Tech Lead role files** — inspect each file first to confirm it is a regular file carrying Gongyu's `GENERATED from ~/.agents/sources/tech-lead.md by gongyu` header (leave independent files untouched), then clear read-only (`chmod u+w` on macOS/Linux or `attrib -R` on Windows) and remove only verified generated files:
   - `~/.claude/agents/tech-lead.md`
   - `~/.gemini/config/agents/tech-lead.md`
   - `<effective Codex home>/tech-lead.config.toml`
   - `<effective Copilot home>/agents/tech-lead.agent.md`
2. **Unlink verified Gongyu skill symlinks** (if `claude` or `agy` was configured) — confirm each entry is a symlink whose target resolves to `~/.agents/skills/<name>` before unlinking (leave independently managed directories or symlinks untouched):
   - `~/.claude/skills/{dispatch-brief,hc,herdr-app}`
   - `~/.gemini/config/skills/{dispatch-brief,hc,herdr-app}`
3. **Remove individual Gongyu-managed files (and empty directories only)** — delete only the managed files `~/.agents/sources/tech-lead.md`, `~/.agents/gongyu.json`, and `~/.agents/skills/dispatch-brief/SKILL.md` (plus `~/.agents/skills/{hc,herdr-app}/SKILL.md` only if generated by Gongyu rather than owner-supplied); remove any parent directory **only when empty** (`rmdir`) so sibling owner files are preserved.
4. **Optional launcher entries & shortcuts** — if you added Gongyu entries in `<herdr-app-dir>/programs.json`, `<herdr-core-dir>/templates/`, or shell shortcuts (`cltl`/`atl`/`ctl`/`cxtl`), remove only those specific entries/functions while preserving the rest of `programs.json` and your shell profile.

To remove the CLI installed by uv, run `uv tool uninstall gongyu`.
