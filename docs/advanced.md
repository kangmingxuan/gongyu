# Advanced Setup (Herdr GUI Templates, Shortcuts, Custom Homes & Cleanup)

Gongyu runs worker dispatch through **Herdr GUI** (`herdr-app` + `hc`) with direct `hc run --bg` launches out of the box. Use this guide for managed Herdr GUI launch assets, optional shell shortcuts, custom harness homes, live troubleshooting drills, or removal.

## CLI Output Modes and Redirection

- Use `-v` or `--verbose` where supported for full detail on a terminal. Redirected text includes this detail by default.
- Pass `--no-color` or set `NO_COLOR` to a nonempty value to disable terminal styling.
- Redirected text includes full IDs, paths, reasons, and commands without folding or terminal styling.
- `--json` writes one compact line of ASCII-escaped JSON so non-ASCII paths survive shell piping across Windows code pages.
- On Windows, printed `Next:` and `Launch:` commands (and commands in JSON `next` and `launch_commands`) use PowerShell quoting. Replace any `<...>` placeholders and run those commands in PowerShell, not `cmd.exe`. If a legacy code-page terminal escapes characters in a path, read the command from parsed JSON (for example, `--json | ConvertFrom-Json`).
- Redirect `show ASSET` or use `show ASSET --raw` on a terminal to read the original file.
- Read the `markdown` field from `matrix --json` for a Markdown view. Use `matrix --refresh` to write the snapshot for all roles on current routes.

## Upgrade to the New Command Tree

Update scripts and saved commands using this table. Old commands exit with code 2 and a migration hint. Use `gongyu --help` to see the current tree.

| Previous command | Current command |
| --- | --- |
| `ledger open` | `status` |
| `ledger matrix` | `matrix` |
| `ledger assign` | `assign` |
| `ledger assess` | `assess` |
| `ledger log` | `log` |
| `doctor`, `apply`, `uninstall`, `show [ASSET]` | Same commands |
| Grants in `ledger open -v` | `grant list` |
| `ledger decide --action approve-grant` | `grant add` |
| `ledger decide --action revoke` (grant ID) | `grant revoke` |
| Cooldowns in `ledger open` | `cooldown list` |
| `ledger decide --action cooldown` | `cooldown add` |
| `ledger decide --action revoke` (cooldown ID) | `cooldown revoke` |
| `ledger decide --action promote-primary` | `binding promote` |
| `ledger decide --action clear-primary` | `binding clear-primary` |
| `ledger decide --action retire` | `binding retire` |
| `ledger decide --action retest` | `binding retest` |
| `ledger agent` / `ledger remove-agent` | `agent show` / `agent remove` |
| Harnesses in `config show` | `harness list` |
| `config route` / `config capabilities --set` | `harness set` |
| `ledger acceptance list` / `ledger acceptance record` | `acceptance list` / `acceptance add` |
| Leads in `config show` | `lead list` |
| `config lead add` / `config lead remove` | `lead set` / `lead remove` |
| Workers in `config show` | `worker list` |
| `config worker add` / `config worker remove` | `worker add` / `worker remove` |
| `ledger note list` / `ledger note set` / `ledger note clear` | `note list` / `note set` / `note remove` |
| `ledger role list` / `ledger role add NAME` | `role list` / `role add NAME` |
| `config capability list` / `config capability add NAME` | `capability list` / `capability add NAME` |

For `harness set`, pass `--route`, repeat `--capability` for each tag in the replacement set, or use `--clear-capabilities` to empty the set. You can change both the route and the set in one call. Use `grant list` or `cooldown list` to find the full decision ID for revocation.

Update JSON consumers to [schema v5](json.md). Read the full command path from `command` and remove dependencies on `subcommand`. Parse one compact JSON line per invocation. Every handled failure includes `error`. Read `next` only when present.

Uninstall usage errors (exit 2) and runtime exceptions without a diagnostic plan (exit 1) return only the common fields and `error`. An uninstall diagnostic plan with blocking issues includes its plan fields alongside `error`.

Redirected text includes full IDs, paths, reasons, commands, and records by default. Update scripts that parse redirected text. The `-v` flag changes only the terminal view.

Remove `--color auto` and `--color always` from saved commands. Replace `--color never` with `--no-color`. For redirected Markdown from `matrix`, read the `markdown` field from `matrix --json`.

## 1. Herdr GUI Integration (`herdr-app` + `hc`)

Gongyu targets the **Herdr GUI** app (`herdr-app` together with its bundled `hc` terminal core; legacy CLI-only `herdr` is not targeted).

| OS | `herdr-core` config directory | `herdr-app` config directory |
| --- | --- | --- |
| macOS / Linux | `~/.config/herdr-core/` | `~/.config/herdr-app/` (or `$HERDR_APP_HOME`) |
| Windows | `%APPDATA%\herdr-core\` | `~/.config/herdr-app/` (or `$HERDR_APP_HOME`) |

1. Read `gongyu show herdr/config.toml`. Copy the setting (`restore_screen = true`) into `<herdr-core-dir>/config.toml` (only if not already present or after owner-approved merge).
2. In `<herdr-app-dir>/settings.json`, leave `worktrees.directory` unset (defaults to `~/.herdr/worktrees`) or set a machine-appropriate absolute path.
3. Complete the initial apply from the [installation checklist](setup.md#installation-checklist). Include the lead and worker harnesses in the approved scope. Register each Tech Lead with `gongyu lead set`. Read back the owner-approved launch identities with `gongyu lead list`.
4. Register the Herdr workers with `gongyu worker add --harness <harness> --model "<model>" --effort <effort>`. To retire an entry, use `gongyu worker remove` with the same harness, model, and effort. Read back the worker list with `gongyu worker list`.
5. Preview and run `gongyu apply --runtime herdr` with the approved home flags. Supply `--herdr-core-home` or `--herdr-app-home` on apply, doctor, and uninstall when overriding the directories above.
6. Verify the launchers and worker templates with `gongyu doctor --runtime herdr --strict`. Before using any launcher entry, check its `run` array against the owner-approved launch identity and verify [effective permissions](permissions-and-safety.md#pre-launch-effective-permission-gate).

Apply plans one update for all selected, launchable Tech Leads in `<herdr-app-dir>/programs.json`. The key is `<harness>-tech-lead`. Antigravity uses `antigravity-tech-lead`. Apply preserves the other keys and top-level fields. It builds the `run` array from the configured model and effort. It uses `--effort` for Claude and Antigravity, `--reasoning-effort` for Copilot, and `-c model_reasoning_effort=<value>` for Codex. It omits the effort flag and value for `default`. Read the launcher metadata with `gongyu show herdr/programs.json.template`.

The receipt records each launcher key and a SHA-256 digest of its JSON entry. Changes to indentation or object key order do not affect ownership. Apply adopts an unrecorded entry when it matches the generated entry. If a different unrecorded entry uses the same key, remove or rename it with the owner's approval, then rerun apply. Apply also blocks if a recorded entry with a digest has been edited, even if the lead was removed. Restore the original entry or move the edited entry to a different key before applying.

To retire a lead, run `gongyu lead remove --harness <harness> --actor owner`. Verify the remaining leads with `gongyu lead list`. Preview and run apply. Apply removes a recorded launcher only when its harness has no registered lead and its digest matches. It preserves the file, unrelated entries, and keys without a digest. Narrowing the installation scope alone does not unregister a lead. If the receipt contains launcher digests, apply requires agent, routing, or acceptance history. Restore a missing or empty ledger before applying.

Schema-3 receipts list launcher keys without digests. Apply compares each managed lead's existing launcher with the entry it would generate. If any entry differs, apply reports a conflict and makes no changes. Otherwise, apply adopts the matching entries and records their digests in a schema-4 receipt. Other launcher keys can still lack a digest until apply adopts them. Uninstall warns and preserves launcher entries with no recorded digest.

Finish saving changes to `programs.json` and the worker template files before running apply or uninstall. Wait for the command to finish before editing these files again.

Apply writes `<harness>-<model>-<effort>.md` for each registered worker in `<herdr-core-dir>/templates/`. It replaces `/` and `:` in the model with `-` and uses the file stem as the template name. Apply refreshes templates after an upgrade and deletes templates for removed workers when their bytes match the receipt. If a filename collides with an unowned template, move that file aside with the owner's approval or remove the colliding worker entry. If a generated template has been edited, preserve the edits separately or restore the original bytes before applying. The installation receipt records template filenames and digests. The source templates are available through `gongyu show herdr/templates/<harness>.md.template`.

Apply and doctor report registered workers whose harnesses are outside the selected scope. Apply blocks before writing and does not generate their templates. Remove those workers or add their harnesses to the installation scope. Doctor runs permission checks for the selected harnesses only.

`gongyu worker add` and apply planning compare filenames in Unicode NFC with case folding. If an older worker list already contains a collision, remove one entry before applying.

Apply preserves read-only templates and reports a conflict if removal is pending. If the receipt records templates, apply requires a worker list. An empty list requires recorded agent, routing, or acceptance history. If you removed the last worker from an otherwise empty ledger, apply keeps the template because the empty ledger can indicate lost state. Once you confirm the removal was deliberate and the ledger is intact, register an approved Tech Lead in a selected harness and rerun apply. If ledger loss is possible, restore the ledger or worker list from a backup before applying.

- Use `--effort default` for the harness default. The worker command omits the effort flag in this case. Check `gongyu harness list -v` for captured effort choices. A new worker registration with an unlisted value fails when Gongyu has captured choices. Check the installed CLI and selected model for supported values.
- Run `gongyu worker add --help` or `gongyu harness list -v` for supported worker permission modes. When you omit the option, Claude uses `--permission-mode auto` and Antigravity uses `--mode auto`. Choose Antigravity `--permission-mode inherit` to omit `--mode`. Verify the inherited mode and sandbox before dispatch.
- Copilot templates use `--mode interactive`. Never add `--allow-tool="shell(hc send:*)"` to a template. Copilot prompts once per callback send in manual permission mode.
- Kimi is worker-only. It uses the default `~/.kimi-code` home and Ask When Needed mode (`--yolo`). Gongyu offers no Kimi permission-mode option. Verify model approval review separately. For Kimi, `--effort` records the expected `[thinking] effort` value for the Kimi config. Gongyu does not change the Kimi config. The template description shows the expected value. The worker launch argv stays the same for a given model. The Tech Lead confirms the displayed effort matches the assigned effort before scoring.
- Template command tokenization is unverified on Windows. Check the worker's argv after its first template launch.

### Upgrade worker permission defaults

Before applying an upgrade, run `gongyu worker list` and check Claude and Antigravity workers with a null `permission_mode`. Use `gongyu apply --dry-run` or `gongyu apply --check` to show their commands before and after the upgrade. Review each command with the owner before running `gongyu apply`.

| Worker with no saved mode | Previous permission argument | New permission argument |
| --- | --- | --- |
| Claude | `--permission-mode manual` | `--permission-mode auto` |
| Antigravity | Omitted `--mode` | `--mode auto` |

Explicit mode choices carry forward. To preserve earlier launch arguments for workers with no saved mode, remove and re-register the Claude worker with `--permission-mode manual` or the Antigravity worker with `--permission-mode inherit`. Antigravity `inherit` uses the effective harness settings, so verify them before dispatch.

Existing Claude `dontAsk` registrations remain readable and removable. `gongyu worker list` warns about them. Before dispatching one of these workers, use `gongyu worker remove` and re-register it with a supported mode. New `dontAsk` registrations fail. Preview the changes with `gongyu apply --dry-run`. After the approved apply, read the generated commands again.

### Upgrade generated worker templates

Earlier releases wrote template values in YAML double quotes. Herdr passes the `command` text to `sh` as written, so a quoted command line runs as one program name and exits with "command not found". Use `gongyu apply --dry-run` or `gongyu apply --check` to review the commands before and after each generated worker template change. After review, run `gongyu apply`. Apply rewrites the generated templates it owns without quotes. Doctor and apply report a hand-written template whose whole `command` is one quoted value that contains whitespace after YAML decoding, and apply stops before it writes. This rule also rejects a quoted path to a single executable that contains spaces. Rewrite a reported line as a plain shell command line. For an executable path, prefer a path without spaces. Otherwise keep every shell escape the path needs, not only the escaped spaces. Remove the enclosing quotes and any YAML escapes such as `\"`, and keep each argument intact.

Gongyu cannot write a template for a model name that contains a colon followed by a space or ends with a colon. `gongyu worker add` rejects such a name. If an earlier release registered one, apply reports it. Remove it with `gongyu worker remove` and register a supported name.

### Upgrade the Claude lead launcher

The generated Claude Tech Lead command now includes `--allow-dangerously-skip-permissions`. The session still starts in the mode from your Claude settings. The flag adds `bypassPermissions` to the Shift+Tab cycle. It also removes Plan mode's blocks in interactive sessions. Step 1 restricts mode switching to the owner. See [Lead approval-mode switch](permissions-and-safety.md#lead-approval-mode-switch).

This release also changes the core Tech Lead policy. Review it with `gongyu show roles/tech-lead.md` and `gongyu show dispatch-brief`. Preview with `gongyu apply --dry-run --update-core` and the installation's home and runtime flags. After owner approval, run the same command without `--dry-run`. Check the Claude launcher's `run` array in `programs.json` and run `gongyu doctor --strict`. A conflicting `programs.json` entry stays unchanged for owner review. Update hand-written shortcuts separately.

## 2. Optional Shell Shortcuts (`cltl` / `atl` / `ctl` / `cxtl`)

Add shortcuts only for approved harnesses if the owner wants quick Tech Lead launch commands. Replace `<...>` placeholders with verified local values from `gongyu lead list`. Include the effort option when the configured effort differs from `default`. Leads inherit harness permission settings except where a launch flag supplies an override. Verify the effective reviewed or stricter human-prompt mode before launch. See [effective permission checks](permissions-and-safety.md#pre-launch-effective-permission-gate).

**Zsh / Bash (`~/.zshrc` or shell overlay):**

```bash
# Claude Code Tech Lead (verify permissions.defaultMode first; add --effort "<effort>" if set on the approved row)
cltl() { claude --agent tech-lead --disallowedTools Agent --allow-dangerously-skip-permissions --model "<claude-lead-model>" "$@"; }

# Antigravity Tech Lead (verify agentMode/toolPermission first; add --effort "<effort>" if set on the approved row)
atl()  { agy --agent tech-lead --model "<agy-lead-model>" "$@"; }

# Copilot CLI Tech Lead (explicit --model avoids org default drift; omit --reasoning-effort if unset on the approved row)
ctl()  { copilot --agent tech-lead --excluded-tools=task,run_dynamic_workflow,dynamic_workflows_manage --deny-tool="shell(hc exec:*)" --deny-tool="shell(hc send --force:*)" --model "<copilot-lead-model>" --reasoning-effort "<effort>" "$@"; }

# Codex CLI Tech Lead (Profile V2 reads <effective Codex home>/tech-lead.config.toml; omit -c model_reasoning_effort if unset on the approved row)
cxtl() { codex --no-daemon -p tech-lead -m "<codex-lead-model>" -c model_reasoning_effort="<effort>" "$@"; }
```

**Windows PowerShell 7 (`$PROFILE`):**

```powershell
# Verify effective harness permission settings per docs/permissions-and-safety.md; match each row's verified effort flag (omit if unset).
function cltl { claude --agent tech-lead --disallowedTools Agent --allow-dangerously-skip-permissions --model '<claude-lead-model>' @args }
function atl  { agy --agent tech-lead --model '<agy-lead-model>' @args }
function ctl  { copilot --agent tech-lead '--excluded-tools=task,run_dynamic_workflow,dynamic_workflows_manage' '--deny-tool=shell(hc exec:*)' '--deny-tool=shell(hc send --force:*)' --model '<copilot-lead-model>' --reasoning-effort '<effort>' @args }
function cxtl { codex --no-daemon -p tech-lead -m '<codex-lead-model>' -c model_reasoning_effort='<effort>' @args }
```

## 3. Custom `CODEX_HOME` and `COPILOT_HOME`

- `CODEX_HOME` and `COPILOT_HOME` must be absolute paths outside `~/.agents/`. `COPILOT_HOME` must not contain a literal `~` (Copilot CLI does not expand `~`).
- `--home` ignores ambient harness homes. Supply custom paths with `--codex-home` or `--copilot-home` on each `gongyu` invocation (`doctor`, `apply`, and `uninstall`), because `~/.agents/gongyu.json` does not save harness home overrides.
- Before launch, verify that the launch terminal uses the intended harness home. Doctor adds the environment assignment, in POSIX shell or Windows PowerShell form, only when the selected home differs from the one that doctor's own environment resolves.
- After convergence, use the `Launch:` command for the chosen Codex or Copilot lead. The PowerShell form keeps the environment variable set for the rest of that PowerShell session.
- Set the matching `CODEX_HOME` or `COPILOT_HOME` in the Herdr app and Gongyu environments. If the resolved home differs, apply blocks the launcher update because the `run` array cannot set the variable.
- Verify that the custom-home role loaded. [Role Load Check](usage.md#step-1-role-load-check)
- Setting `COPILOT_HOME` disables Copilot CLI's default `~/.agents/skills` lookup. To load both bundled skills, link or copy the `dispatch-brief` and `harness-probe` directories from `~/.agents/skills/` into `<COPILOT_HOME>/skills/`.

### Optional Herdr skill discovery

For Herdr skill discovery outside Gongyu Tech Lead sessions, you can install `skills/herdr-core/SKILL.md` from the upstream `herdrdev/herdr-core` repository yourself. Gongyu does not install, update, or remove that skill.

## 4. Optional Live Verification Drills

Run these live drills after `gongyu doctor --strict` passes when troubleshooting or validating a new harness setup:

- **Role isolation check:** confirm a plain worker session does not load `tech-lead` instructions, while explicit `--agent tech-lead` / `codex -p tech-lead` loads your composed role.
- **Antigravity (`agy`) tool boundary check:** launch `agy --agent tech-lead` from `$HOME` and from a repo checkout; confirm it resolves `~/.gemini/config/agents/tech-lead.md` with only the 9 allowlisted built-in tools (no built-in `invoke_subagent` / `swarm` tools).
- **End-to-end handoff smoke (Herdr GUI):** follow the 2-step smoke test in **[docs/usage.md](usage.md)**.

## 5. Uninstall

1. Run `gongyu uninstall --dry-run` with the same home flags used for installation. Review the planned `remove` and `skip` actions and any ownership conflicts. Existing Herdr skills and links stay in place.
2. Run `gongyu uninstall` with those options. A preflight conflict stops all removals. If an I/O error interrupts execution, correct the reported problem and rerun the command. The scope record is removed last.
3. Confirm removal of the launcher entries and worker templates that match their recorded digests. Review warnings for entries or templates preserved because they were edited or lack a launcher digest. Uninstall preserves the other keys and the `programs.json` file. You can remove shell shortcuts separately. To remove the CLI itself, run `uv tool uninstall gongyu`.
