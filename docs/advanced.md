# Advanced Setup (Herdr GUI Templates, Shortcuts, Custom Homes & Cleanup)

Gongyu runs worker dispatch through **Herdr GUI** (`herdr-app` + `hc`) with direct `hc run --bg` launches out of the box. Use this guide for optional Herdr GUI worker templates, `programs.json` launcher entries, shell shortcuts, custom harness homes, live troubleshooting drills, or removal.

## CLI Output Modes and Redirection

- Use `-v` or `--verbose` with `doctor`, `apply`, `uninstall`, `ledger open`, `ledger log`, or `ledger matrix` for more detail, such as full paths and records.
- Each command that accepts `--json` also accepts `--color auto|always|never`.
- `--json` writes ASCII-escaped JSON so non-ASCII paths survive shell piping across Windows code pages.
- On Windows, printed `Next:` and `Launch:` commands (and commands in JSON `next` and `primary_launch_command`) use PowerShell quoting. Replace any `<...>` placeholders and run those commands in PowerShell, not `cmd.exe`. If a legacy code-page terminal escapes characters in a path, read the command from parsed JSON (for example, `--json | ConvertFrom-Json`).
- A nonempty `NO_COLOR` selects plain output.
- Redirect `show ASSET` or use `show ASSET --raw` on a terminal to read the original file.
- Redirect `ledger matrix` to render Markdown from the ledger without changing `matrix.md`. Use `ledger matrix --refresh` to write the full snapshot.
- An explicit `ledger matrix --color=always` selects the table in a pipe, with no ANSI escapes.

## 1. Herdr GUI Integration (`herdr-app` + `hc`)

Gongyu targets the **Herdr GUI** app (`herdr-app` together with its bundled `hc` terminal core; legacy CLI-only `herdr` is not targeted).

| OS | `herdr-core` config directory | `herdr-app` config directory |
| --- | --- | --- |
| macOS / Linux | `~/.config/herdr-core/` | `~/.config/herdr-app/` (or `$HERDR_APP_HOME`) |
| Windows | `%APPDATA%\herdr-core\` | `~/.config/herdr-app/` (or `$HERDR_APP_HOME`) |

1. Read `gongyu show herdr/config.toml`. Copy the setting (`restore_screen = true`) into `<herdr-core-dir>/config.toml` (only if not already present or after owner-approved merge).
2. In `<herdr-app-dir>/settings.json`, leave `worktrees.directory` unset (defaults to `~/.herdr/worktrees`) or set a machine-appropriate absolute path.
3. **Optional GUI launcher menu (`programs.json`):** read `gongyu show herdr/programs.json.template` and stage a local copy, adapt each `"run"` array to the owner-approved launch identity from `gongyu config show` (fill verified model IDs; include `"--effort", "<value>"` on Claude/`agy`, `"--reasoning-effort", "<value>"` on Copilot, or `"-c", "model_reasoning_effort=<value>"` on Codex when the configured effort differs from `default`, and remove the entire effort flag+value pair when the configured effort is `default`), verify every `"run"` array against [docs/permissions-and-safety.md](permissions-and-safety.md#pre-launch-effective-permission-gate) and the owner-approved identity, validate JSON syntax, and merge approved entries into `<herdr-app-dir>/programs.json`.
4. **Optional reusable worker templates:** generate `<harness>-<model ID>-<effort>.md` files in `<herdr-core-dir>/templates/` from the corresponding asset listed by `gongyu show` (matching each file's `name:` frontmatter to its filename stem, replacing `/` and `:` in `<model ID>` with `-`, and filling verified model/effort values).
   - After upgrading Gongyu, regenerate live worker templates from `gongyu show herdr/templates/<harness>.md.template`.
   - Template command tokenization is unverified on Windows, so check the worker's argv after its first template launch.
   - Never add `--allow-tool="shell(hc send:*)"` to a template. Copilot prompts once per callback send in manual permission mode.
   - Kimi is worker-only. Use `gongyu show herdr/templates/kimi.md.template` for the starter. It uses the default `~/.kimi-code` home and Ask When Needed mode (`--yolo`). Read thinking effort from `[thinking] effort` in the Kimi config.
   - Verify `herdr/templates/` and `programs.json` with `gongyu doctor --runtime herdr --strict`.

## 2. Optional Shell Shortcuts (`cltl` / `atl` / `ctl` / `cxtl`)

Add shortcuts only for approved harnesses if the owner wants quick Tech Lead launch commands. Replace `<...>` placeholders with verified local values from `gongyu config show`. Include the effort option when the configured effort differs from `default`. Always verify effective harness permission settings per **[docs/permissions-and-safety.md](permissions-and-safety.md#pre-launch-effective-permission-gate)** first: omitting `--permission-mode` (`claude`), `--mode` (`agy`), or a prompt-based `defaultPermissionMode` (`copilot`) can inherit `auto`, `allow-all`, `assisted`, or `autopilot` depending on local settings, so add explicit prompt-based flags (e.g., `--permission-mode default` on `claude`) under stricter prompts and add lower-friction modes only with explicit owner opt-in.

**Zsh / Bash (`~/.zshrc` or shell overlay):**

```bash
# Claude Code Tech Lead (verify permissions.defaultMode first; add --effort "<effort>" if set on the approved row)
cltl() { claude --agent tech-lead --disallowedTools Agent --model "<claude-lead-model>" "$@"; }

# Antigravity Tech Lead (verify agentMode/toolPermission first; add --effort "<effort>" if set on the approved row)
atl()  { agy --agent tech-lead --model "<agy-lead-model>" "$@"; }

# Copilot CLI Tech Lead (explicit --model avoids org default drift; omit --reasoning-effort if unset on the approved row)
ctl()  { copilot --agent tech-lead --excluded-tools=task,run_dynamic_workflow,dynamic_workflows_manage --model "<copilot-lead-model>" --reasoning-effort "<effort>" "$@"; }

# Codex CLI Tech Lead (Profile V2 reads <effective Codex home>/tech-lead.config.toml; omit -c model_reasoning_effort if unset on the approved row)
cxtl() { codex --no-daemon -p tech-lead -m "<codex-primary-model>" -c model_reasoning_effort="<effort>" "$@"; }
```

**Windows PowerShell 7 (`$PROFILE`):**

```powershell
# Verify effective harness permission settings per docs/permissions-and-safety.md; match each row's verified effort flag (omit if unset).
function cltl { claude --agent tech-lead --disallowedTools Agent --model '<claude-lead-model>' @args }
function atl  { agy --agent tech-lead --model '<agy-lead-model>' @args }
function ctl  { copilot --agent tech-lead '--excluded-tools=task,run_dynamic_workflow,dynamic_workflows_manage' --model '<copilot-lead-model>' --reasoning-effort '<effort>' @args }
function cxtl { codex --no-daemon -p tech-lead -m '<codex-primary-model>' -c model_reasoning_effort='<effort>' @args }
```

## 3. Custom `CODEX_HOME` and `COPILOT_HOME`

- `CODEX_HOME` and `COPILOT_HOME` must be absolute paths outside `~/.agents/`. `COPILOT_HOME` must not contain a literal `~` (Copilot CLI does not expand `~`).
- `--home` ignores ambient harness homes. Supply custom paths with `--codex-home` or `--copilot-home` on each `gongyu` invocation (`doctor`, `apply`, and `uninstall`), because `~/.agents/gongyu.json` records only the logical selection.
- Before launch, verify that the launch terminal uses the intended harness home. Doctor adds the environment assignment, in POSIX shell or Windows PowerShell form, only when the selected home differs from the one that doctor's own environment resolves.
- Run the command after the converged doctor's `Launch:` to start the primary Codex or Copilot harness. The PowerShell form keeps the environment variable set for the rest of that PowerShell session.
- For a separate launcher, set the matching `CODEX_HOME` or `COPILOT_HOME` in its environment.
- Verify that the custom-home role loaded. [Role Load Check](usage.md#step-1-role-load-check)
- Setting `COPILOT_HOME` disables Copilot CLI's default `~/.agents/skills` lookup. To load both bundled skills, link or copy the `dispatch-brief` and `capability-probe` directories from `~/.agents/skills/` into `<COPILOT_HOME>/skills/`.

### Optional Herdr skill discovery

For Herdr skill discovery outside Gongyu Tech Lead sessions, you can install `skills/herdr-core/SKILL.md` from the upstream `herdrdev/herdr-core` repository yourself. Gongyu does not install, update, or remove that skill.

## 4. Optional Live Verification Drills

Run these live drills after `gongyu doctor --strict` passes when troubleshooting or validating a new harness setup:

- **Role isolation check:** confirm a plain worker session does not load `tech-lead` instructions, while explicit `--agent tech-lead` / `codex -p tech-lead` loads your composed role.
- **Antigravity (`agy`) tool boundary check:** launch `agy --agent tech-lead` from `$HOME` and from a repo checkout; confirm it resolves `~/.gemini/config/agents/tech-lead.md` with only the 9 allowlisted built-in tools (no built-in `invoke_subagent` / `swarm` tools).
- **End-to-end handoff smoke (Herdr GUI):** follow the 2-step smoke test in **[docs/usage.md](usage.md)**.

## 5. Uninstall

1. Run `gongyu uninstall --dry-run` with the same `--home`, `--codex-home`, and `--copilot-home` flags used for installation. Review the planned `remove` and `skip` actions and any ownership conflicts. Existing Herdr skills and links stay in place.
2. Run `gongyu uninstall` with those options. A preflight conflict stops all removals. If an I/O error interrupts execution, correct the reported problem and rerun the command. The scope record is removed last.
3. Optionally remove your Gongyu launcher entries, worker templates, and shell shortcuts. To remove the CLI itself, run `uv tool uninstall gongyu`.
