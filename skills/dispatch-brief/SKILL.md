---
name: dispatch-brief
description: Checklist for writing a handoff brief from the Tech Lead to another agent (Claude, agy, Codex, or Copilot) — implementation, review, consultation, doc fact-check, or live ops. Use before every dispatch.
---

# Dispatch Brief

Pick the worker from `~/.agents/local/tech-lead.md` following `~/.agents/sources/tech-lead.md` (`Dispatch Gate`, `Collaboration & Review`, `Role Matrix & Shadow Trials`). Record notable lessons in `~/.agents/local/dispatch-log.md`; put machine-local notes in `~/.agents/local/tech-lead.md` (then run `gongyu apply`) and portable checklist lessons upstream in `gongyu`. Never edit generated files directly or name private hosts, projects, or networks in upstream files.

## Every brief

1. **Orchestration guardrails**: forbid spawning subagents unless assigned; under Herdr GUI, interpolate the Tech Lead's literal `$HC_TERMINAL_ID` into the callback command (`hc send <id> "<message>"`) and state that writing a file alone does not count as reporting; assign a distinct per-worker, per-round result path under `~/.agents/local/runs/<YYYY-MM-DD>-<topic>/` (outside the checkout).
2. **Scope & isolation**: for parallel writers, require disjoint file ownership in separate `git worktree` checkouts (if a single writer shares a directory with read-only reviewers, forbid `git add`/`git commit`). For read-only reviews and shadow trials, restrict writes to the worker's own result file with no repo/config edits, side-effecting dry runs, commits, pushes, or live changes.
3. **Decision attribution**: state explicitly what the user approved and what the Tech Lead decided within that scope, and require result files to preserve that attribution.
4. **Verified commands & premises**: run every locally runnable, read-only, safe command in the brief from the Tech Lead's shell first to catch quoting/assumption errors; check `--help` before asserting dry-run or post-apply behavior; mark optional checks explicitly as optional; restate every applicable exemption and privileged read path precisely.
5. **Clean-worktree & parser fixtures**: when a workflow has a clean-worktree gate, keep drafts and result files outside the checkout; when verification parses a third-party CLI's output, capture a real-host sample as a fixture first.

## Implementation, reviews & docs

6. **Verify findings before editing**: require implementers to recheck every review finding against actual code; forbid applying any finding that does not hold and require reporting why.
7. **Local checks & CI**: require running the repo's linters, tests, and affected platform/render checks locally where supported, and name the affected CI paths.
8. **Review & doc fact-check**: tell reviewers to inspect primary sources and governing code, rate severity by consequence (what breaks and for whom), and verify doc/link edits retain every rule, condition, and command.
9. **Short report**: keep result files concise and structured — verdict, findings/changes, verification results, and unverified gaps.

## Live ops & scripts

10. **Allowed paths & visible failures**: list every path a command may create (including temp files); make every verification stage check exit status explicitly (never rely solely on `set -e` inside pipelines/conditions or `a && b; echo ok`); enforce stop conditions inside the script itself and state expected output for expected nonzero exit codes.
11. **Sandboxed SSH & rollback**: disable SSH multiplexing inside sandboxes (`ControlMaster=no`, `ControlPath=none`) and run unmultiplexed SSH connections sequentially; separate local client errors from remote target mismatches in rollback triggers.

## Pre-submit check

- Read the brief once against this checklist before sending.
- After completion, log notable brief defects or lessons in `~/.agents/local/dispatch-log.md`.
