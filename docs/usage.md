# Usage — Launch, Smoke Test & Daily Prompts

Run `gongyu doctor --strict --json`. Require exit code `0`, `summary.state` equal to `converged`, and `selection.runtime` equal to `herdr`. Open Herdr GUI in any workspace. Confirm that `herdr-app ls` lists the lead's own `HC_TERMINAL_ID` before dispatch.

## 1. Launch Your Tech Lead Inside Herdr GUI

Open a terminal inside **Herdr GUI** in your workspace, and launch your approved Primary Tech Lead (verify effective harness permissions per [docs/permissions-and-safety.md](permissions-and-safety.md#pre-launch-effective-permission-gate) first; replace `<...>` with verified local values from `~/.agents/local/tech-lead.md`; include the bracketed effort flag when your approved row specifies an effort, and omit it when the row leaves effort unset):

- **Claude Code:** `claude --agent tech-lead --model "<claude-lead-model>" [--effort "<effort>"]`
- **Antigravity (`agy`):** `agy --agent tech-lead --model "<agy-lead-model>" [--effort "<effort>"]`
- **Codex CLI:** `codex --no-daemon -p tech-lead -m "<codex-primary-model>" [-c model_reasoning_effort="<effort>"]`
- **Copilot CLI:** `copilot --agent tech-lead --model "<copilot-lead-model>" [--reasoning-effort "<effort>"]` *(always pass `--model`)*

## 2. Two-Step Smoke Test (~1 Minute, Read-Only)

Run **Step 1** first inside the fresh Tech Lead session in your workspace, and verify it passes before pasting **Step 2**:

### Step 1 — Role Load Check (~15 seconds, zero tool calls)

```text
From your already-loaded instructions, quote my Primary Tech Lead declaration and its full Active Matrix row (including the Basis cell). Use no tools or workers. If bindings are unavailable, say "bindings unavailable."
```

- **Pass:** The quoted declaration and full row match your `~/.agents/local/tech-lead.md` with zero file reads. A single-family host can pass this check.
- **If Step 1 fails or says `"bindings unavailable"`:** **stop—do not paste Step 2.** Verify your generated role file with `gongyu apply --check` and confirm your launch command matches Section 1, then retry Step 1 in a fresh Tech Lead session.

### Step 2 — Herdr GUI Worker Handoff (~1 minute, read-only)

After Step 1 passes, send this one-line trigger to your Tech Lead (it reads this section on demand via `gongyu show`):

```text
Run Step 2 of the smoke test in gongyu show docs/usage.md.
```

Or paste the full Step 2 instruction directly:

```text
Dispatch one approved worker via `hc run --bg` to compute SHA-256 of `~/.agents/sources/tech-lead.md`. Grant read access to that file and write access to one fresh result file under `~/.agents/local/runs/`. Give the worker its exact result path and literal parent callback. Keep the workspace read-only. Use no nested workers. Wait for the callback, read that result, and hash the same file independently. After the hashes match, use `hc kill` and `hc rm` on this worker. Report SMOKE PASS or the failed step.
```

**Pass:** Tech Lead dispatches via `hc run --bg`, receives the literal `hc send <parent>` callback, matches the SHA-256 digest in that exact result file, preserves the workspace, and leaves no smoke worker running in `hc ls`. *(A same-family worker proves Herdr transport; it earns no cross-family review credit.)*

Use the same file for both reads. For a default home, this command prints its digest on all supported platforms:

```sh
python -c "import hashlib, pathlib; print(hashlib.sha256((pathlib.Path.home() / '.agents/sources/tech-lead.md').read_bytes()).hexdigest())"
```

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

For optional Herdr GUI worker templates, `programs.json`, shell shortcuts (`cltl`/`atl`/`ctl`/`cxtl`), custom homes, or removal, see **[docs/advanced.md](advanced.md)**.
