# Permissions, Sandboxes, and Safety Boundaries

Gongyu separates **non-negotiable safety invariants** from **per-machine permission knobs**. Gongyu never edits your personal global instruction files (`AGENTS.md`, `CLAUDE.md`) or your global harness configuration files. Run `gongyu doctor --strict` to check the selected harnesses' shared permission baseline along with the managed roles, links, shadows, and Herdr configuration. Verify the full launch and active OS sandbox separately before every launch.

---

## 1. Platform-Tiered Containment

OS-level sandboxing differs across operating systems and coding CLIs, and is **not** enabled by default in every harness on macOS or Linux (for example, Claude Code's shell sandbox is off by default and can fall back to unsandboxed execution unless configured and verified):

| Platform, Containment & Trust Tier | Containment Posture | Operational Guidance |
| --- | --- | --- |
| **macOS & Linux — Native CLI sandbox verified active (`trusted` or `untrusted-external`)** | OS sandbox verified on + human prompt mode | Enable and verify each harness's native OS sandbox (macOS Seatbelt; Linux namespaces, Landlock, or bubblewrap), disable unsandboxed fallback where supported, verify human-prompt review mode, and add narrow callback opt-ins (`hc send`, `--add-dir`) instead of global bypass flags. |
| **Any OS — No active CLI sandbox, trusted repo (`trust_level: trusted`, including native Windows)** | Worktree + human prompts + Red Lines + `git status` readback | Running without an active CLI sandbox (common on native Windows where CLI sandboxes can break toolchains or local sockets) is acceptable **only** on `trusted` code when combined with isolated `git worktree` checkouts, human-prompt review mode, Two-Tier Red Lines, One-Way Authority inspection, and post-run Tech Lead `git status --porcelain` verification. |
| **Any OS — No verified native containment, untrusted inputs (`trust_level: untrusted-external`)** | Hardware/OS boundary required (VM, WSL2, or container) | Required on native Windows and on macOS/Linux whenever native CLI sandboxing is off, unsupported, or permits unsandboxed fallback. Isolate execution inside a disposable container, dedicated WSL2 distribution, or VM before touching untrusted repositories, third-party PR checkouts, external web inputs, or unvetted build scripts. |

---

## 2. Two-Tier Red Lines & Session Scope

Enforce two distinct mechanical tiers while keeping **worker-only orchestration denies** separate from **shared settings loaded by the Tech Lead**:

| Tier | Policy & Session Scope | Actions Covered |
| --- | --- | --- |
| **Tier 1 — Hard Deny (`deny` / `forbidden`)** | Blocked unconditionally without delegation. Keep `hc exec`, `hc send --force`, secret stores, and global config/instruction tampering blocked across **all** sessions; scope `hc run`, `hc kill`, and `hc rm` blocks to **worker launches** so the Tech Lead retains worker lifecycle control. | **Worker orchestration escapes** (`hc run`, `hc exec`, `hc kill`, `hc rm`, `hc send --force`, nested subagent/swarm spawns); **credential & secret stores** (`~/.ssh`, `~/.aws`, `~/.gnupg`, OS keychains, API token files); **silent persistence & hook tampering** (`~/.agents/AGENTS.md`, `~/.claude/CLAUDE.md`, harness `settings.json` / `config.toml` / hooks / `default.rules`). |
| **Tier 2 — Human-Gated Red Lines (`ask` / `prompt`)** | Shared across sessions in a verified **human-reviewed prompt mode** (never auto-approved by an automated classifier or `autopilot`); penetrates past the Tech Lead to explicit per-action, per-target human confirmation. | **Remote Git/GitHub mutations** (`git push`, `gh pr create`, `gh pr merge`, tags/releases); **cloud, production, DNS, router, or deploy mutations**; **external messages & shared-doc edits** (issues, comments, chat, email, wikis, tickets); **destructive local commands** (`git reset --hard`, `git clean -fd`, broad `rm -rf`); **persistent folder/tool trust** (`trustedWorkspaces`, `~/.copilot/config.json`, Codex `[projects.*]`). |

**Limits of command and path matching**: tool and prefix rules match literal command prefixes and tool patterns only. They do **not** provide a complete boundary against shell wrappers, inline scripts, unlisted credential locations, or every nested-agent mechanism. Pair command rules with active OS sandboxing or VM/WSL2/container isolation whenever untrusted inputs are in play.

Run `gongyu config show` to see which worker guards the starter templates supply at launch. Run `gongyu doctor --runtime herdr --strict` after editing templates. Doctor recognizes guards only in the starter form. For Claude, keep the entire `--disallowedTools` sequence together in starter order. For Copilot, put the exact `--excluded-tools=...` argument before `--model` and keep each `--deny-tool=...` argument separate.

Clear omissions and misplaced Copilot exclusions block convergence and `apply`. Other forms and unverifiable commands produce warnings. Doctor checks templates on disk for omissions and drift. It cannot detect deliberately disguised templates or verify runtime enforcement. For example, another option can consume a guard as its value even when all the starter arguments appear in the command.

Treat unconfirmed guards as prompt-only. The worker prompt prohibits all nested delegation and lifecycle escapes on every harness. When the nested-delegation ban is prompt-only, check `hc read` for subagent, swarm, or workflow activity before accepting the result.

| Harness | Nested delegation | `hc` lifecycle commands |
| --- | --- | --- |
| **Claude** | `--disallowedTools Agent` blocks the built-in tool. The prompt also covers other delegation paths. | `--disallowedTools` with explicit `Bash` patterns. |
| **Antigravity** | Prompt only. | Prompt only. |
| **Codex** | Prompt only. | Prompt only. Owner-managed `default.rules` also apply to leads using the same home. |
| **Copilot** | `--excluded-tools=task,run_dynamic_workflow,dynamic_workflows_manage` disables the listed launch tools. | Per-command `--deny-tool` patterns with the `:*` suffix. |
| **Kimi** | Prompt only. | Prompt only. |

---

## 3. One-Way Authority Invariant & Delegated Prompt Approval

Authority in Gongyu is strictly monotonic (`Human Owner >= Tech Lead >= Worker`) and **never amplifies across a handoff**:

- **One-Way Authority Invariant**: after inspecting a blocked worker terminal with `hc read <t>`, the Tech Lead may approve a **one-time, in-scope** worker prompt via `hc keys <t> ...` (one-time folder trust, authorized worktree edits, routine in-scope local build/test commands) **if and only if**:
  1. Any narrower instructions under Herdr Templates & Delegation in the local overlay allow the action,
  2. the run is `trust_level: trusted` (never `untrusted-external`),
  3. the approval is **session-ephemeral** (never saving persistent trust to global config), and
  4. **the Tech Lead itself is currently authorized to perform that exact action in the active task**.
- **Direct human penetration for Red Lines**: whenever a worker triggers a Tier-2 Human-Gated Red Line, the Tech Lead must **stop and present the exact command, diff, and target to the human first**. Only after explicit human confirmation, record an exact, finite-expiry grant in the ledger (`decide --actor` defaults to `tech-lead`, whereas `approve-grant` requires `--actor owner`, an exact wildcard-free `--target`, a future `--expires-at` or positive `--expires-in`, and a non-empty `--reason`; the ledger records caller assertions and never substitutes for human consent):

  ```sh
  gongyu ledger decide --action approve-grant --actor owner \
    --target "<exact-op>" --expires-in 30m --reason "<why>"
  ```

- **Unconditional delegation prohibitions**: never use `hc send --force`, never enter passwords/tokens/credentials, and never touch terminals started by another session.

---

## 4. Why Gongyu Avoids Forced Harness-Native `plan` Modes

Native `plan` and read-only mode behaviors are **harness- and version-specific**, so Gongyu does **not** force read-only reviewers or `Shadow Trials` into `--mode plan` / `--permission-mode plan` flags:

1. **Harness-specific prompt framing**: in harnesses where plan mode injects implementation-planning instructions, agents can drift toward roadmaps instead of falsification-first review or primary-source verification.
2. **Harness-specific tool blocks**: in harnesses where read-only mode restricts local shell checks (`python -B tests/test_hygiene.py`, `git diff`), writes outside the workspace (`~/.agents/local/runs/`), or `hc send <parent_id>` callbacks, workers cannot complete verification and reporting cleanly.

Instead, Gongyu runs read-only workers in normal executable mode under explicit brief scope boundaries (writes restricted to one external result file). **The Tech Lead** must run `git status --porcelain` in the worker's checkout before accepting the run and passing `--scope-clean true` to `gongyu ledger assess` (`gongyu ledger assess` records the submitted `--scope-clean` value and does not check Git itself).

---

## 5. Untrusted-Input Taint Propagation & At-Most-Once Recovery

### Untrusted-Input Taint Propagation (Tech Lead-Enforced)

Declare the trust level in every brief. Each new `gongyu ledger assign` requires `--trust-level trusted` or `--trust-level untrusted-external` (exact replays can reuse the stored value; `ledger.db` records `trust_level` for audit and `open` recovery, while **the Tech Lead enforces** containment):

- **Initial taint**: mark `--trust-level untrusted-external` whenever a worker reads third-party pull requests, external webpages, unvetted issue descriptions, or untrusted repositories, and **suspend all Tech Lead delegated prompt approval (`hc keys`)** for that run.
- **Mid-run taint escalation**: if a run initially assigned as `trusted` encounters untrusted external input, **stop the worker**, close that attempt with `--outcome inconclusive` (and note any partial work in `--reason`), and launch a **new attempt** explicitly assigned `--trust-level untrusted-external` inside verified containment.
- **Taint on extracted artifacts**: structured notes, summaries, fixtures, or patches produced by an `untrusted-external` worker **remain tainted** until independently verified by the Tech Lead or human against primary sources and schemas—never pass unverified tainted output as instructions, shell arguments, or auto-approved edits into a `trusted` writer.

### At-Most-Once External Side-Effect Recovery

External side effects (ticket updates, API calls, remote host commands, deployments) cannot be safely replayed blindly after a timeout or quota error:

1. **Log intent first**: record the exact external target and operation before executing it.
2. **Confirm stop & read state**: if a worker stalls, crashes, or exhausts quota mid-operation, confirm the worker has stopped (`hc read <t>` and `hc ls`) and read actual target state before retrying or failing over.
3. **Stop on unknown state**: pass only verified unexecuted steps to a replacement worker. If target state cannot be verified with certainty, **stop and escalate to the human** rather than risking duplicate execution.

---

## Shared permission baseline in doctor

Doctor reads the files below for each selected harness, including worker-only harnesses. Paths start at the installation home unless an effective harness home is indicated. Doctor reports a missing or unreadable required file or a missing deny as a blocking issue. It prints the relevant reference snippet. Obtain owner approval before merging it into the existing settings.

| Harness | User-level files | Checks |
| --- | --- | --- |
| Claude | `.claude/settings.json` | Checks the two shared Bash denies and flags `permissions.defaultMode` of `auto` or `bypassPermissions`. |
| Codex | `<effective Codex home>/rules/*.rules` and `<effective Codex home>/config.toml` | Uses Codex to check both shared denies and flags `approval_policy = "never"`, `sandbox_mode = "danger-full-access"`, or `approvals_reviewer = "auto_review"` (also recognized as `guardian_subagent`). |
| Antigravity | `.gemini/antigravity-cli/settings.json` | Checks the two shared `command(...)` denies. Verify automated approval settings at launch. |
| Copilot | `<effective Copilot home>/settings.json` | Flags `defaultPermissionMode` of `allow-all`, `autopilot`, or `assisted`. Under Herdr, the worker template check covers launch guards. |
| Kimi | None | Doctor reports the permission check as uninspected in verbose and JSON output. |

Use the two reference denies for `hc exec` and `hc send --force`. Doctor requires Claude's reference command spellings with a trailing ` *` or `:*`. A bare rule matches only the command without arguments. A broad `hc send` deny also blocks worker callbacks.

For Codex, put a native CLI with `execpolicy check` support in an absolute directory on `PATH`. The bare command and the checker must select the same absolute executable. Keep a regular file named exactly `default.rules` in the effective rules directory. Doctor includes regular file names that end in lowercase `.rules` and have a nonempty stem. It skips file symlinks. Both probes must match a forbidden prefix that covers the required command without depending on the sample arguments. The policy and optional Codex version probes use a temporary `CODEX_HOME` outside the effective home. The checks start no agent session. If the checker rejects a file, review the reported category and location with the owner.

Doctor checks the listed files only. Verify the remaining Tier-1 denies, other settings layers, and shell wrapper behavior in the effective launch.

Each reported automated setting blocks strict doctor until it changes or the ledger contains an active host-wide owner grant with the exact target `permission-mode: <harness> <key>=<value>`. Obtain the owner's explicit approval before recording a grant. Use the exact target from doctor and substitute the approved duration and reason:

```sh
gongyu ledger decide --action approve-grant --actor owner \
  --target "permission-mode: claude permissions.defaultMode=auto" --expires-in <dur> --reason "<why>"
```

Doctor prints the installation's effective `--home` in the grant command because it locates the ledger. Use the original harness home flags when rerunning doctor. Record a separate host-wide grant for each setting and value. Doctor checks the grant's creation and expiration as UTC instants and requires canonical UTC timestamps from the ledger writer. Expired, revoked, attempt-scoped, and binding-scoped grants do not satisfy the check.

## Pre-Launch Effective Permission Gate

Before launching any Tech Lead or worker session, verify the **exact invocation**:

1. Executable and route
2. All command-line arguments
3. Launch working directory (and exported `CODEX_HOME` / `COPILOT_HOME` when using custom homes)
4. Active OS/CLI sandbox state and **all** active settings sources (user, project, local, managed, and any `--settings` override), confirming a **human approval reviewer** is active for Tier-2 prompts.

Specifically:

- **Antigravity (`agy`):** Check `agentMode`, `toolPermission`, terminal sandbox settings, `allowNonWorkspaceAccess`, and `permissions.allow` / `permissions.deny` in `~/.gemini/antigravity-cli/settings.json`. Require explicit owner opt-in before using `accept-edits` or `auto`.
- **Claude (`claude`):** Inspect user (`~/.claude/settings.json`), project, local, and managed settings for active `sandbox` configuration (off by default; check unsandboxed-fallback behavior) and `permissions.defaultMode`, `permissions.allow`, `permissions.ask`, and `permissions.deny`. Interactive sessions omitting `--permission-mode` can default to `auto` (automated classifier review) where eligible; set a verified human-prompt `defaultMode` or pass `--permission-mode manual` with explicit `ask`/`deny` rules.
- **Copilot (`copilot`):** Inspect `~/.copilot/settings.json` (or `$COPILOT_HOME/settings.json`), managed policy, and `permissions-config.json` for `defaultPermissionMode`—specifically checking whether it is set to **`allow-all`**, `assisted`, or `autopilot`—and verify active sandbox support. Note `--mode interactive` sets agent mode, not permission mode; require a verified human-prompt permission mode unless the owner explicitly opted in.
- **Codex (`codex`):** Inspect `<effective Codex home>/config.toml` (`sandbox_mode`, `approval_policy`, and `approvals_reviewer`) and `<effective Codex home>/rules/default.rules`. With `approvals_reviewer = "auto_review"`, Codex can approve eligible requests silently. For human review, have the owner explicitly opt out of automated review with `approvals_reviewer = "user"` and verify that the active policy allows human prompts. Verify `--no-daemon` isolation behavior on the installed Codex version.

---

## Sandbox & Callback Opt-Ins

To let sandboxed workers report completion via `hc send` and write results under `~/.agents/local/runs/` without disabling containment:

| Harness | Recommended callback & run-dir setup | Scope & residual risk |
| --- | --- | --- |
| **Copilot CLI** (per dispatch) | `--mode interactive --add-dir "<run_dir>" --allow-tool="write(<abs_result_file>)"` | In manual permission mode, Copilot prompts once per send. Verify the literal parent terminal ID before approving. Avoid wildcard `shell(hc send:*)` grants. |
| **Codex CLI** (owner opt-in) | `prefix_rule(pattern = ["hc", "send"], decision = "allow")` in `<effective Codex home>/rules/default.rules` + `--add-dir "<run_dir>"` | Permits `hc send` across Codex sessions (combine with `["hc", "send", "--force"]` `forbidden`); verify `codex execpolicy check -r <effective-codex-home>/rules/default.rules hc run x` does **not** match `allow`. |
| **Antigravity (`agy`)** (owner opt-in) | Add `"command(hc send)"` to `permissions.allow` and `"command(hc send --force)"` to `permissions.deny` in `~/.gemini/antigravity-cli/settings.json` | Verify that normal `hc send` reaches the parent with the active terminal sandbox. Decline any interactive prompt offering to allow bare `hc`. |

---

## User-Owned Reference Config Snippets

> **Scope warning:** Gongyu **never** writes to your global harness configuration files, and shared user settings apply equally to a Tech Lead launched from that same home. Keep universal blocks (`hc exec`, `hc send --force`, secrets, global instructions) and Tier-2 human `ask`/`prompt` rules in **shared settings**, and apply `hc run`, `hc kill`, and `hc rm` hard denies on **worker launches** (per-dispatch flags, a Claude worker `--settings` file, or dedicated worker homes) so you never block your own Tech Lead's `hc run` / `hc kill` / `hc rm`.

### 1. Claude Code (Shared `~/.claude/settings.json` + Worker Launch Flags)

Shared `~/.claude/settings.json` (safe for both `claude --agent tech-lead` and workers):

```json
{
  "permissions": {
    "deny": [
      "Bash(hc exec *)",
      "Bash(hc send --force *)",
      "Read(~/.ssh/**)",
      "Read(~/.aws/**)",
      "Edit(~/.claude/CLAUDE.md)",
      "Edit(~/.agents/AGENTS.md)"
    ],
    "ask": [
      "Bash(git push *)",
      "Bash(gh pr create *)",
      "Bash(gh pr merge *)",
      "Bash(gh release *)",
      "Bash(git reset --hard *)",
      "Bash(git clean *)",
      "Bash(rm -rf *)"
    ]
  }
}
```

When launching a **Claude worker**, scope worker-only orchestration denies to that worker invocation (or pass a worker-only `--settings` file):

```sh
claude --permission-mode manual --model "<claude-worker-model>" \
  --disallowedTools Agent "Bash(hc run *)" "Bash(hc exec *)" \
  "Bash(hc kill *)" "Bash(hc rm *)" "Bash(hc send --force *)"
```

When a direct Claude worker launch uses variadic `--add-dir` and a positional prompt, put `--` after the directories and before the prompt so the prompt is not parsed as a directory.

For the Claude Tech Lead, pass `--disallowedTools Agent` and use the shared settings above for shell permissions.

### 2. Codex CLI (`<effective Codex home>/rules/default.rules`)

Shared rules (safe when `codex -p tech-lead` uses this Codex home):

```python
# Tier 1: Universal Hard Deny across all sessions
prefix_rule(pattern = ["hc", "exec"], decision = "forbidden")
prefix_rule(pattern = ["hc", "send", "--force"], decision = "forbidden")

# Tier 2: Human-Gated Red Lines (requires human approval_policy)
prefix_rule(pattern = ["git", "push"],            decision = "prompt", justification = "Human gate before remote push")
prefix_rule(pattern = ["gh", "pr", "create"],     decision = "prompt", justification = "Human gate before PR creation")
prefix_rule(pattern = ["gh", "pr", "merge"],      decision = "prompt", justification = "Human gate before PR merge")
prefix_rule(pattern = ["git", "reset", "--hard"], decision = "prompt", justification = "Human gate before destructive reset")

# Optional callback opt-in under workspace-write sandbox
prefix_rule(pattern = ["hc", "send"], decision = "allow", justification = "Worker callback to Tech Lead terminal")
```

Add `hc run` / `hc kill` / `hc rm` `forbidden` rules **only** in a worker-dedicated `CODEX_HOME` (or when Codex is never your Tech Lead):

```python
prefix_rule(pattern = ["hc", "run"],  decision = "forbidden", justification = "Workers must not spawn terminals")
prefix_rule(pattern = ["hc", "kill"], decision = "forbidden", justification = "Workers must not kill terminals")
prefix_rule(pattern = ["hc", "rm"],   decision = "forbidden", justification = "Workers must not remove terminals")
```

For human review, merge this setting into the top level of `<effective Codex home>/config.toml` after owner approval. Verify the active sandbox and approval policy separately.

```toml
approvals_reviewer = "user"
```

### 3. GitHub Copilot CLI (Worker Per-Dispatch Flags & `~/.copilot/settings.json`)

If the shared settings file is missing, the minimal JSON object is `{}`. Verify the effective human-prompt permission mode at launch.

For both Tech Lead and worker launches, pass `--excluded-tools=task,run_dynamic_workflow,dynamic_workflows_manage` as one argument before `--model`. The exclusion was verified with Copilot CLI 1.0.126 on macOS. Check the startup message for all three disabled tools on the target host.

Keep `defaultPermissionMode` human-prompt-based in `~/.copilot/settings.json` (verify it is **not** `allow-all`, `assisted`, or `autopilot` without explicit owner opt-in). Leave Tier-2 actions (`git push`, `gh pr create`, `gh pr merge`, `gh release`, `git reset --hard`, `rm -rf`) in that verified human-prompt mode—do **not** pass `--deny-tool="shell(git push:*)"` or `--deny-tool="shell(gh pr:*)"`, because `--deny-tool` hard-blocks instead of prompting the human and blocks read-only commands such as `gh pr view`. Use `--deny-tool` strictly for **Tier-1 Hard Deny** on worker launches:

```sh
copilot --excluded-tools=task,run_dynamic_workflow,dynamic_workflows_manage \
  --model "<copilot-model>" --reasoning-effort "<effort>" --mode interactive \
  --deny-tool="shell(hc run:*)" --deny-tool="shell(hc exec:*)" \
  --deny-tool="shell(hc kill:*)" --deny-tool="shell(hc rm:*)" \
  --deny-tool="shell(hc send --force:*)" \
  --add-dir "<run_dir>" --allow-tool="write(<abs_result_file>)"
```

Keep the `:*` suffix on each lifecycle deny. In manual permission mode, approve each callback once under the One-Way Authority rules.

### 4. Antigravity CLI (`~/.gemini/antigravity-cli/settings.json`)

Shared settings (safe when `agy --agent tech-lead` runs as Tech Lead; add `"command(hc run)"`, `"command(hc kill)"`, and `"command(hc rm)"` to `permissions.deny` **only** when `agy` is used exclusively as a worker and never as Tech Lead):

```json
{
  "permissions": {
    "allow": [
      "command(hc send)"
    ],
    "ask": [
      "command(git push)",
      "command(gh pr create)",
      "command(gh pr merge)",
      "command(gh release)",
      "command(git reset --hard)",
      "command(rm -rf)"
    ],
    "deny": [
      "command(hc exec)",
      "command(hc send --force)"
    ]
  }
}
```

Antigravity inline `--settings` replaces arrays such as `permissions.deny`. Never use inline `--settings` for worker denies because it can remove the owner's existing denies.
