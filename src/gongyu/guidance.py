"""Build follow-up guidance for both JSON and terminal reports."""

import os
import re
import shlex


def powershell_literal(value):
    return "'" + value.replace("'", "''") + "'"


def follow(args, command):
    """Keep the explicit options that the follow-up command accepts."""
    subcommand = command.split()[0]
    flags = ["home"]
    if subcommand in ("doctor", "apply", "uninstall"):
        flags.extend(("codex_home", "copilot_home"))
    if subcommand in ("doctor", "apply"):
        flags.extend(("harnesses", "runtime"))
    if subcommand == "doctor":
        flags.extend(("herdr_core_home", "herdr_app_home"))
    if subcommand == "apply":
        flags.append("manuals")
    result = "gongyu " + command
    for name in flags:
        value = getattr(args, name, None)
        if value is None:
            continue
        value = ",".join(value) if isinstance(value, list) else value
        if os.name != "nt":
            value = shlex.quote(value)
        elif not re.fullmatch(r"[\w./:\\+-]+", value):
            value = powershell_literal(value)
        result += f" --{name.replace('_', '-')} {value}"
    if subcommand == "apply" and getattr(args, "update_core", False):
        result += " --update-core"
    return result


def doctor_next(args, report):
    state, overlay, ledger = report["summary"]["state"], report["overlay"], report["ledger"]
    if state == "needs-attention":
        step = "Resolve the reported issues, then run " + follow(args, "doctor")
    elif state == "needs-onboarding" and overlay["status"] != "missing":
        step = f"Complete the Primary Tech Lead binding in {overlay['path']}, then run {follow(args, 'apply')}"
    elif state != "converged" or not ledger["exists"] and not ledger.get("error"):
        drift = any(a["group"] == "core" and a["status"] == "update" for a in report["actions"])
        preview = follow(args, "apply --dry-run" + (" --update-core" if drift else ""))
        if drift:
            preview = ("Review the differences first with gongyu show roles/tech-lead.md and "
                       "gongyu show skills/dispatch-brief/SKILL.md. Preview with " + preview)
        if args.herdr_core_home or args.herdr_app_home:
            preview = "Confirm the effective Herdr homes for apply. " + preview
        step = preview
    elif ledger.get("error"):
        step = ""
    elif not ledger["matrix_bytes"]:
        step = follow(args, "ledger matrix")
    elif report["selection"]["runtime"] == "herdr" and not report["runtime_session"]["in_herdr_session"]:
        step = "Open a Herdr GUI terminal and verify permissions before launch."
    else:
        step = "Verify permissions and follow the role-load check in gongyu show docs/usage.md."
    if ledger.get("error"):
        step = ("Inspect the invalid ledger before recording new work. " + step).rstrip()
    return step


def changes_next(args, report):
    command = args.command
    mode, actions = report["summary"]["mode"], report["actions"]
    if report["issues"]:
        return "Resolve the reported issues, then run " + follow(args, f"{command} --dry-run")
    if command == "uninstall":
        if mode == "dry-run":
            return follow(args, "uninstall") if report["summary"]["planned_removals"] else "No removal is needed."
        return follow(args, "uninstall --dry-run")
    if mode in ("check", "dry-run") and report["summary"]["planned_writes"]:
        return follow(args, "apply" if mode == "dry-run" else "apply --dry-run")
    if mode == "apply" and any(a["group"] == "overlay" and a["status"] == "create" for a in actions):
        return "Complete the Primary Tech Lead binding in the new overlay, then run " + follow(args, "apply")
    return follow(args, "doctor --strict")


def ledger_next(args, report):
    command = args.ledger_command
    if command == "matrix":
        if report["rows"]:
            target = "open"
        else:
            target = "matrix" if args.role else "assign --help"
    elif command == "open":
        if report["assignments"]:
            target = "assess --help"
        else:
            target = "matrix" if report["decisions"] else "assign --help"
    elif command == "assign":
        target = "assess --help"
    elif command == "decide" and report["action"] in ("approve-grant", "cooldown"):
        target = "open"
    else:
        target = "matrix"
    return follow(args, "ledger " + target)


def guidance(args, report, command, suffix):
    """Return the guidance fields shown by both renderers."""
    if "error" in report:
        if command == "show" and report["error"].startswith("Unknown asset ID:"):
            return {"hint": "Run 'gongyu show' to list assets."}
        topic = ["gongyu"] + ([command] if command else [])
        if command == "ledger" and suffix and suffix[0] in ("matrix", "open", "assign", "assess", "decide"):
            topic += suffix
        return {"hint": "Run '" + " ".join(topic) + " --help'."}
    if command == "doctor":
        return {"next": doctor_next(args, report)}
    if command in ("apply", "uninstall"):
        return {"next": changes_next(args, report)}
    if command == "ledger":
        return {"next": ledger_next(args, report)}
    if command == "show" and "assets" in report:
        return {"next": "gongyu show docs/setup.md"}
    return {}
