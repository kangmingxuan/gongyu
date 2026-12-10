# Usage — Launch, Smoke Test & Daily Prompts

Run `gongyu doctor --strict` (add `--json` for machine-readable output). Require exit code `0`, `State: converged`, and `runtime` equal to `herdr`. Open **Herdr GUI** in your workspace and confirm `herdr-app ls` lists your terminal's `HC_TERMINAL_ID` before dispatching workers.

## 1. Launch Your Tech Lead Inside Herdr GUI

`gongyu doctor --strict` prints your ready-to-paste `Launch: <command>` (`primary_launch_command` in `doctor --json`) directly from your verified Primary Tech Lead row. Verify effective harness permissions per [docs/permissions-and-safety.md](permissions-and-safety.md#pre-launch-effective-permission-gate) first, then run that command inside a **Herdr GUI** terminal:

- **Claude Code:** `claude --agent tech-lead --model "<claude-lead-model>" [--effort "<effort>"]`
- **Antigravity (`agy`):** `agy --agent tech-lead --model "<agy-lead-model>" [--effort "<effort>"]`
- **Codex CLI:** `codex --no-daemon -p tech-lead -m "<codex-primary-model>" [-c model_reasoning_effort="<effort>"]`
- **Copilot CLI:** `copilot --agent tech-lead --model "<copilot-lead-model>" [--reasoning-effort "<effort>"]` *(always pass `--model`)*

## 2. Two-Step Smoke Test (~1 Minute, Read-Only)

Run **Step 1** first inside a fresh Tech Lead session in your workspace, and verify it passes before sending **Step 2**:

### Step 1 — Role Load Check (~15 seconds, zero tool calls)

```text
From your already-loaded instructions, quote my Primary Tech Lead declaration and its full Active Matrix row (including the Basis cell). Use no tools or workers. If bindings are unavailable, say "bindings unavailable."
```

- **Pass:** The quoted declaration and full row match your `~/.agents/local/tech-lead.md` with zero file reads.
- **If Step 1 fails or says `"bindings unavailable"`:** **stop—do not paste Step 2.** Run `gongyu apply --check`, verify your launch flags match `gongyu doctor --strict`, and retry Step 1 in a fresh session.

### Step 2 — Herdr GUI Worker Handoff (~1 minute, read-only)

After Step 1 passes, send this one-line trigger to your Tech Lead:

```text
Run Step 2 of the smoke test in gongyu show docs/usage.md.
```

Or paste the full Step 2 instruction directly:

```text
Dispatch one approved worker via `hc run --bg` to compute SHA-256 of `~/.agents/sources/tech-lead.md`. Grant read access to that file and write access to one fresh result file under `~/.agents/local/runs/`. Give the worker its exact result path and literal parent callback. Keep the workspace read-only. Use no nested workers. Wait for the callback, read that result, and hash the same file independently. After the hashes match, use `hc kill` and `hc rm` on this worker. Report SMOKE PASS or the failed step.
```

**Pass:** Tech Lead dispatches via `hc run --bg`, waits with `hc wait <T>`, receives the literal `hc send <parent>` callback, matches the SHA-256 digest in that result file, verifies a clean checkout, and leaves no smoke worker in `hc ls`.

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

## 4. `gongyu ledger` Daily Loop

The Tech Lead tracks routing qualification and open attempts automatically via `gongyu ledger`:

```sh
# 1. Session start, resume, or post-compaction recovery
gongyu ledger open

# 2. Inspect compact routing snapshot (<= 6 KB at ~/.agents/local/matrix.md)
gongyu ledger matrix --role reviewer

# 3. Register an attempt before launching the worker
gongyu ledger assign --task-id fix-retry --role implementer \
  --harness codex --model "<codex-primary-model>" --effort high \
  --mode primary --trust-level trusted --terminal-id t12 --worktree "<worktree-path>"

# 4. Score outcome after reading result + checking git status --porcelain
gongyu ledger assess --attempt-id "<attempt-id>" --outcome pass \
  --scope-clean true --rework 0 --lesson "Clean root-cause fix and regression test"
```

Use `gongyu ledger decide` for explicit `promote-primary`, `cooldown` (quota/rate-limit faults), `approve-grant`, `retire`, or `retest` governance decisions.

## 5. What Local State Looks Like

```text
~/.agents/local/
├── tech-lead.md                             # Static capabilities, Primary Tech Lead & delegation policy
├── ledger.db                                # Warm SQLite WAL ledger (assignments, assessments, decisions)
├── matrix.md                                # Hot <= 6 KB routing table regenerated from ledger.db
└── runs/2026/12/2026-12-10-fix-retry/       # Cold per-task briefs, worker results & evidence
    ├── brief-impl.md
    ├── result-impl-r1.md
    └── result-review-r1.md
```

For optional Herdr GUI worker templates, `programs.json`, shell shortcuts (`cltl`/`atl`/`ctl`/`cxtl`), custom homes, or removal, see **[docs/advanced.md](advanced.md)**.
