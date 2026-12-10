# Setup

Use this protocol to configure Gongyu on the owner's machine. Obtain owner approval for the installation scope and local bindings. Keep local model names, permissions, and evidence on that machine.

## Code vs. Prompt Boundary

Gongyu splits one-shot onboarding cleanly between deterministic CLI code and agent-guided confirmation:

- **Enforced in CLI code (`gongyu doctor`, `gongyu apply`, `gongyu uninstall`)**: `PATH` and shadow diagnostics, two-phase (`preflight -> apply`) atomic writes, trimmed initial `~/.agents/local/tech-lead.md` creation (`Harnesses & Capabilities` and `Active Matrix`), `~/.agents/local/ledger.db` and `~/.agents/local/matrix.md` (`<= 6,000 UTF-8 bytes`) initialization, skill symlinks with automatic Windows NTFS Directory Junction (`mklink /J`) fallback, read-only role compilation, placeholder validation, and copy-pasteable `Launch:` command generation.
- **Handled by the onboarding agent or human**: confirming which harnesses and runtime (`herdr` or `none`) the owner wants, verifying local model catalogs, active OS sandboxes, and effective CLI permissions, and recording verified capabilities and the Primary Tech Lead in `~/.agents/local/tech-lead.md`.

## 1. Inspect the host

Run `gongyu doctor --json` (passing any custom `--codex-home` or `--copilot-home` flags; `doctor` makes no managed installation writes, using an OS temporary snapshot only when inspecting an active WAL `ledger.db`). Read `selection`, `issues`, `ledger`, `runtime_session`, and `summary.state`. Default discovery checks `PATH` without spawning CLIs; pass `--probe-versions` only when version strings are needed.

- **Upgrading from `v0.6.x` or core asset drift (`needs-apply`)**: un-upgraded `v0.6.x` hosts report `summary.state: "needs-apply"` because bundled core assets (`sources/tech-lead.md`, `skills/dispatch-brief/SKILL.md`) and `gongyu_version` differ from the installed wheel. Review upstream differences (`gongyu show roles/tech-lead.md`, `gongyu show skills/dispatch-brief/SKILL.md`) with the owner, then run `gongyu apply --update-core` (with any custom home flags) to update core files, refresh generated `hc`/`herdr-app` manuals, initialize `ledger.db` and `matrix.md` when missing, and recompile role files.
- **Static convergence vs. dynamic ledger readiness (`converged`)**: `summary.converged` (`gongyu doctor --strict`) verifies **static installation convergence** (managed core files, compiled roles, skill links, Herdr config syntax, and resolved `local/tech-lead.md` bindings) independently of `ledger` or `HC_TERMINAL_ID`. On a `converged` host with no requested scope changes, also confirm `ledger.exists` and `ledger.valid` are `true` and `ledger.matrix_bytes > 0` (`~/.agents/local/matrix.md` present) before reporting `primary_launch_command` (`Launch: <command>`) and stopping—if `ledger.db` or `matrix.md` is missing, run `gongyu apply` (or `gongyu ledger matrix`); if `ledger.valid` is `false`, resolve the corrupt database before running ledger-backed workflows.

## 2. Confirm the scope

- For `fresh` or `needs-onboarding`, verify available harnesses and local model catalogs. Ask the owner which harnesses (`claude`, `agy`, `codex`, `copilot`) to configure and which verified row to set as Primary Tech Lead.
- Choose `--runtime herdr` for worker dispatch inside **Herdr GUI** (`hc` and `herdr-app` must both be on `PATH`; see [docs/advanced.md](advanced.md) or `gongyu show docs/advanced.md`). Choose `--runtime none` for Tech Lead role compilation without Herdr (`none` still installs core assets, local state scaffolding, compiled role files, and `dispatch-brief` skill links for selected Claude/`agy` harnesses, skipping only Herdr CLI checks and `hc`/`herdr-app` manuals).
- For `needs-attention`, resolve the reported shadow, path, or missing CLI conflict with the owner before writing files.

## 3. Apply and complete static bindings

Preview the plan with your owner-approved scope first (`--dry-run` makes no managed installation writes, though `--runtime herdr` manual generation may invoke `hc --skill` and `herdr-app --skill`) and require exit code `0` before writing:

```sh
gongyu apply --dry-run --harnesses <approved-harnesses> --runtime <herdr|none>
gongyu apply --harnesses <approved-harnesses> --runtime <herdr|none>
```

Supply any custom `--codex-home` or `--copilot-home` flags on both commands. On first run, `gongyu apply` automatically:

- creates `~/.agents/local/tech-lead.md` trimmed to the selected `--harnesses` across both `Harnesses & Capabilities` and `Active Matrix` when missing (never overwriting an existing user file),
- initializes `~/.agents/local/ledger.db` (SQLite WAL) and `~/.agents/local/matrix.md` (`<= 6,000 UTF-8 bytes`) when missing, preserving `~/.agents/local/runs/` and `~/.agents/local/dispatch-log.md` (creating `dispatch-log.md` if absent), and
- creates skill links under `~/.claude/skills/<name>` and `~/.gemini/config/skills/<name>`, falling back automatically to **NTFS Directory Junctions** on Windows when Developer Mode or symlink privileges are unavailable. (Gongyu does not link skills inside Copilot homes, and setting `COPILOT_HOME` disables Copilot CLI's default `~/.agents/skills` lookup—link or copy `~/.agents/skills/dispatch-brief` and optional `hc`/`herdr-app` manuals into `<COPILOT_HOME>/skills/` when using a custom Copilot home.)

Edit `~/.agents/local/tech-lead.md` in place (compare against `gongyu show roles/local-tech-lead.md.template` if updating an older file). Replace every `<...>` placeholder with verified local values, remove any unused starter placeholder rows while preserving real verified local rows and `Delegation override` (`gongyu doctor` rejects unresolved `<...>` placeholders anywhere in visible bindings), and set the Primary Tech Lead row status to `assigned`, `qualified`, or `primary`. Specify an effort whenever needed to distinguish rows of the same model.

Run `gongyu apply` again (with the same custom home flags) to compile the read-only harness role files from your updated static bindings.

## 4. Verify convergence and launch

Run `gongyu doctor --strict --json` with the same home overrides. Require exit code `0`, `summary.state: "converged"`, `ledger.valid: true`, and `ledger.matrix_bytes > 0` (outside Herdr GUI without `HC_TERMINAL_ID`, `doctor --strict` still passes and prints a non-blocking session hint). Check effective harness permissions per [docs/permissions-and-safety.md](permissions-and-safety.md#pre-launch-effective-permission-gate) (`gongyu show docs/permissions-and-safety.md`). If you installed with `--codex-home` or `--copilot-home`, **export matching `CODEX_HOME` or `COPILOT_HOME`** in the terminal (or Herdr launcher environment) before pasting `Launch: <command>`, because `Launch:` prints only the CLI arguments and otherwise resolves the default home:

- **`--runtime herdr` finish**: open a **Herdr GUI** terminal (`herdr-app ls` must list `$HC_TERMINAL_ID`), paste `Launch: <command>`, and run **Steps 1 and 2** of the workspace-read-only smoke test in [docs/usage.md](usage.md) (`gongyu show docs/usage.md`).
- **`--runtime none` (role-only) finish**: paste `Launch: <command>` in your terminal and run **Step 1 (Role Load Check)** in [docs/usage.md](usage.md#step-1-role-load-check) (`gongyu show docs/usage.md`) to confirm your compiled Tech Lead role and static bindings load cleanly without Herdr worker dispatch.

## Remove an installation

Run `gongyu uninstall --dry-run` with the **same `--home`, `--codex-home`, and `--copilot-home` flags** used during installation, review planned `remove` and `skip` actions, and then run `gongyu uninstall` with those same flags. `uninstall` removes generated role files, frontmatter-verified core assets (`~/.agents/sources/tech-lead.md`, `~/.agents/skills/dispatch-brief/SKILL.md`), target-verified skill symlinks and Windows NTFS junctions (deleting the link itself without deleting target contents), and—when `~/.agents/gongyu.json` records `runtime: "herdr"` and `manuals: "generate"`—removes `~/.agents/skills/hc/SKILL.md` and `~/.agents/skills/herdr-app/SKILL.md` (including pre-existing files at those paths; owners with hand-maintained manuals should use `--manuals existing` or verify `manual` rows in `--dry-run`). A clean second preview reports zero planned removals, and `~/.agents/local/` (`tech-lead.md`, `ledger.db`, `matrix.md`, `runs/`, `dispatch-log.md`) stays yours.
