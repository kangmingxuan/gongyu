"""Build follow-up guidance for both JSON and terminal reports."""

import os
import re
import shlex
from copy import copy
from pathlib import Path

from . import assets
from .harnesses import LEAD_HARNESSES
from .ledger_values import OUTCOMES


def powershell_literal(value):
    return "'" + value.replace("'", "''") + "'"


def quote(value):
    if os.name != "nt":
        return shlex.quote(value)
    return value if re.fullmatch(r"[\w./:\\+-]+", value) else powershell_literal(value)


def follow(args, command):
    """Keep the explicit options that the follow-up command accepts."""
    subcommand = command.split()[0]
    flags = ["home"]
    if subcommand in ("doctor", "apply", "uninstall"):
        flags.extend(("codex_home", "copilot_home", "herdr_core_home", "herdr_app_home"))
    if subcommand in ("doctor", "apply"):
        flags.extend(("harnesses", "runtime"))
    result = "gongyu " + command
    for name in flags:
        value = getattr(args, name, None)
        if value is None:
            continue
        value = ",".join(value) if isinstance(value, list) else value
        if name.endswith("home") and Path(value).parts[:1] == ("~",):
            base = Path(args.home).expanduser() if args.home and name != "home" else Path.home()
            value = str(base.joinpath(*Path(value).parts[1:]))
        result += f" --{name.replace('_', '-')} {quote(value)}"
    if subcommand == "apply" and getattr(args, "update_core", False):
        result += " --update-core"
    return result


def overlay_next(args, overlay, command="apply"):
    if overlay["status"] == "unresolved-placeholders":
        step = "Replace the remaining <...> placeholders in "
    else:
        step = "Fix the reported overlay sections in "
    return step + overlay["path"] + ", then run " + follow(args, command)


def doctor_next(args, report):
    state, overlay, ledger = report["summary"]["state"], report["overlay"], report["ledger"]
    if state == "converged":
        return
    if state == "needs-attention":
        step = "Resolve the reported issues, then run " + follow(args, "apply --dry-run")
    elif state == "needs-onboarding" and overlay["status"] not in ("ok", "missing"):
        step = overlay_next(args, overlay)
    elif state == "needs-onboarding" and report.get("lead_problems") and overlay["status"] == "ok":
        step = ""
    else:
        drift = [Path(a["path"]) for a in report["actions"] if a["group"] == "core" and a["status"] == "update"]
        preview = follow(args, "apply --dry-run" + (" --update-core" if drift else ""))
        if drift:
            home = Path(args.home).expanduser() if args.home else Path.home()
            commands = ["gongyu show " + quote(assets.CORE[path.relative_to(home / ".agents").as_posix()])
                        for path in drift]
            preview = "Review the differences first with " + ", ".join(commands) + ". Preview with " + preview
        step = preview
    if ledger.get("error"):
        step = ("Inspect the invalid ledger before recording new work. " + step).rstrip()
    elif report.get("lead_problems") and (args.strict or state != "fresh"):
        selected = report["selection"]["harnesses"]
        if selected and not any(key in LEAD_HARNESSES for key in selected):
            expanded = copy(args)
            expanded.harnesses = [*selected, "<lead-capable-harness>"]
            lead_step = ("Add a lead-capable harness before registering a Tech Lead. "
                         "Replace <lead-capable-harness> with its name and preview with "
                         + follow(expanded, "apply --dry-run"))
        elif any(p["harness"] not in selected or p["harness"] not in LEAD_HARNESSES
                 for p in report["lead_problems"] if p["harness"]):
            lead_step = ("Review the harness selection with the owner. For obsolete registrations, run "
                         + follow(args, "lead remove --help"))
        else:
            lead_step = "To set a lead for an installed harness, run " + follow(args, "lead set --help")
        step = (step + ". " if step else "") + lead_step
    return step


def changes_next(args, report):
    command = args.command
    mode = report["summary"]["mode"]
    preview = mode in ("check", "dry-run")
    if report["issues"]:
        if not preview:
            return "Resolve the reported issues, then run " + follow(args, f"{command} --dry-run")
        return
    if command == "uninstall":
        if preview and report["summary"]["planned_removals"]:
            return follow(args, "uninstall")
        return
    if preview:
        if not report["summary"]["planned_writes"]:
            return
        selection = report["selection"]
        if "auto" in selection["origin"].values():
            args = copy(args)
            args.harnesses = selection["harnesses"] or None
            args.runtime = selection["runtime"]
    if report["overlay"]["status"] in ("unresolved-placeholders", "invalid-sections"):
        return overlay_next(args, report["overlay"], "apply" if preview else "apply --dry-run")
    if preview:
        return follow(args, "apply")
    return follow(args, "doctor --strict")


def assess_next(args, attempt):
    selector = quote("--attempt-id=" + attempt) if attempt.startswith("-") else "--attempt-id " + quote(attempt)
    return follow(args, f"assess {selector} --outcome <{'|'.join(OUTCOMES)}> --scope-clean <true|false>")


def next_step(args, report):
    """Return a concrete follow-up for both output formats, when one exists."""
    if args.command == "doctor":
        return doctor_next(args, report)
    if args.command in ("apply", "uninstall"):
        return changes_next(args, report)
    if args.command == "status" and report["assignments"]:
        return assess_next(args, report["assignments"][0]["attempt_id"])
    if args.command == "assign" and args.assessment_pending:
        return assess_next(args, report["assignment"]["attempt_id"])


def usage_hint(command, *, unknown_asset=False):
    if unknown_asset:
        return "Run 'gongyu show' to list assets."
    if command == "lead":
        return "Use 'gongyu lead list', 'gongyu lead set', or 'gongyu lead remove'."
    topic = "gongyu " + command if command else "gongyu"
    return f"Run '{topic} --help'."
