# Multi-Agent Orchestration Methodology

This document explains the harness-agnostic engineering principles behind Gongyu. Apply these principles with any combination of AI coding CLIs and model families.

## 1. Software Engineering Discipline vs. Permission Friction

**Divide work for throughput. Use independent review and human control of external actions for safety.**

Approving every file read or unit test consumes developer attention without guaranteeing correctness. Conversely, granting a single agent broad authority to edit code, review its own diff, and push or mutate external systems removes the independence that catches defects.

- Give each writer a bounded task and an isolated workspace.
- Give an independent reviewer from another model family a concrete claim to challenge and primary sources to verify against.
- Run the actual build, test, or readback against the code that will ship.
- Keep execution visible, and give the human the diff, real test evidence, and exact external action before approval.

## 2. Why Multiple Harnesses and Model Families

Choose the **harness** for its tools and the **model** for the task:

- A reviewer inspecting a live browser needs a harness with a working browser host.
- A worker diagnosing a failing build needs direct access to the repository and local toolchain.
- An auditor scanning a large codebase benefits from batch search and targeted file reads.

Choose a **second model family** when the first worker's assumptions matter. A GPT implementer and a Claude or Gemini reviewer approach the same problem with different blind spots. Two models from the same family running in different CLIs do not provide cross-family independence. Even a different family can miss a bug unless given concrete checks.

## 3. Separate Tech Lead and Worker Roles (Zero Global Intrusion)

- Separate upstream portable orchestration policy (`~/.agents/sources/tech-lead.md`) from machine-local bindings (`~/.agents/local/tech-lead.md`) so upstream upgrades never overwrite earned local evidence.
- Generate read-only per-harness Tech Lead configs deterministically with `~/.agents/scripts/sync.py` (Python 3.11+): `~/.claude/agents/tech-lead.md`, `~/.gemini/config/agents/tech-lead.md`, `<effective Codex home>/tech-lead.config.toml`, and `<effective Copilot home>/agents/tech-lead.agent.md` (kept outside `~/.agents/agents/` so `agy --agent tech-lead` is never shadowed by workspace discovery when launched from `$HOME`).
- Load the Tech Lead role via `--agent tech-lead` (`claude`, `agy`, `copilot`) or `-p tech-lead` (`codex`). User-owned global instruction files (`AGENTS.md` / `CLAUDE.md`) remain completely untouched; note that Claude Code can still auto-discover registered agents in `~/.claude/agents/` by description.
- Start workers in their ordinary default role and pass their exact scope, allowed writes, stop conditions, and callback in the task brief. Workers must not inherit orchestration or approval authority.
- Keep machine-local state (`tech-lead.md`, `dispatch-log.md`, `runs/<YYYY-MM-DD>-<topic>/`) under `~/.agents/local/`.

## 4. Dispatch and Review by Consequence

Ask whether a change affects **command execution, effective permissions, data handling, or a rule others rely on**.

- If the answer is **yes or uncertain**, require at least one checker from a **different model family than the last substantive editor**, even for a small local preference or a one-character launch flag change.
- Otherwise, the Tech Lead may handle lookups, meaning-preserving mechanical edits, and reversible local preferences directly and verify them in context.

| Work type | Required review & verification |
| --- | --- |
| Implementation | Writer verifies every proposed review finding against the governing code before editing (must not apply findings that do not hold). Reviewer checks affected behavior, real test output, and consequences. Dispatch heavy implementation. |
| Documentation & factual claims | A checker from a different model family than the last substantive editor verifies newly written factual claims, conditions, scopes, commands, or link replacements against primary sources. Repeat cross-family checks after any fix that changes a fact, condition, scope, or command. |
| Complex audit | Split co-reviewers by **perspective**, not by file: assign factual verification and command/permission consequences to the cross-family reviewer, and consistency, duplication, edge cases, and navigation to the paired reviewer. |

Additional stop rules:

- When replacing instructions with a link, verify the link target retains every rule, condition, command, and exception removed from the source.
- Rate every finding by consequence (what breaks and for whom).
- At the **second** instance of one defect class, stop patching individual instances and audit the class or design invariant.
- After **three consecutive rechecks** that each find new defects, pause the recheck cycle and revisit the underlying design.

## 5. Evidence-Based Role Matrix and Shadow Trials

Do not copy model rankings from another machine or another month. Endpoints, model catalogs, tool adapters, and prompt behavior drift.

1. Start every machine's `~/.agents/local/tech-lead.md` from `core/templates/local-tech-lead.md.template` with `n = 0` on every row.
2. Log notable observations, trials, Tech Lead self-audits, and promotion evidence in `~/.agents/local/dispatch-log.md`.
3. Use **Shadow Trials** to evaluate `trial` or `untested` rows on medium, verifiable tasks:
   - Run the shadow in its own isolated `git worktree` (for writing tasks) with a distinct result file.
   - Only the primary worker's output counts; the shadow never commits, pushes, or makes live changes.
   - Score both outputs against criteria written before reading them.
4. Promote or change a role only after **3 consistent real-task samples** (or an explicit user decision). Keep `excluded` rows excluded until new evidence arrives.
