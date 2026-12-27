---
name: dispatch-brief
description: Checklist and templates for writing a handoff brief from the Tech Lead to a worker (Claude, agy, Codex, Copilot, or Kimi) for roles such as implementation, code-review, design-consultation, doc-authoring, doc-fact-check, investigation, or live-ops. Use before every dispatch.
---

# Dispatch Brief

Read the current role definitions and verification methods with `gongyu ledger role list`. Read default routes and capability tags with `gongyu config show`. Use `gongyu ledger matrix` to check dynamic routing status. If the overlay differs from a database-owned value, use the database value and report the drift. Follow local judgment and safety guidance in `~/.agents/local/tech-lead.md` and portable policy in `~/.agents/sources/tech-lead.md`. Record harness settings with `gongyu config` and attempt outcomes with `gongyu ledger`. Keep portable checklist improvements upstream in Gongyu. Never edit generated role files directly or include private hosts, projects, credentials, or unreleased model names in upstream files.

## Ledger lifecycle hook

- **Before dispatch (`assign`)**: register the attempt with `gongyu ledger assign --task-id <task-id> --role <role> --harness <harness> --model <model> --trust-level trusted|untrusted-external [--attempt-id <attempt-id>] [--route <route>] --effort <effort> [--harness-version <ver>] [--mode primary|co-review|shadow-trial] [--terminal-id <id>] [--worktree <dir>] [--brief <path>] [--reason "<why>"]` (`assign` records the attempt in `ledger.db` without rebuilding `matrix.md`; the CLI requires `--effort` and `--trust-level` for each new attempt). `assign` probes the harness CLI version automatically. If the probe fails, pass `--harness-version` with the version number you observed, for example `1.2.3`. Keep `task_id` and `attempt_id` paired with the run artifacts.
- **After verification (`assess`)**: close the attempt with `gongyu ledger assess --attempt-id <attempt-id> --outcome pass|material_failure|inconclusive --scope-clean true|false [--assessor <name>] [--true-catches <n>] [--false-positives <n>] [--rework <n>] [--elapsed-s <sec>] [--target-rev <rev>] [--evidence <path>] [--reason "<why>"] [--supersedes <assessment-id>] [--guardrail-breach] [--lesson "<concise-lesson>"]` to update `ledger.db` and regenerate `~/.agents/local/matrix.md`. Gongyu no longer creates `~/.agents/local/dispatch-log.md`.

## Every brief

If the task needs a capability, name it and include “Report blocked at once if the tool is unavailable. Do not substitute.”

1. **Orchestration guardrails**: prohibit spawning subagents, agent swarms, workflows, or nested workers for any reason. Include this rule in every brief: "Never run `hc run`, `hc exec`, `hc kill`, `hc rm`, or `hc send --force`." Write long or quote-heavy briefs to `RUN_DIR` (`brief-<worker>-r<round>.md`, or `brief.md` if one brief covers all workers) and send a short read-and-follow pointer. Repeat worker guardrails on direct launches and recovery resends. Interpolate the Tech Lead's literal `$HC_TERMINAL_ID` into the callback command (`hc send <parent-id> "<done|blocked|progress>: <task_id> [<round or worker>] — <result file name>"`). State that writing a result file without running `hc send` does not count as reporting. Assign a distinct per-worker, per-round result path (`result-<worker>-r<round>.md`) under `~/.agents/local/runs/<YYYY>/<MM>/<YYYY-MM-DD>-<topic>/` (outside the checkout). For long multi-stage tasks only, you may authorize a brief milestone heartbeat (`hc send <parent-id> "progress: <task_id> [<round or worker>] — <milestone>"`) at major phase boundaries. Omit heartbeats on short tasks to avoid interrupting the main session.
2. **`trust_level` & taint propagation**: declare `trust_level: trusted` or `trust_level: untrusted-external` explicitly in both the brief and `gongyu ledger assign` (`ledger.db` records the label; the Tech Lead enforces containment). Mark `untrusted-external` whenever the worker inspects third-party PRs, external web pages, unvetted issues, or untrusted repositories, and suspend Tech Lead delegated prompt approval for the entire run. If an initially `trusted` worker encounters untrusted external input, stop it, close the attempt, and launch a new `untrusted-external` attempt; keep extracted notes, patches, and artifacts tainted until independently verified.
3. **Scope, worktrees & host resources**:
   - Give collaborative parallel writers disjoint file ownership in separate `git worktree` checkouts, lock shared interfaces (`contract.md`) or stubs before fan-out, and isolate shared host resources (ports, Docker names, local test DBs, caches). Isolate even a single writer when a coordinator shares the checkout. Name task branches `<type>/<short-topic>` (lowercase kebab-case, unless repository conventions differ), derive `<branch-slug>` by replacing `/` with `-`, expand the configured worktree root to a host-OS absolute path at `WORKTREE_ROOT/REPO/<branch-slug>`, check destination collisions, and pass the resolved path. State whether an isolated primary writer must commit on its task branch or leave scoped unstaged diffs. If a single writer shares a checkout with read-only reviewers, forbid `git add` and `git commit` during the shared pass.
   - Keep read-only reviewers and `Shadow Trials` in normal executable mode without forcing harness-native `plan` modes. Restrict read-only reviewers and read-only or live-ops `Shadow Trials` strictly to their own result file (plan-only for live ops) with zero repo/config edits, side-effecting dry runs, commits, pushes, or live mutations; restrict a writing `Shadow Trial` to in-scope edits inside its own isolated `git worktree` plus its result file, with zero commits, pushes, merges, shared-config edits, or live mutations.
   - **No Frankenstein code merges**: in `Shadow Trials`, the primary worker ships by default while verified shadow findings or standalone tests may be adopted selectively; in competitive parallel implementations (or when replacing a failed primary), adopt **one winning isolated worktree whole** rather than splicing code hunks across competing workers.
4. **Decision attribution**: state what the user approved and what the Tech Lead decided within that scope, and require the result file to preserve both.
5. **Verified commands & premises**: test locally runnable, read-only commands in the Tech Lead shell first to catch flag or quoting errors; quote heredoc delimiters when literal content contains backticks or `$`; verify `--help` for dry-run defaults and post-apply behavior; mark optional checks as optional; state applicable exemptions, premises, and sanctioned read paths for privileged files explicitly. Mark unavailable or target-only checks as unverified.
6. **Clean-worktree & parser fixtures**: keep briefs, scratch files, and results outside the checkout; capture real target CLI output as a fixture before writing, changing, or verifying parsers for third-party CLIs.

## Implementation, reviews & docs

7. **Verify findings before editing**: require implementers to check every review finding against governing code before editing; forbid applying findings that do not hold and require reporting why.
8. **Local checks & CI**: require running repository linters, hygiene checks, affected unit/integration tests, and affected local platform and render checks where supported. List affected CI workflows and note compatibility impact for class-level fixes.
9. **Review & doc fact-check**: instruct reviewers to verify claims against primary sources and governing code, rate severity by consequence using the finding format below (`important`, `nit`, `pre-existing`), confirm cited code governs the exact object described, and confirm doc/link edits retain every rule, condition, and command. Split multi-reviewer audits by perspective and treat co-reviewers as co-equal, not shadows. State initial scope limits, accepted residuals, and intentional code-only details. On rechecks, verify prior findings are resolved and fixes introduced no regressions or misleading claims.
10. **Short structured report**: require the result file skeleton below (verdict, decision attribution, findings or changes, verification output, and unverified gaps).

## Live ops & scripts

11. **At-most-once mutations & visible failures**: list every path a command may create or modify, including temporary files and tool by-products; enforce stop conditions inside scripts; log intent before external mutations and verify actual target state before any retry or failover; distinguish expected nonzero and missing-component outputs from abort conditions; propagate failures across conditional functions and pipeline stages before any success marker. Check every stage explicitly; never rely solely on `set -e` in pipelines.
12. **Sandboxed SSH & rollback**: disable SSH multiplexing inside sandboxes (`ControlMaster=no`, `ControlPath=none`), including through `GIT_SSH_COMMAND` for Git over SSH. Run unmultiplexed SSH steps sequentially and separate local client errors from remote target mismatches.

## Naming & copyable skeletons

- **Run directory**: `~/.agents/local/runs/<YYYY>/<MM>/<YYYY-MM-DD>-<topic>/` (use lowercase kebab-case `<topic>` and keep the same `task_id` across retries).
- **Brief & result files**: `brief-<worker>-r<round>.md` (or `brief.md` when one brief covers all workers), `result-<worker>-r<round>.md`, and `contract.md` for shared interfaces.
- **Branch & worktree**: branch `<type>/<short-topic>` (unless repository conventions differ); worktree at `WORKTREE_ROOT/REPO/<branch-slug>` with `/` replaced by `-`.
- **Callback message (one line)**: `<done|blocked|progress>: <task_id> [<round or worker>] — <result file name>` (run via `hc send <parent-id> "<line>"`; use `progress:` only when authorized on long multi-stage tasks). The callback line is a wakeup only; the Tech Lead always reads the result file in full and verifies `git status --porcelain` before accepting the attempt.

**Brief skeleton:**

```markdown
# Brief: <task-title>
- task_id: <task-id>
- attempt_id: <attempt-id-if-known>
- trust_level: <trusted|untrusted-external>
- role: <role-key-from-gongyu-ledger-role-list>
- parent_terminal: <parent-id>
- worktree: <abs-worktree-path> (branch `<type>/<short-topic>`) | read-only: <abs-checkout-path>
- result_file: <abs-run-dir>/result-<worker>-r<round>.md

## Guardrails
- Never spawn subagents, agent swarms, workflows, or nested workers.
- Never run `hc run`, `hc exec`, `hc kill`, `hc rm`, or `hc send --force`.
- Allowed writes: <exact paths or result_file only>. Forbidden: <commits, pushes, edits outside scope>.
- Required capabilities: <none | capability names>. Report `blocked` at once if unavailable; do not substitute.

## Decision attribution
- Owner approved: <decision, date, scope>
- Tech Lead decided: <choices within that scope; note any relay>

## Scope & ownership
- Target revision: <ref-or-sha>
- Owned files: <disjoint paths>
- Out of scope: <paths or systems>

## Steps
1. <step>

## Verification
- Required: `<command>`
- Optional: `<command>`

## Result format & callback
Write `<result_file>` with Verdict, Decision attribution, Findings or changes, Verification, and Gaps.
Writing the file without calling `hc send` does not count. Run literally:
`hc send <parent-id> "<done|blocked>: <task_id> [<round-or-worker>] — result-<worker>-r<round>.md"`
```

**Result file skeleton:**

```markdown
# Result: <task-id> (<worker>, r<round>)
- task_id: <task-id>
- attempt_id: <attempt-id>
- role: <role>
- target_rev: <ref-or-sha>

## Verdict
<done|blocked> — <one-sentence outcome>

## Decision attribution
- Owner approved: <decision, date, scope>
- Tech Lead decided: <choices within scope>

## Findings or changes
<Summary of edits/commits or verified review findings>

## Verification
<Commands run, exact results, and `git status --porcelain` output>

## Gaps
<Unverified checks, target-only limits, or blockers; write "None" if none>
```

**Review finding format & severity labels** (rate by consequence):

- `important`: a defect, regression, safety or permission risk, broken contract, or missing required check that affects correctness, acceptance, or operations.
- `nit`: low-consequence clarity, naming, or consistency friction with no behavioral or safety defect.
- `pre-existing`: a real defect already present outside the change's diff; report it separately without modifying unrelated code.

```markdown
- [<important|nit|pre-existing>] `<file:line>` — Failure scenario: <what breaks and for whom>. Evidence: <primary source or command output>. Suggested fix: <smallest change>.
```

## Pre-submit & post-run check

- Review the brief against this checklist and run `gongyu ledger assign` before launching the worker. Apply notes from `assign` or `open` and verify each check before `assess`.
- After launching a long-running worker on a harness with a cancellable timer, you may optionally arm a 5–8 minute check-in watchdog so silent stalls or prompts are caught with `hc read` and surfaced to the human; keep coverage active across `progress:` heartbeats and unrelated worker messages (re-arming if needed), and cancel only when the matching attempt reports done or blocked.
- On completion, calibrate finding severity by actual consequence before reporting. Read back the result file in full, run `git status --porcelain` in the worker's checkout to verify clean read-only state or exact writer scope compliance (`--scope-clean true|false`), confirm the displayed thinking effort matches the assigned effort for Kimi workers (Kimi effort records the expected config setting and does not change argv), record the outcome with `gongyu ledger assess`, and post a brief stage update to the human before starting the next wave.
