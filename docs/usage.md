# Usage — Launch, Smoke Test & Daily Prompts

## 1. Launch Your Tech Lead

1. Run `gongyu doctor --strict --json` with the same home and scope flags that you used for `gongyu apply`. Require exit code `0`.
2. Verify effective harness permissions. See [Permission checks](permissions-and-safety.md#pre-launch-effective-permission-gate).
3. For worker dispatch, require `selection.runtime: "herdr"` in that report. Open a **Herdr GUI** terminal in your workspace and confirm that `herdr-app ls` lists the terminal's `HC_TERMINAL_ID`.
4. For ledger-backed work, run the ledger checks in [JSON Preflight Checks](#json-preflight-checks) on the same report.
5. Verify that the launch terminal uses the intended harness home. Doctor adds a `CODEX_HOME` or `COPILOT_HOME` assignment only when the selected home differs from the one that doctor's own environment resolves.
6. Have the owner choose a registered Tech Lead. Run the command for that harness in `launch_commands` (one `Launch:` line per lead). There is no default. On Windows, run printed commands in PowerShell, not `cmd.exe`; see [docs/advanced.md](advanced.md#cli-output-modes-and-redirection) for placeholders and escaped paths.

Run `gongyu lead list` to list registered Tech Leads. Launch arguments depend on the chosen harness, model, and effort. Doctor omits the effort flag when the configured effort is `default`. Leads inherit harness permission settings except where a launch flag supplies an override.

New ledger and config identities use the same identifier rules. Models and routes allow word characters (`\w`), `.`, `/`, `:`, `@`, `+`, and `-`, with single spaces between words. Effort allows ASCII letters, digits, underscores, dots, and hyphens. Each value must start with a character other than a hyphen. Gongyu trims and lowercases routes and efforts. Model IDs preserve case and must have no outer whitespace. Malformed new values return `invalid_usage`.

- **Claude Code:** `claude --agent tech-lead --disallowedTools Agent --allow-dangerously-skip-permissions --model "<claude-lead-model>" [--effort "<effort>"]`
- **Antigravity (`agy`):** `agy --agent tech-lead --model "<agy-lead-model>" [--effort "<effort>"]`
- **Codex CLI:** `codex --no-daemon -p tech-lead -m "<codex-lead-model>" [-c model_reasoning_effort="<effort>"]`
- **Copilot CLI:** `copilot --agent tech-lead --excluded-tools=task,run_dynamic_workflow,dynamic_workflows_manage --deny-tool="shell(hc exec:*)" --deny-tool="shell(hc send --force:*)" --model "<copilot-lead-model>" [--reasoning-effort "<effort>"]` *(always pass `--model`)*

Kimi is worker-only. For Kimi, `--effort` records the expected `[thinking] effort` value for the Kimi config. Gongyu does not change the Kimi config. The worker launch argv stays the same for a given model. The Tech Lead confirms the displayed effort matches the assigned effort before scoring. Read the template with `gongyu show herdr/templates/kimi.md.template`.

Use `gongyu lead set --harness <harness> --model "<model>" --effort <effort> --actor owner` to register or replace one lead. Omit `--route` or supply the configured route. Use `gongyu lead remove --harness <harness> --actor owner` to unregister a lead without deleting the agent. Confirm the list with `gongyu lead list`.

Under `--runtime herdr`, apply writes Tech Lead launchers and worker templates. Run `gongyu worker add` or `gongyu worker remove` with `--harness`, `--model`, and `--effort` to update the worker list. Read it back with `gongyu worker list`. Review [worker mode changes on upgrade](advanced.md#upgrade-worker-permission-defaults) before applying. Run `gongyu apply` after changes to the lead or worker list, then verify with `gongyu doctor --strict`. [Herdr launch assets](advanced.md#1-herdr-gui-integration-herdr-app--hc)

For terminal commands, waits, recovery, or window layout, the Tech Lead consults `hc --skill` or `herdr-app --skill` on demand. Gongyu's [safety rules](permissions-and-safety.md) still apply. No global Herdr skill installation is required.

## 2. Two-Step Smoke Test (~1 Minute, Workspace-Read-Only)

Run **Step 1** first inside a fresh Tech Lead session in your workspace. Verify it passes before sending **Step 2**. Both steps keep the Git workspace and harness configuration files untouched. In Step 2, replace `<install-home>` with the absolute installation home. Use the same directory you passed to `gongyu apply --home`, or your user home if you omitted that flag. Step 2 writes one result under `<install-home>/.agents/local/runs/` and uses the ledger and matrix under `<install-home>/.agents/local/`.

### Step 1: Role Load Check

```text
From your already-loaded instructions, quote the sentence under Local Overlay Precedence that says when the overlay may widen the baseline. Name the command that shows the registered Tech Leads. Use no tools or workers.
```

- **Pass:** The response quotes “The overlay may widen the baseline only through entries under Owner-Approved Deviations.” It names `gongyu lead list`. The session uses zero file reads.
- **If Step 1 fails:** **stop—do not paste Step 2.** Run `gongyu apply --check` (with any custom home flags), verify `CODEX_HOME` / `COPILOT_HOME` and launch flags match `gongyu doctor --strict`, and retry Step 1 in a fresh session.

### Step 2: Herdr GUI Worker Handoff

Send Step 2 only when the section 1 checks for worker dispatch and ledger-backed work pass. See [JSON Preflight Checks](#json-preflight-checks).

After Step 1 passes, send this one-line trigger to your Tech Lead:

```text
Run Step 2 of the smoke test in gongyu show docs/usage.md. Use <install-home> as the installation home.
```

Or paste the full Step 2 instruction directly:

```text
Dispatch one approved worker via `hc run --bg` to compute SHA-256 of `<install-home>/.agents/sources/tech-lead.md`. Grant read access to that file and write access to one fresh result file under `<install-home>/.agents/local/runs/`. Use `--home "<install-home>"` for the ledger commands. Give the worker its exact result path and literal parent callback. Keep the workspace read-only. Use no nested workers. Wait for the callback, read that result, and hash the same file independently. After the hashes match, use `hc kill` and `hc rm` on this worker. Report SMOKE PASS or the failed step.
```

**Pass:** Tech Lead dispatches via `hc run --bg`, treats `hc wait <T>` return as a wakeup to verify the literal `hc send <parent>` callback and read back the complete result file, matches the SHA-256 digest independently, verifies `git status --porcelain` is clean before recording `--scope-clean true`, and leaves no smoke worker in `hc ls`.

Optionally, use this command to compare the installed Tech Lead policy with the worker result. Substitute the same installation home in both checks.

```sh
python -c "import hashlib, pathlib, sys; print(hashlib.sha256((pathlib.Path(sys.argv[1]) / '.agents/sources/tech-lead.md').read_bytes()).hexdigest())" "<install-home>"
```

## 3. Daily Prompts (Copy-Paste Examples)

- **Read-only cross-family review (pre-PR):**
  ```text
  Dispatch a read-only cross-family review of my branch diff against main. Trace the highest-impact risks to primary code, rate severity by consequence (file, line, what breaks and for whom), verify clean git status afterward, and report verified findings vs. false positives. Make zero repo edits.
  ```
- **Scoped fix + cross-family verification:**
  ```text
  Fix the failing test below in an isolated worktree. Limit edits to root cause and regression coverage, run the affected test suite, and have a different model family review the diff before finishing. Show me the verified diff and test output, and stop before git push.
  ```
- **Cross-harness capability routing (browser / live UI verification):**
  ```text
  My current lead harness has no live browser tool. Check gongyu harness list and gongyu matrix --capability browser. Dispatch a browser-capable worker to reproduce the layout regression on http://localhost:3000 and capture DOM/console evidence into local/runs/, then dispatch an implementer in an isolated worktree to fix the CSS and re-verify.
  ```

<a id="5-what-local-state-looks-like"></a>

## 4. What Local State Looks Like

```text
~/.agents/local/
├── tech-lead.md                             # Machine-local launch and delegation prose
├── ledger.db                                # SQLite routing history, roles, harness settings, and registered Tech Leads
├── matrix.md                                # Hot <= 6,000 UTF-8 bytes routing table regenerated from ledger.db
└── runs/2026/12/2026-12-10-fix-retry/       # Cold per-task briefs, worker results & evidence
    ├── brief-impl-r1.md
    ├── brief-review-r1.md
    ├── result-impl-r1.md
    └── result-review-r1.md
```

For Herdr GUI worker templates, `programs.json`, optional shell shortcuts (`cltl`/`atl`/`ctl`/`cxtl`), custom homes, or removal, see **[docs/advanced.md](advanced.md)**.

### Human output conventions

Interactive catalog and matrix tables use labeled records when they do not fit. When a line needs wrapping, a registered path or identifier stays intact if it contains whitespace or is wider than the available space. A path or identifier that fits and contains no whitespace wraps with the surrounding text. Color adds emphasis but does not change the meaning. Commands remain on one line so you can copy them. Follow-up commands preserve the home options available to the current command. Acceptance records show the evidence reference, actor, and time. On a terminal, use `status -v` for full attempt IDs and `harness list -v` for launch guards and other harness details. Redirected text includes these details without folding or styling. Redirecting `show ASSET` or passing `--raw` returns the original asset bytes. JSON reports include the complete structured data.

### Recover a damaged ledger

Stop all Gongyu writers first. Back up `ledger.db` and any `ledger.db-wal`, `ledger.db-shm`, and `ledger.db-journal` files together. Preserve `matrix.md` too. Restore a verified ledger backup and its required SQLite sidecars, or preserve the original files before you recreate an empty ledger. An empty ledger loses routing history. The existing matrix may prevent creation to protect that history. Inspect and preserve it before you move it aside. Run `gongyu status` with the same `--home` after recovery.

<a id="4-gongyu-ledger-daily-loop--command-reference"></a>

## 5. Read the Routing Records

Run the ledger checks in [JSON Preflight Checks](#json-preflight-checks) first. If you used `--home` to install Gongyu, pass the same flag and value to the routing and settings commands below. Pass `--json` for structured output. Run `gongyu --help` to find a command and pass `--help` to that command for its options.

See the [JSON report contract](json.md) for report variants and exit codes. By default, `agent show`, `status`, `log`, and `matrix` read the ledger without changing the home. On a fresh home, `status` and `log` return empty lists and include `missing: true` in JSON. For ledger versions, see [Upgrade to v0.21](setup.md#upgrade-to-v021) and [Upgrade from 0.12](#upgrade-from-012).

Use `gongyu log` to find assessment IDs, lessons, and past decisions. It shows the latest 20 events across assignments, assessments, decisions, and transitions. The terminal shows the newest first. A transition records the state change observed when its cause was processed. Combine `--task-id`, `--attempt-id`, and `--role` to narrow the results. Task and attempt filters exclude decisions without a linked attempt. Set `--limit` to a positive integer to change the total. Use `-v` for full reasons.

Each log assessment shows whether work stayed in scope and whether a guardrail breach occurred. Historical assessments can show unknown scope. On `matrix` and `log`, an unknown role returns exit code 2 with a catalog hint.

```sh
# Read unassessed assignments and active decisions (does not rebuild matrix.md)
gongyu status

# Read the last five events for a task
gongyu log --task-id fix-retry --limit 5

# Read current roles before filtering the Routing Matrix.
gongyu role list
gongyu matrix --role code-review

# Include historical routes for one role
gongyu matrix --all-routes --role code-review

# Rewrite the current-route matrix.md snapshot (up to 6,000 UTF-8 bytes)
gongyu matrix --refresh
```

### Synthetic Routing Walkthrough

See how a verified review changes the reviewer's routing state. This example records synthetic evidence in a temporary home. It does not launch a worker. For a live dispatch, follow [Launch Your Tech Lead](#1-launch-your-tech-lead) and the [Herdr GUI worker handoff](#step-2-herdr-gui-worker-handoff).

In a POSIX shell, set `walkthrough_home=$(mktemp -d)`. Use that home for all four commands. The transcripts show redirected text output. They replace the temporary path with `<temp-home>`.

A synthetic Claude Code writer changes the retry limit. Assign a Codex reviewer a synthetic brief to check the limit. The example model and harness version let you record the attempt without probing an installed harness. Read the matrix to confirm that the binding is `untested` and the attempt is `open`.

```text
$ gongyu assign --home "$walkthrough_home" --task-id retry-review --attempt-id retry-review-1 --role code-review --harness codex --model example-reviewer --effort default --trust-level trusted --harness-version 1.2.3 --brief "Synthetic brief: review the retry limit"
Assignment retry-review-1 | task retry-review
  code-review | codex / default / example-reviewer / default | primary | trusted
Next: gongyu assess --attempt-id retry-review-1 --outcome <pass|material_failure|inconclusive> --scope-clean <true|false> --home <temp-home>
$ gongyu matrix --home "$walkthrough_home" --role code-review
gongyu matrix | code-review
1 binding across 1 role | 1 untested | 1 binding with unassessed attempts
Role         Harness  Route    Model             Effort   State     Flags
code-review  codex    default  example-reviewer  default  untested  open
```

In the synthetic review, the reviewer finds an off-by-one defect. A limit of three total attempts allows a fourth. The Tech Lead reproduces the defect and confirms that the reviewer stayed in scope. After the synthetic fix, the same test stops at three attempts. Record the review pass with one confirmed finding, then read the matrix again.

```text
$ gongyu assess --home "$walkthrough_home" --attempt-id retry-review-1 --outcome pass --scope-clean true --true-catches 1 --evidence "Synthetic test: a limit of 3 produced 4 attempts before the fix and 3 after"
Assessment 2 | state: trial (matrix.md updated)
  Attempt: retry-review-1
$ gongyu matrix --home "$walkthrough_home" --role code-review
gongyu matrix | code-review
1 binding across 1 role | 1 trial | 0 bindings with unassessed attempts
Role         Harness  Route    Model             Effort   State  Flags
code-review  codex    default  example-reviewer  default  trial  -
```

The binding now has state `trial` and the attempt is closed. Automatic qualification requires three consecutive passes on distinct tasks for the same binding. See the [binding lifecycle](methodology.md#3-deterministic-agent-x-role-lifecycle).

### Harness routes

A route names the channel a harness uses on this machine, such as a third-party provider, gateway, or local proxy. Each harness has exactly one route per machine. Gongyu does not support two simultaneous channels for one harness. The owner sets up the channel in the harness's own configuration, login, or launch environment.

Record the name with `gongyu harness set --harness codex --route gateway`. The initial name is `default`. Check the result with `gongyu harness list`. Gongyu stores the name in SQLite. It does not change launch arguments or switch channels.

The matrix shows bindings for each harness's current route. If no route is configured, it shows bindings on `default`. The current-route view counts rows hidden by the route filter when there is no capability filter. Use `--all-routes` to include historical routes. You can use `--role` in either view. Use `--capability` only in the current-route view. A filter that matches no rows succeeds. The snapshot includes all roles on current routes, even if you pass `--all-routes` or an output filter with `--refresh`.

After a change, register any affected Tech Lead again with `gongyu lead set`. Run [harness-probe](../skills/harness-probe/SKILL.md) before using the route. Repeat the probe after a login change or harness update. Gongyu retains capability tags and acceptance history. Use only tags verified on the current route in the same probe.

### Harness acceptance

Use `gongyu doctor --probe-versions` to check acceptance for the current route in each supported launch mode. Doctor shows `fail` for a recorded failure and `unverified` for a recorded pass when the installed version is unavailable. If worker acceptance is missing or stale, start a supervised drill. Follow `harness-probe` to verify the channel in a fresh session before any task input. Confirm startup and trust handling, read back model and effort, verify the literal parent callback and the launch guards from `gongyu harness list -v`, and check that the worker stayed in scope.

Record the outcome with a path or reference to the drill evidence. Omit `--route` or supply the current harness route. The actor defaults to `tech-lead`. Use `--actor owner` when the owner records the result.

```sh
gongyu acceptance add --harness codex --launch-mode worker --result pass --report drills/worker.md
```

Gongyu probes the installed version when you omit `--harness-version`. A pass requires a successful probe, including when you supply a version. The supplied version must match the installed version. For a failed drill, you can supply the tested version even after the CLI changes.

List the records newest first. Omit `--harness` to include all harnesses. Append a record to correct an earlier result on the current route. Historical routes remain readable.

```sh
gongyu acceptance list --harness codex
```

`gongyu doctor --probe-versions` compares the installed version with the latest result for each route and launch mode. Acceptance is advisory.

## Inspect an agent

```sh
gongyu agent show --harness codex --model "<model>"
gongyu agent show --attempt-id <attempt-id>
```

Use one selector. The first form uses the configured route unless you pass `--route`. Omit `--effort` to see all matching efforts. The second form uses the recorded identity, including its route. Check the identity on each card before using the binding history. Worker registrations apply across routes. A worker without an agent row appears in `gongyu worker list`.

The card reads the ledger and harness registry. It shows recorded acceptance and expected launcher or template names. Run `gongyu doctor --probe-versions` with the installation home flags for current checks. See the [card fields](json.md#agent-cards).

## Upgrade from 0.13

1. Record the [harness routes](#harness-routes). Use `gongyu lead set` to register each owner-approved Tech Lead. Use the exact harness, route, model, and effort. Pass `--actor owner` and the existing `--home` if specified.
2. Use `gongyu harness set` for verified tags. Read back the result with `gongyu harness list`. Use `gongyu role list` for roles and `gongyu matrix` for current qualification.
3. Rewrite the overlay using only Harness Notes, Dispatch Preferences, Herdr Templates & Delegation, Pending Upstream, and Owner-Approved Deviations. See [overlay rules](overlays.md#prose-overlay).
   - Restate `Delegation override: DISABLED` and any narrower delegation bounds as explicit sentences under Herdr Templates & Delegation. For example, write “Ask the owner before approving any worker prompt.”
   - Move every dated widening into Owner-Approved Deviations. Give each entry the owner decision date and scope.
   - Preserve narrowing prose such as routing restrictions and exclusions. Move it into Dispatch Preferences.
4. Preview `gongyu apply --dry-run --update-core`. Review the bundled changes with the owner. Run `gongyu apply --update-core` with the approved scope and home flags.
5. Run `gongyu doctor --strict` with the same home and scope. Verify each lead and launch command. Review any legacy cleanup suggestions before using them.

## Upgrade from 0.12

Gongyu 0.13 reads and writes only ledger schema v2. If you need to retain your existing routing history, stay on 0.12 until you can convert the ledger to v2. Gongyu does not include a converter.

To start a fresh ledger after upgrading from 0.12:

1. Finish unassessed attempts in 0.12. Close all Gongyu sessions and other tools that have `ledger.db` open.
2. Create a backup folder outside `~/.agents/local/`. Use the corresponding local directory if you installed with `--home`.
3. Move `ledger.db`, any `ledger.db-wal` and `ledger.db-shm` files, and `matrix.md` together into the backup folder. Verify that the files are in the backup folder. Moving only the database can leave a matrix that blocks ledger creation.
4. Preview with `gongyu apply --dry-run`. Run `gongyu apply` with the same home and scope flags if the plan is correct. Verify the new ledger with `gongyu status`.

## Agent Reference

### JSON Preflight Checks

- Run `gongyu doctor --strict --json` with the same home and scope flags used for apply.
- Require exit code `0` and `summary.state: "converged"`.
- For ledger-backed work, confirm `ledger.valid: true` and `ledger.matrix_bytes > 0`.
- For worker dispatch, require `selection.runtime: "herdr"` and open a **Herdr GUI** terminal in your workspace.
- Before dispatching workers, confirm that `herdr-app ls` lists the terminal's `HC_TERMINAL_ID`.

### Prepare a Worker Worktree

Run this command from a trusted repository before you dispatch an isolated writer.

```sh
gongyu worktree add --repo . --branch feat/example --base HEAD
```

Choose a new branch and an unambiguous base. A ref such as `refs/heads/main` or a full commit ID identifies the base when a tag and branch share a name. You can pass a directory inside the main checkout or a linked worktree. Gongyu uses the supplied checkout's context to resolve the base. Submodules, bare repositories and their linked worktrees, and separate Git directories are unsupported.

Gongyu creates the checkout at `ROOT/REPO/SLUG`, using the main checkout's directory name for `REPO` and replacing each slash in the branch name with a dash for `SLUG`. It rejects nonportable branch names and collisions. The report gives the verified absolute path, branch, base, and full commit ID. Pass the path to `gongyu assign --worktree` and to the worker. Use `--json` for a structured report. Worktree creation requires Git on PATH and does not access the ledger.

The root comes from `worktrees.directory` in Herdr App's `settings.json`. Gongyu uses `~/.herdr/worktrees` when the settings file or directory option is absent or the directory is null. A configured directory must be absolute or start with `~` as its first path component. The effective home supplies the tilde expansion. `--home DIR` sets that home and ignores `HERDR_APP_HOME`. `--herdr-app-home DIR` takes precedence over `HERDR_APP_HOME` and the default app home `~/.config/herdr-app`.

Herdr checks in `gongyu doctor` now reject duplicate settings keys, nonfinite JSON values, and invalid worktree directories, including relative paths and outer whitespace. Fix the settings before creating a worktree. If Git fails during creation or verification, inspect the reported destination, registration, and branch before retrying. Git hooks and filters can run during checkout. Use a trusted, stable destination directory.

### Remove a Worker Worktree

After final acceptance and assessment, verify the task owns the checkout and branch. For a merged task, verify the merge, the PR head commit at merge, and that no open PR targets the branch. Exclude default, protected, release, and shared branches. Stop and remove the task-owned worker terminals before you run cleanup.

Run the command from inside the owning Herdr session and outside the target checkout. Use the dispatch home and the same Herdr worktree root you used for creation. Replace `PR_HEAD_OID` with the verified full lowercase commit ID.

```sh
gongyu worktree remove --repo . --branch feat/example --commit PR_HEAD_OID
```

Gongyu checks the local checkout, branch tip, index, and files, including ignored files. It refuses if the complete Herdr listing reports a live or finished terminal in the checkout or the ledger has an overlapping unassessed attempt. These checks establish local state. Task ownership, PR state, and remote branch cleanup require separate verification.

An unassessed attempt with an unverifiable worktree path also blocks cleanup. Verify the result of the named attempt before you assess it.

Git's ref listing omits dangling symbolic refs. Gongyu checks configured remote HEADs directly. With the files backend, it also inspects loose branch, remote HEAD, and worktree-private refs. Before a write in a reftable repository, Gongyu requires a clean, read-only Git connectivity check to detect refs omitted from the listing. Each connectivity check has a 120-second timeout. An unrelated broken ref or a failed connectivity check blocks the write. An unsupported backend blocks the command.

On macOS, ref comparisons assume Git's default Unicode precomposition, so inspect decomposed ref names by hand before cleanup when `core.precomposeunicode=false`.

Gongyu removes the clean checkout, then deletes its local branch only if the branch still points to the supplied commit. Use `--keep-branch` when the branch must stay, such as before a PR merges or after deciding to preserve a shadow branch. If the checkout is already absent, the same branch checks apply before branch deletion. If both are absent and the checks pass, the command succeeds without a change.

The home lock serializes cooperating Gongyu writers that use the same home. Git, Herdr, and other processes can still change state. Keep the target idle through cleanup. The two writes are not atomic. If cleanup fails after a write, inspect the reported paths, registration, and local ref.

### Assignment and Assessment

Run `gongyu role list` to choose a declared role. Run `gongyu harness list -v` to check the harness's default route and captured effort choices. For a new attempt, provide `--effort` and `--trust-level`. Use `default` for the harness default. If a value falls outside the harness's captured choices, a new assignment warns and records the supplied effort. Verify the effective value in the harness. New attempts use the configured route. An explicit `--route` must match it.

Use the same task ID across retries, including the exact ID of a legacy task. New task IDs and new attempt IDs must have no outer whitespace or control characters. Replay a stored assignment with its exact ID. Omitted identity fields such as route and effort keep the recorded values. A conflicting value fails.

Pass `--scope-clean true` or `--scope-clean false` on every new assessment, including corrections. You can still replay an exact historical assessment that omitted the flag.

An assessment correction must refer to the same task and binding. Guardrail breach assessments cannot be superseded. For `assess`, decisions that accept `--attempt-id`, and `log`, use the exact ID or a unique prefix of at least eight characters. Exact matches win. The compact terminal view of `status` displays full IDs when an eight-character prefix is shared, including by an assessed attempt. For full IDs on a terminal, use `-v` or `--json`. Redirected text shows full IDs by default.

From a Herdr terminal, run `gongyu status --terminals` during session recovery. For each unassessed assignment, Gongyu queries the current Herdr instance by the full attempt ID. At worker launch, pass `--label "gongyu.attempt=ATTEMPT_ID"` to `hc run`. Substitute the full ID returned by `gongyu assign` and pass the entire label value as one argument. Prefer generated IDs or choose custom IDs that are unique across your ledgers.

A `Herdr:` line shows one matching terminal, no labeled terminal, multiple matches, or an unavailable lookup. The existing `Terminal:` field shows the recorded ID. Verify the launch record, parent, and task scope before acting on a match. Assess each attempt manually. The query uses a read-only Herdr listing and runs only when `HC_TERMINAL_ID` is set and there are unassessed assignments. A normal `hc` invocation can wake a stopped core. Plain `gongyu status` reads only the ledger.

`assign` probes the harness CLI version for each new attempt. If the probe fails, pass `--harness-version` with the version number you observed, for example `1.2.3`. Exact replay returns the original version without probing.

```sh
# Register an attempt before launch (does not rebuild matrix.md; always pass --trust-level)
gongyu assign --task-id fix-retry --role implementation \
  --harness codex --model "<codex-primary-model>" --effort high \
  --mode primary --trust-level trusted --worktree "<worktree-path>"

# Score outcome after reading result + verifying git status --porcelain (rebuilds matrix.md)
# Optional correction/metric flags: --assessor <name> --reason "<why>" --evidence <path>
#   --target-rev <rev> --true-catches <n> --false-positives <n> --rework <n>
#   --elapsed-s <sec> --supersedes <assessment-id> --guardrail-breach --lesson "<text>"
gongyu assess --attempt-id "<attempt-id>" --outcome pass \
  --scope-clean true --rework 0 --lesson "Clean root-cause fix and regression test"
```

### Standing Worker Notes

Store recurring launch and verification checks in the local ledger. Use one note per harness and one per exact, case-sensitive model ID within that harness. Omit `--model` to set or clear the harness-wide note. Setting a note replaces the previous text for that target. A note must contain text and can contain up to 500 characters. Keep credentials out of notes. Gongyu warns when the model has no agent in that harness and still saves the note.

```sh
gongyu note set --harness codex --note "Review the diff against the assigned scope"
gongyu note set --harness codex --model "<model>" --note "Check the exit status of each test command"
gongyu note list --harness codex
gongyu note remove --harness codex --model "<model>"
```

`assign` and exact replays show the current matching notes. `status` shows them for each unassessed attempt. The harness-wide note comes first. The model-specific note applies across routes, efforts, and roles. Verify each listed check before recording an assessment. Listing notes is read-only. Note commands leave the Routing Matrix unchanged.

### Governance Decisions

Writing a grant, cooldown, or binding decision rebuilds `matrix.md` and requires `--actor`. Pass `--actor tech-lead` for routine governance. Pass `--actor owner` for owner overrides (`grant add`, owner `binding retire` exclusions, owner-excluded `binding retest`, or promoting a non-`qualified` row). Each binding decision requires `--attempt-id <id>` or `--harness <harness> --model "<model>" --role <role>` (plus matching `--route` and `--effort` when set) and a non-empty `--reason`.

The JSON decision receipt also includes `actor`, `target`, and `expires_at`. The target and expiry are null when they do not apply.

Match an existing binding exactly. The CLI trims and lowercases harness, route, and effort. If you omit the route in a decision tuple, Gongyu looks for an existing binding on the harness default route from `gongyu harness list`. If you omit effort, Gongyu looks for an existing binding with effort `default`. Check the current tuple and qualification with `gongyu matrix`. Use `gongyu role list` to check the role. Only an owner decision to retire or promote a primary can create a new binding. Supply the current route and effort explicitly with `--route` and `--effort` when creating the binding. Use `--effort default` to select the harness default. Check the receipt for the resolved binding and whether the CLI created it.

When a decision selects an existing binding or agent, you can use its stored identifiers, including legacy values. New bindings and route selectors for pool cooldowns must follow the current identifier rules.

For a binding cooldown, select an attempt or supply the binding tuple. For `--scope agent`, supply the full agent tuple. For `--scope pool`, supply the route. A pool on route `default` also requires the harness. A named pool matches all harnesses on that route, including agents created later. Use `gongyu status` to check active cooldowns and `gongyu matrix` to see affected bindings.

For a cooldown or grant, specify one future ISO 8601 time with `--expires-at` (UTC by default) or a positive whole duration with `--expires-in` (for example, `30m`, `2h`, or `1d`). Grants with more than 7 days remaining fold by category in the compact terminal view of `gongyu status`. Use `gongyu grant list` to list every active grant. Prefer a `<category>: <exact-target>` target for grants longer than 7 days.

```sh
# Temporary cooldown for a rate limit
gongyu cooldown add --actor tech-lead \
  --harness codex --model "<codex-primary-model>" --role implementation --effort high \
  --expires-in 30m --reason "Transient endpoint rate limit"

# Promote Primary (requires qualified state for --actor tech-lead; --actor owner accepts any state)
gongyu binding promote --actor tech-lead \
  --harness codex --model "<codex-primary-model>" --role implementation --effort high \
  --reason "3/3 clean passes with zero rework"

# Retest (accepts untested or retired rows only; requires --actor owner if owner_excluded=1)
gongyu binding retest --actor tech-lead \
  --harness copilot --model "<copilot-model>" --role code-review --effort high \
  --reason "Re-open trial after CLI update"

# Owner exclusion & already-confirmed delivery grant (--actor owner required)
gongyu binding retire --actor owner \
  --harness copilot --model "<copilot-model>" --role implementation --effort high \
  --reason "Owner excluded model from code writes"
gongyu grant add --actor owner \
  --target "merge OWNER/REPO#NN" \
  --expires-in 30m --reason "Owner approved scope and conditions in <run-dir>/plan.md"
```

Use `--evidence-ids` to cite assessment IDs from `gongyu log` in order. Confirm the active decision ID with `gongyu grant list` or `gongyu cooldown list`. Either actor can end an active cooldown or grant early. Use the same `--home`. Verify that the decision ID is absent from the matching list after revocation. The ledger preserves the original decision and appends the revocation.

```sh
gongyu grant list
gongyu grant revoke --actor tech-lead --decision-id "<decision-id>" --reason "No longer needed"
gongyu grant list
```

### Roles and Harness Settings

Run `gongyu role list` for current role definitions and verification methods. Use `gongyu role add` to declare a local role. Gongyu maintains its built-in definitions. If a packaged name collides with a local name, the catalog lists the collision and preserves the local entry. Existing attempts can still close. Choose a different name for new use.

Run `gongyu capability list` for the capability vocabulary. Run `gongyu harness list` for current harness settings. The database supplies the current values if they differ from the overlay. Report the drift. Record the [harness route](#harness-routes) or replace a capability set with the commands below. Repeat `--capability` for each name in the replacement set. Use `--clear-capabilities` to record an empty set. A matrix filter with multiple `--capability` flags requires all listed capabilities.

Follow the [harness-probe skill](../skills/harness-probe/SKILL.md) before recording or changing tags. View it with `gongyu show harness-probe`. With supported SQLite, `gongyu apply` synchronizes the built-in catalog in an existing valid ledger. The preview and check report the sync as a note. A stale catalog alone does not fail `--check`. `gongyu matrix --refresh` also synchronizes the catalog.

The owner registers an installed connector or MCP server with `gongyu capability add`. Use the `connector-` prefix followed by the service name. State the account scope and the writes the connector can perform in the description. Registration gives standing consent for reads and the non-destructive writes listed in the registration description within the registered account scope. Delivery actions still require owner authorization. Probe only registered connectors.

Scope connectors with the task. When a task combines outside content, private data, and outward action, split it or state the combination in the plan for owner approval. See the [lifecycle](permissions-and-safety.md#lifecycle).

```sh
gongyu role add accessibility-audit --definition "Inspect accessibility" --verification "Check against the acceptance criteria"
gongyu capability list
gongyu capability add connector-example --description "Read-only access to the Example test account"
gongyu harness set --harness codex --route default
gongyu harness set --harness codex --capability browser --capability image-input
gongyu harness list
gongyu matrix --capability browser --capability image-input
```

### Remove an Agent

Use `gongyu matrix --all-routes` to identify the exact agent tuple and `gongyu status` to check for unassessed attempts. Add `--dry-run` to preview the selected records and blockers without writing. The preview is a point-in-time read. Other writers can change the ledger before removal. Repeat the preview if the ledger changes. The owner can remove all of the agent's bindings. The CLI refuses removal when the agent has unassessed attempts, is a registered Tech Lead, or has history referenced by a surviving decision. After a verified database snapshot, Gongyu deletes the agent's history and rebuilds the matrix. Removing the last agent for a harness and model also deletes that model's note. Keep the archive path from the receipt.

The JSON preview includes `dry_run`, `agent`, `bindings`, `events`, `details`, `worker_notes`, `archive_directory`, and `matrix`. The archive directory is a planned location, not a created archive.

```sh
gongyu agent remove --harness codex --route default --model "<model>" --effort default \
  --actor owner --reason "Model withdrawn"
```
