# Permissions, Sandboxes, and Safety Boundaries

Gongyu separates **non-negotiable safety structure** from **per-machine permission knobs**. Harness permission modes start conservative (lower-friction auto modes, callback grants, and any approval scope beyond the safe in-scope default require explicit owner opt-in), while safe in-scope worker prompt delegation after `hc read <t>` is enabled by default and can be disabled per machine.

## Four Layers of Safety

| Layer | How to apply it |
| --- | --- |
| **1. Contain local work** | Use scoped task briefs, separate `git worktree` checkouts for parallel writers, and read-only review briefs. Remember that worktrees separate working directories but share Git metadata and the OS user account. |
| **2. Keep human control of external effects** | Always stop for explicit human approval before pushes, cloud/production mutations, incident updates, DNS/provider changes, credential entry, external messages, or irreversible deletions. |
| **3. Verify the result** | Apply the cross-family review gate when triggered. Run the real build, test, or readback against the actual target before accepting any claim. |
| **4. Keep execution visible** | Retain worker terminals until acceptance. Inspect prompts with `hc read` before acting, allow human takeover with `hc attach`, and kill/remove only workers started by your session. |

## Non-Negotiable Skeleton vs. Per-Machine Tunable Knobs

| Non-negotiable skeleton | Per-machine tunable knobs |
| --- | --- |
| Scoped briefs, isolated parallel writers, read-only reviewers | Worktree root, local paths, fonts, terminal layout, GUI menu entries |
| Explicit owner opt-in for lower-friction harness modes and any delegation beyond the safe in-scope default; hard human gate for persistent trust, external, or irreversible actions | Sandbox mode, classifier instructions, scoped file grants, trusted folder lists, `Delegation override` (`DEFAULT` / `DISABLED`) |
| Cross-family verification relative to the last substantive editor, plus real build/test/readback evidence | Specific model IDs, reasoning effort levels, context sizes, shell shortcuts |
| Observable worker terminals, literal parent callback, distinct per-round results, ownership-based cleanup | Direct `hc run` launches vs. local `<harness>-<model ID>-<effort>.md` templates, visible panes |

## Pre-Launch Effective Permission Gate

Before launching any session or worker under **stricter prompts**, verify the **exact invocation**:

1. Executable and route
2. All command-line arguments
3. Launch working directory
4. **All** active settings sources (user, project, local, managed, and any `--settings` override), including both permission modes and pre-existing explicit allow or bypass grants.

Re-run this check whenever arguments, launch directory, or any settings source changes. Specifically:

- **Antigravity (`agy`):** Check `agentMode`, `toolPermission`, `allowNonWorkspaceAccess`, and `permissions.allow` in `~/.gemini/antigravity-cli/settings.json` (and any `--settings` override). On `agy` v1.5.7+, omitting `--mode` when `agentMode` is unset can still start in `auto` where available, and `accept-edits` automatically approves workspace file creation and edits. Under stricter prompts, configure explicit prompt-based `toolPermission` / restrictive `agentMode` (or pass `--mode plan` for read-only work, plus `--sandbox` if desired), and require explicit owner opt-in for `accept-edits` or `auto`.
- **Claude (`claude`):** Inspect user (`~/.claude/settings.json`), project, local, and managed settings for `permissions.defaultMode` and `permissions.allow`. Interactive launches that omit `--permission-mode` can default to `auto` where eligible; under stricter prompts, pass `--permission-mode manual` (or `plan` for read-only work) or set a verified prompt-based `defaultMode`.
- **Copilot (`copilot`):** Resolve the effective Copilot configuration directory (default `~/.copilot/` or custom config dir), managed policy, `settings.json` (`defaultMode`, `defaultPermissionMode`), and the effective saved approval store (`permissions-config.json` or legacy saved approvals). Note that `--mode interactive` sets only the agent mode, not the permission mode: when user and managed `defaultPermissionMode` are unset, an eligible interactive session can default to `assisted` (classifier-assisted auto-approvals). Require a verified prompt-based permission mode under stricter prompts and explicit owner opt-in for `assisted` or `autopilot`.
- **Codex (`codex`):** Inspect `<effective Codex home>/config.toml` (`sandbox_mode`, `approval_policy`) and `<effective Codex home>/rules/default.rules` (default `~/.codex/` unless `$CODEX_HOME` is set).

## Sandbox & Callback Opt-Ins (Personal Machines)

On personal macOS or Linux machines (unlike disposable isolated VMs), prefer keeping native lightweight sandboxes enabled and applying targeted owner-approved callback grants rather than disabling the entire sandbox:

### Codex (`workspace-write` sandbox on macOS / Linux)

- **Callback socket (`hc send`):** The Codex sandbox blocks access to the `herdr-core` socket. Instead of disabling the sandbox with `danger-full-access`, with owner approval add a targeted user exec-policy rule in `<effective Codex home>/rules/default.rules` (default `~/.codex/rules/default.rules`):
  ```python
  prefix_rule(
      pattern = ["hc", "send"],
      decision = "allow",
      justification = "Worker callback to the Tech Lead terminal via herdr-core",
  )
  ```
  Verify with `codex execpolicy check -r <effective-codex-home>/rules/default.rules hc send t1 x` (must match) and `codex execpolicy check -r <effective-codex-home>/rules/default.rules hc run x` (must not match).
- **Cross-`cwd` result writes:** Pass per-invocation `--add-dir "<run_dir>"` to `codex`, or (as an optional template convenience, with owner approval) add the expanded absolute path of `~/.agents/local/runs` to `[sandbox_workspace_write] writable_roots` in `<effective Codex home>/config.toml` (default `~/.codex/config.toml`). Trade-off: global `writable_roots` enforces per-run isolation inside `runs/` by brief scope rather than the sandbox.

### Antigravity (`agy` with `enableTerminalSandbox: true`)

- The `agy` terminal sandbox hits the same `herdr-core` socket lock. With owner approval, add `"command(hc send)"` to `permissions.allow` in `~/.gemini/antigravity-cli/settings.json`.
- **Red line:** If an interactive prompt offers to allow all commands starting with `hc`, **decline it** — `hc run` and `hc exec` execute arbitrary commands.

### Copilot CLI (Per-Dispatch Scoped Grants)

- Never grant wildcard `--allow-tool="shell(hc send:*)"` in reusable templates (`herdr/templates/copilot.md.template` omits it by design).
- For direct worker dispatches, scope the callback grant to the literal parent terminal ID and exact result file:
  `--mode interactive --allow-tool="shell(hc send <parent_id>:*)" --add-dir "<run_dir>" --allow-tool="write(<abs_result_file>)"`

### Callback Grant Scope Comparison

| Harness | Recommended grant | Scope & residual risk |
| --- | --- | --- |
| Copilot (direct launch) | `--allow-tool="shell(hc send <parent_id>:*)"` per dispatch | Scoped to one literal parent terminal ID for that dispatch only. |
| Codex (owner opt-in) | `<effective Codex home>/rules/default.rules` `prefix_rule(["hc", "send"], "allow")` | User-level rule affecting Codex sessions that inherit user rules; permits `hc send` to any `hc` terminal and cannot block `--force` after positional args. |
| `agy` (owner opt-in) | `~/.gemini/antigravity-cli/settings.json` `permissions.allow` `"command(hc send)"` | User-level setting affecting `agy` sessions that inherit user settings; permits `hc send` to any `hc` terminal and cannot block trailing `--force`. Does not bypass folder-trust prompts. |

## Safe In-Scope Delegation

`core/sources/tech-lead.md` enables **safe in-scope worker prompt delegation by default** (overridable in `~/.agents/local/tech-lead.md`):

- **Allowed by default (after `hc read <t>`):** the Tech Lead may approve safe, in-scope prompts (**one-time folder trust**, **authorized worktree/repo writes**, and **routine in-scope local shell commands**) via `hc keys <t> ...`.
- **Opt-out & legacy precedence:** owners who prefer manual confirmation for every worker prompt can set `` - **Delegation override**: `DISABLED` `` in `~/.agents/local/tech-lead.md`. On upgraded hosts whose overlay still carries a legacy `User-granted delegation` entry (`DISABLED` or an explicit scope) without `Delegation override`, that legacy entry remains in effect until the owner replaces it.
- **Hard stops (never covered by delegated worker approval):**
  - **Prohibited under delegation:** never use `hc send --force`, never enter credentials, and never touch terminals started by another session.
  - **Requires explicit human approval naming the specific action and target:** persistent folder trust (which modifies global harness config such as `trustedWorkspaces` in `agy`, `~/.copilot/config.json`, or `[projects.*]` in Codex — only when the owner's grant explicitly names that folder and persistent change), live host/router/DNS/provider changes, pushes, and irreversible or out-of-scope actions.
