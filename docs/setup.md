# Setup

Use this protocol to configure Gongyu on the owner's machine. Obtain owner approval for the installation scope and Primary Tech Lead. Keep local model names, permissions, and evidence on that machine.

## Code vs. Prompt Boundary

Gongyu splits one-shot onboarding cleanly between deterministic CLI code and agent-guided confirmation:

- **Enforced in CLI code (`gongyu doctor`, `gongyu apply`, `gongyu uninstall`)**: `PATH` and shadow diagnostics, two-phase (`preflight -> apply`) atomic writes, initial prose overlay creation, `~/.agents/local/ledger.db` and `~/.agents/local/matrix.md` (`<= 6,000 UTF-8 bytes`) initialization, skill symlinks with automatic Windows NTFS Directory Junction (`mklink /J`) fallback, read-only role compilation, placeholder validation, Herdr launch asset generation, and copy-pasteable `Launch:` command generation.
- **Handled by the onboarding agent or human**: confirming which harnesses and runtime (`herdr` or `none`) the owner wants, verifying local model catalogs, active OS sandboxes, and effective CLI permissions, and recording verified capabilities with `gongyu config capabilities`, the Primary Tech Lead with `gongyu config lead`, and Herdr workers with `gongyu config worker`.

## 1. Inspect the host

Ledger writes require a Python installation linked to SQLite 3.27 or newer. With an existing valid ledger, `gongyu apply` on an older SQLite reports that it skips built-in catalog synchronization. To check the linked version, run `python -c "import sqlite3; print(sqlite3.sqlite_version)"` with the Python that runs Gongyu.

- Run `gongyu doctor --json` with the intended home and scope flags.
- Read `next` for the suggested follow-up. On Windows, replace `<...>` placeholders and run commands in PowerShell, not `cmd.exe`; see [docs/advanced.md](advanced.md#cli-output-modes-and-redirection) for escaped paths.
- Inspect `selection`, `issues`, `overlay.problems`, `primary_lead`, `ledger`, `runtime_session`, and `summary.state`.
- Pass `--probe-versions` when version strings are needed. Default discovery checks `PATH` without spawning CLIs.

| `summary.state` | Default exit | `--strict` exit | Agent action |
| --- | --- | --- | --- |
| `fresh` | 0 | 1 | Confirm scope and preview the installation. |
| `needs-onboarding` | 0 | 1 | Complete the overlay, add a lead-capable harness, or set the Primary Tech Lead as indicated. |
| `needs-apply` | 0 | 1 | Preview the pending writes. |
| `needs-attention` | 1 | 1 | Resolve the reported issues with the owner. |
| `converged` | 0 | 0 | Verify ledger readiness and launch permissions. |

- `doctor` prints the full JSON report on exit `1`.
- Doctor usage errors return exit `2` with a structured `error` object. See the [JSON report contract](json.md).
- Treat the doctor action table as static checks. Doctor makes no managed installation writes.
- For an active ledger WAL, doctor inspects a temporary snapshot.

If doctor reports core asset drift during an upgrade:

1. View the bundled role with `gongyu show roles/tech-lead.md`.
2. View the bundled skills with `gongyu show dispatch-brief` and `gongyu show capability-probe`.
3. Review the differences with the owner.
4. Include `--update-core` on the apply preview and the approved apply.

`summary.converged` covers managed core files, compiled roles, skill links, Herdr configuration syntax and generated launch assets when Herdr is selected, a valid prose overlay, and a configured Primary Tech Lead with a selected CLI on `PATH`. Check `HC_TERMINAL_ID` separately.

### Upgrade from v0.11.0

Remove `--manuals` from saved commands. Run `gongyu doctor --json` and review any core changes as described above. Preview the `scope` update with `gongyu apply --dry-run`. Use `--update-core` when the bundled policy has changed.

The next successful `gongyu apply` migrates `~/.agents/gongyu.json` from schema 1. It keeps the saved harnesses and runtime unless you override them. It writes schema 2 when there are no recorded Herdr launch assets. **Older Gongyu releases cannot read schema 2.** The installation receipt has a version separate from the [CLI JSON report contract](json.md).

When apply records ownership of Herdr launch assets, it saves the receipt as schema 3. Earlier releases that support only schemas 1 and 2 cannot read it.

### Downgrade an installation

Check the target release's supported receipt versions and harnesses. If it can read the receipt version but predates Kimi support, remove Kimi from the selection with `gongyu apply --harnesses <lead-capable-harnesses>`. Pass the same home flags.

If the target release cannot read the receipt version, use the current version to retire the installation. Preview `gongyu uninstall --dry-run` with the same home flags. Review the removal and skip actions, then run `gongyu uninstall` with those flags after approval. It removes the managed launch assets and the receipt. It preserves edited templates and all of `~/.agents/local/`, including the ledger and overlay. Back up the local state and check that the target release can read the ledger before reinstalling with it.

Gongyu no longer generates, links, or removes `hc` or `herdr-app` skills. Both `doctor` and `apply` list [detected legacy paths](overlays.md) in `legacy_manuals` for owner review. Cleanup is optional. These paths do not block convergence, `doctor --strict`, or `apply --check`.

## 2. Confirm the scope

- For `fresh` or `needs-onboarding`, verify available harnesses and local model catalogs. Ask the owner which harnesses (`claude`, `agy`, `codex`, `copilot`, `kimi`) to configure and which verified agent identity to set as Primary Tech Lead.
- Kimi is worker-only. Add a lead-capable harness to the installation scope before setting a Primary Tech Lead. Gongyu records the Kimi selection and exposes its template source through `gongyu show`. Register Kimi workers to generate their Herdr templates. Kimi has no harness-specific lead role, skill links, or lead launcher entry. Releases before 0.15.0 cannot read a receipt that selects Kimi. See [downgrade an installation](#downgrade-an-installation).
- Choose `--runtime herdr` for worker dispatch inside **Herdr GUI**. Both `hc` and `herdr-app` must be on `PATH`. See [advanced setup](advanced.md).
- Choose `--runtime none` to skip Herdr checks and worker dispatch. Both runtimes install the same core assets, local scaffolding, selected roles, and bundled skills (`dispatch-brief` and `capability-probe`).
- Confirm ownership of conflicting files with the owner when doctor reports `needs-attention`.
- Back up a conflicting file before any owner-approved move.
- Exclude the affected harness if the owner wants to keep the conflicting file in place.

## 3. Apply and complete local setup

Run `gongyu apply --dry-run --json` with the same flags you intend to use for apply. This is the write preview for the owner to approve. Require exit code `0` before applying the approved writes. Use the apply command in `next` to keep the reviewed scope, including any automatically detected options.

```sh
gongyu apply --dry-run --json --harnesses <approved-harnesses> --runtime <herdr|none>
# After approval, run the apply command from the preview.
```

Supply the same explicit home flags on both commands. These include `--home`, `--codex-home`, `--copilot-home`, `--herdr-core-home`, and `--herdr-app-home`. On first run, `gongyu apply` automatically:

- creates `~/.agents/local/tech-lead.md` from the prose starter if it is missing,
- initializes `~/.agents/local/ledger.db` (SQLite WAL) and `~/.agents/local/matrix.md` (`<= 6,000 UTF-8 bytes`) when missing, and preserves the run directory and any existing legacy dispatch log, and
- links `dispatch-brief` and `capability-probe` under `~/.claude/skills/` and `~/.gemini/config/skills/` for the selected harnesses. On Windows, Gongyu uses NTFS directory junctions when symlink privileges are unavailable. See [custom Copilot homes](advanced.md#3-custom-codex_home-and-copilot_home).

Complete local setup after installation.

1. Set the owner-approved launch identity. Supply its exact route and effort. Use `default` for the harness default effort.
2. For Herdr, register the owner-approved workers with `gongyu config worker add --harness <harness> --model "<model>" --effort <effort>`. Pass the same `--home` used for apply, if any.
3. Read back the lead and workers with `gongyu config show`. Pass the same `--home` used for apply, if any.
4. Set verified default routes and capability sets with `gongyu config route` and `gongyu config capabilities`.
5. Edit `~/.agents/local/tech-lead.md`. Replace starter placeholders with local prose and remove unused sections. See [overlay rules](overlays.md#prose-overlay).
6. Run `gongyu apply` again with the same home flags. It compiles the edited overlay into the selected roles. Under Herdr, it writes the Primary Tech Lead launcher and generates worker templates from the list.

```sh
gongyu config lead --harness codex --route default --model "<verified-model>" --effort default --actor owner
gongyu config show
```

## 4. Verify convergence and launch

- Run `gongyu doctor --strict --json` with the same home and scope flags.
- Require exit code `0` and `summary.state: "converged"`.
- Confirm `ledger.exists` and `ledger.valid` are `true`.
- Confirm `ledger.matrix_bytes > 0`.
- Run `gongyu apply` with the same flags to initialize missing ledger files or refresh a missing or empty matrix from a valid database.
- Restore the database or back up the matrix first if only the matrix with routing history survives.
- Inspect `ledger.error` before running ledger-backed workflows when the database is invalid.
- Verify effective harness permissions before launch. [Permission checks](permissions-and-safety.md#pre-launch-effective-permission-gate)
- For `--runtime herdr`, open a **Herdr GUI** terminal.
- For `--runtime herdr`, verify that `herdr-app ls` lists the terminal's `HC_TERMINAL_ID`.
- Use `primary_launch_command` (shown as `Launch:` in human output). It includes the environment assignment when the selected Codex or Copilot home differs from the one that doctor's own environment resolves. Verify that the launch terminal uses the intended home.
- Run Step 1 of the smoke test after launching the Tech Lead. [Role Load Check](usage.md#step-1-role-load-check)
- For `--runtime herdr`, run Step 2 after Step 1 passes. [Worker handoff](usage.md#step-2-herdr-gui-worker-handoff)

## Remove an installation

1. Run `gongyu uninstall --dry-run` with the same home flags used during installation.
2. Review the planned `remove` and `skip` actions with the owner.
3. Run `gongyu uninstall` with the same flags after approval.
4. Run the preview again and confirm zero planned removals.

- Uninstall removes generated roles and frontmatter-verified core assets.
- Uninstall removes target-verified skill symlinks and Windows NTFS junctions while preserving their targets.
- Uninstall removes recorded Herdr worker templates whose bytes match the receipt and removes recorded launcher keys. It warns and preserves edited templates. Other keys and the `programs.json` file remain.
- Uninstall leaves existing `hc` and `herdr-app` skills and links untouched regardless of the receipt version.
- Uninstall preserves `~/.agents/local/`.
