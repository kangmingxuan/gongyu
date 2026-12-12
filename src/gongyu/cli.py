"""Command-line interface for Gongyu."""

import argparse
import json
import sqlite3
import sys
from contextlib import nullcontext
from pathlib import Path

from . import __version__, apply, assets, doctor, ledger, uninstall
from .guidance import guidance
from .paths import Homes, absolute, installation_lock
from .scope import HARNESSES, Scope, UsageError, harness_list


class Parser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        if sys.version_info >= (3, 14):
            kwargs["color"] = False
        super().__init__(*args, allow_abbrev=False, **kwargs)

    def error(self, message):
        raise UsageError(message)


def command(parsers, name, description, example):
    return parsers.add_parser(name, help=description, description=description, epilog="Example: gongyu " + example)


def output_options(parser, *, verbose=False):
    parser.add_argument("--json", action="store_true", help="Write a UTF-8 JSON report.")
    parser.add_argument("--color", choices=("auto", "always", "never"), default="auto",
                        help="Select terminal styling (default: auto). NO_COLOR disables styling.")
    if verbose:
        parser.add_argument("-v", "--verbose", action="store_true", help="Show full paths and individual records.")


def ledger_parser(commands):
    root = command(commands, "ledger", "Record assignments and manage the local routing matrix.", "ledger matrix")
    subs = root.add_subparsers(dest="ledger_command", required=True)
    assign = command(subs, "assign", "Record an assignment or replay its attempt ID.",
                     "ledger assign --task-id docs-1 --role reviewer --harness codex --model example --trust-level trusted")
    assess = command(subs, "assess", "Record assessment evidence for an assignment.",
                     "ledger assess --attempt-id ATTEMPT --outcome pass")
    decide = command(subs, "decide", "Select a binding by attempt ID or by harness, model and role with matching route and effort. "
                     "Only the owner can create a binding with retire or promote-primary. "
                     "Grants and cooldowns require exactly one expiry. Revoke by decision ID.",
                     "ledger decide --attempt-id ATTEMPT --action retire --reason 'Repeated failures'")
    matrix = command(subs, "matrix", "Show the routing matrix without writing by default.", "ledger matrix --role reviewer")
    opened = command(subs, "open", "Show unassessed assignments and active grants and cooldowns.", "ledger open -v")
    for sub in (assign, assess, decide, matrix, opened):
        sub.add_argument("--home", metavar="DIR", help="Use the ledger under DIR/.agents/local (default: user home).")
        output_options(sub, verbose=sub in (matrix, opened))
    attempt_help = f"Exact attempt ID or a unique prefix of at least {ledger.MIN_PREFIX} characters."
    for sub in (assign, decide):
        sub.add_argument("--attempt-id", help="Create or replay this ID (default: generate one)." if sub is assign
                         else attempt_help)
        sub.add_argument("--role", required=sub is assign, help="Role in the agent binding.")
        # Redact before normalization so invalid choices retain no case-sensitive credential markers.
        sub.add_argument("--harness", type=lambda value: ledger.redact(value).strip().lower(), choices=HARNESSES,
                         required=sub is assign, help="CLI in the agent binding.")
        sub.add_argument("--model", required=sub is assign, help="Exact model ID in the agent binding.")
        sub.add_argument("--route", help="Provider route (default: default or the attempt's route).")
        sub.add_argument("--effort", help="Reasoning effort (default: empty or the attempt's effort).")
    assign.add_argument("--task-id", required=True, help="Required task identifier, shared across retries.")
    assign.add_argument("--complexity", choices=("low", "med", "high"), default="med", help="Task complexity (default: med).")
    assign.add_argument("--mode", choices=("primary", "co-review", "shadow-trial"),
                        help="Assignment mode (default: primary).")
    assign.add_argument("--trust-level", choices=("trusted", "untrusted-external"),
                        help="Required for new attempts. Omit on exact replay to keep the stored level.")
    for name, help_text in (("harness-version", "Observed CLI version."), ("capabilities", "Required capabilities."),
                            ("brief", "Assignment brief reference."), ("reason", "Reason for this assignment."),
                            ("terminal-id", "Worker terminal ID."), ("worktree", "Worker checkout path.")):
        assign.add_argument("--" + name, default="", help=help_text)
    assess.add_argument("--attempt-id", required=True, help=attempt_help)
    assess.add_argument("--outcome", choices=ledger.OUTCOMES, required=True, help="Required assessment result.")
    assess.add_argument("--assessor", default="tech-lead", help="Who assessed the work (default: tech-lead).")
    for name, help_text in (("reason", "Reason for this outcome."), ("evidence", "Supporting evidence reference."),
                            ("target-rev", "Revision assessed."), ("lesson", "Lesson to retain (up to 160 characters).")):
        assess.add_argument("--" + name, default="", help=help_text)
    for name, label in (("true-catches", "Confirmed findings"), ("false-positives", "Incorrect findings"), ("rework", "Rework count")):
        assess.add_argument("--" + name, type=int, default=0, help=label + " (nonnegative, default: 0).")
    assess.add_argument("--scope-clean", choices=("true", "false"), help="Whether work stayed within scope (default: unknown).")
    assess.add_argument("--elapsed-s", type=float, help="Elapsed time in seconds (nonnegative).")
    assess.add_argument("--supersedes", type=int, help="Previous assessment ID for the same task and binding.")
    assess.add_argument("--guardrail-breach", action="store_true", help="Record a breach and retire the binding.")
    decide.add_argument("--action", choices=ledger.ACTIONS, required=True, help="Required routing or grant decision.")
    decide.add_argument("--reason", required=True, help="Required reason for this decision.")
    decide.add_argument("--actor", choices=("owner", "tech-lead"), default="tech-lead", help="Decision maker (grants require owner).")
    decide.add_argument("--target", help="Exact grant target (required for approve-grant).")
    decide.add_argument("--decision-id", type=int, help="Active grant or cooldown ID from ledger open (required for revoke).")
    expiry = decide.add_mutually_exclusive_group()
    expiry.add_argument("--expires-at", help="Future ISO 8601 time for a grant or cooldown (default time zone: UTC).")
    expiry.add_argument("--expires-in", metavar="DURATION",
                        help="Positive whole minutes, hours or days for a grant or cooldown (30m, 2h, 7d).")
    decide.add_argument("--evidence-ids", help="Comma-separated assessment IDs supporting the decision.")
    matrix.add_argument("--role", help="Filter output to one role (default: all roles).")
    matrix.add_argument("--refresh", action="store_true", help="Rewrite the full matrix.md before filtering output.")


def make_parser():
    parser = Parser(prog="gongyu", description="Install Tech Lead roles and track local routing decisions.",
                    epilog="Example: gongyu show docs/setup.md")
    parser.add_argument("-V", "--version", action="version", version=f"gongyu {__version__}")
    commands = parser.add_subparsers(dest="command")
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
    diag.add_argument("--herdr-core-home", metavar="DIR", help="Inspect this Herdr Core configuration directory.")
    diag.add_argument("--herdr-app-home", metavar="DIR", help="Inspect this Herdr GUI configuration directory.")
    diag.add_argument("--strict", action="store_true", help="Return exit code 1 unless the installation is statically converged.")
    diag.add_argument("--probe-versions", action="store_true", help="Run bounded CLI version probes.")
    install.add_argument("--manuals", choices=("generate", "existing"),
                         help="Select the Herdr manual source. Required for existing manuals without a saved mode.")
    install.add_argument("--update-core", action="store_true", help="Update upstream files and regenerate selected manuals.")
    mode = install.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Check the plan without writing.")
    mode.add_argument("--check", action="store_true", help="Return exit code 1 for pending writes or conflicts.")
    remove.add_argument("--dry-run", action="store_true", help="Preview removals without changing the home.")
    show.add_argument("asset", metavar="ASSET", nargs="?", help="Exact asset ID (omit to list the catalog).")
    ledger_parser(commands)
    return parser


def run(args):
    if args.command == "ledger":
        raw = str(Path.home()) if args.home is None else args.home
        try:
            home = absolute(raw, tilde=Path.home() if Path(raw).parts[:1] == ("~",) else None)
        except ValueError as exc:
            label = "--home" if args.home is not None else "HOME"
            raise UsageError(f"{label}: {exc}") from exc
        return 0, ledger.run(home, args)
    if args.command == "show":
        if args.asset is not None:
            return 0, {"id": args.asset, "content": assets.read(args.asset).decode("utf-8")}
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
        try:
            with nullcontext() if args.dry_run else installation_lock(homes.home):
                plan = uninstall.build(homes)
                if not args.dry_run:
                    uninstall.execute(plan)
        except (OSError, ValueError, RuntimeError) as exc:
            plan = uninstall.Plan(issues=[str(exc)])
        summary = {"mode": "dry-run" if args.dry_run else "uninstall",
                   "planned_removals": sum(a.status == "remove" for a in plan.actions)}
        return int(bool(plan.issues)), {"actions": [a.report() for a in plan.actions], "issues": plan.issues, "summary": summary}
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
    overlay_text = plan.overlay
    if (mode != "apply" or plan.issues) and any(a.group == "overlay" and a.status == "create" for a in plan.actions):
        overlay_text = None  # The starter is part of the plan, but was not installed.
    overlay_status, _, _ = doctor.check_overlay(overlay_text, scope.harnesses, checked=plan.overlay_checked)
    return code, {"selection": scope.selection(), "actions": [a.report() for a in plan.actions],
                  "issues": plan.issues, "summary": {"mode": mode, "planned_writes": pending},
                  "overlay": {"path": str(homes.overlay), "status": overlay_status}}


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
        ui.overview(ui.Display(sys.stdout))
        return 0
    cmd = argv[0] if argv[0] in ("doctor", "apply", "uninstall", "show", "ledger") else None
    json_output = False
    fallback_dry_run = False
    args = None
    try:
        if argv == ["ledger"]:
            raise UsageError("Select a ledger command: assign, assess, decide, matrix, or open.")
        args = parser.parse_args(argv)
        if args.command is None:
            raise UsageError("Select doctor, apply, uninstall, show, or ledger")
        json_output = args.json
        cmd = args.command
        code, data = run(args)
    except (UsageError, assets.UnknownAsset) as exc:
        if args is None:
            value_flags = {"--home", "--codex-home", "--copilot-home", "--herdr-app-home", "--herdr-core-home",
                           "--manuals", "--harnesses", "--runtime", "--color"}
            if cmd == "ledger":
                value_flags.update({"--attempt-id", "--role", "--harness", "--model", "--route", "--effort", "--task-id",
                                    "--complexity", "--mode", "--trust-level", "--harness-version", "--capabilities",
                                    "--brief", "--reason", "--terminal-id", "--worktree", "--outcome", "--assessor",
                                    "--evidence", "--target-rev", "--lesson", "--true-catches", "--false-positives",
                                    "--rework", "--scope-clean", "--elapsed-s", "--supersedes", "--action", "--actor",
                                    "--target", "--expires-at", "--expires-in", "--decision-id", "--evidence-ids"})
            for index, token in enumerate(argv):
                if token == "--":
                    break
                if index and argv[index - 1] in value_flags:
                    continue
                if token == "--json":
                    json_output = True
                elif token == "--dry-run":
                    fallback_dry_run = True
        message = str(exc)
        if cmd == "ledger":
            message = ledger.redact(message)
        code, data = 2, {"error": message}
    except (OSError, ValueError, RuntimeError, OverflowError, sqlite3.Error) as exc:
        code, data = 1, {"error": str(exc)}
    if cmd == "ledger" and len(argv) > 1 and argv[1] in ("assign", "assess", "decide", "matrix", "open"):
        data["subcommand"] = argv[1]
    advice = guidance(args, data, cmd)
    if cmd == "uninstall" and json_output and "error" in data:
        dry_run = args.dry_run if args is not None else fallback_dry_run
        data = {**data, "actions": [], "issues": [data["error"]], "summary": {
            "mode": "dry-run" if dry_run else "uninstall", "planned_removals": 0,
        }}
    report = {"schema_version": 1, "command": cmd, "version": __version__, "exit_code": code, **data, **advice}
    if json_output:
        output = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
        if hasattr(sys.stdout, "buffer"):
            sys.stdout.buffer.write(output.encode("utf-8", "backslashreplace"))
        else:
            try:
                sys.stdout.write(output)
            except UnicodeEncodeError:
                sys.stdout.write(json.dumps(report, ensure_ascii=True, indent=2) + "\n")
    else:
        from . import ui
        if "error" in report:
            ui.error(report["error"], report["hint"])
        else:
            ui.render(args, report, sys.stdout)
    return code
