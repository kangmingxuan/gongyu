---
name: dispatch-brief
description: Checklist for writing a brief that the Tech Lead hands to another agent (Codex, agy, Copilot worker, or Claude) — live ops, implementation, code review, design consultation, or doc fact-check. Use before every dispatch, after you pick the agent from ~/.agents/local/tech-lead.md (and the policy in ~/.agents/sources/tech-lead.md).
---

# Dispatch Brief

Before writing a brief, pick the agent and model from `~/.agents/local/tech-lead.md` following the `Dispatch Gate`, `Before Each Dispatch`, `Audit and Implementation`, and `Shadow Trials` policy in `~/.agents/sources/tech-lead.md`. Log dated observations in `~/.agents/local/dispatch-log.md`.

Record machine-local lessons in `~/.agents/local/tech-lead.md` (then re-run your scoped `~/.agents/scripts/sync.py --only global,<approved-harnesses>` command, appending custom harness home flags when configured) and propose portable checklist lessons upstream in `gongyu` (`core/skills/dispatch-brief/SKILL.md`). When `3 consistent samples` or one clear stop of a wrong change confirm a repeatable portable practice, promote durable policy to `Agent Collaboration` in upstream `core/sources/tech-lead.md`, while keeping mandatory brief clauses in this checklist so pre-submit readback stays self-contained. Never edit generated files directly, and never name private hosts, private projects, or private networks in upstream files.

## Every brief

1. Include worker orchestration guardrails directly in the brief (especially on direct-CLI launches): forbid spawning subagents unless assigned, interpolate the Tech Lead's literal `$HC_TERMINAL_ID` into the callback command (`hc send <id> "<message>"`), and assign a distinct per-worker, per-round result file path under `~/.agents/local/runs/<YYYY-MM-DD>-<topic>/` (outside the checkout) for parallel, shadow, live-ops, and review runs.
2. For parallel briefs, require disjoint file ownership (separate `git worktree` checkouts for parallel writers; forbid `git add`/`git commit` when a single writer shares a directory with read-only reviewers). For read-only review briefs and shadow briefs, restrict output to the worker's own result file with no repo/config edits, commits, pushes, or live changes.
3. Run every locally runnable, read-only, safe command in the brief from the Tech Lead's shell before dispatching (skip remote-host-only commands, target-only worktrees, or tools absent from the active harness) to catch quoting errors and wrong assumptions (such as checking HTTP status codes on a gRPC API).
4. State explicitly what the user approved and what the Tech Lead decided within that approval, so workers do not misattribute Tech Lead decisions to the user.
5. Restate every applicable exemption in each brief and state premises precisely (for example, persistent config file vs. runtime state file).
6. Before stating an expected command result, read its `--help` for dry-run defaults and post-apply behavior. Quote heredocs that contain backticks.
7. Mark optional checks explicitly as optional so a missing tool does not halt the run.
8. When a workflow has a clean-worktree gate, keep drafts and result files outside the checkout until gate-bearing commands finish.
9. Name any privileged or root-only files the agent must read and the sanctioned read path.
10. When a verification step parses a third-party binary's output (live or implementation briefs), capture a real-host sample as a fixture before the run.

## Live ops and scripts

11. List every path a command may create in the allowed changes, including temporary files and tool by-products.
12. Make every verification check fail visibly and actually reach the target:
    - When running Git or SSH inside a sandbox, disable SSH multiplexing: set `GIT_SSH_COMMAND='ssh -o ControlMaster=no -o ControlPath=none'` for Git, and pass `-o ControlMaster=no -o ControlPath=none` directly on standalone `ssh` invocations.
    - Run commands that open unmultiplexed SSH connections sequentially to avoid `MaxStartups` rejections.
    - Never rely solely on `sh -e`, `set -e`, or `|| exit` inside a pipeline or a function called in a condition (in Bash, `errexit` is ignored inside a function called in `if check; then` or a non-final `&&`/`||` operand even with `pipefail`, and POSIX `sh` ignores left-side pipeline errors); check every required stage's exit status explicitly (`cmd || return 1` / `cmd || exit 1` and propagate failure from the caller) before printing a combined success marker (and never `a && b; echo ok`).
    - Separate local client errors from remote server mismatches in rollback triggers.
13. In script briefs, enforce every stop condition inside the script itself, not only in prose. State the expected output for expected nonzero exit codes (for example, GNU `ls` exiting 2 on an empty glob in POSIX `sh` or Bash when both `nullglob` and `failglob` are off — Bash `failglob` exits 1 before `ls` runs and `nullglob` drops the glob) and for nodes lacking an optional component.
14. In measurement briefs, specify data persistence per run and sampler timing.

## Implementation and doc authoring

15. Require the agent to recheck every review finding against the actual code before editing; forbid applying any finding that does not hold and require reporting why.
16. Require the agent to run the repository's linters, tests, and affected platform/render checks locally where supported, and name the affected CI paths that must pass.
17. State whether isolated worktree writers should commit on their task branch or leave scoped unstaged diffs.
18. When ordering a class-level fix, state its compatibility consequences in the same brief.
19. When a doc restructure groups content by platform, mark each statement in the outline as shared or platform-specific before moving it (a "move only" rule alone does not prevent scope drift).

## Review and fact-check

20. Define severity by consequence (per `Audit and Implementation` in `~/.agents/sources/tech-lead.md`), state scope limits and accepted residuals in the initial review brief, and for perspective-split multi-reviewer audits state each reviewer's perspective boundary explicitly (assigning factual verification and command/permission consequences to the cross-family reviewer).
21. Export session evidence without truncating tool results so a checker does not flag supported claims as unsupported.
22. For doc fact-checks (including speaker notes in decks), state which implementation details the doc intentionally leaves to code; when an edit replaces content with a link, require confirming the link target retains every removed rule, condition, and command; for rechecks, state the review boundary and verify both that earlier findings are resolved and that fixes introduce no false or misleading claims.

## Readback

- Review the brief once against this checklist before submitting it.
- After the agent finishes, log any new brief defect in `~/.agents/local/dispatch-log.md`. Record machine-specific lessons in `~/.agents/local/tech-lead.md` (then re-run your scoped `sync.py` command) and propose portable defect classes upstream in `gongyu` (`core/skills/dispatch-brief/SKILL.md`) rather than editing installed upstream skill files in place.
