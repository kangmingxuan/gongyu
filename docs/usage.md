# Usage — Launch, Smoke Test & Daily Prompts

- Run `gongyu doctor --strict --json` with the same home and scope flags used for apply.
- Require exit code `0` and `summary.state: "converged"`.
- For ledger-backed work, confirm `ledger.valid: true` and `ledger.matrix_bytes > 0`.
- For worker dispatch, require `selection.runtime: "herdr"` and open a **Herdr GUI** terminal in your workspace.
- Before dispatching workers, confirm that `herdr-app ls` lists the terminal's `HC_TERMINAL_ID`.

## 1. Launch Your Tech Lead

`gongyu doctor --strict` prints `Launch: <command>` (`primary_launch_command` in JSON) when the installation converges. The command includes the environment assignment for a custom Codex or Copilot home.

Verify effective harness permissions before launch. [Permission checks](permissions-and-safety.md#pre-launch-effective-permission-gate)

Run `Launch: <command>` in your terminal. Use a **Herdr GUI** terminal for worker dispatch. The launch arguments depend on the primary harness.

- **Claude Code:** `claude --agent tech-lead --model "<claude-lead-model>" [--effort "<effort>"]`
- **Antigravity (`agy`):** `agy --agent tech-lead --model "<agy-lead-model>" [--effort "<effort>"]`
- **Codex CLI:** `codex --no-daemon -p tech-lead -m "<codex-primary-model>" [-c model_reasoning_effort="<effort>"]`
- **Copilot CLI:** `copilot --agent tech-lead --model "<copilot-lead-model>" [--reasoning-effort "<effort>"]` *(always pass `--model`)*

## 2. Two-Step Smoke Test (~1 Minute, Workspace-Read-Only)

Run **Step 1** first inside a fresh Tech Lead session in your workspace, and verify it passes before sending **Step 2**. Both steps keep your Git workspace and harness configuration files completely untouched (`git status --porcelain` stays clean); **Step 2** writes one worker result file under `~/.agents/local/runs/` and updates `~/.agents/local/ledger.db` and `~/.agents/local/matrix.md` when the Tech Lead logs the smoke attempt.

### Step 1: Role Load Check

```text
From your already-loaded instructions, quote my Primary Tech Lead declaration and its full Active Matrix row (including the Basis cell). Use no tools or workers. If bindings are unavailable, say "bindings unavailable."
```

- **Pass:** The quoted declaration and full row match your `~/.agents/local/tech-lead.md` with zero file reads.
- **If Step 1 fails or says `"bindings unavailable"`:** **stop—do not paste Step 2.** Run `gongyu apply --check` (with any custom home flags), verify `CODEX_HOME` / `COPILOT_HOME` and launch flags match `gongyu doctor --strict`, and retry Step 1 in a fresh session.

### Step 2: Herdr GUI Worker Handoff

After Step 1 passes, send this one-line trigger to your Tech Lead:

```text
Run Step 2 of the smoke test in gongyu show docs/usage.md.
```

Or paste the full Step 2 instruction directly:

```text
Dispatch one approved worker via `hc run --bg` to compute SHA-256 of `~/.agents/sources/tech-lead.md`. Grant read access to that file and write access to one fresh result file under `~/.agents/local/runs/`. Give the worker its exact result path and literal parent callback. Keep the workspace read-only. Use no nested workers. Wait for the callback, read that result, and hash the same file independently. After the hashes match, use `hc kill` and `hc rm` on this worker. Report SMOKE PASS or the failed step.
```

**Pass:** Tech Lead dispatches via `hc run --bg`, treats `hc wait <T>` return as a wakeup to verify the literal `hc send <parent>` callback and read back the complete result file, matches the SHA-256 digest independently, verifies `git status --porcelain` is clean before recording `--scope-clean true`, and leaves no smoke worker in `hc ls`.

```sh
python -c "import hashlib, pathlib; print(hashlib.sha256((pathlib.Path.home() / '.agents/sources/tech-lead.md').read_bytes()).hexdigest())"
```

## 3. Daily Prompts (Copy-Paste Examples)

- **Read-only cross-family review (pre-PR):**
  ```text
  Dispatch a read-only cross-family review of my branch diff against main. Trace the highest-impact risks to primary code, rate severity by consequence (file, line, what breaks and for whom), verify clean git status afterward, and report verified findings vs. false positives. Make zero repo edits.
  ```
- **Scoped fix + cross-family verification:**
  ```text
  Fix the failing test below in an isolated worktree. Limit edits to root cause and regression coverage, run the affected test suite, and have a different model family review the diff before finishing. Show me the verified diff and test output, and stop before git push.
  ```
- **Cross-harness capability routing (browser / live UI verification):**
  ```text
  My current lead harness has no live browser tool. Check Harnesses & Capabilities, dispatch a browser-capable worker to reproduce the layout regression on http://localhost:3000 and capture DOM/console evidence into local/runs/, then dispatch an implementer in an isolated worktree to fix the CSS and re-verify.
  ```

## 4. `gongyu ledger` Daily Loop & Command Reference

The Tech Lead tracks routing qualification and open attempts via `gongyu ledger` (pass `--json` on each subcommand via `gongyu ledger <subcommand> --json`, or inspect full options with `gongyu ledger <subcommand> --help`):

```sh
# 1. Session start, resume, or post-compaction recovery (does not rebuild matrix.md)
gongyu ledger open

# 2. Refresh full <= 6,000 UTF-8 bytes matrix.md on disk, then filter output by role
gongyu ledger matrix --role reviewer

# 3. Register an attempt before launch (does not rebuild matrix.md; always pass --trust-level)
gongyu ledger assign --task-id fix-retry --role implementer \
  --harness codex --model "<codex-primary-model>" --effort high \
  --mode primary --trust-level trusted --terminal-id t12 --worktree "<worktree-path>"

# 4. Score outcome after reading result + verifying git status --porcelain (rebuilds matrix.md)
# Optional correction/metric flags: --assessor <actor> --reason "<why>" --evidence <path>
#   --target-rev <rev> --true-catches <n> --false-positives <n> --rework <n>
#   --elapsed-s <sec> --supersedes <assessment-id> --guardrail-breach --lesson "<text>"
gongyu ledger assess --attempt-id "<attempt-id>" --outcome pass \
  --scope-clean true --rework 0 --lesson "Clean root-cause fix and regression test"
```

### Governance Decisions (`gongyu ledger decide`)

`decide` rebuilds `matrix.md` and defaults `--actor` to `tech-lead`. Pass `--actor tech-lead` explicitly on routine governance and require `--actor owner` for owner overrides (`approve-grant`, owner `retire` exclusions, owner-excluded `retest`, or promoting a non-`qualified` row). Every row action requires `--attempt-id <id>` or `--harness <harness> --model "<model>" --role <role>` (plus matching `--route` and `--effort` when set) and a non-empty `--reason`:

```sh
# Transient infra/quota cooldown (requires row selector or --attempt-id, plus finite --expires-at)
gongyu ledger decide --action cooldown --actor tech-lead \
  --harness codex --model "<codex-primary-model>" --role implementer --effort high \
  --expires-at "<future-iso-8601-utc-time>" --reason "Transient endpoint rate limit"

# Promote Primary (requires qualified state for --actor tech-lead; --actor owner accepts any state)
gongyu ledger decide --action promote-primary --actor tech-lead \
  --harness codex --model "<codex-primary-model>" --role implementer --effort high \
  --reason "3/3 clean passes with zero rework"

# Retest (accepts untested or retired rows only; requires --actor owner if owner_excluded=1)
gongyu ledger decide --action retest --actor tech-lead \
  --harness copilot --model "<copilot-model>" --role reviewer --effort high \
  --reason "Re-open trial after CLI update"

# Owner exclusion & already-confirmed human Red-Line grant (--actor owner required)
gongyu ledger decide --action retire --actor owner \
  --harness copilot --model "<copilot-model>" --role implementer \
  --reason "Owner excluded model from code writes"
gongyu ledger decide --action approve-grant --actor owner \
  --target "git push origin feat/retry-fix" \
  --expires-at "<future-iso-8601-utc-time>" --reason "Owner confirmed branch push after review"
```

- Replace the expiry placeholder with a future ISO 8601 UTC time.
- Confirm the returned decision ID appears as active in `gongyu ledger open`.

## 5. What Local State Looks Like

```text
~/.agents/local/
├── tech-lead.md                             # Static capabilities, Primary Tech Lead & delegation policy
├── ledger.db                                # Warm SQLite WAL ledger (assignments, assessments, decisions)
├── matrix.md                                # Hot <= 6,000 UTF-8 bytes routing table regenerated from ledger.db
└── runs/2026/12/2026-12-10-fix-retry/       # Cold per-task briefs, worker results & evidence
    ├── brief-impl.md
    ├── result-impl-r1.md
    └── result-review-r1.md
```

For optional Herdr GUI worker templates, `programs.json`, shell shortcuts (`cltl`/`atl`/`ctl`/`cxtl`), custom homes, or removal, see **[docs/advanced.md](advanced.md)**.
