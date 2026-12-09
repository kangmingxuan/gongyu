# Start Here — Agent Convergence Protocol

Hand this file to any AI coding agent (`claude`, `agy`, `codex`, or `copilot`) to install, update, or migrate **Gongyu** on this machine. Gongyu is **pure multi-agent orchestration** on **Herdr GUI** (`herdr-app` + `hc`) persistent terminals: it installs role-scoped Tech Lead definitions (`--agent tech-lead` / `codex -p tech-lead`) and **never** modifies your global instruction files (`~/.agents/AGENTS.md`, `~/.claude/CLAUDE.md`, `~/.gemini/AGENTS.md`, `~/.codex/AGENTS.md`, or `~/.copilot/copilot-instructions.md`). Note that Claude Code can still auto-discover custom agents in `~/.claude/agents/` by description.

## Guardrails

Follow Phases 1–4 in order. Never skip read-only checks, never enter credentials automatically, never write literal `<...>` config placeholders into active files, never hand-edit generated files or `~/.agents/sources/*`, and never enable lower-friction harness auto modes or widen delegation beyond the safe in-scope default without explicit owner approval.

---

### Phase 1: Read-Only Convergence Audit

Run the stdlib Python 3.11+ auditor (`core/scripts/audit.py`, zero disk writes, PATH-only by default):

```bash
# macOS / Linux
python3 core/scripts/audit.py --json
```

```powershell
# Windows (PowerShell 7)
python core\scripts\audit.py --json
```

- Pass `--harnesses <list>` (or `--all-harnesses`), `--skip-herdr`, `--codex-home <path>`, or `--copilot-home <path>` to scope the check; pass `--repo <path-to-gongyu>` when running from `~/.agents/scripts/audit.py`.
- If Python 3.11+ (`host.python_ok == false`) is missing, stop and ask the owner to install Python 3.11+ first.
- Summarize `summary.state`, detected harnesses, upstream core parity, `~/.agents/local/tech-lead.md`, generated targets, skill links, and any deprecated/Herdr findings in a short table.
- **Fast exit:** If `summary.state` is `"converged"` and the owner requested no changes, stop (zero writes). If `selection.herdr_route == "herdr-gui"`, print their resolved Primary Tech Lead launch command (from `~/.agents/local/tech-lead.md`, matching the row's model and verified effort if set, with explicit `--model` on Copilot) to run inside Herdr GUI and link **[docs/first-run.md](docs/first-run.md)**; if `selection.herdr_route == "none"`, confirm role-file convergence and note that worker dispatch and `docs/first-run.md` require Herdr GUI (`herdr-app` + `hc`) without `--skip-herdr`.

---

### Phase 2: Branch by State (Ask Once, Wait for Approval)

- **`"conflict"`:** Report every conflict verbatim (unsafe ancestor symlink/junction, wrong-target link, wildcard `shell(hc send:*)` in Herdr templates/`programs.json`, BOM/unreadable overlay) and resolve with the owner before installing.
- **`"needs-migration"`:** Read and follow **[docs/migration.md](docs/migration.md)** (`v0.1.0`, `v0.2.0`, or `v0.3.x -> v0.4.0`), wait for owner approval, clear retired paths, then run Phase 3 Step 1 (`--force-core` / `-ForceCore`) and Phase 4.
- **`"needs-update"`:** List outdated upstream files (`sources/`, `scripts/`, `skills/`), skill links, or generated role files, confirm `--harnesses` and Herdr opt-in/out, and get approval to run `--force-core` / `-ForceCore` (leaves `~/.agents/local/` untouched). Skip Phase 3 Step 2 unless overlay changes were requested.
- **`"fresh"` or `"needs-onboarding"`:** Probe available model IDs for detected harnesses via non-session inventory/config inspection, then ask **two questions once** and wait for approval:
  1. **Harnesses & Herdr GUI:** Which detected harnesses (`claude`, `agy`, `codex`, `copilot`) to configure? Worker dispatch requires **Herdr GUI** (both `herdr-app` and `hc` on `PATH`): if present, enable Herdr integration; if missing, advise installing Herdr GUI first (or confirm installing role files only with `--skip-herdr` / `-SkipHerdr` and adding Herdr GUI before dispatching workers).
  2. **Primary Tech Lead:** Which `<harness>` · `<model>` row to designate as `` - **Primary Tech Lead**: `<harness>` · `<model>` `` in `## Active Matrix`?
  *(Defaults for a **new** overlay: strict pre-launch permission gate per `docs/permissions-and-safety.md`, `Delegation override: DEFAULT` for safe in-scope worker prompts after `hc read`, direct `hc run --bg` launches with zero upfront worker templates, and no shell profile edits unless requested. When repairing an **existing** `~/.agents/local/tech-lead.md`, preserve its existing `Delegation override` or legacy `User-granted delegation` scope, earned `n` counts, and `excluded` rows unless the owner explicitly approves a change. See [docs/advanced.md](docs/advanced.md) for optional Herdr GUI templates, `programs.json`, and shell shortcuts.)*

---

### Phase 3: Execute Approved Steps

#### Step 1: Preview & Apply Installer

```bash
# macOS / Linux (replace claude,codex with approved subset; add --skip-herdr if Herdr GUI is not enabled; add --force-core on updates)
bash ./scripts/install.sh --harnesses claude,codex --dry-run
bash ./scripts/install.sh --harnesses claude,codex
```

```powershell
# Windows (PowerShell 7; add -SkipHerdr if Herdr GUI is not enabled; add -ForceCore on updates)
& .\scripts\install.ps1 -Harnesses copilot,codex -DryRun
& .\scripts\install.ps1 -Harnesses copilot,codex
```

- Review every `[dry-run]`, `[skip]`, and `[ok]` line with the owner before applying. If dry-run reports any conflict, stop and resolve it first.
- Windows note: `codex` and `copilot` require **zero symlinks** (no Developer Mode needed); only `claude` and `agy` skill links use symlinks.

#### Step 2: Create or Repair `~/.agents/local/tech-lead.md` & Re-Sync

Skip on routine `needs-update` runs when `~/.agents/local/tech-lead.md` is already valid.

- **If `~/.agents/local/tech-lead.md` does not exist:** create it from `core/templates/local-tech-lead.md.template` with verified models **only for approved harnesses** (zero `<...>` placeholders) and `n = 0`.
- **If `~/.agents/local/tech-lead.md` already exists (`needs-onboarding` repair):** edit it **in place** — never overwrite it from the template. Preserve its earned `n` counts, `excluded` rows, and effective delegation scope (`Delegation override` or legacy `User-granted delegation` — do **not** insert `Delegation override: DEFAULT` over a legacy `DISABLED` or narrower grant unless the owner explicitly approved widening delegation). Remove any retired `<...>` placeholders (such as `v0.3.x` `<claude-or-agy-checker-model>`) only with owner approval.
- Set `` - **Primary Tech Lead**: `<harness>` · `<model>` `` (adding ``(`<effort>`)`` if multiple rows share the same harness and model) inside `## Active Matrix`, and mark that row `assigned`.
- On a single-family host (only one model family configured), note that explicit owner authorization permits a single-family exception, while true cross-family review still requires a second model family.
- Run the exact scoped `sync.py` command printed by the installer once to **apply** the overlay, then run that same command with `--check` to verify read-only per-harness outputs (and confirm the effective delegation scope in generated outputs matches the owner's setting).
- Before launching any live session or worker, follow the pre-launch gate in **[docs/permissions-and-safety.md](docs/permissions-and-safety.md#pre-launch-effective-permission-gate)**.

---

### Phase 4: Strict Convergence Verification

Run the exact `audit.py ... --strict` command printed by the installer:

```bash
# macOS / Linux
python3 "$HOME/.agents/scripts/audit.py" --repo /path/to/gongyu --home "$HOME" --harnesses <approved> [--skip-herdr] --strict
```

```powershell
# Windows (PowerShell 7)
python "$HOME\.agents\scripts\audit.py" --repo C:\path\to\gongyu --home "$HOME" --harnesses <approved> [--skip-herdr] --strict
```

Confirm exit code `0` (`state: converged`). If `selection.herdr_route == "herdr-gui"`, print the owner's exact Primary Tech Lead launch command (from `~/.agents/local/tech-lead.md`, matching the row's model and effort when specified, with explicit `--model` on Copilot and `--no-daemon -p tech-lead` on Codex) to run inside **Herdr GUI**, and link **[docs/first-run.md](docs/first-run.md)** for the 1-minute smoke test and Day-1 prompts. If `selection.herdr_route == "none"`, confirm role-file convergence and defer `docs/first-run.md` until Herdr GUI (`herdr-app` + `hc`) is installed and re-run without `--skip-herdr`. For optional Herdr GUI worker templates, `programs.json`, shell shortcuts (`cltl`/`atl`/`ctl`/`cxtl`), custom `CODEX_HOME`/`COPILOT_HOME`, or manual cleanup, see **[docs/advanced.md](docs/advanced.md)**.
