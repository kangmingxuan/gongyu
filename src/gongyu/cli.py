"""Command-line interface for Gongyu."""

import argparse
import json
import sqlite3
import sys
from contextlib import nullcontext
from difflib import get_close_matches
from pathlib import Path

from . import (
    __version__, apply, assets, doctor, harnesses, ledger, ledger_values, terminal_activity, uninstall, worktree,
    worktree_remove,
)
from .guidance import follow, next_step, usage_hint
from .paths import Homes, absolute, installation_lock
from .scope import HARNESSES, Scope, UsageError, harness_list


class Parser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        if sys.version_info >= (3, 14):
            kwargs["color"] = False
        super().__init__(*args, allow_abbrev=False, **kwargs)
        self.commands = {}
        self.suggestions = None

    def add_subparsers(self, **kwargs):
        group = super().add_subparsers(**kwargs)
        self.commands = group.choices
        return group

    def _check_value(self, action, value):
        # Use argparse's converted value and choices without parsing localized error text.
        try:
            super()._check_value(action, value)
        except argparse.ArgumentError:
            self.suggestions = get_close_matches(value, action.choices, n=1)
            raise

    def error(self, message):
        raise UsageError(message)


def command(parsers, name, description, example, *, summary=None):
    return parsers.add_parser(name, help=summary or description, description=description, epilog="Example: gongyu " + example)


def output_options(parser, *, verbose=False):
    parser.add_argument("--json", action="store_true", help="Write a UTF-8 JSON report.")
    parser.add_argument("--no-color", action="store_true", help="Disable terminal styling. NO_COLOR also disables styling.")
    if verbose:
        parser.add_argument("-v", "--verbose", action="store_true", help=verbose if isinstance(verbose, str) else "Show full paths and individual records.")


def ledger_options(parser, *, verbose=False):
    parser.add_argument("--home", metavar="DIR", help="Use the ledger under DIR/.agents/local (default: user home).")
    output_options(parser, verbose=verbose)


def harness_option(parser, *, required=False):
    # Redact before normalization so invalid choices retain no case-sensitive credential markers.
    parser.add_argument("--harness", type=lambda value: ledger.redact(value).strip().lower(),
                        choices=HARNESSES, required=required, help="Supported agent CLI.")


def operations(commands, name, description, example):
    group = command(commands, name, description, example)
    return group.add_subparsers(dest="operation", required=True)


def catalog_parser(commands, name, fields):
    ops = operations(commands, name, f"List or add a {name}.", f"{name} list")
    listing = command(ops, "list", f"List the {name} catalog.", f"{name} list")
    example = " ".join(f"--{field} 'Example {field}'" for field in fields)
    add = command(ops, "add", f"Add a local {name}.", f"{name} add custom {example}")
    add.add_argument("name", metavar="NAME", help=f"Local {name} name.")
    for field in fields:
        add.add_argument("--" + field, required=True, metavar="TEXT", help=f"Required {field}.")
    for sub in (listing, add):
        ledger_options(sub)


def settings_parser(commands):
    ops = operations(commands, "harness", "Inspect and edit local harness settings.", "harness list")
    listing = command(ops, "list", "Show configured routes and capabilities.", "harness list -v")
    ledger_options(listing, verbose="Show launch guards, permission modes, and effort choices.")
    setting = command(ops, "set", "Record a configured harness route or replace its capability set. "
                      "Configure the channel in the harness first. Two simultaneous channels for one harness are unsupported.",
                      "harness set --harness codex --route default --capability browser --capability image-input")
    ledger_options(setting)
    harness_option(setting, required=True)
    setting.add_argument("--route", metavar="ROUTE", help="Channel name. Does not change launch arguments.")
    caps = setting.add_mutually_exclusive_group()
    caps.add_argument("--capability", action="append", metavar="NAME", help="Repeat to supply the full capability set.")
    caps.add_argument("--clear-capabilities", action="store_true", help="Replace the capability set with an empty set.")

    ops = operations(commands, "lead", "Manage registered Tech Leads. No lead is the default.", "lead set --help")
    listing = command(ops, "list", "Show registered Tech Leads.", "lead list")
    setting = command(ops, "set", "Register or replace the Tech Lead for one installed harness.",
                      "lead set --harness codex --model example --effort default --actor owner")
    remove = command(ops, "remove", "Remove a Tech Lead registration and keep the agent.",
                     "lead remove --harness codex --actor owner")
    for sub in (listing, setting, remove):
        ledger_options(sub)
        if sub is not listing:
            harness_option(sub, required=True)
            sub.add_argument("--actor", choices=("owner", "tech-lead"), required=True, help="Requires owner authority.")
    setting.add_argument("--route", metavar="ROUTE", help="Must match the configured harness route if supplied.")
    setting.add_argument("--model", required=True, help="Exact model to launch.")
    setting.add_argument("--effort", required=True, help=harnesses.EFFORT_HELP)

    ops = operations(commands, "worker", "Manage the worker list used for Herdr templates.", "worker list")
    ledger_options(command(ops, "list", "Show registered Herdr workers.", "worker list"))
    for operation in ("add", "remove"):
        edit = command(ops, operation, f"{operation.capitalize()} a worker launch identity.",
                       f"worker {operation} --harness codex --model example --effort default")
        ledger_options(edit)
        harness_option(edit, required=True)
        edit.add_argument("--model", required=True, help="Exact model to launch.")
        edit.add_argument("--effort", required=True, help=harnesses.EFFORT_HELP)
        if operation == "add":
            modes = " ".join(f"{key}: {', '.join(values)}." for key, values in harnesses.WORKER_PERMISSION_MODES.items())
            edit.add_argument("--permission-mode", metavar="MODE", help=modes)

    acceptance_parser(commands)
    note_parser(commands)
    catalog_parser(commands, "role", ("definition", "verification"))
    catalog_parser(commands, "capability", ("description",))


def acceptance_parser(subs):
    ops = operations(subs, "acceptance", "Record or list supervised harness drills.", "acceptance list")
    record = command(ops, "add", "Append a harness acceptance result.",
                     "acceptance add --harness codex --launch-mode worker --result pass --report drill.md")
    listing = command(ops, "list", "List acceptance records, newest first.", "acceptance list --harness codex")
    for sub in (record, listing):
        ledger_options(sub)
        harness_option(sub, required=sub is record)
    record.add_argument("--launch-mode", required=True, choices=ledger_values.ACCEPTANCE_MODES, help="Mode used in the drill.")
    record.add_argument("--result", required=True, choices=ledger_values.ACCEPTANCE_RESULTS, help="Observed drill result.")
    record.add_argument("--report", required=True, help="Path or reference to the drill evidence.")
    record.add_argument("--route", help="Must match the configured harness route if supplied.")
    record.add_argument("--actor", choices=("owner", "tech-lead"), default="tech-lead", help="Who recorded the result.")
    record.add_argument("--harness-version", help="Version tested (default: probe). A pass requires an installed match.")


def note_parser(subs):
    ops = operations(subs, "note", "Manage local standing worker notes.", "note list")
    listing = command(ops, "list", "List standing worker notes.", "note list --harness codex")
    setting = command(ops, "set", "Set or replace a standing worker note.",
                      "note set --harness codex --model example --note 'Check test output'")
    clearing = command(ops, "remove", "Remove a standing worker note.",
                       "note remove --harness codex --model example")
    for sub in (listing, setting, clearing):
        ledger_options(sub)
        harness_option(sub, required=sub is not listing)
        if sub is not listing:
            sub.add_argument("--model", help="Exact model ID. Omit for a harness-wide note.")
    setting.add_argument("--note", required=True, metavar="TEXT", help=f"Check text (up to {ledger.NOTE_LIMIT} characters).")


ATTEMPT_HELP = f"Exact attempt ID or a unique prefix of at least {ledger.MIN_PREFIX} characters."


def binding_options(parser, *, assign=False):
    parser.add_argument("--attempt-id", help="Create or replay this ID (default: generate one)." if assign else ATTEMPT_HELP)
    parser.add_argument("--role", required=assign, help="Role in the agent binding.")
    harness_option(parser, required=assign)
    parser.add_argument("--model", required=assign, help="Exact model ID in the agent binding.")
    parser.add_argument("--route", help="New attempts must use the configured route. Exact replays keep the recorded route." if assign
                        else "Use the configured route to create a binding. Omit to look up a binding on the configured route.")
    parser.add_argument("--effort", help="Required for a new attempt. " + harnesses.EFFORT_HELP if assign
                        else "Reasoning effort. Required to create a binding. Omit to match an existing default-effort binding.")


def daily_parser(commands):
    opened = command(commands, "status", "Show unassessed assignments and active grants and cooldowns. "
                     "On a terminal, grants with more than 7 days remaining fold unless you use -v.", "status -v",
                     summary="Show open attempts, grants, and cooldowns.")
    opened.add_argument("--terminals", action="store_true",
                        help="Contact Herdr for a read-only listing of terminals labeled with unassessed attempt IDs.")
    matrix = command(commands, "matrix", "Show the routing matrix for current routes without writing by default.",
                     "matrix --role code-review")
    assign = command(commands, "assign", "Record an assignment or replay its attempt ID.",
                     "assign --task-id docs-1 --role code-review --harness codex --model example --effort default --trust-level trusted")
    assess = command(commands, "assess", "Record assessment evidence for an assignment.",
                     "assess --attempt-id ATTEMPT --outcome pass --scope-clean true")
    log = command(commands, "log", "Read recent assignments, assessments, decisions, and state transitions.", "log --task-id docs-1")
    for sub in (assign, assess, matrix, opened, log):
        ledger_options(sub, verbose={matrix: "Show routes.", opened: "Show full IDs, expiry, evidence, reasons, worktrees, and timestamps.",
                                     log: "Show full reasons and details."}.get(sub, False))
    binding_options(assign, assign=True)
    assign.add_argument("--task-id", required=True, help="Required task identifier, shared across retries.")
    assign.add_argument("--mode", choices=ledger_values.ATTEMPT_MODES,
                        help="Assignment mode (default: primary).")
    assign.add_argument("--trust-level", choices=ledger_values.TRUST_LEVELS,
                        help="Required for new attempts. Omit on exact replay to keep the stored level.")
    assign.add_argument("--harness-version", help="Manually observed CLI version. Omit to probe on new attempts.")
    for name, help_text in (("brief", "Assignment brief reference."), ("reason", "Reason for this assignment."),
                            ("terminal-id", "Worker terminal ID."), ("worktree", "Worker checkout path.")):
        assign.add_argument("--" + name, default="", help=help_text)
    assess.add_argument("--attempt-id", required=True, help=ATTEMPT_HELP)
    assess.add_argument("--outcome", choices=(*ledger_values.OUTCOMES, ledger_values.OUTCOME_ALIAS), required=True,
                        help="Required assessment result. Store material-failure as material_failure.")
    assess.add_argument("--assessor", default="tech-lead", help="Who assessed the work (default: tech-lead).")
    for name, help_text in (("reason", "Reason for this outcome."), ("evidence", "Supporting evidence reference."),
                            ("target-rev", "Revision assessed."), ("lesson", "Lesson to retain (up to 160 characters).")):
        assess.add_argument("--" + name, default="", help=help_text)
    for name, label in (("true-catches", "Confirmed findings"), ("false-positives", "Incorrect findings"), ("rework", "Rework count")):
        assess.add_argument("--" + name, type=int, default=0, help=label + " (nonnegative, default: 0).")
    assess.add_argument("--scope-clean", choices=("true", "false"), help="Whether work stayed within scope. Required for new assessments.")
    assess.add_argument("--elapsed-s", type=float, help="Elapsed time in seconds (nonnegative).")
    assess.add_argument("--supersedes", type=int, help="Previous assessment ID for the same task and binding.")
    assess.add_argument("--guardrail-breach", action="store_true", help="Record a breach and retire the binding.")
    matrix.add_argument("--role", help="Filter output to one role (default: all roles).")
    route_filter = matrix.add_mutually_exclusive_group()
    route_filter.add_argument("--all-routes", action="store_true", help="Include rows on historical routes.")
    route_filter.add_argument("--capability", action="append", metavar="NAME",
                              help="Require a capability on the current route. Repeat to require all listed capabilities.")
    matrix.add_argument("--refresh", action="store_true", help="Rewrite matrix.md for all roles on current routes.")
    log.add_argument("--task-id", help="Filter events by exact task ID.")
    log.add_argument("--attempt-id", help=ATTEMPT_HELP)
    log.add_argument("--role", help="Filter events by role.")
    log.add_argument("--limit", type=int, default=20, metavar="N", help="Show the latest N events (positive, default: 20).")



def decision_options(parser, action):
    ledger_options(parser)
    parser.set_defaults(action=action, attempt_id=None, role=None, harness=None, model=None, route=None, effort=None,
                        target=None, decision_id=None, expires_at=None, expires_in=None, evidence_ids=None, scope=None)
    parser.add_argument("--reason", required=True, help="Required reason for this decision.")
    parser.add_argument("--actor", choices=("owner", "tech-lead"), required=True,
                        help="Requires owner authority." if action == "approve-grant" else "Decision maker.")
    if action == "revoke":
        parser.add_argument("--decision-id", type=int, required=True, help="Active ID from the corresponding list command.")
        return
    binding_options(parser)
    parser.add_argument("--evidence-ids", help="Comma-separated assessment IDs supporting the decision.")
    if action in ("approve-grant", "cooldown"):
        expiry = parser.add_mutually_exclusive_group(required=True)
        expiry.add_argument("--expires-at", help="Future ISO 8601 time (default time zone: UTC).")
        expiry.add_argument("--expires-in", metavar="DURATION", help="Positive whole minutes, hours or days (30m, 2h, 7d).")


def decisions_parser(commands):
    for name, action, selector in (("grant", "approve-grant", "--target 'Read evidence'"),
                                   ("cooldown", "cooldown", "--attempt-id ATTEMPT")):
        ops = operations(commands, name, f"List, add, or revoke a {name}.", f"{name} list")
        ledger_options(command(ops, "list", f"List all active {name}s.", f"{name} list"))
        add = command(ops, "add", f"Record a {name} with an expiry.",
                      f"{name} add {selector} --expires-in 1h --actor owner --reason 'Approved scope'")
        decision_options(add, action)
        if name == "grant":
            add.add_argument("--target", required=True, help="Exact grant target.")
        else:
            add.add_argument("--scope", choices=ledger_values.COOLDOWN_SCOPES, help="Cooldown scope (default: binding).")
        revoke = command(ops, "revoke", f"Revoke an active {name} by ID.",
                         f"{name} revoke --decision-id 123 --actor tech-lead --reason 'No longer needed'")
        decision_options(revoke, "revoke")

    ops = operations(commands, "binding", "Record a routing decision for an agent binding.", "binding promote --help")
    for operation, action, description in (
            ("promote", "promote-primary", "Promote a binding to primary."),
            ("clear-primary", "clear-primary", "Clear a binding's primary status."),
            ("retire", "retire", "Retire a binding."),
            ("retest", "retest", "Mark an untested or retired binding for retest.")):
        edit = command(ops, operation, description,
                       f"binding {operation} --attempt-id ATTEMPT --actor owner --reason 'Review outcome'")
        decision_options(edit, action)

    ops = operations(commands, "agent", "Inspect or remove an agent.", "agent show --help")
    agent = command(ops, "show", "Read agent cards by attempt ID or by harness and model.",
                    "agent show --harness codex --model example")
    ledger_options(agent)
    harness_option(agent)
    agent.add_argument("--model", help="Exact model ID.")
    agent.add_argument("--route", help="Provider route (default: configured harness route).")
    agent.add_argument("--effort", help="Exact effort (default: all matching efforts).")
    agent.add_argument("--attempt-id", help=ATTEMPT_HELP)
    remove = command(ops, "remove", "Archive and delete an agent and its owned routing history.",
                     "agent remove --harness codex --route default --model example --effort default "
                     "--actor owner --reason 'Model withdrawn'")
    ledger_options(remove)
    remove.add_argument("--dry-run", action="store_true", help="Preview the removal without writing.")
    harness_option(remove, required=True)
    for name in ("route", "model", "effort"):
        remove.add_argument("--" + name, required=True, help=f"Exact agent {name}.")
    remove.add_argument("--actor", required=True, choices=("owner",), help="Removal requires owner authorization.")
    remove.add_argument("--reason", required=True, help="Reason for removal.")


COMMAND_GROUPS = {
    "Daily": ("status", "matrix", "assign", "assess", "log", "worktree"),
    "Decisions": ("grant", "cooldown", "binding", "agent"),
    "Settings": ("harness", "acceptance", "lead", "worker", "note", "role", "capability"),
    "Install": ("doctor", "apply", "uninstall", "show"),
}
INSTALL_COMMANDS = COMMAND_GROUPS["Install"]


def make_parser():
    groups = "\n".join(f"  {label:<10} {', '.join(names)}" for label, names in COMMAND_GROUPS.items())
    parser = Parser(prog="gongyu", usage="%(prog)s [-h] [-V] COMMAND ...",
                    description="Install Tech Lead roles and track local routing decisions.",
                    formatter_class=argparse.RawDescriptionHelpFormatter,
                    epilog=f"Commands:\n{groups}\n\nExample: gongyu show docs/setup.md")
    parser.add_argument("-V", "--version", action="version", version=f"gongyu {__version__}")
    commands = parser.add_subparsers(dest="command", metavar="COMMAND", help=argparse.SUPPRESS)
    diag = command(commands, "doctor", "Inspect the host and report convergence. Return 1 on needs-attention.",
                   "doctor --strict")
    install = command(commands, "apply", "Plan or apply the selected installation.", "apply --dry-run")
    remove = command(commands, "uninstall", "Remove verified Gongyu files and links.", "uninstall --dry-run")
    show = command(commands, "show", "List or print packaged assets.", "show docs/setup.md")
    for sub in (diag, install, remove, show):
        output_options(sub, verbose=sub is not show)
    for sub in (diag, install):
        sub.add_argument("--harnesses", type=harness_list, metavar="LIST",
                         help=f"Comma-separated harness names ({', '.join(HARNESSES)}, or all).")
        sub.add_argument("--runtime", choices=("herdr", "none"), help="Select the runtime (default: saved scope or PATH).")
    for sub in (diag, install, remove):
        sub.add_argument("--home", metavar="DIR", help="Use this home and ignore ambient harness homes.")
        sub.add_argument("--codex-home", metavar="DIR", help="Override CODEX_HOME (usual default: ~/.codex).")
        sub.add_argument("--copilot-home", metavar="ABS_DIR", help="Override COPILOT_HOME with an absolute path (usual default: ~/.copilot).")
        sub.add_argument("--herdr-core-home", metavar="DIR", help="Use this Herdr Core configuration directory.")
        sub.add_argument("--herdr-app-home", metavar="DIR", help="Use this Herdr GUI configuration directory.")
    diag.add_argument("--strict", action="store_true", help="Return exit code 1 unless the installation is statically converged.")
    diag.add_argument("--probe-versions", action="store_true", help="Run bounded CLI version probes.")
    install.add_argument("--update-core", action="store_true", help="Update upstream files.")
    mode = install.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Check the plan without writing.")
    mode.add_argument("--check", action="store_true", help="Return exit code 1 for pending writes or conflicts.")
    remove.add_argument("--dry-run", action="store_true", help="Preview removals without changing the home.")
    show.add_argument("asset", metavar="ASSET", nargs="?", help="Exact asset ID or unique short name (omit to list assets).")
    show.add_argument("--raw", action="store_true", help="Write the original asset bytes even on a terminal.")
    daily_parser(commands)
    example = "worktree add --repo . --branch feat/example --base HEAD"
    worktrees = operations(commands, "worktree", "Create or remove a Git worktree at Herdr's path.", example)
    add = command(worktrees, "add", "Create and verify a Git worktree on a new branch.", example)
    add.add_argument("--branch", required=True, metavar="BRANCH", help="New portable local branch name.")
    add.add_argument("--base", required=True, metavar="REF", help="Unambiguous ref or object ID to check out.")
    remove = command(worktrees, "remove", "Verify and remove a clean task worktree from inside Herdr.",
                     "worktree remove --repo . --branch feat/example --commit PR_HEAD_OID")
    remove.add_argument("--branch", required=True, metavar="BRANCH", help="Portable local branch name.")
    remove.add_argument("--commit", required=True, metavar="OID", help="Verified full lowercase PR head commit ID.")
    remove.add_argument("--keep-branch", action="store_true", help="Keep the local branch if it exists.")
    for sub in (add, remove):
        sub.add_argument("--repo", required=True, metavar="DIR", help="Directory inside an existing working tree.")
        sub.add_argument("--home", metavar="DIR", help="Use this home and ignore HERDR_APP_HOME.")
        sub.add_argument("--herdr-app-home", metavar="DIR", help="Use this Herdr GUI configuration directory.")
        output_options(sub)
    decisions_parser(commands)
    settings_parser(commands)
    return parser


def run(args):
    if args.command == "worktree":
        return 0, worktree.add(args) if args.operation == "add" else worktree_remove.remove(args)
    if args.command not in INSTALL_COMMANDS:
        raw = str(Path.home()) if args.home is None else args.home
        try:
            home = absolute(raw, tilde=Path.home() if Path(raw).parts[:1] == ("~",) else None)
        except ValueError as exc:
            label = "--home" if args.home is not None else "HOME"
            raise UsageError(f"{label}: {exc}") from exc
        report = ledger.run(home, args)
        if args.command == "status" and args.terminals and report["assignments"]:
            terminal_activity.enrich(report["assignments"])
        return 0, report
    if args.command == "show":
        if args.asset is not None:
            asset_id = assets.resolve(args.asset)
            return 0, {"id": asset_id, "content": assets.read(asset_id).decode("utf-8")}
        return 0, {"assets": [{"id": k, "description": v} for k, v in assets.CATALOG.items()]}
    try:
        homes = Homes.from_args(args)
    except ValueError as exc:
        raise UsageError(str(exc)) from exc
    if args.command == "doctor":
        scope = Scope.resolve(args, homes)
        report = doctor.diagnose(homes, scope, args.probe_versions)
        summary = report["summary"]
        return int(not summary["converged"] if args.strict else summary["state"] == "needs-attention"), report
    if args.command == "uninstall":
        with nullcontext() if args.dry_run else installation_lock(homes.home):
            plan = uninstall.build(homes)
            if not args.dry_run:
                uninstall.execute(plan)
        summary = {"mode": "dry-run" if args.dry_run else "uninstall",
                   "planned_removals": sum(a.status == "remove" for a in plan.actions)}
        return int(bool(plan.issues)), {"actions": [a.report() for a in plan.actions], "issues": plan.issues,
                                       **({"warnings": plan.warnings} if plan.warnings else {}), "summary": summary}
    mode = "check" if args.check else "dry-run" if args.dry_run else "apply"
    try:
        with installation_lock(homes.home) if mode == "apply" else nullcontext():
            scope = Scope.resolve(args, homes)
            plan = apply.build(homes, scope, update=args.update_core)
            if mode == "apply":
                apply.execute(plan)
    except UsageError:
        raise
    except (OSError, ValueError) as exc:
        scope = Scope.resolve(args, homes)
        plan = apply.Plan(homes, scope, issues=[str(exc)])
    pending = sum(a.pending for a in plan.actions)
    code = int(bool(plan.issues) or (args.check and pending > 0))
    notes = []
    if not plan.issues and plan.existing_ledger is not None:
        if not plan.will_sync_catalogs:
            notes.append(("Skipped" if mode == "apply" else "Apply will skip")
                         + " the built-in catalog sync because ledger writes require SQLite 3.27 or newer.")
        elif mode != "apply":
            notes.append("Apply will sync the built-in catalogs in ledger.db.")
            if plan.migrate_ledger:
                notes.append("Apply will upgrade ledger.db to v3. Back up the v2 ledger before upgrading.")
    overlay_text = plan.overlay
    if (mode != "apply" or plan.issues) and any(a.group == "overlay" and a.status == "create" for a in plan.actions):
        overlay_text = None  # The starter is part of the plan, but was not installed.
    overlay = doctor.check_overlay(overlay_text, checked=plan.overlay_checked)
    warnings = []
    actions = [a.report() if mode == "apply" else a.preview_report(warnings) for a in plan.actions]
    return code, {"selection": scope.selection(), "actions": actions,
                  "issues": plan.issues, "summary": {"mode": mode, "planned_writes": pending},
                  "legacy_manuals": plan.legacy_manuals,
                  **({"notes": notes} if notes else {}),
                  **({"warnings": warnings} if warnings else {}),
                  "overlay": {"path": str(homes.overlay), "status": overlay["status"]}}


def exception_details(exc, command, *, json_output):
    parts = (str(exc), *getattr(exc, "__notes__", ()))
    if json_output:
        parts = ("\n".join(parts),)
    if command is not None and command not in INSTALL_COMMANDS:
        parts = tuple(map(ledger.redact, parts))
    return parts[0], parts[1:]


def ledger_recovery_hint(args):
    home = Path(args.home).expanduser() if args.home else Path.home()
    path = home / ".agents/local/ledger.db"
    return (f"Ledger may be damaged or unreadable: {path}. Stop writers and back up the ledger "
            "and any -wal, -shm, and -journal files together. Restore a verified backup, "
            "or preserve those files and matrix before recreating an empty ledger. "
            f"After recovery, run {follow(args, 'status')}.")


def ledger_file_error(exc):
    trace = exc.__traceback__
    while trace is not None:
        if trace.tb_frame.f_code is ledger.database_info.__code__:
            return True
        trace = trace.tb_next
    return False


LEGACY_COMMANDS = {
    "ledger open": "status",
    "ledger matrix": "matrix",
    "ledger assign": "assign",
    "ledger assess": "assess",
    "ledger log": "log",
    "ledger agent": "agent show",
    "ledger remove-agent": "agent remove",
    "ledger note": "note",
    "ledger note list": "note list",
    "ledger note set": "note set",
    "ledger note clear": "note remove",
    "ledger acceptance": "acceptance",
    "ledger acceptance list": "acceptance list",
    "ledger acceptance record": "acceptance add",
    "ledger role": "role",
    "ledger role list": "role list",
    "ledger role add": "role add",
    "config show": "harness list, gongyu lead list, and gongyu worker list",
    "config route": "harness set",
    "config capabilities": "harness set",
    "config lead": "lead",
    "config lead add": "lead set",
    "config lead remove": "lead remove",
    "config worker": "worker",
    "config worker add": "worker add",
    "config worker remove": "worker remove",
    "config capability": "capability",
    "config capability list": "capability list",
    "config capability add": "capability add",
}
LEGACY_DECISIONS = {
    "approve-grant": "grant add",
    "cooldown": "cooldown add",
    "revoke": "grant revoke or gongyu cooldown revoke, according to the decision kind",
    "promote-primary": "binding promote",
    "clear-primary": "binding clear-primary",
    "retire": "binding retire",
    "retest": "binding retest",
}
# These retired options can consume a token that looks like an output flag.
LEGACY_VALUE_OPTIONS = {
    "--action", "--actor", "--assessor", "--attempt-id", "--brief", "--capability", "--decision-id",
    "--definition", "--description", "--effort", "--elapsed-s", "--evidence", "--evidence-ids",
    "--expires-at", "--expires-in", "--false-positives", "--harness", "--harness-version",
    "--launch-mode", "--lesson", "--limit", "--mode", "--model", "--note", "--outcome", "--permission-mode",
    "--reason", "--report", "--result", "--rework", "--role", "--route", "--scope", "--scope-clean", "--set",
    "--supersedes", "--target", "--target-rev", "--task-id", "--terminal-id", "--true-catches", "--trust-level",
    "--verification", "--worktree",
}


def legacy_usage(argv):
    """Recognize retired command paths for usage errors."""
    tokens = iter(argv)
    root = action = None
    topic = []
    reading_topic = True
    for token in tokens:
        if token == "--":
            break
        option, equals, value = token.partition("=")
        if token in ("--json", "--no-color"):
            continue
        if option in ("--home", "--color"):
            if not equals and next(tokens, None) == "--":
                break
        elif root is None:
            if token not in ("ledger", "config"):
                return None
            root = token
        elif reading_topic and not token.startswith("-") and len(topic) < 2:
            topic.append(token)
        else:
            reading_topic = False
            if option in LEGACY_VALUE_OPTIONS:
                if not equals:
                    value = next(tokens, None)
                    if value == "--":
                        break
                if option == "--action":
                    action = value
    if root is None:
        return None

    while topic:
        name = " ".join((root, *topic))
        if name == "ledger decide":
            target = LEGACY_DECISIONS.get(action, "grant, gongyu cooldown, or gongyu binding")
            return name, f"Use gongyu {target}."
        if name in LEGACY_COMMANDS:
            return name, f"Use gongyu {LEGACY_COMMANDS[name]}."
        topic.pop()
    return root, "Run gongyu --help for the current command tree."


def select_command(parser, argv):
    """Find the requested command for usage errors, even with misplaced output flags."""
    path = []
    color_value = False
    for token in argv:
        if token in parser.commands:
            path.append(token)
            parser = parser.commands[token]
        elif token == "--color":
            color_value = True
            continue
        elif token not in ("--json", "--no-color") and not token.startswith("--color="):
            if not color_value or token.startswith("-"):
                break
        color_value = False
    return path, parser


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            if stream.isatty():
                stream.reconfigure(errors="backslashreplace")
            else:
                stream.reconfigure(encoding="utf-8", newline="")
    parser = make_parser()
    if not argv:
        from . import ui
        ui.overview(ui.Display(sys.stdout), COMMAND_GROUPS)
        return 0
    path, selected = select_command(parser, argv)
    cmd = path[0] if path else None
    command_path = " ".join(path) or None
    if path == argv and selected.commands:
        selected.print_help()
        return 0
    suggestions = []
    json_output = "--json" in argv
    args = None
    error_hint = None
    error_notes = ()
    error_code = None
    retired_color = any(token.partition("=")[0] == "--color" for token in argv)
    migration = legacy_usage(argv)
    if migration is not None:
        command_path, error_hint = migration
    try:
        if retired_color:
            error_hint = "Use --no-color."
            raise UsageError("The --color option was removed.")
        if migration is not None:
            raise UsageError(f"The 'gongyu {command_path.split()[0]}' command group was removed.")
        args = parser.parse_args(argv)
        if args.command is None:
            raise UsageError("Select a command")
        cmd = args.command
        if not args.json and not sys.stdout.isatty():
            args.verbose = True
        code, data = run(args)
        if code == 0:
            json_output = args.json
    except (UsageError, assets.UnknownAsset) as exc:
        if args is None and error_hint is None:
            suggestions = selected.suggestions
            # An empty list means a choice failed without a match. Only scan flags for other errors.
            scan_options = suggestions is None
            options = selected._option_string_actions
            value_flags = {name for name, action in options.items() if action.nargs != 0}
            for index, token in enumerate(argv):
                if token == "--":
                    break
                if index and argv[index - 1] in value_flags:
                    continue
                if not scan_options or suggestions:
                    continue
                option = token.partition("=")[0]
                if option.startswith("-") and option not in options and option != "--json":
                    suggestions = get_close_matches(option, options, n=1)
        elif isinstance(exc, assets.UnknownAsset):
            suggestions = exc.suggestions
        message = str(exc)
        if cmd is not None and cmd not in INSTALL_COMMANDS:
            message = ledger.redact(message)
        error_code = "unknown_asset" if isinstance(exc, assets.UnknownAsset) else "invalid_usage"
        code, data = 2, {}
    except ledger.LedgerError as exc:
        code = 2 if exc.code in ("unknown_role", "unknown_capability") else 1
        error_code = exc.code
        message, error_notes = exception_details(exc, cmd, json_output=json_output)
        data = {}
        error_hint = exc.hint
        if exc.code in ("unsupported_schema", "invalid_ledger") and cmd not in INSTALL_COMMANDS and args is not None:
            error_hint = ((error_hint + " ") if error_hint else "") + ledger_recovery_hint(args)
    except (OSError, ValueError, RuntimeError, OverflowError, sqlite3.Error) as exc:
        if isinstance(exc, sqlite3.Error):
            error_code = "database_error"
        elif isinstance(exc, OSError):
            error_code = "io_error"
        else:
            error_code = "operation_failed"
        message, error_notes = exception_details(exc, cmd, json_output=json_output)
        if isinstance(exc, worktree.WorktreeError):
            error_hint = exc.hint
        elif cmd not in INSTALL_COMMANDS and args is not None and (cmd != "worktree" or args.operation == "remove"):
            home = Path(args.home).expanduser() if args.home else Path.home()
            path = home / ".agents/local/ledger.db"
            ledger_files = {str(path) + suffix for suffix in ("", "-wal", "-shm", "-journal")}
            if (isinstance(exc, sqlite3.DatabaseError) or getattr(exc, "filename", None) in ledger_files
                    or isinstance(exc, ValueError) and ledger_file_error(exc)):
                error_hint = ledger_recovery_hint(args)
        code, data = 1, {}
    handled_error = error_code is not None
    step = None if handled_error else next_step(args, data)
    if handled_error:
        hint = error_hint or usage_hint(command_path, unknown_asset=error_code == "unknown_asset")
        if suggestions:
            hint = f"Did you mean {suggestions[0]!r}? " + hint
    elif code:
        hint = step or usage_hint(command_path)
        if cmd == "doctor":
            error_code = "not_converged"
            state = data["summary"]["state"]
            message = f"Installation state: {state}."
            if state == "needs-attention":
                retry = "doctor --strict" if args.strict else "doctor"
                hint = "Resolve the reported issues, then run " + follow(args, retry)
        elif data["issues"]:
            error_code = "operation_failed"
            message = "\n".join(data["issues"])
            hint = step or "Resolve the reported issues."
        else:
            error_code = "pending_changes"
            count = data["summary"]["planned_writes"]
            changes = "file change is" if count == 1 else "file changes are"
            message = f"{count} {changes} pending."
    report = {"schema_version": 5, "command": command_path, "version": __version__, "exit_code": code, **data}
    if code:
        report["error"] = {"code": error_code, "message": message, "hint": hint}
    if step:
        report["next"] = step
    if json_output:
        output = json.dumps(report, ensure_ascii=True, separators=(",", ":")) + "\n"
        if hasattr(sys.stdout, "buffer"):
            sys.stdout.buffer.write(output.encode("ascii"))
        else:
            sys.stdout.write(output)
    else:
        from . import ui
        if handled_error:
            ui.error(report["error"]["message"], report["error"]["hint"], notes=error_notes,
                     command=command_path, no_color="--no-color" in argv)
        else:
            ui.render(args, report, sys.stdout)
    return code
