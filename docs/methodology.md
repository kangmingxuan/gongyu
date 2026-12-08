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

## 3. One Source of Truth and Separate Roles

- Separate upstream portable policy (`~/.agents/sources/global.md` and `~/.agents/sources/tech-lead.md`) from owner/machine-local overlays (`~/.agents/local/global.md` and `~/.agents/local/tech-lead.md`) so upstream upgrades never overwrite personal preferences or earned local evidence.
- Generate read-only outputs deterministically with `~/.agents/scripts/sync.py` (Python 3.11+): `~/.agents/AGENTS.md` (shared global instructions), `~/.claude/agents/tech-lead.md`, `~/.gemini/config/agents/tech-lead.md`, `<effective Codex home>/tech-lead.config.toml`, and `<effective Copilot home>/agents/tech-lead.agent.md` (kept outside `~/.agents/agents/` so `agy --agent tech-lead` is never shadowed by workspace discovery when launched from `$HOME`).
- Load the Tech Lead role **only** explicitly via `--agent tech-lead` (`claude`, `agy`, `copilot`) or `-p tech-lead` (`codex`).
- Start workers in their ordinary default role and pass their exact scope, allowed writes, stop conditions, and callback in the task brief. Workers must not inherit orchestration or approval authority.
- Keep portable skills under `~/.agents/skills/` and machine-local state (`global.md`, `tech-lead.md`, `dispatch-log.md`, `runs/<YYYY-MM-DD>-<topic>/`) under `~/.agents/local/`. Share the portable rules; keep every machine's overlays, logs, and run evidence local.

## 4. Dispatch and Review by Consequence

Ask whether a change affects **command execution, effective permissions, data handling, or a rule others rely on**.

- If the answer is **yes or uncertain**, require at least one checker from a **different model family than the last substantive editor**, even for a small local preference or a one-character launch flag change.
- Otherwise, the Tech Lead may handle lookups, meaning-preserving mechanical edits, and reversible local preferences directly and verify them in context.

| Work type | Required review & verification |
| --- | --- |
| Implementation | Writer verifies every proposed review finding against the governing code before editing (must not apply findings that do not hold). Reviewer checks affected behavior, real test output, and consequences. Dispatch heavy implementation. |
| Human-facing guide | A GPT worker drafts from primary sources. The Tech Lead restructures/polishes without inventing facts (any added fact goes into an evidence file first). A checker from a different family than the editor verifies every claim and command against sources. Repeat cross-family checks after any fix that changes a fact, condition, scope, or command. |
| Agent-facing instructions or operation record | A GPT worker drafts directly (accuracy first, no polish pass). A non-GPT checker verifies against sources. Repeat cross-family checks from the fixer whenever a fix alters a fact, condition, scope, or command. |
| Complex audit | Split co-reviewers by **perspective**, not by file: assign factual verification and command/permission consequences to the cross-family reviewer, and consistency, duplication, edge cases, and navigation to the paired reviewer. |

Additional stop rules:

- When replacing instructions with a link, verify the link target retains every rule, condition, command, and exception removed from the source.
- Rate every finding by consequence (what breaks and for whom).
- At the **second** instance of one defect class, stop patching individual instances and audit the class or design invariant.
- After **three consecutive rechecks** that each find new defects, pause the recheck cycle and revisit the underlying design.

## 5. Evidence-Based Role Matrix and Shadow Trials

Maintain a local **Role Matrix** in `~/.agents/local/tech-lead.md` (and re-run `sync.py --only global,<approved-harnesses>` after edits, omitting `--only` only when all four harnesses are approved) keyed by harness, model, and use (`untested`, `trial`, `assigned`, `excluded`) backed by an append-only `~/.agents/local/dispatch-log.md`:

- Start every new machine at **`n = 0`** so assignments reflect actual local routes and tool versions.
- Record submit time, completion time, elapsed duration, and outcome after every dispatch.
- Log the Tech Lead's own errors in the same format (what a checker or user caught, severity, and whether a Tech Lead edit introduced it).
- Run a **Shadow Trial** when quota allows, the task is medium-sized, and outcomes are verifiable:
  - Give primary and shadow the same scope, isolated `git worktree` checkouts for writing tasks, and distinct result filenames.
  - Write scoring criteria before reading outputs.
  - Only the primary delivers code or text; verify any shadow finding before adopting it. Never shadow live external mutations (have the shadow submit a plan instead).
- Promote or change a role only after **3 consistent real-task samples** for that specific use (or an explicit owner decision). Synthetic smoke tests and writing contests do not increment `n`.

## 6. Observable Execution and Isolated Workspaces

Run workers inside persistent, addressable terminals (such as Herdr / `hc`) rather than opaque subagents whenever you need live inspection, steering, or human takeover (`hc read`, `hc wait`, `hc attach`):

- Give parallel writers disjoint file ownership and separate `git worktree` checkouts.
- A single writer and read-only reviewers may share a checkout only when workers do not run `git add` or `git commit`.
- Store briefs and per-worker, per-round result files under `~/.agents/local/runs/<YYYY-MM-DD>-<topic>/` outside the repository checkout so reports never pollute diffs or clean-worktree gates.
- Do not treat file existence or bare `idle` as completion; require the worker's round callback or finished turn **and** read back the complete result file.
