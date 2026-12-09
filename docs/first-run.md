# First Run — 1-Minute Smoke Test & Day-1 Prompts

Run this guide once `audit.py --strict` reports `state: converged` **and** `selection.herdr_route == "herdr-gui"` (if `selection.herdr_route == "none"`, install Herdr GUI and re-run the installer without `--skip-herdr` first). Worker dispatch runs through **Herdr GUI** (`herdr-app` + `hc`) persistent terminals (hidden in the background by default; inspect anytime with `hc read <t>` or take over with `hc attach <t>`).

## 1. Launch Your Tech Lead Inside Herdr GUI

Open a terminal inside **Herdr GUI** in your `gongyu` clone (for the smoke test) or any project repository, and launch your approved Primary Tech Lead (verify effective harness permissions per [docs/permissions-and-safety.md](permissions-and-safety.md#pre-launch-effective-permission-gate) first; replace `<...>` with verified local values from `~/.agents/local/tech-lead.md`; include the bracketed effort flag when your approved row specifies an effort, and omit it when the row leaves effort unset):

- **Claude Code:** `claude --agent tech-lead --model "<claude-lead-model>" [--effort "<effort>"]`
- **Antigravity (`agy`):** `agy --agent tech-lead --model "<agy-lead-model>" [--effort "<effort>"]`
- **Codex CLI:** `codex --no-daemon -p tech-lead -m "<codex-primary-model>" [-c model_reasoning_effort="<effort>"]`
- **Copilot CLI:** `copilot --agent tech-lead --model "<copilot-lead-model>" [--reasoning-effort "<effort>"]` *(always pass `--model`)*

## 2. Two-Step Smoke Test (~1 Minute, Read-Only)

Run **Step 1** first inside the fresh Tech Lead session in your `gongyu` clone, and verify it passes before pasting **Step 2**:

### Step 1 — Role Load Check (~15 seconds, zero tool calls)

```text
From your already-loaded instructions, quote my Primary Tech Lead declaration and its full Active Matrix row (including the Basis cell). Use no tools or workers. If bindings are unavailable, say "bindings unavailable."
```

- **Pass:** The quoted declaration and full row match your `~/.agents/local/tech-lead.md` with zero file reads. A single-family host can pass this check.
- **If Step 1 fails or says `"bindings unavailable"`:** **stop—do not paste Step 2.** Verify your generated role file with `sync.py --check` and confirm your launch command matches Section 1, then retry Step 1 in a fresh Tech Lead session.

### Step 2 — Herdr GUI Worker Handoff (~1 minute, read-only)

```text
Dispatch one approved worker via Herdr GUI (hc run --bg) from this checkout to run `git hash-object --no-filters -- LICENSE` and write the full object ID to a fresh, unused run path under ~/.agents/local/runs/<YYYY-MM-DD>-smoke-<id>/result-r1.md (never overwrite an existing result file). Keep the checkout strictly read-only, use no nested workers, wait for the literal hc send callback, read back that exact result file, compare it against your own `git hash-object --no-filters -- LICENSE`, and clean up the worker terminal with hc kill and hc rm after verification. Report SMOKE PASS or SMOKE FAIL.
```

**Pass:** Tech Lead dispatches via `hc run --bg`, receives the literal `hc send <parent>` callback, matches the object ID independently from that exact result file, leaves `git status --short` unchanged, and leaves no smoke worker running in `hc ls`. *(A same-family worker proves Herdr transport; it earns no cross-family review credit.)*

## 3. First Real Tasks (Copy-Paste Prompts)

Open a Tech Lead session inside **Herdr GUI** in your target project repository:

- **Read-only cross-family review (pre-PR):**
  ```text
  Dispatch a read-only cross-family review of my staged diff (or branch diff against main). Trace the highest-impact risks to primary code, rate severity by consequence (file, line, what breaks and for whom), and report verified findings vs. false positives. Make zero repo edits.
  ```
- **Scoped fix + cross-family verification:**
  ```text
  Fix the failing test below. Limit edits to its root cause and regression coverage, run the affected test, and have a different model family review the diff before finishing. Show me the verified diff and test output, and stop before git commit or git push. (If no second model family is configured, mark the review pending and ask me before proceeding.)
  ```

## 4. What a Completed Run Looks Like

All briefs and per-round worker outputs stay outside your repository under `~/.agents/local/runs/`:

```text
~/.agents/local/runs/2026-12-09-fix-retry/
├── brief-impl.md              # Scoped task, allowed writes, test command & callback
├── result-impl-r1.md          # Writer summary + real test evidence
└── result-review-r1.md        # Independent cross-family verification
```

For optional Herdr GUI worker templates, `programs.json`, shell shortcuts (`cltl`/`atl`/`ctl`/`cxtl`), custom homes, or manual cleanup, see **[docs/advanced.md](advanced.md)**.
