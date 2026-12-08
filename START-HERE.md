# Gongyu Convergence Guide (`START-HERE.md`)

Hand this file to your AI coding agent inside a cloned or updated `gongyu` repository. One idempotent protocol handles **fresh machines**, **routine upstream updates**, and **migrations from older (`v0.1.0` / `v0.2.0`) or hand-edited setups** — keeping upstream core (`sources/`, `scripts/`, `skills/`) cleanly separated from owner/machine-local overlays (`local/`).

## Quick Start (For Humans)

Open your AI coding agent inside your local `gongyu` clone and paste:

```text
Read START-HERE.md and follow its Agent Convergence Protocol.
First run Phase 1 (read-only audit via core/scripts/audit.py --json).
Summarize the current host state and present only the required choices or proposed actions, then wait for my explicit confirmation before installing, editing configs, or launching sessions.
```

---

## Agent Convergence Protocol

Follow Phases 1–4 in order. Never skip read-only checks, never enter credentials automatically, never write literal `<...>` config placeholders into active configs or templates, never hand-edit generated files or `~/.agents/sources/*`, and never enable low-friction harness permission modes or widen delegation beyond the safe in-scope default without explicit owner approval.

### Phase 1: Read-Only Convergence Audit

Inspect the current machine with zero disk writes using the packaged stdlib Python 3.11+ auditor (`core/scripts/audit.py`). See `docs/overlays.md` for the directory ownership contract.

**macOS / Linux (Bash / zsh):**

```bash
python3 core/scripts/audit.py --json
```

**Windows (PowerShell 7):**

```powershell
python core\scripts\audit.py --json
```

- Pass `--harnesses <list>` (or `--all-harnesses`), `--skip-herdr`, `--codex-home <path>`, or `--copilot-home <path>` to scope the audit to a known subset or custom harness home; without `--harnesses`, `audit.py` auto-detects installed CLIs via `PATH` only (disabling Python bytecode writes and spawning zero child processes by default). Pass `--probe-versions` only when you explicitly want `<cli> --version` output for selected CLIs.
- When running `audit.py` outside a `gongyu` checkout (for example, from `~/.agents/scripts/audit.py`), pass `--repo <path-to-gongyu>` so upstream core parity is verified; without `--repo`, present regular upstream files that pass applicable mode checks are marked `unverified` (missing, conflicting, or wrong-mode files retain their actionable status), `--strict` always exits nonzero, and `summary.state` reports `"unverified"` once no higher-priority actionable state (`conflict`, `needs-migration`, `fresh`, `needs-update`, or `needs-onboarding`) applies.
- If `python3` / `python` 3.11+ is missing on the machine, stop and ask the owner to install Python 3.11+ (required by `audit.py` and `sync.py`) before proceeding.
- Summarize the audit JSON in a short table: `summary.state`, installed vs. missing CLIs, Windows Developer Mode (on Windows), upstream core parity, `~/.agents/local/{global,tech-lead}.md` status, generated target status, harness links, and any deprecated/shadow findings.
- **Fast exit:** If `summary.state` is `"converged"` and the owner did not ask to change harnesses, models, or permissions, report that the host is already converged and **stop** (zero writes).

### Phase 2: Branch by Audit State (Ask Once, Wait for Approval)

Present only the decisions required for the observed `summary.state`, and wait for explicit owner approval before changing any file:

- **If `summary.state` is `"conflict"`:**
  - Report every hard conflict verbatim (unsafe ancestor symlink/junction, wrong-target symlink, wildcard `shell(hc send:*)` grant in a Herdr template or `programs.json`, unreadable/BOM overlay, or destination type collision). Resolve conflicts with the owner before installing or syncing.
- **If `summary.state` is `"needs-update"` (already on the layered `sources/` + `local/` layout):**
  - List the exact outdated or missing upstream core files (`sources/`, `scripts/`, `skills/`), harness links, or generated outputs.
  - Confirm the approved `--harnesses` / `-Harnesses` subset, Herdr opt-in/out (`--skip-herdr` / `-SkipHerdr`), and approval to run the installer with `--force-core` / `-ForceCore` (which updates only upstream core and re-syncs generated files — `~/.agents/local/` is never overwritten). Do **not** re-ask unchanged onboarding choices unless the owner asks to modify them.
- **If `summary.state` is `"needs-migration"` (`v0.1.0` / `v0.2.0` mixed files, unmanaged `~/.agents/AGENTS.md`, `~/.agents/agents/tech-lead.md`, retired `sync-tech-lead.py`, old `sync-tech-lead.py` generated role files, or symlinked Tech Lead destinations):**
  - Present a concrete inventory and migration plan and wait for explicit owner approval:
    1. Copy every existing unmanaged, mixed, or deprecated file to a backup directory outside discovery paths (`~/.agents/local/backups/<YYYY-MM-DD>-gongyu-migration/`), including old `~/.agents/AGENTS.md`, old `~/.agents/sources/tech-lead.md` (`v0.2.0`) or `~/.agents/agents/tech-lead.md` (`v0.1.0`), and any existing generated role files carrying the retired `sync-tech-lead.py` header.
    2. Extract personal/team global preferences from the backed-up `AGENTS.md` into `~/.agents/local/global.md` (never symlink `local/*.md` back to `~/.agents/sources/*` or any generated output; if a dotfiles manager such as `chezmoi` owns `~/.agents/AGENTS.md`, identify its source and ask the owner to point the dotfiles manager at `~/.agents/local/global.md` instead).
    3. Extract verified `Harnesses & Capabilities`, `Active Matrix` (preserving every earned `n` count and `excluded` row, and carrying forward the established primary Tech Lead row as `` - **Primary Tech Lead**: `<harness>` · `<model>` `` inside `## Active Matrix` — append ``(`<effort>`)`` if multiple rows share the same model, and ask the owner only if the historical assignment is ambiguous), `Writing and Review Bindings`, installed Herdr templates, and any existing `Delegation override` or legacy `User-granted delegation` clause (preserving `DISABLED` or its explicit scope unless the owner explicitly replaces that choice during migration) from the backed-up `tech-lead.md` into `~/.agents/local/tech-lead.md`.
    4. Remove only the owner-approved retired paths: old unmanaged `~/.agents/AGENTS.md`, dependent instruction symlinks that would become dangling when `AGENTS.md` is removed (`~/.gemini/AGENTS.md`, `<effective Codex home>/AGENTS.md`, `<effective Copilot home>/copilot-instructions.md` — the installer recreates them cleanly), `~/.agents/agents/tech-lead.md` and empty `~/.agents/agents/`, retired `~/.agents/scripts/sync-tech-lead.py`, and old `v0.1.0` Tech Lead symlinks (including the nested `v0.1.0` Antigravity symlink `~/.gemini/config/agents/tech-lead/agent.md` and empty `~/.gemini/config/agents/tech-lead/` directory) or `v0.2.0` `sync-tech-lead.py`-generated role files (`~/.claude/agents/tech-lead.md`, `~/.gemini/config/agents/tech-lead.md`, `<effective Codex home>/tech-lead.config.toml`, `<effective Copilot home>/agents/tech-lead.agent.md`). Re-run `audit.py --json` to verify conflicts cleared, then execute Phase 3 Step 1 (`--force-core` / `-ForceCore` if any old upstream files remain) and Phase 4.
- **If `summary.state` is `"fresh"` or `"needs-onboarding"`:**
  - Ask these 4 targeted choices once and wait for explicit answers:
    1. **Harnesses & Optional Herdr:**
       - Which harnesses to configure (`claude`, `agy`, `codex`, `copilot`). This approved list controls every link, config edit, launcher, shortcut, and verification step.
       - Whether to configure **Herdr** (`hc` / `herdr-app`) for persistent worker terminals.
    2. **Primary Tech Lead Harness & Model:**
       - Which **approved harness** (`claude`, `agy`, `codex`, or `copilot` from Choice 1) and verified model row to designate as `` - **Primary Tech Lead**: `<harness>` · `<model>` `` on this machine (`--agent tech-lead` for `claude`, `agy`, and `copilot`; `-p tech-lead` via Codex Profile V2 for `codex`).
       - Note that under `codex -p tech-lead`, live `hc` dispatch remains subject to Codex's global `sandbox_mode`, `approval_policy`, and `<effective Codex home>/rules/default.rules` (default `~/.codex/rules/default.rules`; do **not** widen `default.rules` to `hc run` or `hc exec`).
    3. **Optional Overlays, Templates & Shell Shortcuts:**
       - Any personal global rules to place in `~/.agents/local/global.md` (for example, conversation language or default browser profile).
       - If Herdr is approved: which `<harness>-<model ID>-<effort>.md` worker templates to generate locally from `herdr/templates/*.md.template` after probing live model catalogs, and whether to merge Tech Lead entries from `herdr/programs.json.template`.
       - Whether to add optional Tech Lead shell shortcuts (`cltl`, `atl`, `ctl`, `cxtl`) to the user's shell profile.
    4. **Permissions & Delegation Boundary:**
       - Whether to keep **stricter default harness prompts** (recommended on personal machines; see `docs/permissions-and-safety.md`) or opt in to lower-friction harness settings (such as Claude `--permission-mode auto`, `agy` `--mode auto`, or macOS/Linux sandbox callback opt-ins for `hc send` and `~/.agents/local/runs`).
       - Whether to keep Gongyu's default **safe in-scope worker approval delegation** (after `hc read <t>`, Tech Lead approves one-time folder trust, authorized worktree/repo writes, and routine in-scope local commands via `hc keys`; `hc send --force`, credentials, and other sessions' terminals remain prohibited, and persistent folder trust, live hosts, pushes, and irreversible actions still require explicit per-action/per-target human approval) or disable/restrict it via `Delegation override` in `~/.agents/local/tech-lead.md`.

### Phase 3: Execute Approved Steps

#### Step 0: Verify Prerequisites (Stop on Missing Tools)

- Check Phase 1 audit output for every approved harness (`claude`, `agy`, `codex`, `copilot`), **Python 3.11+** (`host.python_ok == true`, with stdlib `tomllib` required by `sync.py` and `audit.py`), plus `hc`, `herdr-app`, and Windows `sh.exe` **only if Herdr is approved** (`sh.exe` is required by `hc` templates on Windows core `0.1.23`).
- On Windows, if new symlinks are required and `host.windows_developer_mode` is not `1`, stop and ask the owner to enable Windows Developer Mode (or use an elevated shell) before Step 1.
- If any chosen prerequisite is missing or failed its version probe, stop before Step 1 and ask the owner either to install it from its trusted vendor source or to narrow the approved harness/Herdr list.

#### Step 1: Dry-Run and Install Upstream Core + Harness Links + Composed Outputs

Both installers run a **two-phase preflight -> apply** check (identical checks in dry-run and apply), reject destination symlinks/reparse points even with force flags, preserve everything under `~/.agents/local/` (overlays, `dispatch-log.md`, `runs/`), touch **only** the harnesses passed to `--harnesses` / `-Harnesses`, and run `~/.agents/scripts/sync.py` to compose read-only `~/.agents/AGENTS.md` and per-harness `tech-lead` outputs (`~/.claude/agents/tech-lead.md`, `~/.gemini/config/agents/tech-lead.md`, `<effective Codex home>/tech-lead.config.toml`, and `<effective Copilot home>/agents/tech-lead.agent.md`).

**macOS / Linux:**

```bash
# Replace claude,codex with the approved subset of (claude, agy, codex, copilot).
# Add --skip-herdr if Herdr was declined. Add --force-core when updating existing upstream core files.
bash ./scripts/install.sh --harnesses claude,codex --dry-run
# Review every [dry-run], [skip], and [ok] line with the user; then apply:
bash ./scripts/install.sh --harnesses claude,codex
```

**Windows (PowerShell 7):**

```powershell
# Run in the same PowerShell 7 session; replace copilot,codex with the approved subset of (claude, agy, codex, copilot).
# Add -SkipHerdr if Herdr was declined. Add -ForceCore when updating existing upstream core files.
& .\scripts\install.ps1 -Harnesses copilot,codex -DryRun
# Review every [dry-run], [skip], and [ok] line with the user; then apply:
& .\scripts\install.ps1 -Harnesses copilot,codex
```

- In same-session `&` calls, `-Harnesses` accepts a PowerShell array or comma-separated list. In child `pwsh -File` calls, pass one comma-separated string (for example, `-Harnesses copilot,codex`).
- When updating an already-converged machine to a newer `gongyu` release, pass `--force-core` (Bash) or `-ForceCore` (PowerShell) on both dry-run and apply. It updates upstream files under `~/.agents/{sources,scripts,skills}/` and generated Herdr manuals while leaving `~/.agents/local/` untouched.
- If dry-run preflight reports any conflict, stop, inspect the conflict with the owner, resolve it, and re-run dry-run before applying.

#### Step 2: Probe Live Model Catalogs, Finalize `~/.agents/local/{global,tech-lead}.md`, and Re-Sync

Skip this step on routine `needs-update` runs where `~/.agents/local/tech-lead.md` is already valid and the owner requested no overlay changes.

- Inspect available model IDs **only for the approved CLIs** via non-session inventory commands or CLI config inspection (do not open interactive sessions before Step 3's permission gate).
- Create or update `~/.agents/local/tech-lead.md` from `core/templates/local-tech-lead.md.template`, filling real verified model IDs, effort levels, and capabilities **only for the approved harnesses** (remove rows for unselected harnesses or mark them `excluded` with basis `not configured on this machine`).
  - Set `` - **Primary Tech Lead**: `<harness>` · `<model>` `` (adding ``(`<effort>`)`` whenever multiple rows share the same harness and model) in `## Active Matrix` to match the owner-chosen approved Tech Lead row, and mark that row `assigned`. On a **fresh** machine, keep `n = 0` on every row so evidence is earned on this host.
  - On a **migration**, preserve previously earned `n` counts, statuses, and bases from the backed-up `tech-lead.md`.
  - **Preserving the cross-family floor on single-family setups:** if the approved harnesses span only **one** model family (for example, GPT-only or Claude-only), do **not** substitute a same-family model as a cross-family checker in `Writing and Review Bindings`. Mark cross-family checker slots as `unavailable (single-family host)`, treat gated tasks as pending cross-family review, and stop for explicit owner authorization before proceeding under a single-family exception until a second model family is configured.
  - Record the owner's `Delegation override` choice (`DEFAULT` for safe in-scope worker prompt delegation, `DISABLED` for manual confirmation on every worker prompt, or an explicit owner-approved scope).
- If the owner wants personal global overrides (language, default browser profile, local toolchain or team notes), create or update `~/.agents/local/global.md` from `core/templates/local-global.md.template` (with zero unresolved `<...>` placeholders).
- **Re-sync generated read-only outputs** after editing `~/.agents/local/global.md` or `~/.agents/local/tech-lead.md` (pass `--only global,<approved-harnesses>` unless all four harnesses `claude,agy,codex,copilot` were approved; omitting `--only` syncs all five targets and creates missing harness directories):
  - **macOS / Linux:** `python3 "$HOME/.agents/scripts/sync.py" --home "$HOME" --only global,<approved-harnesses> && python3 "$HOME/.agents/scripts/sync.py" --home "$HOME" --only global,<approved-harnesses> --check`
  - **Windows (PowerShell 7):** `python "$HOME\.agents\scripts\sync.py" --home "$HOME" --only global,<approved-harnesses>; if ($LASTEXITCODE -eq 0) { python "$HOME\.agents\scripts\sync.py" --home "$HOME" --only global,<approved-harnesses> --check }`
  - Because passing `--home` suppresses environment overrides, append custom harness flags to **both** the sync and `--check` commands whenever custom homes are configured (using absolute paths; `COPILOT_HOME` must not contain a literal `~`, because Copilot CLI does not expand `~` in `COPILOT_HOME`):
    - **macOS / Linux:** `--codex-home "$CODEX_HOME"` / `--copilot-home "$COPILOT_HOME"`
    - **Windows (PowerShell 7):** `--codex-home "$env:CODEX_HOME"` / `--copilot-home "$env:COPILOT_HOME"`

#### Step 3: Pre-Launch Effective Permission Gate (Applies to ALL Approved Harnesses and EVERY Live Launch)

Before launching **any** session (Phase 4 verification, role discovery, smoke tests, shortcuts, GUI launchers, templates, or later Tech Lead dispatches), verify the **exact invocation** — executable, arguments, launch directory, and **all** active permission sources (user, project, local, managed, and any `--settings` override, including built-in defaults and any pre-existing explicit allow or bypass grants). Re-run this check whenever arguments, launch directory, or any settings source changes.

- **If the owner chose stricter prompts (default):**
  - Inspect all active settings sources and built-in startup defaults for every approved harness:
    - **Antigravity (`agy`):** inspect `~/.gemini/antigravity-cli/settings.json` (and any `--settings` override) for `agentMode`, `toolPermission`, `allowNonWorkspaceAccess`, and `permissions.allow`. Note that `agy` v1.5.7+ can start in `auto` where available when `agentMode` is unset, and `accept-edits` automatically approves workspace file creation and edits (so `accept-edits` is **not** a strict prompt-based mode). Under stricter prompts, require explicit prompt-based `toolPermission` / restrictive `agentMode` in settings (or `--mode plan` for read-only work, plus `--sandbox` if desired), and require explicit owner opt-in before enabling `accept-edits` or `auto`.
    - **Claude (`claude`):** inspect user (`~/.claude/settings.json`), project, local, and managed Claude settings for `permissions.defaultMode` and `permissions.allow`. Interactive launches that omit `--permission-mode` (such as bare `cltl` or `programs.json` entries) can default to `auto` where eligible; require explicit `--permission-mode manual` (or `plan` for read-only work) or a verified restrictive `defaultMode` in settings.
    - **Copilot (`copilot`):** resolve the effective Copilot configuration directory (default `~/.copilot/` or custom config dir), managed policy, `settings.json` (`defaultMode`, `defaultPermissionMode`), and the effective saved approval store (`permissions-config.json` or legacy saved approvals). Note that `--mode interactive` sets only the **agent** mode, not the permission mode: when user and managed `defaultPermissionMode` are unset, an eligible interactive Copilot session can still start in `assisted` (classifier-assisted auto-approvals). Under stricter prompts, require an explicit verified prompt-based permission mode and explicit owner opt-in before relying on `assisted` or `autopilot`.
    - **Codex (`codex`):** inspect `<effective Codex home>/config.toml` (`sandbox_mode`, `approval_policy`) and `<effective Codex home>/rules/default.rules` (default `~/.codex/` unless `$CODEX_HOME` is set).
  - A restrictive CLI mode flag alone does not verify that pre-existing explicit grants were reviewed.
  - Before starting any session or activating any launcher/shortcut/template, either **(a)** tighten active saved settings sources (and review/remove unwanted explicit grants) and bind any required explicit prompt-based permission mode into every final invocation (`programs.json`, `cltl`/`atl`, templates, Phase 4 commands), or **(b)** obtain explicit owner opt-in to automatic edits (`accept-edits`), classifier-assisted (`assisted`), or `auto` permissions for that harness. Never pass permission-weakening flags (`--dangerously-skip-permissions`, `--mode auto`, `--mode accept-edits`, `--permission-mode auto`/`acceptEdits`/`bypassPermissions`, or unreviewed `--settings`) when stricter prompts apply. If any invocation cannot pass this check, **stop** and do not activate or run it.
- **If the owner opted in to sandbox callback grants or lower-friction settings:** apply only the owner-approved items documented in `docs/permissions-and-safety.md`.

#### Step 4: Configure Herdr and Generate Approved Worker Templates (ONLY if Herdr Was Approved)

Skip Step 4 completely if the owner declined Herdr in Phase 2 Choice 1 (or on routine `needs-update` runs with no Herdr changes).

| OS | `herdr-core` config directory | `herdr-app` config directory |
| --- | --- | --- |
| macOS / Linux | `~/.config/herdr-core/` | `~/.config/herdr-app/` (or `$HERDR_APP_HOME`) |
| Windows | `%APPDATA%\herdr-core\` | `~/.config/herdr-app/` (or `$HERDR_APP_HOME`) |

1. Merge `restore_screen = true` from `herdr/config.toml` into `<herdr-core-dir>/config.toml`.
2. In `<herdr-app-dir>/settings.json`, leave `worktrees.directory` unset (defaults to `~/.herdr/worktrees`) or set a machine-appropriate absolute path.
3. If approved, stage a copy of `herdr/programs.json.template`, fill verified model IDs and `<effort>`, ensure every merged `"run"` array satisfies Step 3's Effective Permission Gate, validate JSON syntax, and merge only approved entries into `<herdr-app-dir>/programs.json`.
4. Generate each approved worker template from `herdr/templates/<harness>.md.template` (`claude.md.template`, `agy.md.template`, `codex.md.template`, `copilot.md.template`), staging **outside** `<herdr-core-dir>/templates/` first:
   - Name each active template `<harness>-<model ID>-<effort>` (matching `<active-name>.md` and `name:` frontmatter; keep roles in `~/.agents/local/tech-lead.md` and briefs, never in template names), following four rules:
     1. **Provider prefix with `/`:** keep only the part after the last `/` (for example, `codex-<model>-high` for `provider/<model>`).
     2. **Colon `:` or effort already in model ID:** replace `:` with `-` for valid cross-OS filenames and do not repeat the effort.
     3. **Harness already starts model ID:** do not repeat the harness prefix.
     4. **Distinct efforts or versions:** create a separate template name instead of mutating the model inside an existing name.
   - **Claude (`claude.md.template`):** set `<claude-permission-mode>` to `auto` **only** if the owner opted in during Phase 2 Choice 4; otherwise set `manual` (or `plan` for read-only workers) and satisfy Step 3 before activation.
   - **Antigravity (`agy.md.template`):** set `<agy-effort-flags>` to `--effort <agy-effort>` whenever `<agy-model>` does not already embed effort (omit and collapse spaces if it does); set `<agy-mode-flags>` to `--mode auto` (or `--mode accept-edits`) **only** if the owner opted in during Phase 2 Choice 4, otherwise satisfy Step 3 first and use an explicit verified prompt-based configuration or `--mode plan` for read-only workers (plus `--sandbox` if desired; remember unset `agentMode` on `agy` v1.5.7+ can default to `auto` and `accept-edits` auto-approves workspace edits), setting `<agy-mode-desc>` accurately.
   - **Codex (`codex.md.template`):** verify `codex --help` supports `--no-daemon` before activating. After any edit to Codex `hooks.json`, open `codex` once interactively by hand to clear its hook-review dialog before template dispatch.
   - **Copilot (`copilot.md.template`):** keep reusable templates free of wildcard `--allow-tool="shell(hc send:*)"` grants; use a direct CLI launch with literal `--allow-tool="shell(hc send <parent_id>:*)"` when preapproving callbacks. Because `--mode interactive` does not set permission mode, satisfy Step 3's prompt-based Copilot permission check before launching unless the owner opted in to `assisted` approvals.
   - Confirm **zero** unresolved `<...>` placeholders remain in `name:`, `description:`, or `command:`, move verified files into `<herdr-core-dir>/templates/`, and verify with `hc templates`.

#### Step 5: Optional Shell Shortcuts (Only if Approved in Phase 2 Choice 3)

Add only the shortcuts the user approved to `~/.zshrc` / `~/.bashrc` or PowerShell `$PROFILE` (or your shell profile overlay), replacing `<claude-lead-model>`, `<agy-lead-model>`, `<copilot-lead-model>`, `<codex-primary-model>`, and `<effort>` with verified local values.

**Shortcut permission guard:** Because convenience shortcuts forward caller arguments (`"$@"` / `@args`), tighten saved settings in Step 3 first when stricter prompts apply, and add an argument check (or skip creating forwarding shortcuts and run verified Step 3 commands directly) if you want the shortcut itself to reject permission-weakening flags (`--dangerously-skip-permissions`, `--mode auto`, `--permission-mode auto`/`bypassPermissions`, or `--settings`).

**zsh / bash (macOS & Linux):**

```bash
cltl() {
  local has_model=0 arg
  for arg in "$@"; do
    case "$arg" in --) break ;; --model|--model=*) has_model=1 ;; esac
  done
  if [ "$has_model" -eq 0 ]; then
    claude --agent tech-lead --model "<claude-lead-model>" "$@"
  else
    claude --agent tech-lead "$@"
  fi
}
atl() {
  local has_model=0 arg
  for arg in "$@"; do
    case "$arg" in --) break ;; --model|--model=*|-m) has_model=1 ;; esac
  done
  if [ "$has_model" -eq 0 ]; then
    agy --agent tech-lead --model "<agy-lead-model>" "$@"
  else
    agy --agent tech-lead "$@"
  fi
}
ctl() {
  local extra=() arg has_model=0 has_effort=0
  for arg in "$@"; do
    case "$arg" in
      --) break ;;
      --model|--model=*|-m) has_model=1 ;;
      --reasoning-effort|--reasoning-effort=*) has_effort=1 ;;
    esac
  done
  [ "$has_model" -eq 0 ] && extra+=(--model "<copilot-lead-model>")
  [ "$has_effort" -eq 0 ] && extra+=(--reasoning-effort "<effort>")
  copilot --agent tech-lead "${extra[@]}" "$@"
}
cxtl() {
  codex --no-daemon -p tech-lead -m "<codex-primary-model>" -c "model_reasoning_effort=<effort>" "$@"
}
```

**PowerShell 7 (Windows):**

```powershell
function cltl {
    $hasModel = $false
    foreach ($arg in $args) {
        if ($arg -eq '--') { break }
        if ($arg -match '^--model(=|$)') { $hasModel = $true; break }
    }
    $extra = if ($hasModel) { @() } else { @('--model', '<claude-lead-model>') }
    claude --agent tech-lead @extra @args
}
function atl {
    $hasModel = $false
    foreach ($arg in $args) {
        if ($arg -eq '--') { break }
        if ($arg -match '^(--model|-m)(=|$)') { $hasModel = $true; break }
    }
    $extra = if ($hasModel) { @() } else { @('--model', '<agy-lead-model>') }
    agy --agent tech-lead @extra @args
}
function ctl {
    $hasModel = $false; $hasEffort = $false
    foreach ($arg in $args) {
        if ($arg -eq '--') { break }
        if ($arg -match '^(--model|-m)(=|$)') { $hasModel = $true }
        if ($arg -match '^--reasoning-effort(=|$)') { $hasEffort = $true }
    }
    $extra = @()
    if (-not $hasModel) { $extra += @('--model', '<copilot-lead-model>') }
    if (-not $hasEffort) { $extra += @('--reasoning-effort', '<effort>') }
    copilot --agent tech-lead @extra @args
}
function cxtl {
    codex --no-daemon -p tech-lead -m '<codex-primary-model>' -c 'model_reasoning_effort=<effort>' @args
}
```

### Phase 4: Verify End to End (Scope to Approved Harnesses & Tools)

1. **Deterministic disk convergence check (mandatory on every run):**
   - **macOS / Linux:** `python3 core/scripts/audit.py --harnesses <approved-harnesses> [--skip-herdr] --strict`
   - **Windows (PowerShell 7):** `python core\scripts\audit.py --harnesses <approved-harnesses> [--skip-herdr] --strict`
   - Pass `--codex-home` / `--copilot-home` whenever custom harness homes are configured. Confirm exit code `0` and `state: converged`.
2. **Role discovery and declared tool verification (mandatory on fresh installs, migrations, or changed loading routes):**
   - Before **every** live session below, verify that the exact executable, arguments, launch directory, and all active settings sources satisfy the Step 3 Effective Permission Gate.
   - From an unrelated directory (and from `$HOME` itself when verifying `agy`), start each approved Tech Lead launcher (`claude --agent tech-lead`, `agy --agent tech-lead`, `copilot --agent tech-lead`, or `codex -p tech-lead`, using the exact Step 3 gate-passing command and settings) and verify **both** role discovery (`tech-lead` + composed `~/.agents/local/tech-lead.md` bindings + `~/.agents/local/dispatch-log.md`) **and** actual declared tool availability:
     - For **`agy --agent tech-lead`**: confirm all 9 declared native tools (`read_file`, `edit_file`, `write_file`, `run_command`, `manage_task`, `schedule`, `search_web`, `update_steps`, `ask_question`) and any configured global MCP tools are present, while the 6 built-in subagent/swarm tools are absent — both inside a repository and from `$HOME`.
     - For **`claude --agent tech-lead`** and **`copilot --agent tech-lead`**: confirm full native and MCP tool inheritance.
     - For **`codex -p tech-lead`**: confirm `<effective Codex home>/tech-lead.config.toml` loads alongside base `AGENTS.md` without altering global `sandbox_mode` or `default.rules`.
   - Start an ordinary worker without `--agent tech-lead` (or without `-p tech-lead` for Codex) and verify it loads the composed global rules (including `~/.agents/local/global.md` when present) and does **not** load the Tech Lead role.
3. **Smoke test (fresh installs or Herdr changes):**
   - **If Herdr was approved (inside Herdr):**
     - **Prerequisites:** Run from an interactive terminal inside Herdr (`HC_TERMINAL_ID` / `$env:HC_TERMINAL_ID` set), with `hc` installed and `~/.agents/skills/hc/SKILL.md` present.
     - Compute the local SHA-256 of `~/.agents/skills/hc/SKILL.md`, generate a unique worker name (`smoke-<8-hex>`), and dispatch **one approved, locally verified worker** (either a direct CLI launch following `tech-lead.md` or a locally generated `<harness>-<model ID>-<effort>` template) with `--cwd ~/.agents/skills/hc` to read only `SKILL.md`, compute its SHA-256 without editing files or starting agents, and run `hc send <literal-parent-id>` as a shell command returning one line with `<worker-name>` and the 64-hex hash.
     - Inspect `hc get <worker>` and `hc read <worker>`, wait with one `hc wait <worker>` per tool call, verify the callback matches `<worker-name>` and the local SHA-256, then clean up (`hc kill <worker>` and `hc rm <worker>`).
   - **If Herdr was declined:** Open one read-only session per approved harness from an unrelated directory and verify the active model, effective permission mode, and global instruction discovery (`AGENTS.md`).
