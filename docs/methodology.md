# Multi-Agent Orchestration Methodology

Gongyu separates portable engineering method from local control-plane mechanics across two layers:

| Layer | Scope | What it provides |
| --- | --- | --- |
| **Layer 1 — Multi-Agent Orchestration Methodology** | Harness-agnostic engineering discipline | Self-aware Tech Lead coordination, capability-first and cross-family routing, isolated parallel execution, deterministic `Agent x Role` qualification, `Shadow Trials`, and tiered memory. |
| **Layer 2 — Gongyu Control Plane** | Pure-Python local CLI & runtime plumbing | Role compilation (`--agent tech-lead` / `codex -p tech-lead`) with zero global instruction edits, observable Herdr GUI (`herdr-app` + `hc`) worker terminals, and SQLite-backed routing state (`gongyu ledger`). |

---

## 1. Self-Aware Tech Lead & Zero Global Intrusion

Granting one coding session unchecked authority to write code, grade its own diff, and mutate external systems removes the independence that catches defects. Conversely, manually approving every file read or test run wastes human attention without improving design quality.

Gongyu separates the **Tech Lead** from **Workers**:

- **Four Tech Lead core traits**:
  1. **Context Hygiene / Anti-Execution Bias**: keep the Tech Lead context clean for architecture, task specification, routing, and synthesis. Delegate bulk edits, wide repository scans, and specialized tool execution to workers.
  2. **Falsification-First Verification**: treat every worker summary, and the Tech Lead's own draft conclusions, as unverified hypotheses. Check claims against primary source files, `git status --porcelain`, diffs, and actual test or command output. Before reporting a conclusion that guides an owner decision, such as adopting or rejecting a change or accepting a root cause, tie each claim to a direct observation. Check any claim that lacks one or label it as inferred. For universal or negative claims, search the full claimed scope for counterexamples, or narrow the claim to the scope you searched. If the conclusion supports a shared-rule change or an adopt-or-reject decision, have a checker from a different model family than the Tech Lead recheck it before reporting, unless a cross-family worker has already verified the same claims against primary sources. If no such checker is available, report the conclusion as pending cross-family review. Routine progress updates are exempt.
  3. **Specification Precision**: state exact file scope, allowed writes, invariants, `trust_level`, verification commands, and literal callback commands before dispatch.
  4. **Convergence Control & Anti-Self-Licensing**: bound rework loops (audit the defect class at the second instance; pause and revisit design after three consecutive defect-finding rechecks) and never self-license exceptions to cross-family gates, owner exclusions, or owner authorization for deliveries.
- **Progress cadence & stall watchdogs**: on multi-step or dispatched work, the Tech Lead reports concise 2–4 line updates at the applicable stage boundaries (plan before start, active owners before waiting, verified verdict between waves, and immediate notice on deviations or blocks) rather than chaining silent waves. For long-running workers, harnesses with cancellable timers can optionally arm a 5–8 minute check-in watchdog (kept active across `progress:` heartbeats and unrelated messages, cancelled only when the matching attempt finishes or blocks) and long briefs can authorize milestone heartbeats, while `gongyu ledger open` surfaces time elapsed since assignment (calculated when `ledger open` runs).
- **Zero global intrusion**: `gongyu apply` compiles upstream policy (`~/.agents/sources/tech-lead.md`) plus the generated precedence rules and machine-local prose (`~/.agents/local/tech-lead.md`) into read-only role files (`~/.claude/agents/tech-lead.md`, `~/.gemini/config/agents/tech-lead.md`, `<effective Codex home>/tech-lead.config.toml`, and `<effective Copilot home>/agents/tech-lead.agent.md`). Personal `AGENTS.md` and `CLAUDE.md` files stay untouched. Workers launch in their ordinary default role and obey their task brief without inheriting orchestration or approval authority.

---

## 2. Capability-First & Evidence-Based Routing

Effective routing matches **both** harness capabilities and model independence:

- **Capability-first & data-class gate**: before declining a task or returning manual steps to the human, query `gongyu config show` and classify input trust (`trusted` vs. `untrusted-external`). Filter `gongyu ledger matrix` with `--capability` for each required operation. Route the task to a harness with the verified capabilities, or split primary evidence capture from reasoning and review. Follow the [harness-probe skill](../skills/harness-probe/SKILL.md) before recording tags.
- **Cross-family floor**: whenever a change affects **command execution, effective permissions, data handling, or a shared rule** (or when impact is uncertain), require at least one checker from a **different model family than the last substantive editor**. Two CLIs running the same model family share correlated blind spots and do not satisfy cross-family review.

### Dynamic 4-Tuple `(harness, route, model, effort) x Role` Mapping

Real-world reliability depends on the full execution tuple, not a model name alone:

- **`harness`**: CLI tool adapters, prompt framing, batch/browser tools, and permission mechanics (`claude`, `agy`, `codex`, `copilot`, and worker-only `kimi`; read current harness settings and lead eligibility with `gongyu config show`).
- **`route`**: the channel the owner configures in the harness. Each harness has one route per machine. Check the current route with `gongyu config show`. Use only matching rows from `gongyu ledger matrix` for new attempts.
- **`model`**: exact pinned model identifier.
- **`effort`**: reasoning effort. Use `default` for the harness default. Read recorded efforts with `gongyu ledger matrix`. For Kimi, `--effort` records the expected `[thinking] effort` value for the Kimi config. Gongyu does not change the Kimi config. It does not change launch argv; confirm the displayed effort before scoring.
- **`role`**: task class and verification method. Read the current catalog with `gongyu ledger role list`.

Gongyu tracks qualification per `(harness, route, model, effort, role)` rather than assuming one model ranks best at every role or across endpoints.

---

## 3. Deterministic `Agent x Role` Lifecycle

Read current lifecycle state with `gongyu ledger matrix`. Each `(harness, route, model, effort, role)` tuple progresses through four core states in `~/.agents/local/ledger.db`, with an optional `Primary` marker (`is_primary`, at most one per `role`) and non-destructive transient flags (`open`, `reverify`, and `cooldown`). The table and Markdown flag is `open`, JSON rows use `active`, and human summaries and `ledger open` report `unassessed` attempts:

```mermaid
stateDiagram-v2
    [*] --> Untested
    Untested --> Trial : first non-inconclusive assess / decide retest
    Trial --> Qualified : 3 consecutive pass (3 distinct task_ids)
    Trial --> Retired : 2 material_failure in last 3 distinct task_ids
    Qualified --> Trial : 2 material_failure in last 3 distinct task_ids (clears Primary)
    Qualified --> Trial : 1 material_failure while reverify active (clears Primary)
    Qualified --> Qualified : decide promote-primary / clear-primary
    Untested --> Qualified : decide promote-primary (--actor owner, sets Primary)
    Trial --> Qualified : decide promote-primary (--actor owner, sets Primary)
    Retired --> Qualified : decide promote-primary (--actor owner, sets Primary, clears excluded)
    Untested --> Retired : guardrail-breach / decide retire
    Trial --> Retired : guardrail-breach / decide retire
    Qualified --> Retired : guardrail-breach / decide retire
    Retired --> Trial : decide retest (--actor owner required if owner_excluded)
```

- **Streak, retry & `--supersedes` rules**: `inconclusive` outcomes neither advance nor break a streak, and an `inconclusive` retry on an already-scored `task_id` preserves that task's prior score. Non-inconclusive retries on the same `task_id` update that task's entry in the active state's score window so retrying one broken task cannot fabricate a 3-task promotion streak. Passing `--supersedes <assessment-id>` on `gongyu ledger assess` replaces an earlier assessment for the same `task_id` and role binding during event replay (except `--guardrail-breach` assessments, which cannot be superseded), which is required when correcting an assessment that already triggered a state transition.
- **`reverify` flag (drift & staleness detection)**: computed automatically on a `qualified` row when a non-null `last_verified_at` timestamp exceeds 21 days (owner promotion of a non-qualified row sets the timestamp to the promotion time) or when a known harness version recorded by `assign` differs from `verified_version`. A `pass` assessment without `--scope-clean false` refreshes `last_verified_at` and `verified_version` and clears `reverify` (the Tech Lead must check `git status --porcelain` and pass `--scope-clean true|false` explicitly). While `reverify` is active, **a single `material_failure` immediately demotes `qualified -> trial`** and clears `is_primary`.
- **`cooldown` flag (infra vs. competence separation)**: record a binding cooldown for a rate limit, endpoint outage, or quota exhaustion with a binding selector (`--harness <harness> --model "<model>" --role <role>` plus matching `--route`/`--effort`, or `--attempt-id <id>`), `--actor tech-lead`, a future `--expires-at` or a positive `--expires-in`, and `--reason` without demoting earned `qualified` or `trial` status:
  `gongyu ledger decide --action cooldown --actor tech-lead --attempt-id "<attempt-id>" --expires-in 30m --reason "<why>"`.
  Use `--scope agent` for all roles on one agent or `--scope pool` for a shared route. Run `gongyu ledger open` to check the active decisions.
- **Actor authority & owner overrides**: `decide` requires `--actor` on every action. Pass `--actor tech-lead` for routine Tech Lead governance (`promote-primary` on an already-`qualified` row, `clear-primary`, `cooldown`, routine `retire`, or `retest` on `untested` or non-excluded `retired` rows; `retest` accepts only `untested` or `retired` rows). `--actor owner` is required for owner overrides:
  - `gongyu ledger decide --action retire --actor owner --harness <harness> --route "<route>" --model "<model>" --effort "<effort>" --role <role> --reason "<why>"` sets `owner_excluded=1`, blocking `--actor tech-lead` on `retest`.
  - `gongyu ledger decide --action retest --actor owner --harness <harness> --route "<route>" --model "<model>" --effort "<effort>" --role <role> --reason "<why>"` re-opens an `owner_excluded` row into `trial` and clears `owner_excluded`.
  - `gongyu ledger decide --action promote-primary --actor owner --harness <harness> --route "<route>" --model "<model>" --effort "<effort>" --role <role> --reason "<why>"` promotes an `untested`, `trial`, or `retired` row directly to `qualified` + `is_primary=1` (clearing `owner_excluded`, resetting the score window if not already `qualified`, and clearing any previous primary for that `role`).
  - `gongyu ledger decide --action approve-grant --actor owner --target "<exact-op>" --expires-in 30m --reason "<why>"` records an already confirmed, exact, finite-expiry human grant.
- **Early revocation**. Find the active grant or cooldown ID with `gongyu ledger open -v`. For example, run `gongyu ledger decide --action revoke --actor tech-lead --decision-id "<decision-id>" --reason "<why>"`. Either actor can revoke either kind of decision. Run `gongyu ledger open -v` again and confirm that the original ID is absent.

---

## 4. Parallel & Redundant Execution Rules

Parallelism increases speed or assurance only when tasks are decoupled or intentionally adversarial:

| Pattern | Goal | Execution rule |
| --- | --- | --- |
| **Collaborative parallel writers** | Throughput across independent modules | Lock shared contracts (`contract.md`) first; isolate each writer in its own `git worktree` with disjoint file ownership. |
| **Perspective-split co-review (`co-review`)** | Deep defect detection on high-risk diffs | Pair a cross-family factual/permission reviewer with an architectural/consistency reviewer on the same target revision; take the verified union of findings. |
| **Competitive parallel implementations** | Best full design on a hard bounded problem | Isolate each candidate writer in its own `git worktree`; evaluate independently and adopt **one winning worktree whole** (never splice). |
| **Qualification `Shadow Trials` (`shadow-trial`)** | Low-risk qualification of candidate tuples | Pair an `untested` or `trial` candidate against a primary worker on a verifiable task; the primary ships by default while both runs are scored in `ledger.db`. |
| **Parallel capability probes** | Fast evidence collection | Run read-only reproducers, log inspections, or browser checks concurrently into separate run files. |

### Four Parallel Anti-Patterns to Avoid

1. **Frankenstein code merges**: never splice functions or hunks from two competing parallel implementations into a hybrid diff. Unverified cross-agent interactions introduce subtle regressions. Merge review findings and regression tests as a union, but adopt **one winning isolated worktree whole** for implementation code.
2. **Uncoordinated coupled writers**: never fan out parallel writers across shared schemas, CLI flags, or module boundaries without freezing a written interface contract (`contract.md`) or stub commit first.
3. **Shared-host resource contention**: separate `git worktree` directories still share the OS kernel, localhost ports, Docker daemon/container names, local test databases, and user caches. Assign distinct ports/prefixes or serialize host-bound test runs.
4. **Same-family redundancy**: running two workers from the same model family as co-reviewers duplicates correlated blind spots without meeting the cross-family floor.

---

## 5. `Shadow Trials` (Controlled Qualification Trials)

Gongyu standardizes on **`Shadow Trials`** because each run is a controlled, hypothesis-driven **qualification trial** of a candidate `(harness, route, model, effort, role)` tuple against pre-declared evaluation criteria, rather than unverified background busywork:

1. Pick a verifiable medium-scope task (clear tests, factual check, review precision, or scope discipline) and write evaluation criteria before inspecting outputs. Skip extra shadows by default when co-reviewers are already active. Reuse the primary task and evaluation criteria for the shadow, updating routing, mode, isolated paths, and the stricter shadow write or plan-only boundaries in step 3.
2. Register the primary worker (`--mode primary`) and shadow candidate (`--mode shadow-trial`) via `gongyu ledger assign` with explicit `--effort` and `--trust-level`.
3. Match write boundaries to the role under trial:
   - **Writing `Shadow Trial`** (candidate implementer or doc writer): runs in its **own isolated `git worktree`** (branch `<type>/<short-topic>` unless repository conventions differ; worktree at `WORKTREE_ROOT/REPO/<branch-slug>` after replacing `/` with `-`, sanitizing for the host OS, and checking collisions) with a distinct result file (`result-<worker>-r<round>.md`), edits only in-scope files inside **that isolated worktree** plus its result file to build and test its candidate change, and **never commits, pushes, merges, edits shared/global configs, or mutates live systems**.
   - **Read-only or live-ops `Shadow Trial`** (candidate reviewer, auditor, or live-ops planner): writes **only its own result file** with zero repository/config edits or live mutations (for live ops, the shadow writes an execution plan only).
4. Compare live-ops shadow plans against verified primary actions. Score both attempts with `gongyu ledger assess`. Pass `--scope-clean true|false` and record findings and rework with `--true-catches`, `--false-positives`, and `--rework`. The primary worker ships by default; selectively adopt verified review findings or standalone test cases from the shadow, or adopt the shadow's verified isolated worktree **whole** only if replacing a failed primary—never splice code hunks.

---

## 6. Three-Tier History (`Cold -> Warm -> Hot`)

Flat append-only Markdown logs either grow too large to load into Tech Lead context or go unread during routing. Gongyu separates local operational memory under `~/.agents/local/` into three tiers:

```mermaid
flowchart LR
    Cold["Cold: local/runs/<br/>Briefs, result files & raw evidence"] -->|"gongyu ledger assign / assess"| Warm["Warm: local/ledger.db<br/>SQLite WAL assignments, assessments & decisions"]
    Warm -->|"deterministic render (<= 6,000 UTF-8 bytes)"| Hot["Hot: local/matrix.md<br/>Compact active routing table"]
    Hot -->|"fast read per dispatch"| TL["Tech Lead Routing"]
```

- **Cold (`~/.agents/local/runs/YYYY/MM/YYYY-MM-DD-<topic>/`)**: full dispatch briefs (`brief-<worker>-r<round>.md`, or `brief.md` when shared), per-round worker reports (`result-<worker>-r<round>.md`), harness probe records (`probe-<worker>-r<round>.md`), and raw verification outputs. Kept outside repositories and read on demand when auditing specific runs (`gongyu doctor` reports any legacy dispatch log for owner review).
- **Warm (`~/.agents/local/ledger.db`)**: transactional SQLite database storing structured attempt records, scored outcomes, automatic lifecycle transitions, cooldowns, and temporary approval grants. Use `gongyu ledger open` to recover unassessed attempts, active grants, and cooldowns after session resume or compaction without rebuilding `matrix.md`. Use `gongyu ledger log` to inspect past events.
- **Hot (`~/.agents/local/matrix.md`)**: compact Routing Matrix snapshot capped at **6,000 UTF-8 bytes**, regenerated automatically on `assess`, `decide`, `remove-agent`, `matrix --refresh`, and `config route` when the snapshot exists. The snapshot includes all roles on current routes. Use `gongyu ledger matrix` to read current routing evidence without writing. Use `--all-routes` to include historical routes. The `--all-routes`, `--role`, and `--capability` flags affect only displayed output.
