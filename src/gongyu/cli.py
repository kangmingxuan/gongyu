"""Command-line interface for Gongyu."""

import argparse
import json
import sys
from contextlib import nullcontext

from . import __version__, apply, assets, doctor
from .paths import Homes, installation_lock
from .scope import Scope, UsageError, harness_list


class Parser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, allow_abbrev=False, **kwargs)

    def error(self, message):
        raise UsageError(message)


def make_parser():
    parser = Parser(prog="gongyu", description="Install and inspect Tech Lead roles.")
    parser.add_argument("-V", "--version", action="version", version=f"gongyu {__version__}")
    commands = parser.add_subparsers(dest="command", metavar="{doctor,apply,show}")
    diag = commands.add_parser("doctor", help="Inspect the host and report convergence.")
    install = commands.add_parser("apply", help="Plan or apply the selected installation.")
    show = commands.add_parser("show", help="List or print packaged assets.")
    for sub in (diag, install, show):
        sub.add_argument("--json", action="store_true", help="Write a UTF-8 JSON report.")
    for sub in (diag, install):
        sub.add_argument("--harnesses", type=harness_list, metavar="LIST", help="all or comma-separated harness names")
        sub.add_argument("--runtime", choices=("herdr", "none"))
        sub.add_argument("--home", metavar="DIR", help="Use this home and ignore ambient harness homes.")
        sub.add_argument("--codex-home", metavar="DIR")
        sub.add_argument("--copilot-home", metavar="ABS_DIR")
    diag.add_argument("--herdr-core-home", metavar="DIR")
    diag.add_argument("--herdr-app-home", metavar="DIR")
    diag.add_argument("--strict", action="store_true", help="Return exit code 1 unless converged.")
    diag.add_argument("--probe-versions", action="store_true", help="Run bounded CLI version probes.")
    install.add_argument("--manuals", choices=("generate", "existing"))
    install.add_argument("--update-core", action="store_true", help="Update upstream files and regenerate selected manuals.")
    mode = install.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Check the plan without writing.")
    mode.add_argument("--check", action="store_true", help="Return exit code 1 for pending writes or conflicts.")
    show.add_argument("asset", metavar="ASSET", nargs="?")
    return parser


def run(args):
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
        return int(args.strict and not report["summary"]["converged"]), report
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
    return code, {"selection": scope.selection(), "actions": [a.report() for a in plan.actions],
                  "issues": plan.issues, "summary": {"mode": mode, "planned_writes": pending}}


def human(report):
    if "error" in report:
        print(report["error"], file=sys.stderr)
    elif "content" in report:
        sys.stdout.write(report["content"])
    elif "assets" in report:
        for asset in report["assets"]:
            print(f"{asset['id']}  {asset['description']}")
    else:
        selection = report["selection"]
        print(f"Harnesses: {', '.join(selection['harnesses']) or '(none)'} | Runtime: {selection['runtime']}")
        if report["command"] == "doctor":
            print(f"State: {report['summary']['state']}")
            host = report["host"]
            print(f"Host: {host['os']} {host['arch']} | Python {host['python']}")
            if host["os"] == "Windows":
                print(f"Windows Developer Mode: {host['windows_developer_mode']}")
            for key, origin in selection["origin"].items():
                print(f"{key} ({origin}): {selection[key]}")
            print(f"Overlay: {report['overlay']['status']}  {report['overlay']['path']}")
            for name, info in report["clis"].items():
                print(f"{name}: {info['path'] or 'missing'} {info.get('version') or info.get('version_error', '')}".rstrip())
        else:
            print(f"{report['summary']['mode']}: {report['summary']['planned_writes']} planned writes")
        for row in report["actions"]:
            print(f"[{row['status']}] {row['group']}  {row['path']}")
        for issue in report["issues"]:
            print(f"[issue] {issue}")


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = make_parser()
    if not argv:
        parser.print_help()
        return 0
    cmd = argv[0] if argv[0] in ("doctor", "apply", "show") else None
    json_output = False
    args = None
    try:
        args = parser.parse_args(argv)
        if args.command is None:
            raise UsageError("Select doctor, apply, or show")
        json_output = args.json
        cmd = args.command
        code, data = run(args)
    except (UsageError, assets.UnknownAsset) as exc:
        if args is None:
            value_flags = {"--home", "--codex-home", "--copilot-home", "--herdr-app-home", "--herdr-core-home",
                           "--manuals", "--harnesses", "--runtime"}
            for index, token in enumerate(argv):
                if token == "--":
                    break
                if token == "--json" and (index == 0 or argv[index - 1] not in value_flags):
                    json_output = True
                    break
        code, data = 2, {"error": str(exc)}
    except (OSError, ValueError, RuntimeError) as exc:
        code, data = 1, {"error": str(exc)}
    report = {"schema_version": 1, "command": cmd, "version": __version__, "exit_code": code, **data}
    if json_output:
        output = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
        if hasattr(sys.stdout, "buffer"):
            sys.stdout.buffer.write(output.encode("utf-8"))
        else:
            sys.stdout.write(output)
    else:
        human(report)
    return code
