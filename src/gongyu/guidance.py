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


def overlay_next(args, overlay):
    if overlay["status"] == "unresolved-placeholders":
        step = "Replace the remaining <...> placeholders in "
    else:
        step = "Fix the reported overlay sections in "
    return step + overlay["path"] + ", then run " + follow(args, "apply")


def doctor_next(args, report):
    state, overlay, ledger = report["summary"]["state"], report["overlay"], report["ledger"]
    if state == "needs-attention":
        step = "Resolve the reported issues, then run " + follow(args, "doctor")
    elif state == "needs-onboarding" and overlay["status"] not in ("ok", "missing"):
        step = overlay_next(args, overlay)
    elif state == "needs-onboarding" and report.get("lead_problems") and overlay["status"] == "ok":
        step = ""
    elif state != "converged" or not ledger["exists"] and not ledger.get("error"):
        drift = [Path(a["path"]) for a in report["actions"] if a["group"] == "core" and a["status"] == "update"]
        preview = follow(args, "apply --dry-run" + (" --update-core" if drift else ""))
        if drift:
            home = Path(args.home).expanduser() if args.home else Path.home()
            commands = ["gongyu show " + quote(assets.CORE[path.relative_to(home / ".agents").as_posix()])
                        for path in drift]
            preview = "Review the differences first with " + ", ".join(commands) + ". Preview with " + preview
        step = preview
    elif ledger.get("error"):
        step = ""
    elif not ledger["matrix_bytes"]:
        step = follow(args, "ledger matrix --refresh")
    elif report["selection"]["runtime"] == "herdr" and not report["runtime_session"]["in_herdr_session"]:
        step = "Open a Herdr GUI terminal and verify permissions before launch."
    else:
        step = "Verify permissions and follow the role-load check in gongyu show docs/usage.md."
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
                         + follow(args, "config lead remove --help"))
        else:
            lead_step = "To set a lead for an installed harness, run " + follow(args, "config lead add --help")
        step = (step + ". " if step else "") + lead_step
    return step


def changes_next(args, report):
    command = args.command
    mode = report["summary"]["mode"]
    if report["issues"]:
        return "Resolve the reported issues, then run " + follow(args, f"{command} --dry-run")
    if command == "apply" and mode in ("check", "dry-run"):
        selection = report["selection"]
        if "auto" in selection["origin"].values():
            args = copy(args)
            args.harnesses = selection["harnesses"] or None
            args.runtime = selection["runtime"]
    if command == "uninstall":
        if mode == "dry-run":
            return follow(args, "uninstall") if report["summary"]["planned_removals"] else "No removal is needed."
        return follow(args, "doctor")
    if report["overlay"]["status"] in ("unresolved-placeholders", "invalid-sections"):
        return overlay_next(args, report["overlay"])
    if mode in ("check", "dry-run") and report["summary"]["planned_writes"]:
        return follow(args, "apply" if mode == "dry-run" else "apply --dry-run")
    return follow(args, "doctor --strict")


def ledger_next(args, report):
    command = args.ledger_command
    if command == "agent":
        return ("For live launch checks and acceptance verification, run "
                + follow(args, "doctor --probe-versions") + " with the installation's home flags.")
    if command == "acceptance_record":
        return follow(args, "ledger acceptance list --harness " + args.harness)
    if command == "acceptance_list":
        # Ledger commands do not know any custom harness homes. Keep the next
        # step within the home that was explicitly selected for this view.
        return follow(args, "ledger open")
    if command == "role":
        return follow(args, "ledger role list" if args.catalog_command == "role_add" else "ledger matrix")
    if command == "note":
        if args.note_command == "note_list":
            return follow(args, "ledger matrix")
        return follow(args, "ledger note list --harness " + args.harness)
    if command == "matrix":
        if report["rows"]:
            target = "open"
        else:
            target = "matrix" if args.role else "assign --help"
    elif command in ("open", "log"):
        if report.get("missing"):
            return "No ledger exists yet. Run " + follow(args, "ledger assign --help")
        if command == "log":
            target = "open"
        elif report["assignments"]:
            target = "assess --help"
        else:
            target = "matrix" if report["decisions"] else "assign --help"
    elif command == "assign":
        attempt = report["assignment"]["attempt_id"]
        selector = quote("--attempt-id=" + attempt) if attempt.startswith("-") else "--attempt-id " + quote(attempt)
        target = (f"assess {selector} --outcome <{'|'.join(OUTCOMES)}> "
                  "--scope-clean <true|false>")
    elif command == "decide" and report["action"] in ("approve-grant", "cooldown", "revoke"):
        target = "open"
    else:
        target = "matrix"
    return follow(args, "ledger " + target)


def guidance(args, report, command):
    """Return the guidance fields shown by both renderers."""
    if "error" in report:
        if command == "show" and report["error"].startswith("Unknown asset ID:"):
            return {"hint": "Run 'gongyu show' to list assets."}
        if command == "config" and report.get("subcommand") == "lead":
            return {"hint": "Use 'gongyu config lead add' or 'gongyu config lead remove'."}
        topic = ["gongyu"] + ([command] if command else [])
        if "subcommand" in report:
            topic.append(report["subcommand"])
        return {"hint": "Run '" + " ".join(topic) + " --help'."}
    if command == "doctor":
        return {"next": doctor_next(args, report)}
    if command in ("apply", "uninstall"):
        return {"next": changes_next(args, report)}
    if command == "ledger":
        return {"next": ledger_next(args, report)}
    if command == "config":
        target = "capability list" if getattr(args, "catalog_command", None) == "capability_add" else "show"
        return {"next": follow(args, "config " + target)}
    if command == "show" and "assets" in report:
        return {"next": "gongyu show docs/setup.md"}
    return {}
