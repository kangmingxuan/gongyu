# Setup

Use this checklist to configure Gongyu on the owner's machine. Keep local model names, permissions, and evidence on that machine.

## Installation checklist

1. **Inspect the host and confirm the scope.** Run `gongyu doctor --json` with the intended home flags. Verify available harnesses and model catalogs. Ask the owner to approve which harnesses to install and which verified identities to register as Tech Leads. Kimi is worker-only, so select a lead-capable harness as well. Use `--runtime herdr` for worker dispatch in Herdr GUI. Require `hc` and `herdr-app` on `PATH`. Use `--runtime none` for a lead-only installation without Herdr.
   - **Readback.** Check `selection`, `issues`, `permissions`, `overlay.problems`, `leads`, `lead_problems`, `ledger`, `runtime_session`, and `summary.state`. Pass `--probe-versions` when you need tool versions. When Codex is selected, doctor runs its policy checker as part of the permission check.
2. **Preview and apply the approved installation.** Run `gongyu apply --dry-run --json --harnesses <approved-harnesses> --runtime <herdr|none>`. Supply the same installation home flags throughout this checklist. These include `--home`, `--codex-home`, `--copilot-home`, `--herdr-core-home`, and `--herdr-app-home`. For `config` and `ledger` commands, pass the installation's `--home` if set. Confirm file ownership with the owner when the preview reports a conflict. Back up a conflicting file before any owner-approved move. Exclude the affected harness if the owner wants to keep the conflict in place.
   - If doctor reports core asset drift on upgrade, view the bundled policy with `gongyu show roles/tech-lead.md` and skills with `gongyu show dispatch-brief` and `gongyu show harness-probe`. Review the differences with the owner. Include `--update-core` in the preview and approved apply.
   - **Readback.** Require preview exit code 0. Review the actions with the owner and run the apply command from `next` after approval. Check exit code 0 and read the created files. On first run, apply creates the overlay at `<home>/.agents/local/tech-lead.md`, initializes `ledger.db` and `matrix.md` in that directory when missing, and preserves the run directory and any legacy dispatch log. Check the installed roles and the bundled skill links for selected Claude and Antigravity harnesses. Gongyu uses NTFS directory junctions on Windows when symlink privileges are unavailable.
   - If you use a custom `COPILOT_HOME`, link or copy `dispatch-brief` and `harness-probe` from `<home>/.agents/skills/` into `<COPILOT_HOME>/skills/`. Confirm both `SKILL.md` files are readable in the custom home. See [custom harness homes](advanced.md#3-custom-codex_home-and-copilot_home).
3. **Register Tech Leads and workers.** Each harness has one route per machine. The owner sets up the channel in the harness. Gongyu cannot use two channels for the same harness at once. Record its name with `gongyu harness set --harness <harness> --route <route>` and check `gongyu harness list`. See [harness routes](usage.md#harness-routes).
   - Run `gongyu lead set --harness <harness> --route <route> --model "<verified-model>" --effort <effort> --actor owner` for each owner-approved lead. Register at most one lead per harness. Adding a lead replaces any previous lead for that harness. Omit `--route` or supply the configured route. Use `default` for the harness default effort. For Herdr, register each owner-approved worker with `gongyu worker add --harness <harness> --model "<model>" --effort <effort>` so apply can generate its template. This includes Kimi workers. For Kimi, `--effort` records the expected `[thinking] effort` value for the Kimi config. Gongyu does not change the Kimi config. It does not change launch argv; confirm the displayed effort before scoring.
   - Worker registration requires a successful apply that selects the worker's harness. To add a harness, rerun step 2 with the expanded selection.
   - **Readback.** Run `gongyu lead list`, `gongyu worker list`, and `gongyu harness list`. Compare the registered Tech Leads, worker list, routes, and capability sets with the approved values.
4. **Complete the local overlay and generate launch assets.** Edit `<home>/.agents/local/tech-lead.md`. Replace starter placeholders with local prose and remove unused sections. See [overlay rules](overlays.md#prose-overlay). Preview and repeat `gongyu apply` to compile the edited overlay into the roles. For Herdr, apply must also write each registered Tech Lead launcher entry and generate the registered worker templates.
   - **Readback.** Run `gongyu apply --check` with the same scope and home flags. Require exit code 0. For Herdr, inspect the launcher entries in the effective Herdr App `programs.json` and the worker templates in the effective Herdr Core `templates/` directory. Compare them with `gongyu lead list` and `gongyu worker list`. See [Herdr integration](advanced.md#1-herdr-gui-integration-herdr-app--hc).
5. **Establish the shared permission baseline.** Run `gongyu doctor --strict` with the same scope and home flags. Review the reported shared denies and unreviewed approval settings. Use the [reference snippets](permissions-and-safety.md#user-owned-reference-config-snippets). The owner approves the exact harness changes. The onboarding agent applies the approved changes. Gongyu only checks the settings. If the owner approves retaining a reported unreviewed setting, record the exact finite grant using the command printed by doctor.
   - **Readback.** Read the approved settings back from the indicated files. Run `gongyu doctor --strict --json` again and require exit code 0 and `summary.state` equal to `converged`. Use the [effective permission gate](permissions-and-safety.md#pre-launch-effective-permission-gate) to verify the actual launch arguments, settings layers, reviewer, and OS sandbox.
   - **Push precondition.** For every repository and every identity that will push, verify on the server that the default branch requires a PR for that identity. This covers leads and workers. If protection is absent, bypassable, or unknown, withhold push scope from that route and report the gap once. Repository protection changes require item 9 approval.
6. **Launch and smoke-test.** Confirm that `ledger.exists` and `ledger.valid` are true and that `ledger.matrix_bytes > 0` in the doctor report. For Herdr, open a Herdr GUI terminal and confirm `herdr-app ls` lists its `HC_TERMINAL_ID`. The owner chooses a Tech Lead at startup. There is no default. Verify the intended harness home. Run the corresponding command from `launch_commands` by harness key (one `Launch:` line per lead in human output). Doctor adds an environment assignment when the selected Codex or Copilot home differs from the one in doctor's environment. On Windows, run guidance in PowerShell. See [CLI output and redirection](advanced.md#cli-output-modes-and-redirection).
   - **Readback.** Use [harness-probe](../skills/harness-probe/SKILL.md) to check the route in each fresh session before task input. Record capability tags with `gongyu harness set` only after a passing probe. Run the [role-load check](usage.md#step-1-role-load-check) in the new session. For Herdr, run the [worker handoff check](usage.md#step-2-herdr-gui-worker-handoff) after the role-load check passes.

## Doctor states and recovery

| `summary.state` | Default exit | `--strict` exit | Agent action |
| --- | --- | --- | --- |
| `fresh` | 0 | 1 | Confirm scope and preview the installation. |
| `needs-onboarding` | 0 | 1 | Complete the overlay, add a lead-capable harness, or resolve all reported Tech Lead problems. |
| `needs-apply` | 0 | 1 | Preview the pending writes. |
| `needs-attention` | 1 | 1 | Resolve the reported issues with the owner. |
| `converged` | 0 | 0 | Verify ledger readiness and effective launch permissions. |

Doctor reports static findings and makes no managed installation writes. It inspects a temporary ledger snapshot when a WAL is active. It prints the full JSON report on exit 1. Usage errors return exit 2 with a structured `error` object. See the [JSON report contract](json.md).

Ledger writes require SQLite 3.27 or newer. Check with `python -c "import sqlite3; print(sqlite3.sqlite_version)"` using the Python that runs Gongyu. With an existing valid ledger on an older SQLite version, apply reports that it skips built-in catalog synchronization. Run apply to initialize missing ledger files or refresh a missing or empty matrix from a valid database. If only the matrix with routing history survives, restore the database or back up the matrix first. Inspect `ledger.error` before running ledger-backed workflows when the database is invalid. Apply caps the generated matrix at 6,000 UTF-8 bytes.

## Upgrade from v0.11.0

Remove `--manuals` from saved commands. Run `gongyu doctor --json` and review any core changes as described in step 2. Preview the `scope` update with `gongyu apply --dry-run`. Use `--update-core` when the bundled policy has changed.

The next successful `gongyu apply` migrates `~/.agents/gongyu.json` from schema 1. It keeps the saved harnesses and runtime unless you override them. It writes schema 2 when there are no recorded Herdr launch assets. **Older Gongyu releases cannot read schema 2.** The installation receipt has a version separate from the [CLI JSON report contract](json.md).

For Herdr launch assets, receipt schema 3 holds template digests and a launcher key list. The first recorded launcher digest upgrades the receipt to schema 4. Gongyu reads receipt schemas 1 through 4. The CLI JSON report uses schema 4.

## Upgrade to v0.21

Back up the ledger before the first write. Stop writers and preserve `ledger.db`, any WAL, SHM, or journal sidecars, and `matrix.md` together. Read-only commands accept ledger v2 and v3 without migration. The first successful ledger writer, including apply with catalog synchronization, upgrades v2 to v3. It preserves the previous lead and registration timestamp. Check the registrations with `gongyu lead list`.

Review the [Herdr launcher rules](advanced.md#1-herdr-gui-integration-herdr-app--hc) before applying. Register each lead you want to keep. Apply removes digest-matched launcher entries for harnesses without a registered lead. Review the updated baseline and generated roles as in step 2.

## Downgrade an installation

**Ledger v3 requires Gongyu v0.21 or later.** Earlier versions report `unsupported_schema`. Before downgrading, archive the v3 state and restore a verified pre-upgrade v2 backup or archive for a v2 reader. Verify the restored registrations and history. Changes made after that backup remain only in the newer state.

Check the target release's supported receipt versions and harnesses. Releases through v0.17.0 cannot read a schema-4 receipt. If the release supports the receipt version but predates Kimi support, remove Kimi workers before removing Kimi from the selection with `gongyu apply --harnesses <lead-capable-harnesses>`. Pass the same home flags.

If the older release manages launcher entries by name, back up the effective Herdr App `programs.json` separately before downgrading. Its apply can overwrite a same-name entry, and its uninstall can delete a recorded key by name.

If the target release cannot read the receipt, use the current version to retire the installation. Preview `gongyu uninstall --dry-run` with the same home flags. Review the removal and skip actions, then run `gongyu uninstall` with those flags after approval. It removes launch assets that match their recorded digests and removes the receipt. It preserves edited launch assets, launcher entries without a digest, and all of `~/.agents/local/`, including the ledger and overlay. Back up the local state and check that the target release can read the ledger before reinstalling with it.

Before running the older release, inspect all retained Tech Lead entries in `programs.json`, including entries the current uninstall preserved. With the owner's approval, move custom entries to unused names outside the [generated launcher keys](advanced.md#1-herdr-gui-integration-herdr-app--hc). Verify their saved launch commands before running the older release. Check the file again after applying.

Gongyu does not install a lead role, skill links, or a lead launcher entry for Kimi. View the Kimi worker template source with `gongyu show herdr/templates/kimi.md.template`. Releases before 0.15.0 cannot read a receipt that selects Kimi.

Gongyu no longer generates, links, or removes `hc` or `herdr-app` skills. Both `doctor` and `apply` list [detected legacy paths](overlays.md) in `legacy_manuals` for owner review. Cleanup is optional. These paths do not block convergence, `doctor --strict`, or `apply --check`.

## Remove an installation

1. Run `gongyu uninstall --dry-run` with the same home flags used during installation.
2. Review the planned `remove` and `skip` actions with the owner.
3. Run `gongyu uninstall` with the same flags after approval.
4. Run the preview again and confirm zero planned removals.

- Uninstall removes generated roles and frontmatter-verified core assets.
- Uninstall removes target-verified skill symlinks and Windows NTFS junctions while preserving their targets.
- Uninstall removes recorded Herdr worker templates and launcher entries when their digests match the receipt. It warns and preserves edited launch assets and launcher entries without a recorded digest. Other keys and the `programs.json` file remain.
- Uninstall leaves existing `hc` and `herdr-app` skills and links untouched regardless of the receipt version.
- Uninstall preserves `~/.agents/local/`.
