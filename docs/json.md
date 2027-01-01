# JSON Reports

Pass `--json` to a command to read its report from stdout. The report is one compact JSON object on one line, followed by a newline. Gongyu escapes non-ASCII characters. Handled failures use JSON when `--json` appears anywhere in the arguments, including invalid invocations and retired command names. Help and version flags print text.

## Common Fields

| Field | Type | Meaning |
| --- | --- | --- |
| `schema_version` | integer | Report contract version, currently 5. The installation receipt and ledger schema have their own versions. |
| `command` | string or null | Full command path, such as `grant add`, `status`, or `matrix`. On usage errors, this is the command path Gongyu could identify, or null. |
| `version` | string | Gongyu release that produced the report. |
| `exit_code` | integer | Same value as the process exit code. |
| `next` | string, optional | Human-readable follow-up. |
| `error` | object, present on exit 1 or 2 | String fields `code`, `message`, and `hint`. Branch on the code, and show the message and hint to the operator. |

Exit code **0** means the command succeeded. Exit code **1** means a state or runtime failure, a diagnostic that needs attention, or pending changes under a check. Exit code **2** means an invalid invocation or an unknown asset or catalog name. When a command produces a diagnostic or preview with a nonzero exit code, the report includes its diagnostic fields alongside `error`.

Clients must accept additive keys within a version. Treat messages, hints, Markdown, and host paths as display strings. See the [upgrade table](advanced.md#upgrade-to-the-new-command-tree).

### Error Codes

| Exit | Codes | Meaning |
| --- | --- | --- |
| 2 | `invalid_usage`, `unknown_asset`, `unknown_role`, `unknown_capability` | Correct arguments or query the available names. |
| 1 | `io_error`, `database_error`, `operation_failed`, `invalid_ledger`, `unsupported_schema`, `archive_failed`, `unsupported_sqlite` | Inspect the reported system or database problem. See the upgrade instructions for an unsupported schema. An unsupported SQLite version requires a newer library for writes. |
| 1 | `not_converged`, `pending_changes` | Read the doctor diagnostics or the apply check plan. |
| 1 | `catalog_collision`, `identity_conflict`, `unknown_attempt`, `ambiguous_attempt`, `unknown_binding`, `unknown_agent`, `unknown_evidence` | The supplied identity conflicts with the ledger or cannot be resolved. |
| 1 | `invalid_correction`, `inactive_decision`, `decision_kind_mismatch`, `owner_required`, `invalid_state`, `primary_conflict`, `removal_blocked` | The current record, authority, or references prevent the requested change. |

### Follow-up Commands

Gongyu emits `next` in these cases. Text output shows the same step as `Next:`.

| Command and condition | Follow-up |
| --- | --- |
| `doctor` reports `fresh`, `needs-onboarding`, or `needs-apply` and has a follow-up | Preview the required apply, fix the overlay, or review the lead setup, according to the diagnosis. |
| `apply --dry-run` or `apply --check` reports pending changes and no blocking issues | Run apply after reviewing the plan. Resolve any reported overlay problems first. |
| `apply` completes | Run strict doctor to verify the installation, or correct the reported overlay problems and preview the changes. |
| A write with `apply` or `uninstall` produces a report with blocking issues | Resolve the issues, then preview the write. |
| `uninstall --dry-run` reports pending removals and no blocking issues | Run uninstall after reviewing the plan. |
| `status` reports unassessed assignments | Assess the oldest unassessed assignment in event order. The command includes its full attempt ID and placeholders for the required judgment flags. |
| `assign` records or replays an unassessed assignment | Assess that assignment after verifying its result. |

When `doctor` reports `needs-attention`, `error.hint` asks you to resolve the reported issues and rerun `doctor` to verify the fix. The command preserves explicit home and scope flags and `--strict` when supplied. Text output shows this instruction as `Hint:`.

## Installation and Assets

An action has string fields `group`, `path`, and `status`. A selection has a string array `harnesses`, a string `runtime`, and an `origin` object with a string value for each of `harnesses` and `runtime`. The fields `issues`, `legacy_manuals`, and `shadows` are string arrays where present.

Herdr launch actions use groups `herdr-programs` and `herdr-template`. A stale worker template appears as `remove` and counts toward apply's `planned_writes`. The same applies to verified removals of the previous probe skill, its links, and its directory. Apply combines launcher additions, changes, and removals into one file action. Removing a key from an existing file is an `update`. A launcher-key removal counts as one uninstall removal for the reported file. The file stays in place. Launcher ownership conflicts and worker scope violations appear in the `issues` string array of apply and doctor. With runtime `herdr`, doctor also includes them in `herdr.issues`.

In `apply --dry-run` and `apply --check`, `herdr-template` actions with status `create`, `update`, or `remove` can include `before_command` and `after_command`. Each is the literal single-line command string or null if that side has no template. An update can report the same string on both sides. If a command cannot be read from a template, the report omits that side's field and includes its path and cause in the optional `warnings` string array. These warnings do not affect the exit code.

| Command | Success or diagnostic fields |
| --- | --- |
| `show` | `assets` is an array of objects with string `id` and `description`. |
| `show ASSET` | String `id` and `content`. |
| `apply`, `apply --check`, `apply --dry-run` | `selection`, `actions`, `issues`, `legacy_manuals`, `overlay` with string `path` and `status`, `summary` with string `mode` and nonnegative integer `planned_writes`, and optional string arrays `notes` and `warnings`. Issues return 1. In check mode pending file actions also return 1. |
| `uninstall`, `uninstall --dry-run` | `actions`, `issues`, optional string array `warnings` for edited launch assets and launcher entries without a digest that are skipped, and `summary` with string `mode` and nonnegative integer `planned_removals`. |
| `doctor`, `doctor --strict` | `selection`, `actions`, `issues`, `legacy_manuals`, `shadows`, and the diagnostic fields below. Ordinary doctor returns 1 for `needs-attention`. Strict doctor returns 1 for any state other than `converged`. |

Apply notes are informational. The preview and check report planned catalog synchronization for an existing valid ledger and the v2 to v3 migration when applicable. On SQLite older than 3.27, apply reports that it skips that sync. Sync does not contribute to `planned_writes` or the check exit code.

Uninstall failures without a diagnostic plan return only the common fields and `error`. This includes usage errors (exit 2) and runtime exceptions such as an unavailable installation lock (exit 1). A diagnostic plan with blocking issues returns exit 1 and includes its plan fields alongside `error`.

Doctor diagnostic objects:

- `host` has string `os`, `arch`, and `python`, boolean `python_ok`, and integer (0 or 1) or null `windows_developer_mode`.
- `clis` maps tool names to objects with boolean `installed`, string or null `path` and `version`, and optional string `version_error`.
- With `--probe-versions`, installed registry harnesses use the same probe as the ledger. Doctor gives the Codex version probe a temporary `CODEX_HOME` outside the effective home. The `version` is canonical, for example `0.177.4` for a Codex version banner. A failed probe leaves `version` null and reports `version_error`. The non-registry tools (`hc` and `herdr-app`) keep the first-line version report.
- With `--probe-versions`, each registry harness has a `clis.<name>.acceptances` array. Each object represents the highest acceptance ID for its route and launch mode. It contains integer `id`, strings `route`, `launch_mode`, `result`, `harness_version`, and `created_at`, and boolean `verified`. Verification requires a passing result and a successful probe matching the recorded version. A missing or invalid ledger yields empty arrays. Acceptance does not affect `summary.state` or the exit code.
- With `--probe-versions`, each registry harness also has `current_route` (string, or null if the settings are unreadable) and `route_verified`. This object contains boolean `worker` and, for lead-capable harnesses, boolean `lead`. A mode is true only when its latest acceptance on the current route is verified. The optional string `route_hint` suggests running `harness-probe` for modes without a verified result on a known route. These fields do not change convergence.
- `overlay` has string `path` and `status`. The status is `ok`, `missing`, `unverified`, `unresolved-placeholders`, or `invalid-sections`.
- `overlay.problems` is an array of objects with string `reason` and `text`, and integer `line`. A legacy heading problem also has a string `migration_command`.
- `overlay.warnings` is a string array. It covers size, tables, legacy delegation wording, and content outside a listed entry under Owner-Approved Deviations. Warnings do not block strict doctor. `overlay.deviations` is an array of objects with integer `line` and string `text`. Line numbers are one-based.
- `leads` is an array of registered agent objects in harness registry order. An empty array indicates no registrations or an unreadable ledger. Check `ledger.error`.
- `lead_problems` is an array of objects with string `message` and string `harness` (null for a global problem). A lead on a different route from its harness requires registration again with `lead set`. An empty lead list or any lead problem requires onboarding unless a higher-priority state applies. A missing selected CLI remains a blocking issue.
- `launch_commands` appears only when converged. It maps each registered harness name to a command string. Use the owner's choice of harness. No entry is the default.
- `legacy_suggestions` is an array of objects with string `path` and `command`. A legacy heading suggestion also has integer `line`. Doctor suggests removal only for a dispatch log with the exact old scaffold. It suggests moving other dispatch logs into the runs directory for the owner to preserve.
- `runtime_session` has boolean `in_herdr_session` and string or null `terminal_id`. With runtime `none`, `herdr` is null. With runtime `herdr`, it contains string arrays `issues` and `warnings`. Missing or stale managed launch assets appear as pending actions and block convergence. Unowned collisions and missing or misplaced worker launch guards in independent templates appear in `issues` and block convergence. Unverifiable commands in independent templates appear in `warnings` and do not change the status or `--strict` exit code.
- `ledger` has boolean `exists` and `valid`, integer `open_attempts`, `active_decisions`, and `matrix_bytes`, and optional string `error`. The `ledger.open_attempts` field counts unassessed attempts. With `--probe-versions`, an unreadable acceptance history sets `ledger.valid` to false without changing `summary.state` or the strict exit code.
- `permissions` reports the shared settings baseline for the selected harnesses. `warnings` is a string array. `not_inspected` maps harness names to display strings for skipped checks. `issues` is an array of blocking findings with string `harness`, `path`, `code`, and `message`. The top-level `issues` also contains each permission finding's message. Codes `missing_file`, `missing_deny`, and `unsupported` include a string `snippet` to review with the owner. Code `unreadable_file` also includes a snippet except for Codex `config.toml`, which has no reference snippet. An absent Codex `config.toml` produces no issue. A Codex probe without sufficient forbidden prefix evidence reports `missing_deny`. Code `unsupported` means the Codex checker rejected the rules set. Doctor uses the offending file as `path` and adds a one-based integer `line` when that information is available. Code `unverifiable` means doctor could not obtain a usable Codex checker result. Its message gives the recovery step. Code `unacknowledged_mode` includes the exact ledger `target` and a shell `command` template to use after owner approval. These are static checks. See [the shared permission baseline](permissions-and-safety.md#shared-permission-baseline-in-doctor).
- `summary` has boolean `converged` and string `state` with one of `fresh`, `needs-onboarding`, `needs-apply`, `needs-attention`, or `converged`.

## Routing and Settings

Successful variants return exit 0. State and usage failures use the common error object. Unless a field is marked optional or nullable, it is present and non-null.

An **agent** contains string `harness`, `route`, `model`, and `effort`. A **binding** adds string `role` to the agent fields. An event receipt ID is a positive integer. IDs in ordered arrays retain the order of the supporting evidence.

A **note** contains strings `harness`, `note`, and `updated_at` (UTC), plus a string `model` or null for a harness-wide note. Assignment note arrays contain current matches, with the harness-wide note first and the exact model match second. An assignment with no matching notes has an empty array.

A **worker** contains strings `harness`, `model`, and `effort`, and a string or null `permission_mode`. A null mode selects the generated worker default for the harness. For Claude and Antigravity, the generated default is `auto`. Antigravity `inherit` omits the mode flag. `worker list` includes a non-blocking `warnings` array when registered Claude workers still have legacy `dontAsk` modes. The worker array is ordered by harness, model, and effort. A missing ledger or worker table yields an empty array.

| Command | Success fields |
| --- | --- |
| `assign` | `assignment` has binding fields and string `attempt_id`, `task_id`, `created_at`, `mode`, `trust_level`, `harness_version`, `reason`, `brief`, `terminal_id`, and `worktree`. The CLI probes `harness_version` for new attempts. If the probe fails, it returns `invalid_state`. Pass a nonblank `--harness-version` with the version number you observed, for example `1.2.3`. The `reason`, `brief`, `terminal_id`, and `worktree` can be empty. Exact replay returns the original assignment without probing. The top-level `notes` array reflects current notes on both new attempts and replays. |
| `assess` | Integer `assessment_id`, string `attempt_id` and `state`. New assessments require `--scope-clean true\|false`. An exact replay, including a historical assessment with unknown scope, reports the state at the original event. |
| `grant add`, `grant revoke`, `cooldown add`, `cooldown revoke`, `binding promote`, `binding clear-primary`, `binding retire`, `binding retest` | Requires `--actor owner\|tech-lead`. Integer `decision_id`, strings `action` and `actor`, string or null `attempt_id`, binding or null `binding`, and boolean `binding_created`. String or null `target` is the exact grant target. String or null `expires_at` is the resolved UTC expiry for a grant or cooldown. A revoke adds integer `revoked_decision_id`. Revoking an active decision of the other kind returns exit code 1 and `decision_kind_mismatch`. An inactive ID returns `inactive_decision`. A cooldown adds string `scope` with value `binding`, `agent`, or `pool`. An agent or pool cooldown also includes its target in `agent` or `pool`. A pool has string `route` and string or null `harness`. |
| `matrix` | String `routes` (`current` by default, `all` with `--all-routes`), string `markdown`, and array `rows`. Each row contains the binding fields, string `state`, string or null `last_verified_at`, and booleans `active`, `cooldown`, `is_primary`, `owner_excluded`, and `reverify`. The `roles` array gives `name`, `definition`, and `verification` for each role in the rows or the explicitly filtered role. The `capabilities` object maps each harness in the rows to its current array of tags. |
| `status` | `assignments` has objects with string `attempt_id`, `task_id`, `role`, `mode`, `trust_level`, `terminal_id`, `worktree`, and `created_at`, plus an `agent` object and a `notes` array. With `--terminals`, each assignment also has a [terminal observation](#terminal-observations). `decisions` holds active decision objects. |
| `worktree add` | String `path` (absolute host path), `branch` (new local branch), `base` (supplied ref or object ID), and `commit` (verified full commit object ID). |
| `worktree remove` | Strings `path` (absolute host path), `branch` (local branch), and `commit` (verified full commit object ID). `worktree` is `removed` or `absent`. `branch_ref` is `deleted`, `absent`, or `kept`. `kept` means the branch existed and `--keep-branch` was set. |
| `grant list` / `cooldown list` | Array `decisions` with every active decision of the requested kind, in ascending ID order. Each decision has its full integer `decision_id`. |
| `note set` | Saved `note`, boolean `known_model`, and string or null `suggestion`. `known_model` is true for a harness-wide note or an exact model in the harness's agent records. `suggestion` contains a close model ID from that harness when one is available for an unknown model. |
| `note list` | Array `notes`, ordered by harness and then model with harness-wide notes first within each harness. A missing ledger or notes table yields an empty array. |
| `note remove` | Object `target` with string `harness` and string or null `model`. Boolean `removed` reports whether a note was deleted. |
| `log` | `assignments`, `assessments`, `transitions`, and `decisions` are arrays. Each array is ordered by descending event ID. The limit applies across the arrays. |
| `role list` / `role add NAME` | Array `roles` or object `role`. Each role has string `name`, `definition`, and `verification`, and boolean `builtin`. |
| `acceptance add` | Object `acceptance` contains integer `id` and strings `harness`, `harness_version`, `route`, `launch_mode` (`worker` or `lead`), `result` (`pass` or `fail`), `report`, `actor` (`owner` or `tech-lead`), and `created_at` (UTC). A required probe failure, a version mismatch on a pass, or `--launch-mode lead` for a worker-only harness returns `invalid_state`. |
| `acceptance list` | Array `acceptances` contains the same objects in descending ID order. The optional `--harness` selects one harness. A missing ledger yields an empty array. |
| `agent remove` | `agent` and string `actor`, `reason`, and `archive`. The archive is the verified pre-delete snapshot. |
| `agent remove --dry-run` | Boolean `dry_run` is true. `agent`, arrays `bindings`, `events`, and `worker_notes`, and object `details` identify the records selected for removal. `details` contains arrays `assignments`, `assessments`, `transitions`, `decisions`, and `decision_evidence`. Strings `archive_directory` and `matrix` are planned paths. The preview does not create an archive or modify the ledger. |
| `agent show` | Array `cards` in ascending effort order. See [Agent cards](#agent-cards). |
| `harness list` | Array `harnesses` of settings in registry order. |
| `lead list` | Array `leads` in registry order. |
| `worker list` | Array `workers`. Includes a `warnings` string array when legacy Claude `dontAsk` workers remain registered. |
| `lead set` / `lead remove` | Array `leads` after the change. Both require `--actor owner`. Adding an unselected or worker-only harness or removing an absent registration returns `invalid_state`. |
| `worker add` / `worker remove` | Array `workers` after the change. Adding a worker without an installation receipt that selects its harness returns `invalid_state`. Duplicate additions, template filename collisions, and unknown removals also return `invalid_state`. |
| `harness set` | Object `settings` for the updated harness. A route change adds a `warnings` string array with a reminder to probe again. |
| `capability list` / `capability add NAME` | Array `capabilities` or object `capability`. Each capability has string `name` and `description`, and boolean `builtin`. |

In the current-route view, each row matches its harness's configured route, or `default` when no route is configured. `--all-routes` with `--capability` returns exit code 2 and `invalid_usage`. `--role` applies in either view. Zero matches return an empty array and exit code 0.

A matrix row has `active: true` when its binding has at least one unassessed attempt. The Markdown display shows the `open` flag for the same condition. It displays these flags when the corresponding JSON fields are true.

| Matrix row field | Markdown flag in `matrix.md` |
| --- | --- |
| `is_primary` | `primary` |
| `active` | `open` |
| `reverify` | `reverify` |
| `cooldown` | `cooldown` |
| `owner_excluded` | `excluded` |

Each harness has one route per machine. The owner configures the channel in the harness. `harness set` records its name as `default_route`. Two simultaneous channels for one harness are unsupported. A different explicit route returns `invalid_usage` for new assignments, new bindings, lead registrations, and acceptance records. Exact replays and existing bindings retain their recorded routes.

Settings have string `harness` and `default_route`, a string array `capabilities`, and boolean `can_lead`. The `launch_guards` object has booleans `nested_delegation` and `hc_lifecycle` for the verified worker launch guards in the registry. `hc_lifecycle` covers only `hc exec` and `hc send --force`. Role and capability lists include boolean `collision: true` on local entries that share a packaged name. With an existing ledger, these lists reflect its stored catalog. A successful `apply` synchronizes built-in entries when the linked SQLite supports ledger writes. Ledger writes also synchronize them. A missing ledger gives `status` and `log` empty arrays with `missing: true`. Matrix rows and the decision lists are empty. The catalog lists return packaged built-ins. `harness list` returns default settings, and `lead list` and `worker list` return empty arrays. These reads do not create files.

Settings include `worker_permission_modes` as a string array. An empty array means the harness has no Gongyu worker mode option. The `effort_choices` field is either a string array that contains `default` and the values from captured help, or null when no choices have been verified. A new assignment, lead selection, or decision that creates a binding can include a `warnings` string array when the supplied effort falls outside the captured choices. A new worker registration returns `invalid_usage` in that case.

An undeclared `--role` on `matrix` or `log` returns exit code 2 and `unknown_role`.

### Terminal observations

`assignments[].terminal` appears only with `status --terminals`. It describes a read-only query to Herdr for a label that matches the full attempt ID.

- `lookup` is `found` for one match, `none` for zero matches, `ambiguous` for multiple matches, or `unavailable` if the lookup could not be completed.
- On `found`, `address` is a string and `state` is `live` or `finished`. `parent`, `status`, and `reason` are strings or null. `status` preserves Herdr's program-reported value for a live terminal. `exit_code` is an integer or null. A finished terminal can have a `reason` and no exit code. These fields are all null for other lookup values.
- `error` is null unless `lookup` is `unavailable`. Its values are `outside_herdr`, `hc_not_found`, `timeout`, `exec_failed`, `exit_N` (the nonzero process exit status), `bad_response`, `output_too_large`, and `budget` (lookup time budget exhausted). A lookup failure leaves the command's exit code unchanged.

### Agent cards

Select an exact attempt or a unique attempt prefix with `--attempt-id`. Alternatively, supply `--harness` and `--model`. The route defaults to the configured harness route. Omit `--effort` to get one card per matching effort. A missing agent returns `unknown_agent`. Use `worker list` for worker-only registrations.

- `identity` is the exact agent object. Boolean `is_lead` identifies a registered Tech Lead. String `launcher_key` is the expected Herdr key or null if none applies.
- `worker` is null or the matching worker object with `shared_across_routes: true` and string `template_name` (expected filename).
- `bindings` contains the matrix fields for each role, excluding the repeated identity. Each binding adds `assessments`, the five most recent non-superseded assessment events or fewer, newest first.
- `notes` includes harness and model notes. `settings` contains the harness settings from `harness list`, or null for an unrecognized historical harness.
- `acceptances` contains the latest recorded result per launch mode for the exact harness and route. Each item has `id`, `harness`, `route`, `launch_mode`, `result`, `harness_version`, and `created_at`. Use `doctor --probe-versions` for current verification and live asset checks.
- `decisions` contains active grants linked to the agent's bindings and active binding, agent, and pool cooldowns. Named pools span harnesses. The `default` pool matches only the same harness.

### Event Objects

Each log event and each open decision has integer `event_id`, string `created_at`, and string or null `attempt_id` and `task_id`. Timestamps written by Gongyu use UTC ISO 8601 with six fractional digits.

- Log assignments have binding fields and strings `mode` and `trust_level`.
- Log assessments have integer `assessment_id`, strings `outcome`, `assessor`, `reason`, and `lesson`, and integer or null `supersedes`. They include boolean or null `scope_clean` and boolean `guardrail_breach`.
- Log transitions have binding fields, strings `from_state` and `to_state`, and integer `cause`. They report what changed at the cause receipt. Later corrections can change the recomputed state.
- Decisions have integer `decision_id`, strings `action`, `actor`, and `reason`, nullable string binding fields, string or null `target` and `expires_at`, and integer array `evidence_ids`. An agent cooldown has agent fields with null role. A pool has its target in `pool`; a cooldown or its revoke has `scope`. A grant or cooldown includes string `status` with value `active`, `expired`, or `revoked`. A revoked decision includes integer `revoked_by`. A revoke includes integer `revoked_decision_id` and presents the original decision's target and assignment context when available.
