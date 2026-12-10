# Multi-Agent Orchestration Methodology

Gongyu separates portable engineering method from local control-plane mechanics across two layers:

| Layer | Scope | What it provides |
| --- | --- | --- |
| **Layer 1 — Multi-Agent Orchestration Methodology** | Harness-agnostic engineering discipline | Self-aware Tech Lead coordination, capability-first and cross-family routing, isolated parallel execution, deterministic `Agent x Role` qualification, `Shadow Trials`, and tiered memory. |
| **Layer 2 — Gongyu Control Plane** | Zero-dependency local CLI & runtime plumbing | Role compilation (`--agent tech-lead` / `codex -p tech-lead`) with zero global instruction edits, observable Herdr GUI (`herdr-app` + `hc`) worker terminals, and SQLite-backed routing state (`gongyu ledger`). |

---

## 1. Self-Aware Tech Lead & Zero Global Intrusion

Granting one coding session unchecked authority to write code, grade its own diff, and mutate external systems removes the independence that catches defects. Conversely, manually approving every file read or test run wastes human attention without improving design quality.

Gongyu separates the **Tech Lead** from **Workers**:

- **Four Tech Lead core traits**:
  1. **Context Hygiene / Anti-Execution Bias**: keep the Tech Lead context clean for architecture, task specification, routing, and synthesis. Delegate bulk edits, wide repository scans, and specialized tool execution to workers.
  2. **Falsification-First Verification**: treat every worker summary as an unverified hypothesis. Check claims against primary source files, `git status --porcelain`, diffs, and actual test or command output.
  3. **Specification Precision**: state exact file scope, allowed writes, invariants, `trust_level`, verification commands, and literal callback commands before dispatch.
  4. **Convergence Control & Anti-Self-Licensing**: bound rework loops (audit the defect class at the second instance; pause and revisit design after three consecutive defect-finding rechecks) and never self-license exceptions to cross-family gates, owner exclusions, or human red lines.
- **Zero global intrusion**: `gongyu apply` compiles upstream policy (`~/.agents/sources/tech-lead.md`) plus static local bindings (`~/.agents/local/tech-lead.md`) into read-only role files (`~/.claude/agents/tech-lead.md`, `~/.gemini/config/agents/tech-lead.md`, `<effective Codex home>/tech-lead.config.toml`, and `<effective Copilot home>/agents/tech-lead.agent.md`). Personal `AGENTS.md` and `CLAUDE.md` files stay untouched. Workers launch in their ordinary default role and obey their task brief without inheriting orchestration or approval authority.

---

## 2. Capability-First & Evidence-Based Routing

Effective routing matches **both** harness capabilities and model independence:

- **Capability-first & data-class gate**: before declining a task or returning manual steps to the human, inspect `Harnesses & Capabilities` and classify input trust (`trusted` vs. `untrusted-external`). Route the task to a harness with the required tool (live browser host, web search, MCP server, or batch search), or split capability acquisition (one worker captures primary evidence) from reasoning and review.
- **Cross-family floor**: whenever a change affects **command execution, effective permissions, data handling, or a shared rule** (or when impact is uncertain), require at least one checker from a **different model family than the last substantive editor**. Two CLIs running the same model family share correlated blind spots and do not satisfy cross-family review.

### Dynamic 4-Tuple `(harness, route, model, effort) x Role` Mapping

Real-world reliability depends on the full execution tuple, not a model name alone:

- **`harness`**: CLI tool adapters, prompt framing, batch/browser tools, and permission mechanics (`claude`, `agy`, `codex`, `copilot`).
- **`route`**: direct vendor endpoint vs. enterprise proxy or router (`default` or named route).
- **`model`**: exact pinned model identifier.
- **`effort`**: reasoning effort level (`low`, `medium`, `high`, `xhigh`, or unset).
- **`role`**: task class being evaluated (for example `implementer`, `reviewer`, `browser-verifier`, or `auditor`).

Gongyu tracks qualification per `(harness, route, model, effort, role)` rather than assuming one model ranks best at every role or across endpoints.

---

## 3. Deterministic `Agent x Role` Lifecycle

Every `(harness, route, model, effort, role)` tuple progresses through four core states in `~/.agents/local/ledger.db`, with an optional `Primary` marker (`is_primary`, at most one per `role`) and two non-destructive transient flags (`reverify` and `cooldown`):

```mermaid
stateDiagram-v2
    [*] --> Untested
    Untested --> Trial : first scored assess / decide retest
    Trial --> Qualified : 3 consecutive pass (3 distinct task_ids)
    Trial --> Retired : 2 material_failure in last 3 distinct task_ids
    Qualified --> Trial : 2 material_failure in last 3 distinct task_ids (clears Primary)
    Qualified --> Qualified : decide promote-primary / clear-primary
    Untested --> Retired : guardrail-breach / decide retire
    Trial --> Retired : guardrail-breach / decide retire
    Qualified --> Retired : guardrail-breach / decide retire
    Retired --> Trial : decide retest (owner required if owner_excluded)
```

- **Streak & retry rules**: `inconclusive` outcomes neither advance nor break a streak. Multiple attempts on the same `task_id` collapse to the latest non-superseded assessment so retrying one broken task cannot fabricate a 3-task promotion streak.
- **`reverify` flag (drift detection)**: computed automatically on a `qualified` row when `last_verified_at` exceeds 21 days or when an observed `harness_version` differs from the last verified pass. One clean `pass` clears `reverify`; a `material_failure` demotes the row to `trial`.
- **`cooldown` flag (infra vs. competence separation)**: rate limits, endpoint outages, and quota exhaustion are recorded via `gongyu ledger decide --action cooldown --expires-at <ISO8601> --reason "<why>"` without demoting earned `qualified` or `trial` status.
- **Owner authority floor**: `gongyu ledger decide --action retire --actor owner` sets `owner_excluded=1`. The Tech Lead cannot re-open an owner-excluded row (`retest` rejects `--actor tech-lead`).

---

## 4. Parallel & Redundant Execution Rules

Parallelism increases speed or assurance only when tasks are decoupled or intentionally adversarial:

| Pattern | Goal | Execution rule |
| --- | --- | --- |
| **Collaborative parallel writers** | Throughput across independent modules | Lock shared contracts (`contract.md`) first; isolate each writer in its own `git worktree` with disjoint file ownership. |
| **Perspective-split co-review (`co-review`)** | Deep defect detection on high-risk diffs | Pair a cross-family factual/permission reviewer with an architectural/consistency reviewer on the same target revision; take the verified union of findings. |
| **Competitive `Shadow Trials` (`shadow-trial`)** | Low-risk qualification of candidate tuples | Pair an `untested` or `trial` worker against a primary worker on a bounded, verifiable task; ship only one winning tree. |
| **Parallel capability probes** | Fast evidence collection | Run read-only reproducers, log inspections, or browser checks concurrently into separate run files. |

### Four Parallel Anti-Patterns to Avoid

1. **Frankenstein code merges**: never splice functions or hunks from two competing parallel implementations into a hybrid diff. Unverified cross-agent interactions introduce subtle regressions. Merge review findings and regression tests as a union, but adopt **one winning isolated worktree whole** for implementation code.
2. **Uncoordinated coupled writers**: never fan out parallel writers across shared schemas, CLI flags, or module boundaries without freezing a written interface contract (`contract.md`) or stub commit first.
3. **Shared-host resource contention**: separate `git worktree` directories still share the OS kernel, localhost ports, Docker daemon/container names, local test databases, and user caches. Assign distinct ports/prefixes or serialize host-bound test runs.
4. **Same-family redundancy**: running two workers from the same model family as co-reviewers duplicates correlated blind spots without meeting the cross-family floor.

---

## 5. `Shadow Trials` (Why "Trials", Never "Tasks")

Gongyu standardizes on **`Shadow Trials`** — never "Shadow Tasks" — because the activity is a controlled, hypothesis-driven **qualification trial** of a candidate `(harness, route, model, effort, role)` tuple against pre-declared evaluation criteria, not throwaway background work.

1. Pick a verifiable medium-scope task (clear tests, factual check, review precision, or scope discipline) and write evaluation criteria before inspecting outputs.
2. Register the primary worker (`--mode primary`) and shadow candidate (`--mode shadow-trial`) via `gongyu ledger assign`.
3. Give a writing shadow its own isolated `git worktree` and distinct result file (`TASK-WORKER-r1.md`). Only the primary worker's output counts toward shipping; the shadow writes its result file only and never commits, pushes, or mutates live systems (for live ops, the shadow writes an execution plan only).
4. Score both attempts with `gongyu ledger assess` (`--true-catches`, `--false-positives`, `--rework`, `--scope-clean`). Adopt verified findings or test cases cleanly without Frankenstein code merges.

---

## 6. Three-Tier History (`Cold -> Warm -> Hot`)

Flat append-only Markdown logs either grow too large to load into Tech Lead context or go unread during routing. Gongyu separates local operational memory under `~/.agents/local/` into three tiers:

```mermaid
flowchart LR
    Cold["Cold: local/runs/<br/>Briefs, result files & raw evidence"] -->|"gongyu ledger assign / assess"| Warm["Warm: local/ledger.db<br/>SQLite WAL assignments, assessments & decisions"]
    Warm -->|"deterministic render (<= 6 KB)"| Hot["Hot: local/matrix.md<br/>Compact active routing table"]
    Hot -->|"fast read per dispatch"| TL["Tech Lead Routing"]
```

- **Cold (`~/.agents/local/runs/YYYY/MM/YYYY-MM-DD-<topic>/`)**: full dispatch briefs, per-round worker reports, and raw verification outputs. Kept outside repositories and read on demand when auditing specific runs (`~/.agents/local/dispatch-log.md` is preserved untouched for optional narrative notes).
- **Warm (`~/.agents/local/ledger.db`)**: transactional SQLite database storing structured attempt records, scored outcomes, automatic lifecycle transitions, cooldowns, and temporary approval grants (`gongyu ledger open` recovers active state after session resume or compaction).
- **Hot (`~/.agents/local/matrix.md`)**: compact Markdown snapshot capped at **6 KB**, regenerated automatically on `assess`, `decide`, and `matrix` so the Tech Lead always routes from fresh local evidence with minimal token overhead.
