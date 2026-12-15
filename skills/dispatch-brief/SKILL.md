---
name: dispatch-brief
description: Checklist for writing a handoff brief from the Tech Lead to another agent (Claude, agy, Codex, or Copilot) — implementation, review, consultation, doc fact-check, or live ops. Use before every dispatch.
---

# Dispatch Brief

Read the current role definitions and verification methods with `gongyu ledger role list`. Read default routes and capability tags with `gongyu config show`. Use `gongyu ledger matrix` to check dynamic routing status. If the overlay differs from a database-owned value, use the database value and report the drift. Follow local judgment and safety guidance in `~/.agents/local/tech-lead.md` and portable policy in `~/.agents/sources/tech-lead.md`. Record harness settings with `gongyu config` and attempt outcomes with `gongyu ledger`. Keep portable checklist improvements upstream in Gongyu. Never edit generated role files directly or include private hosts, projects, credentials, or unreleased model names in upstream files.

## Ledger lifecycle hook

- **Before dispatch (`assign`)**: register the attempt with `gongyu ledger assign --task-id <task-id> --role <role> --harness <harness> --model <model> --trust-level trusted|untrusted-external [--attempt-id <attempt-id>] [--route <route>] --effort <effort> [--harness-version <ver>] [--mode primary|co-review|shadow-trial] [--terminal-id <id>] [--worktree <dir>] [--brief <path>] [--reason "<why>"]` (`assign` records the attempt in `ledger.db` without rebuilding `matrix.md`; the CLI requires `--effort` and `--trust-level` for each new attempt). `assign` probes the harness CLI version automatically. If the probe fails, pass `--harness-version` with the version number you observed, for example `1.2.3`. Keep `task_id` and `attempt_id` paired with the run artifacts.
- **After verification (`assess`)**: close the attempt with `gongyu ledger assess --attempt-id <attempt-id> --outcome pass|material_failure|inconclusive --scope-clean true|false [--assessor <name>] [--true-catches <n>] [--false-positives <n>] [--rework <n>] [--elapsed-s <sec>] [--target-rev <rev>] [--evidence <path>] [--reason "<why>"] [--supersedes <assessment-id>] [--guardrail-breach] [--lesson "<concise-lesson>"]` to update `ledger.db` and regenerate `~/.agents/local/matrix.md`. Gongyu no longer creates `~/.agents/local/dispatch-log.md`.

## Every brief

If the task needs a capability, name it and include “Report blocked at once if the tool is unavailable. Do not substitute.”

1. **Orchestration guardrails**: prohibit spawning subagents, agent swarms, workflows, or nested workers for any reason. Include this rule in every brief: "Never run `hc run`, `hc exec`, `hc kill`, `hc rm`, or `hc send --force`." Interpolate the Tech Lead's literal `$HC_TERMINAL_ID` into the callback command (`hc send <parent-id> "<message>"`). State that writing a result file without running `hc send` does not count as reporting. Assign a distinct per-worker, per-round result path under `~/.agents/local/runs/<YYYY>/<MM>/<YYYY-MM-DD>-<topic>/` (outside the checkout). For long multi-stage tasks only, you may authorize a brief milestone heartbeat (`hc send <parent-id> "progress: <milestone>"`) at major phase boundaries. Omit heartbeats on short tasks to avoid interrupting the main session.
2. **`trust_level` & taint propagation**: declare `trust_level: trusted` or `trust_level: untrusted-external` explicitly in both the brief and `gongyu ledger assign` (`ledger.db` records the label; the Tech Lead enforces containment). Mark `untrusted-external` whenever the worker inspects third-party PRs, external web pages, unvetted issues, or untrusted repositories, and suspend Tech Lead delegated prompt approval for the entire run. If an initially `trusted` worker encounters untrusted external input, stop it, close the attempt, and launch a new `untrusted-external` attempt; keep extracted notes, patches, and artifacts tainted until independently verified.
3. **Scope, worktrees & host resources**:
   - Give collaborative parallel writers disjoint file ownership in separate `git worktree` checkouts, lock shared interfaces (`contract.md`) or stubs before fan-out, and isolate shared host resources (ports, Docker names, local test DBs, caches). If a single writer shares a checkout with read-only reviewers, forbid `git add` and `git commit` during the shared pass.
   - Keep read-only reviewers and `Shadow Trials` in normal executable mode without forcing harness-native `plan` modes. Restrict read-only reviewers and read-only or live-ops `Shadow Trials` strictly to their own result file (plan-only for live ops) with zero repo/config edits, side-effecting dry runs, commits, pushes, or live mutations; restrict a writing `Shadow Trial` to in-scope edits inside its own isolated `git worktree` plus its result file, with zero commits, pushes, merges, shared-config edits, or live mutations.
   - **No Frankenstein code merges**: in `Shadow Trials`, the primary worker ships by default while verified shadow findings or standalone tests may be adopted selectively; in competitive parallel implementations (or when replacing a failed primary), adopt **one winning isolated worktree whole** rather than splicing code hunks across competing workers.
4. **Decision attribution**: state what the user approved and what the Tech Lead decided within that scope, and require the result file to preserve both.
5. **Verified commands & premises**: test locally runnable, read-only commands in the Tech Lead shell first to catch flag or quoting errors; verify `--help` before asserting dry-run behavior; mark optional checks as optional; state applicable exemptions and read paths explicitly.
6. **Clean-worktree & parser fixtures**: keep briefs, scratch files, and results outside the checkout; capture real host output as a fixture before writing parsers for third-party CLIs.

## Implementation, reviews & docs

7. **Verify findings before editing**: require implementers to check every review finding against governing code before editing; forbid applying findings that do not hold and require reporting why.
8. **Local checks & CI**: require running repository linters, hygiene checks, and affected unit/integration tests locally where supported, and list affected CI workflows.
9. **Review & doc fact-check**: instruct reviewers to verify claims against primary sources and governing code, rate severity by consequence (what breaks and for whom), and confirm doc/link edits retain every rule, condition, and command.
10. **Short structured report**: require verdict, decision attribution, summary of findings or changes, verification output, and unverified gaps.

## Live ops & scripts

11. **At-most-once mutations & visible failures**: list every path a command may write; log intent before external mutations and verify actual target state before any retry or failover; check exit codes explicitly on every stage (never rely solely on `set -e` in pipelines) and state expected output for expected nonzero exits.
12. **Sandboxed SSH & rollback**: disable SSH multiplexing inside sandboxes (`ControlMaster=no`, `ControlPath=none`), run unmultiplexed SSH steps sequentially, and separate local client errors from remote target mismatches.

## Pre-submit & post-run check

- Review the brief against this checklist and run `gongyu ledger assign` before launching the worker.
- After launching a long-running worker on a harness with a cancellable timer, you may optionally arm a 5–8 minute check-in watchdog so silent stalls or prompts are caught with `hc read` and surfaced to the human; keep coverage active across `progress:` heartbeats and unrelated worker messages (re-arming if needed), and cancel only when the matching attempt reports done or blocked.
- On completion, read back the result file, run `git status --porcelain` in the worker's checkout to verify clean read-only state or exact writer scope compliance (`--scope-clean true|false`), record the outcome with `gongyu ledger assess`, and post a brief stage update to the human before starting the next wave.
