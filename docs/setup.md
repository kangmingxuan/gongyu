# Setup

Use this protocol to configure Gongyu on the owner's machine. Obtain owner approval for the installation scope and local bindings. Keep local model names, permissions, and evidence on that machine.

## Code vs. Prompt Boundary

Gongyu splits one-shot onboarding cleanly between deterministic CLI code and agent-guided confirmation:

- **Enforced in CLI code (`gongyu doctor`, `gongyu apply`, `gongyu uninstall`)**: PATH and shadow diagnostics, two-phase (`preflight -> apply`) atomic writes, trimmed initial `~/.agents/local/tech-lead.md` creation, `~/.agents/local/ledger.db` and `~/.agents/local/matrix.md` initialization, skill symlinks with automatic Windows NTFS Directory Junction (`mklink /J`) fallback, read-only role compilation, placeholder validation, and copy-pasteable `Launch:` command generation.
- **Handled by the onboarding agent or human**: confirming which harnesses and runtime (`herdr` or `none`) the owner wants, verifying local model catalogs and effective CLI permissions, and recording verified capabilities and the Primary Tech Lead in `~/.agents/local/tech-lead.md`.

## 1. Inspect the host

Run `gongyu doctor --json`. Read `selection`, `issues`, `ledger`, `runtime_session`, and `summary.state`. Default discovery checks `PATH` without spawning CLIs; pass `--probe-versions` only when version strings are needed. On a `converged` host with no requested changes, report `primary_launch_command` (`Launch: <command>` in text output) and stop.

## 2. Confirm the scope

- For `fresh` or `needs-onboarding`, verify available harnesses and local model catalogs. Ask the owner which harnesses (`claude`, `agy`, `codex`, `copilot`) to configure and which verified row to set as Primary Tech Lead.
- Choose `--runtime herdr` for worker dispatch inside Herdr GUI (`hc` and `herdr-app` must both be on `PATH`). Choose `--runtime none` for role files only.
- For `needs-apply`, inspect pending actions and review upstream differences with the owner before passing `--update-core`.
- For `needs-attention`, resolve the reported shadow, path, or missing CLI conflict with the owner before writing files.

## 3. Apply and complete static bindings

Preview the plan first and require exit code `0` before writing:

```sh
gongyu apply --dry-run --harnesses claude,codex --runtime herdr
gongyu apply --harnesses claude,codex --runtime herdr
```

Supply any custom `--codex-home` or `--copilot-home` flags on both commands. On first run, `gongyu apply` automatically:

- creates `~/.agents/local/tech-lead.md` trimmed to the selected `--harnesses` when missing (never overwriting an existing user file),
- initializes `~/.agents/local/ledger.db` (SQLite WAL) and `~/.agents/local/matrix.md` (<= 6 KB) when missing, preserving `~/.agents/local/runs/` and any existing `~/.agents/local/dispatch-log.md`, and
- creates skill links under `~/.claude/skills/<name>` and `~/.gemini/config/skills/<name>`, falling back automatically to **NTFS Directory Junctions** on Windows when Developer Mode or symlink privileges are unavailable.

Edit `~/.agents/local/tech-lead.md` in place (compare against `gongyu show roles/local-tech-lead.md.template` if updating an older file). Replace every `<...>` placeholder with verified local values, preserve existing rows and `Delegation override`, and set the Primary Tech Lead row status to `assigned`, `qualified`, or `primary`. Specify an effort whenever needed to distinguish rows of the same model.

Run `gongyu apply` again (with any custom home flags) to compile the read-only harness role files from your updated static bindings.

## 4. Verify convergence and launch

Run `gongyu doctor --strict` with the same home overrides. Require exit code `0` and `State: converged` (running `doctor --strict` outside Herdr GUI without `HC_TERMINAL_ID` still passes and prints a non-blocking session hint). Check [effective permissions](permissions-and-safety.md#pre-launch-effective-permission-gate), copy the `Launch: <command>` line printed by `gongyu doctor --strict` directly into a **Herdr GUI** terminal, and run the 2-step smoke test in the [usage guide](usage.md).

## Remove an installation

Run `gongyu uninstall --dry-run` with the installation's home options, review planned `remove` and `skip` actions, and then run `gongyu uninstall`. Managed skill symlinks and Windows NTFS junctions are removed safely without deleting target contents, and a clean second preview reports zero planned removals. The entire `~/.agents/local/` directory (`tech-lead.md`, `ledger.db`, `matrix.md`, `runs/`, and `dispatch-log.md`) stays yours.
