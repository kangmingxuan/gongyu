# Advanced Setup (Herdr GUI, Shell Shortcuts, Custom Homes & Live Drills)

Gongyu works out of the box in direct CLI mode (`--skip-herdr`). Use this guide when you want persistent addressable worker terminals via **Herdr GUI**, optional shell shortcuts, custom harness homes, or live troubleshooting drills.

## 1. Herdr GUI Integration (`herdr-app` + `hc`)

Gongyu targets the **Herdr GUI** app (`herdr-app` together with its bundled `hc` terminal core; legacy CLI-only `herdr` is not targeted).

| OS | `herdr-core` config directory | `herdr-app` config directory |
| --- | --- | --- |
| macOS / Linux | `~/.config/herdr-core/` | `~/.config/herdr-app/` (or `$HERDR_APP_HOME`) |
| Windows | `%APPDATA%\herdr-core\` | `~/.config/herdr-app/` (or `$HERDR_APP_HOME`) |

1. Copy `herdr/config.toml` (`restore_screen = true`) into `<herdr-core-dir>/config.toml` (only if not already present or after owner-approved merge).
2. In `<herdr-app-dir>/settings.json`, leave `worktrees.directory` unset (defaults to `~/.herdr/worktrees`) or set a machine-appropriate absolute path.
3. **Optional GUI launcher menu (`programs.json`):** stage a copy of `herdr/programs.json.template`, fill verified model IDs and `<effort>`, check every `"run"` array against [docs/permissions-and-safety.md](permissions-and-safety.md#pre-launch-effective-permission-gate), validate JSON syntax, and merge approved entries into `<herdr-app-dir>/programs.json`.
4. **Optional reusable worker templates:** generate `<harness>-<model ID>-<effort>.md` files in `<herdr-core-dir>/templates/` from `herdr/templates/*.md.template` (matching each file's `name:` frontmatter to its filename stem, replacing `/` and `:` in `<model ID>` with `-`, and filling verified model/effort values).
   - Never add `--allow-tool="shell(hc send:*)"` to a template; pass `--allow-tool="shell(hc send <parent_id>:*)"` per dispatch on direct Copilot launches.
   - Verify `herdr/templates/` and `programs.json` with `audit.py --strict` (without `--skip-herdr`).

## 2. Optional Shell Shortcuts (`cltl` / `atl` / `ctl` / `cxtl`)

Add shortcuts only for approved harnesses if the owner wants quick Tech Lead launch commands. Replace `<...>` placeholders with verified local models before adding. Always verify effective harness permission settings per **[docs/permissions-and-safety.md](permissions-and-safety.md#pre-launch-effective-permission-gate)** first: omitting `--permission-mode` (`claude`), `--mode` (`agy`), or a prompt-based `defaultPermissionMode` (`copilot`) can inherit `auto` or `assisted` depending on local settings, so add explicit prompt-based flags (e.g., `--permission-mode manual` on `claude`) under stricter prompts and add lower-friction modes only with explicit owner opt-in.

**Zsh / Bash (`~/.zshrc` or shell overlay):**

```bash
# Claude Code Tech Lead (verify effective permissions.defaultMode first; pass --permission-mode manual under stricter prompts, or auto only if owner opted in)
cltl() { claude --agent tech-lead --model "<claude-lead-model>" "$@"; }

# Antigravity Tech Lead (verify effective agentMode/toolPermission first; add --mode auto only if owner opted in)
atl()  { agy --agent tech-lead --model "<agy-lead-model>" "$@"; }

# Copilot CLI Tech Lead (explicit --model avoids org default drift; verify defaultPermissionMode first)
ctl()  { copilot --agent tech-lead --model "<copilot-lead-model>" --reasoning-effort "<effort>" "$@"; }

# Codex CLI Tech Lead (Profile V2 reads <effective Codex home>/tech-lead.config.toml; verify sandbox_mode/approval_policy first)
cxtl() { codex --no-daemon -p tech-lead -m "<codex-primary-model>" -c model_reasoning_effort="<effort>" "$@"; }
```

**Windows PowerShell 7 (`$PROFILE`):**

```powershell
# Verify effective harness permission settings per docs/permissions-and-safety.md before use; pass explicit prompt-based flags under stricter prompts.
function cltl { claude --agent tech-lead --model '<claude-lead-model>' @args }
function atl  { agy --agent tech-lead --model '<agy-lead-model>' @args }
function ctl  { copilot --agent tech-lead --model '<copilot-lead-model>' --reasoning-effort '<effort>' @args }
function cxtl { codex --no-daemon -p tech-lead -m '<codex-primary-model>' -c model_reasoning_effort='<effort>' @args }
```

## 3. Custom `CODEX_HOME` and `COPILOT_HOME`

- `CODEX_HOME` and `COPILOT_HOME` must be absolute paths outside `~/.agents/`. `COPILOT_HOME` must not contain a literal `~` (Copilot CLI does not expand `~`).
- Whenever passing `--home` to `sync.py` or `audit.py`, environment overrides are suppressed; append `--codex-home <abs-path>` and/or `--copilot-home <abs-path>` explicitly (the installer prints the exact command).

## 4. Optional Live Verification Drills

Run these live drills after `audit.py --strict` passes when troubleshooting or validating a new harness setup:

- **Role isolation check:** confirm a plain worker session does not load `tech-lead` instructions, while explicit `--agent tech-lead` / `codex -p tech-lead` loads your composed role.
- **Antigravity (`agy`) tool boundary check:** launch `agy --agent tech-lead` from `$HOME` and from a repo checkout; confirm it resolves `~/.gemini/config/agents/tech-lead.md` with only the 9 allowlisted built-in tools (no built-in `invoke_subagent` / `swarm` tools).
- **End-to-end handoff smoke (Herdr GUI):** from a Tech Lead session inside Herdr, dispatch one read-only worker to hash a known file into `~/.agents/local/runs/<YYYY-MM-DD>-smoke/result.md`, confirm `hc send <parent>` callback arrival, verify the hash independently, and clean up with `hc kill <t> && hc rm <t>`.
