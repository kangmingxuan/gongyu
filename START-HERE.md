# Gongyu Onboarding Guide (`START-HERE.md`)

Hand this file to your AI coding agent inside a cloned `gongyu` repository so it can probe your installed CLIs, walk you through 4 targeted choices, install only the harnesses you approve, fill your real local model IDs, and verify the setup end to end.

## Quick Start (For Humans)

Open your AI coding agent inside your local `gongyu` clone and paste:

```text
Read START-HERE.md and follow its Agent Onboarding Protocol.
First run Phase 1 (read-only environment probe).
Then present the 4 setup choices in Phase 2 and wait for my explicit confirmation before installing links, editing configs, or launching sessions.
```

---

## Agent Onboarding Protocol

Follow Phases 1–4 in order. Never skip read-only checks, never enter credentials automatically, never write literal `<...>` placeholders into active configs or templates, and never enable low-friction permissions or delegation without explicit owner approval.

### Phase 1: Read-Only Environment Probe

Inspect the current machine without modifying any file or configuration.

**macOS / Linux (Bash / zsh):**

```bash
printf 'OS: %s (%s)\n' "$(uname -s)" "$(uname -m)"
for cmd in claude agy codex copilot hc herdr-app mise chezmoi python3; do
  if [ -n "${ZSH_VERSION:-}" ]; then
    bin_path="$(whence -p "$cmd" 2>/dev/null || true)"
  else
    bin_path="$(type -P "$cmd" 2>/dev/null || true)"
  fi
  if [ -z "$bin_path" ]; then
    printf '%-11s MISSING\n' "$cmd"
    continue
  fi
  if out="$("$bin_path" --version 2>&1)"; then
    first_line="$(printf '%s\n' "$out" | awk 'NF {print; exit}')"
    if [ -n "$first_line" ]; then
      printf '%-11s %s (%s)\n' "$cmd" "$bin_path" "$first_line"
    else
      printf '%-11s %s (version probe returned empty output)\n' "$cmd" "$bin_path"
    fi
  else
    rc=$?
    printf '%-11s %s (version probe failed, exit %d)\n' "$cmd" "$bin_path" "$rc"
  fi
done
for p in "$HOME/.agents" "$HOME/.claude/CLAUDE.md" "$HOME/.claude/agents" "$HOME/.codex" "$HOME/.gemini" "$HOME/.copilot" "$HOME/.config/herdr-core" "$HOME/.config/herdr-app"; do
  [ -e "$p" ] || [ -L "$p" ] && ls -ld "$p"
done
```

**Windows (PowerShell 7):**

```powershell
Write-Output "PowerShell: $($PSVersionTable.PSVersion)"
$devMode = (Get-ItemProperty -LiteralPath 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\AppModelUnlock' -ErrorAction SilentlyContinue).AllowDevelopmentWithoutDevLicense
Write-Output "Windows Developer Mode (AllowDevelopmentWithoutDevLicense) = $devMode"

$prevNative = $PSNativeCommandUseErrorActionPreference
$PSNativeCommandUseErrorActionPreference = $false
try {
    foreach ($cmd in 'claude', 'agy', 'codex', 'copilot', 'hc', 'herdr-app', 'sh.exe', 'mise', 'chezmoi') {
        $found = Get-Command $cmd -CommandType Application,ExternalScript -ErrorAction SilentlyContinue | Select-Object -First 1
        if (-not $found) {
            Write-Output ("{0,-11} MISSING" -f $cmd)
            continue
        }
        $fullOut = (& $found.Source --version 2>&1 | Out-String)
        $exitCode = $LASTEXITCODE
        $firstLine = ($fullOut -split "`r?`n" | Where-Object { $_.Trim() -ne '' } | Select-Object -First 1)
        if ($exitCode -ne 0 -or [string]::IsNullOrWhiteSpace($firstLine)) {
            Write-Output ("{0,-11} {1} (version probe failed, exit {2})" -f $cmd, $found.Source, $exitCode)
        } else {
            Write-Output ("{0,-11} {1} ({2})" -f $cmd, $found.Source, $firstLine.Trim())
        }
    }
} finally {
    $PSNativeCommandUseErrorActionPreference = $prevNative
}

@(
    "$HOME\.agents", "$HOME\.claude\CLAUDE.md", "$HOME\.claude\agents", "$HOME\.codex",
    "$HOME\.gemini", "$HOME\.copilot", "$env:APPDATA\herdr-core", "$HOME\.config\herdr-app"
) | Where-Object { Test-Path -LiteralPath $_ } | ForEach-Object {
    $it = Get-Item -Force -LiteralPath $_
    "$($it.Mode) $($it.FullName) [LinkType=$($it.LinkType)]"
}
```

Summarize the probe results in a short table (installed vs. missing CLIs, existing `~/.agents` or harness paths, and Windows Developer Mode status if on Windows).

### Phase 2: Directed Choices (Ask Once, Wait for Approval)

Ask the user these 4 targeted questions and wait for explicit answers before changing any file:

1. **Harnesses & Optional Herdr:**
   - Which harnesses to configure (`claude`, `agy`, `codex`, `copilot`). This approved list controls every link, config edit, launcher, shortcut, and verification step.
   - Whether to configure **Herdr** (`hc` / `herdr-app`) for persistent worker terminals.
2. **Primary Tech Lead Harness:**
   - Which **approved, Tech Lead-capable harness** (`claude`, `agy`, or `copilot` from Choice 1) to use as primary Tech Lead on this machine. (`codex` is worker-only because Codex CLI does not support `--agent tech-lead`.)
   - If the user selects **`codex` only** (no Tech Lead-capable harness approved), confirm whether they want to add a Tech Lead-capable harness or proceed in **worker-only / shared-rules mode** (installs `~/.agents/AGENTS.md`, skills, and `~/.codex/AGENTS.md`, and skips Tech Lead launchers, shortcuts, and role-discovery checks).
3. **Optional Templates & Shell Shortcuts:**
   - If Herdr is approved: which `<harness>-<model ID>-<effort>.md` worker templates to generate locally from `herdr/templates/*.md.template` after probing live model catalogs, and whether to merge Tech Lead entries from `herdr/programs.json.template`.
   - Whether to add optional Tech Lead shell shortcuts (`cltl`, `atl`, `ctl`) to the user's shell profile.
4. **Permissions & Delegation Boundary (Conservative by Default — Explicit Opt-In Required):**
   - Whether to keep **stricter default prompts** (recommended on personal machines; see `docs/permissions-and-safety.md`) or opt in to lower-friction harness settings (such as Claude `--permission-mode auto`, `agy` `--mode auto`, or macOS/Linux sandbox callback opt-ins for `hc send` and `~/.agents/local/runs`).
   - Whether to enable the **User-granted delegation** clause in `~/.agents/agents/tech-lead.md` (disabled by default until explicitly confirmed by the machine owner).

### Phase 3: Execute Approved Steps

#### Step 0: Verify Prerequisites (Stop on Missing Tools)

- Check Phase 1 output for every approved harness (`claude`, `agy`, `codex`, `copilot`), plus `hc` and `herdr-app` (only if Herdr is approved), plus `sh.exe` on Windows (required by `hc` templates on Windows core `0.1.23`).
- On Windows, if new symlinks are required and Developer Mode (`AllowDevelopmentWithoutDevLicense`) is not `1`, stop and ask the owner to enable Windows Developer Mode (or use an elevated shell) before Step 1.
- If any chosen prerequisite is `MISSING` or failed its version probe, stop before Step 1 and ask the owner either to install it from its trusted vendor source or to narrow the approved harness/Herdr list.

#### Step 1: Dry-Run and Install `~/.agents` Core + Scoped Harness Links

Both installers run a **two-phase preflight -> apply** check (identical checks in dry-run and apply), reject destination symlinks/reparse points even with force flags, preserve existing `~/.agents/local/dispatch-log.md` and `~/.agents/local/runs/`, and touch **only** the harnesses passed to `--harnesses` / `-Harnesses`.

**macOS / Linux:**

```bash
# Replace claude,codex with the approved subset of (claude, agy, codex, copilot).
# Add --skip-herdr if the owner declined Herdr in Phase 2 Choice 1.
bash ./scripts/install.sh --harnesses claude,codex --dry-run
# Review every [dry-run], [skip], and [ok] line with the user; then apply:
bash ./scripts/install.sh --harnesses claude,codex
```

**Windows (PowerShell 7):**

```powershell
# Run in the same PowerShell 7 session; replace copilot,codex with the approved subset of (claude, agy, codex, copilot).
# Add -SkipHerdr if the owner declined Herdr in Phase 2 Choice 1.
& .\scripts\install.ps1 -Harnesses copilot,codex -DryRun
# Review every [dry-run], [skip], and [ok] line with the user; then apply:
& .\scripts\install.ps1 -Harnesses copilot,codex
```

- In same-session `&` calls, `-Harnesses` accepts a PowerShell array or comma-separated list. In child `pwsh -File` calls, pass one comma-separated string (for example, `-Harnesses copilot,codex`).
- When Herdr is declined, pass `--skip-herdr` (Bash) or `-SkipHerdr` (PowerShell) on both dry-run and apply so existing `~/.agents/skills/{hc,herdr-app}` manuals are neither generated nor linked.
- If the installer's dry-run preflight reports any conflict on an existing file or symlink, inspect and merge any local rules the user wants to keep, resolve the conflict, and re-run dry-run before applying.

#### Step 2: Probe Live Model Catalogs and Finalize `~/.agents/agents/tech-lead.md`

- Inspect available model IDs **only for the approved CLIs** via non-session inventory commands or CLI config inspection (do not open interactive sessions before Step 3's permission gate).
- In `~/.agents/agents/tech-lead.md`, fill configuration placeholders (`<claude-lead-model>`, `<agy-lead-model>`, `<agy-audit-model>`, `<codex-primary-model>`, `<codex-checker-model>`, `<copilot-model>`, `<effort>`, `<assigned-or-untested>`) **only for the approved harnesses** — keep generic runtime command operands (`<dir>`, `<brief>`, `<parent_id>`, `<t>`, `<run_dir>`, `<mode>`) intact. For any unselected harness, remove its matrix row (or mark it `excluded` with basis `not configured on this machine`).
- **Preserving the cross-family floor on single-family setups:** if the approved harnesses span only **one** model family (for example, GPT-only or Claude-only), do **not** substitute a same-family model as a cross-family checker in `Writing and Review` or `Audit and Implementation`. Mark cross-family checker slots as `unavailable (single-family host — require human review when Dispatch Gate triggers)` until a second model family is configured.
- Mark only the owner-chosen approved Tech Lead-capable row (`claude`, `agy`, or `copilot`) as `assigned` (or skip Tech Lead assignment if running in `codex`-only mode) and keep `n = 0` on every row so evidence is earned on this machine.
- Apply the owner's explicit decision on **User-granted delegation** (enable only if confirmed; otherwise remove or narrow it) and remove the onboarding callout at the top of `tech-lead.md`.

#### Step 3: Pre-Launch Effective Permission Gate (Applies to ALL Approved Harnesses and EVERY Live Launch)

Before launching **any** session (Phase 4 verification, role discovery, smoke tests, shortcuts, GUI launchers, templates, or later Tech Lead dispatches), verify the **exact invocation** — executable, arguments, launch directory, and **all** active permission sources (user, project, local, managed, and any `--settings` override, including built-in defaults and any pre-existing explicit allow or bypass grants). Re-run this check whenever arguments, launch directory, or any settings source changes.

- **If the owner chose stricter prompts (default):**
  - Inspect all active settings sources and built-in startup defaults for every approved harness:
    - **Antigravity (`agy`):** inspect `~/.gemini/antigravity-cli/settings.json` (and any `--settings` override) for `agentMode`, `toolPermission`, `allowNonWorkspaceAccess`, and `permissions.allow`. Note that `agy` v1.5.7+ can start in `auto` where available when `agentMode` is unset, and `accept-edits` automatically approves workspace file creation and edits (so `accept-edits` is **not** a strict prompt-based mode). Under stricter prompts, require explicit prompt-based `toolPermission` / restrictive `agentMode` in settings (or `--mode plan` for read-only work, plus `--sandbox` if desired), and require explicit owner opt-in before enabling `accept-edits` or `auto`.
    - **Claude (`claude`):** inspect user (`~/.claude/settings.json`), project, local, and managed Claude settings for `permissions.defaultMode` and `permissions.allow`. Interactive launches that omit `--permission-mode` (such as bare `cltl` or `programs.json` entries) can default to `auto` where eligible; require explicit `--permission-mode manual` (or `plan` for read-only work) or a verified restrictive `defaultMode` in settings.
    - **Copilot (`copilot`):** resolve the effective Copilot configuration directory (default `~/.copilot/` or custom config dir), managed policy, `settings.json` (`defaultMode`, `defaultPermissionMode`), and the effective saved approval store (`permissions-config.json` or legacy saved approvals). Note that `--mode interactive` sets only the **agent** mode, not the permission mode: when user and managed `defaultPermissionMode` are unset, an eligible interactive Copilot session can still start in `assisted` (classifier-assisted auto-approvals). Under stricter prompts, require an explicit verified prompt-based permission mode and explicit owner opt-in before relying on `assisted` or `autopilot`.
    - **Codex (`codex`):** inspect `~/.codex/config.toml` (`sandbox_mode`, `approval_policy`) and `~/.codex/rules/default.rules`.
  - A restrictive CLI mode flag alone does not verify that pre-existing explicit grants were reviewed.
  - Before starting any session or activating any launcher/shortcut/template, either **(a)** tighten active saved settings sources (and review/remove unwanted explicit grants) and bind any required explicit prompt-based permission mode into every final invocation (`programs.json`, `cltl`/`atl`, templates, Phase 4 commands), or **(b)** obtain explicit owner opt-in to automatic edits (`accept-edits`), classifier-assisted (`assisted`), or `auto` permissions for that harness. Never pass permission-weakening flags (`--dangerously-skip-permissions`, `--mode auto`, `--mode accept-edits`, `--permission-mode auto`/`acceptEdits`/`bypassPermissions`, or unreviewed `--settings`) when stricter prompts apply. If any invocation cannot pass this check, **stop** and do not activate or run it.
- **If the owner opted in to sandbox callback grants or lower-friction settings:** apply only the owner-approved items documented in `docs/permissions-and-safety.md`.

#### Step 4: Configure Herdr and Generate Approved Worker Templates (ONLY if Herdr Was Approved)

Skip Step 4 completely if the owner declined Herdr in Phase 2 Choice 1.

| OS | `herdr-core` config directory | `herdr-app` config directory |
| --- | --- | --- |
| macOS / Linux | `~/.config/herdr-core/` | `~/.config/herdr-app/` (or `$HERDR_APP_HOME`) |
| Windows | `%APPDATA%\herdr-core\` | `~/.config/herdr-app/` (or `$HERDR_APP_HOME`) |

1. Merge `restore_screen = true` from `herdr/config.toml` into `<herdr-core-dir>/config.toml`.
2. In `<herdr-app-dir>/settings.json`, leave `worktrees.directory` unset (defaults to `~/.herdr/worktrees`) or set a machine-appropriate absolute path.
3. If approved, stage a copy of `herdr/programs.json.template`, fill verified model IDs and `<effort>`, ensure every merged `"run"` array satisfies Step 3's Effective Permission Gate, validate JSON syntax, and merge only approved entries into `<herdr-app-dir>/programs.json`.
4. Generate each approved worker template from `herdr/templates/<harness>.md.template` (`claude.md.template`, `agy.md.template`, `codex.md.template`, `copilot.md.template`), staging **outside** `<herdr-core-dir>/templates/` first:
   - Name each active template `<harness>-<model ID>-<effort>` (matching `<active-name>.md` and `name:` frontmatter; keep roles in `tech-lead.md` and briefs, never in template names), following four rules:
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

Add only the shortcuts the user approved to `~/.zshrc` / `~/.bashrc` or PowerShell `$PROFILE` (or your shell profile overlay), replacing `<claude-lead-model>`, `<agy-lead-model>`, `<copilot-lead-model>`, and `<effort>` with verified local values.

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
```

### Phase 4: Verify End to End (Scope to Approved Harnesses & Tools)

Before **every** live session below, verify that the exact executable, arguments, launch directory, and all active settings sources satisfy the Step 3 Effective Permission Gate.

1. **Role discovery (skip if running in `codex`-only mode):** From an unrelated directory, start each approved Tech Lead-capable launcher (`claude`, `agy`, or `copilot` with `--agent tech-lead`, using the exact Step 3 gate-passing command and settings) and ask which role is active and where dispatch results are logged. Expect `tech-lead` and `~/.agents/local/dispatch-log.md`. Start an ordinary worker without `--agent tech-lead` and verify it does **not** load the lead role.
2. **Smoke test:**
   - **If Herdr was approved (inside Herdr):**
     - **Prerequisites:** Run from an interactive terminal inside Herdr (`HC_TERMINAL_ID` / `$env:HC_TERMINAL_ID` set — either an approved Tech Lead terminal, or an ordinary interactive shell inside Herdr if running in `codex`-only mode), with `hc` installed and `~/.agents/skills/hc/SKILL.md` present.
     - Compute the local SHA-256 of `~/.agents/skills/hc/SKILL.md`, generate a unique worker name (`smoke-<8-hex>`), and dispatch **one approved, locally verified worker** (either a direct CLI launch following `tech-lead.md` or a locally generated `<harness>-<model ID>-<effort>` template) with `--cwd ~/.agents/skills/hc` to read only `SKILL.md`, compute its SHA-256 without editing files or starting agents, and run `hc send <literal-parent-id>` as a shell command returning one line with `<worker-name>` and the 64-hex hash.
     - Inspect `hc get <worker>` and `hc read <worker>`, wait with one `hc wait <worker>` per tool call, verify the callback matches `<worker-name>` and the local SHA-256, then clean up (`hc kill <worker>` and `hc rm <worker>`).
   - **If Herdr was declined:** Open one read-only session per approved harness from an unrelated directory and verify the active model, effective permission mode, and global instruction discovery (`AGENTS.md`).
