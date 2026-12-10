# Permissions, Sandboxes, and Safety Boundaries

Gongyu separates **non-negotiable safety invariants** from **per-machine permission knobs**. Gongyu never edits your personal global instruction files (`AGENTS.md`, `CLAUDE.md`) or your global harness configuration files (`~/.claude/settings.json`, `<effective Codex home>/config.toml`, `~/.copilot/settings.json`, `~/.gemini/antigravity-cli/settings.json`). Run `gongyu doctor --strict` to verify managed roles, shadows, and Herdr configuration, and check effective permissions before each launch.

---

## 1. Platform-Tiered Containment

OS-level sandboxing differs substantially across operating systems and coding CLIs:

| Platform & Trust Tier | Containment Posture | Operational Guidance |
| --- | --- | --- |
| **macOS & Linux (`trusted` or `untrusted-external`)** | Lightweight OS sandboxes enabled by default | Keep native CLI sandboxes enabled (macOS Seatbelt, Linux namespaces/Landlock/bwrap). Add narrow callback opt-ins (`hc send`, `--add-dir`) instead of global bypass modes. |
| **Windows — Trusted repos (`trust_level: trusted`)** | Worktree + Red Lines + `git status` readback | Native Windows CLI sandboxes vary widely in fidelity and often break developer toolchains or local sockets. Running with CLI sandboxes off on trusted code is acceptable **only** when combined with isolated `git worktree` checkouts, user-owned Two-Tier Red Lines, One-Way Authority inspection, and post-run `git status --porcelain` verification. |
| **Windows — Untrusted inputs/repos (`trust_level: untrusted-external`)** | Hardware/OS boundary required (VM, WSL2, or container) | Do **not** run unsandboxed native Windows workers on untrusted repositories, third-party PR checkouts, or hostile build scripts. Isolate execution inside a disposable container, dedicated WSL2 distribution, or VM. |

---

## 2. Two-Tier Red Lines

Enforce two distinct mechanical tiers in your user-owned harness settings:

| Tier | Policy | Actions Covered |
| --- | --- | --- |
| **Tier 1 — Hard Deny (`deny` / `forbidden`)** | Blocked unconditionally for workers; never eligible for Tech Lead or routine approval | **Orchestration escapes** (`hc run`, `hc exec`, `hc kill`, `hc rm`, nested subagent/swarm spawns); **credential & secret stores** (`~/.ssh`, `~/.aws`, `~/.gnupg`, OS keychains, API token files); **silent persistence & hook tampering** (`~/.agents/AGENTS.md`, `~/.claude/CLAUDE.md`, harness `settings.json` / `config.toml` / hooks / `default.rules`). |
| **Tier 2 — Human-Gated Red Lines (`ask` / `prompt`)** | Penetrates past the Tech Lead directly to explicit per-action, per-target human confirmation | **Remote Git/GitHub mutations** (`git push`, `gh pr create`, `gh pr merge`, tags/releases); **cloud, production, DNS, router, or deploy mutations**; **external messages & shared-doc edits** (issues, comments, chat, email, wikis, tickets); **destructive local commands** (`git reset --hard`, `git clean -fd`, broad `rm -rf`); **persistent folder/tool trust** (`trustedWorkspaces`, `~/.copilot/config.json`, Codex `[projects.*]`). |

---

## 3. One-Way Authority Invariant & Delegated Prompt Approval

Authority in Gongyu is strictly monotonic (`Human Owner >= Tech Lead >= Worker`) and **never amplifies across a handoff**:

- **One-Way Authority Invariant**: after inspecting a blocked worker terminal with `hc read <t>`, the Tech Lead may approve a **one-time, in-scope** worker prompt via `hc keys <t> ...` (one-time folder trust, authorized worktree edits, routine in-scope local build/test commands) **if and only if**:
  1. `Delegation override` in `~/.agents/local/tech-lead.md` is `DEFAULT` (or explicitly covers that scope; `DISABLED` requires human approval on every prompt),
  2. the run is `trust_level: trusted` (never `untrusted-external`),
  3. the approval is **session-ephemeral** (never saving persistent trust to global config), and
  4. **the Tech Lead itself is currently authorized to perform that exact action in the active task**.
- **Direct human penetration for Red Lines**: whenever a worker triggers a Tier-2 Human-Gated Red Line, the Tech Lead must **stop and present the exact command, diff, and target to the human**. Temporary human grants can be tracked with `gongyu ledger decide --action approve-grant --target "<exact-op>" --expires-at "<ISO8601>" --reason "<why>"`.
- **Unconditional delegation prohibitions**: never use `hc send --force`, never enter passwords/tokens/credentials, and never touch terminals started by another session.

---

## 4. Why Gongyu Avoids Forced Harness-Native `plan` Modes

Gongyu does **not** force read-only reviewers or `Shadow Trials` into harness-native `--mode plan` / `--permission-mode plan` flags:

1. **Prompt distortion**: native plan modes inject planning-specific instructions that bias agents toward implementation roadmaps instead of falsification-first code review or factual verification.
2. **Blocked verification & callbacks**: native read-only modes frequently block benign verification commands (`python -B tests/test_hygiene.py`, `git diff`), block writing the external report under `~/.agents/local/runs/`, or block the mandatory `hc send <parent_id>` callback.

Instead, Gongyu runs read-only workers in normal executable mode with explicit brief scope boundaries (writes limited to one external result path) and mechanically verifies `git status --porcelain` in the checkout before accepting the result and recording `--scope-clean true` in `gongyu ledger assess`.

---

## 5. Untrusted-Input Taint Propagation & At-Most-Once Recovery

### Untrusted-Input Taint Propagation

Every dispatch brief and `gongyu ledger assign` call declares `--trust-level trusted` or `--trust-level untrusted-external`:

- Any worker that reads third-party pull requests, external webpages, unvetted issue descriptions, or untrusted repositories is tainted as **`untrusted-external`** for the remainder of its run.
- **Taint rule**: Tech Lead delegated prompt approval is **automatically disabled** on all `untrusted-external` runs. Split untrusted data ingestion (read-only/isolated worker extracts structured facts) from privileged code-writing workers on trusted branches.

### At-Most-Once External Side-Effect Recovery

External side effects (ticket updates, API calls, remote host commands, deployments) cannot be safely replayed blindly after a timeout or quota error:

1. **Log intent first**: record the exact external target and operation before executing it.
2. **Confirm stop & read state**: if a worker stalls, crashes, or exhausts quota mid-operation, confirm the worker has stopped (`hc read <t>` and `hc ls`) and read actual target state before retrying or failing over.
3. **Stop on unknown state**: pass only verified unexecuted steps to a replacement worker. If target state cannot be verified with certainty, **stop and escalate to the human** rather than risking duplicate execution.

---

## Pre-Launch Effective Permission Gate

Before launching any session or worker, verify the **exact invocation**:

1. Executable and route
2. All command-line arguments
3. Launch working directory
4. **All** active settings sources (user, project, local, managed, and any `--settings` override), including default permission modes and pre-existing allow rules.

Specifically:

- **Antigravity (`agy`):** Check `agentMode`, `toolPermission`, `allowNonWorkspaceAccess`, and `permissions.allow` / `permissions.deny` in `~/.gemini/antigravity-cli/settings.json`. Require explicit owner opt-in before using `accept-edits` or `auto`.
- **Claude (`claude`):** Inspect user (`~/.claude/settings.json`), project, local, and managed settings for `permissions.defaultMode`, `permissions.allow`, `permissions.ask`, and `permissions.deny`. Interactive sessions omitting `--permission-mode` can default to `auto` where eligible; set a verified prompt-based `defaultMode` or pass `--permission-mode default` / explicit ask/deny rules.
- **Copilot (`copilot`):** Inspect `~/.copilot/settings.json` (or `$COPILOT_HOME`), managed policy, and `permissions-config.json`. Note `--mode interactive` sets agent mode, not permission mode; require explicit owner opt-in before `assisted` or `autopilot`.
- **Codex (`codex`):** Inspect `<effective Codex home>/config.toml` (`sandbox_mode`, `approval_policy`) and `<effective Codex home>/rules/default.rules` (default `~/.codex/`).

---

## Sandbox & Callback Opt-Ins

To let sandboxed workers report completion via `hc send` and write results under `~/.agents/local/runs/` without disabling containment:

| Harness | Recommended callback & run-dir setup | Scope & residual risk |
| --- | --- | --- |
| **Copilot CLI** (per dispatch) | `--mode interactive --allow-tool="shell(hc send <parent_id>:*)" --add-dir "<run_dir>" --allow-tool="write(<abs_result_file>)"` | Scoped to one literal parent terminal ID and one result file for that dispatch only (never use wildcard `shell(hc send:*)`). |
| **Codex CLI** (owner opt-in) | `prefix_rule(pattern = ["hc", "send"], decision = "allow")` in `<effective Codex home>/rules/default.rules` + `--add-dir "<run_dir>"` | Permits `hc send` across Codex sessions; verify `codex execpolicy check -r <effective-codex-home>/rules/default.rules hc run x` does **not** match `allow`. |
| **Antigravity (`agy`)** (owner opt-in) | Add `"command(hc send)"` to `permissions.allow` in `~/.gemini/antigravity-cli/settings.json` | Permits `hc send` when terminal sandbox is enabled; decline any interactive prompt offering to allow bare `hc`. |

---

## User-Owned Reference Config Snippets

> **Note:** Gongyu **never** writes to your global harness configuration files. Review and adapt these optional starter snippets in your own config files to enforce Tier-1 Hard Deny and Tier-2 Human-Gated Ask boundaries mechanically.

### 1. Claude Code (`~/.claude/settings.json`)

```json
{
  "permissions": {
    "deny": [
      "Bash(hc run *)",
      "Bash(hc exec *)",
      "Bash(hc kill *)",
      "Bash(hc rm *)",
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

### 2. Codex CLI (`<effective Codex home>/rules/default.rules`)

```python
# Tier 1: Hard Deny worker orchestration escapes
prefix_rule(pattern = ["hc", "run"],  decision = "forbidden", justification = "Workers must not spawn terminals")
prefix_rule(pattern = ["hc", "exec"], decision = "forbidden", justification = "Workers must not exec via herdr")
prefix_rule(pattern = ["hc", "kill"], decision = "forbidden", justification = "Workers must not kill terminals")
prefix_rule(pattern = ["hc", "rm"],   decision = "forbidden", justification = "Workers must not remove terminals")

# Tier 2: Human-Gated Red Lines
prefix_rule(pattern = ["git", "push"],          decision = "prompt", justification = "Human gate before remote push")
prefix_rule(pattern = ["gh", "pr", "create"],   decision = "prompt", justification = "Human gate before PR creation")
prefix_rule(pattern = ["gh", "pr", "merge"],    decision = "prompt", justification = "Human gate before PR merge")
prefix_rule(pattern = ["git", "reset", "--hard"], decision = "prompt", justification = "Human gate before destructive reset")

# Optional callback opt-in under workspace-write sandbox
prefix_rule(pattern = ["hc", "send"], decision = "allow", justification = "Worker callback to Tech Lead terminal")
```

### 3. GitHub Copilot CLI (Per-Dispatch Flags & `~/.copilot/settings.json`)

Keep `defaultPermissionMode` prompt-based in `~/.copilot/settings.json` (avoid unattended `autopilot` without explicit owner opt-in), and pass explicit deny + scoped callback flags on worker launches:

```sh
copilot --model "<copilot-model>" --reasoning-effort "<effort>" --mode interactive \
  --deny-tool="shell(hc run:*)" --deny-tool="shell(hc exec:*)" \
  --deny-tool="shell(hc kill:*)" --deny-tool="shell(hc rm:*)" \
  --deny-tool="shell(git push:*)" --deny-tool="shell(gh pr:*)" \
  --allow-tool="shell(hc send <parent_id>:*)" \
  --add-dir "<run_dir>" --allow-tool="write(<abs_result_file>)"
```

### 4. Antigravity CLI (`~/.gemini/antigravity-cli/settings.json`)

```json
{
  "permissions": {
    "allow": [
      "command(hc send)"
    ],
    "ask": [
      "command(git push)",
      "command(gh pr)",
      "command(gh release)",
      "command(git reset --hard)",
      "command(rm -rf)"
    ],
    "deny": [
      "command(hc run)",
      "command(hc exec)",
      "command(hc kill)",
      "command(hc rm)"
    ]
  }
}
```
