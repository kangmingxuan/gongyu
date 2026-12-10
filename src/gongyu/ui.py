"""Terminal views of the CLI reports. Raw payloads bypass the presentation layer."""

import codecs
import os
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from . import __version__
from .herdr import TOOLS
from .ledger import FLAGS
from .text import printable


GREEN, YELLOW, RED, CYAN = "#34d399", "#fbbf24", "#f87171", "#38bdf8"
STYLES = {
    "fresh": CYAN, "converged": GREEN, "needs-apply": YELLOW, "needs-onboarding": YELLOW,
    "needs-attention": RED, "create": GREEN, "update": YELLOW, "remove": YELLOW,
    "skip": CYAN, "conflict": RED, "qualified": GREEN, "trial": YELLOW, "retired": "dim",
    "primary": GREEN, "open": CYAN, "reverify": YELLOW, "cooldown": YELLOW, "excluded": RED,
}


def color_enabled(stream, mode):
    if mode == "never" or os.environ.get("NO_COLOR"):
        return False
    if mode == "always" or os.environ.get("FORCE_COLOR", "") not in ("", "0"):
        return True
    return stream.isatty() and os.environ.get("TERM", "").lower() != "dumb"


def write(stream, text):
    try:
        stream.write(text)
    except UnicodeEncodeError:
        encoding = stream.encoding or "ascii"
        stream.write(text.encode(encoding, "backslashreplace").decode(encoding))


class Display:
    """Use the same literal cells and report sections in both output formats."""

    def __init__(self, stream, mode="auto"):
        self.stream = stream
        self.console = None
        self.utf8 = codecs.lookup(getattr(stream, "encoding", None) or "utf-8").name == "utf-8"
        if color_enabled(stream, mode):
            try:
                from rich import console
            except ImportError:
                return
            colors = "standard" if os.environ.get("TERM", "").lower() in ("dumb", "unknown") else "auto"
            self.console = console.Console(file=stream, force_terminal=True, force_jupyter=False, no_color=False,
                                           color_system=colors, legacy_windows=None if stream.isatty() else False,
                                           safe_box=False, markup=False, highlight=False, emoji=False)

    def text(self, value, style=""):
        value = printable(value)
        if self.console:
            from rich.text import Text
            return Text(value, style=style)
        return value

    def show(self, block, *, line=False):
        if not self.console:
            write(self.stream, str(block) + "\n")
        elif self.utf8:
            self.console.print(block, soft_wrap=line)
        else:
            # Markdown and third-party renderables may supply their own glyphs.
            with self.console.capture() as capture:
                self.console.print(block, soft_wrap=line)
            write(self.stream, capture.get())

    def line(self, value, style=""):
        self.show(self.text(value, style), line=True)

    def next(self, value):
        self.line("Next: " + value, "bold cyan")

    def table(self, headers, rows, *, rounded=False):
        if self.console:
            from rich import box
            from rich.table import Table
            border = box.ROUNDED if rounded else box.SIMPLE_HEAVY
            table = Table(box=(border if self.utf8 else box.ASCII) if headers else None,
                          show_header=bool(headers), header_style="bold cyan", pad_edge=rounded)
            for index, name in enumerate(headers or [""] * len(rows[0])):
                style = "bold" if index == 0 else ""
                table.add_column(name, overflow="fold", style=style)
            for row in rows:
                table.add_row(*(self.text(v) if isinstance(v, str) else v for v in row))
            return table

        lines = [[printable(v) for v in row] for row in ([headers] if headers else []) + rows]
        widths = [max(len(v) for v in column) for column in zip(*lines)]
        return "\n".join("  ".join(v.ljust(w) for v, w in zip(row, widths)).rstrip() for row in lines)

    def panel(self, title, blocks, style, subtitle=""):
        if self.console:
            from rich import box
            from rich.console import Group
            from rich.panel import Panel
            self.show(Panel(Group(*blocks), title=self.text(title, "bold"), title_align="left",
                            subtitle=self.text(subtitle, "dim") if subtitle else None, subtitle_align="left",
                            box=box.ROUNDED if self.utf8 else box.ASCII, border_style=style))
        else:
            self.line(title)
            for block in blocks:
                self.show(block)
            if subtitle:
                self.line(subtitle)


def overview(view):
    commands = [("Installation", "doctor, apply, uninstall"), ("Routing", "ledger assign, assess, decide, matrix, open"),
                ("Guides", "show [ASSET]")]
    view.panel(f"gongyu v{__version__}", [view.table([], commands)], CYAN)
    view.line("Quick Start", "bold cyan")
    for step in ("gongyu doctor", "gongyu show docs/setup.md", "gongyu apply --dry-run", "gongyu apply"):
        view.line("  " + step)


def error(message, command, suffix):
    topic = ["gongyu"] + ([command] if command else [])
    if command == "ledger" and suffix and suffix[0] in ("matrix", "open", "assign", "assess", "decide"):
        topic += suffix
    hint = "Run '" + " ".join(topic) + " --help'."
    if command == "show" and message.startswith("Unknown asset ID:"):
        message = message.removesuffix(". Run 'gongyu show' to list assets.")
        hint = "Run 'gongyu show' to list assets."
    write(sys.stderr, f"error: {printable(message)}\nhint: {hint}\n")


def home_path(args):
    return Path(args.home).expanduser() if args.home else Path.home()


def display_path(value, args):
    path = Path(value)
    if not args.verbose:
        try:
            actual_home = Path.home()
        except RuntimeError:
            return str(path)  # An explicit --home also works without an ambient profile.
        if actual_home == home_path(args) and path.is_relative_to(actual_home) and ".." not in path.parts:
            return (Path("~") / path.relative_to(actual_home)).as_posix()
    return str(path)


def follow(args, command):
    """Keep the next command in the same explicitly selected installation or ledger."""
    flags = ["home"]
    if not command.startswith("ledger"):
        flags.extend(("codex_home", "copilot_home"))
    if command.startswith(("doctor", "apply")):
        flags.extend(("harnesses", "runtime"))
    if command.startswith("apply"):
        flags.append("manuals")
    result = "gongyu " + command
    for name in flags:
        value = getattr(args, name, None)
        if value is not None:
            value = ",".join(value) if isinstance(value, list) else value
            # Single quotes work in POSIX shells and PowerShell for ordinary paths with spaces.
            if not re.fullmatch(r"[\w./:\\, +~-]+", value):
                return f"Run 'gongyu {command}' with the same scope and home options."
            if " " in value or value.startswith("~") or (os.name != "nt" and "\\" in value):
                value = "'" + value + "'"
            result += f" --{name.replace('_', '-')} {value}"
    if command.startswith("apply") and getattr(args, "update_core", False):
        result += " --update-core"
    return result


def scope_line(selection):
    harnesses = ", ".join(selection["harnesses"]) or "(none)"
    return f"{harnesses} ({selection['origin']['harnesses']}) | runtime: {selection['runtime']} | manuals: {selection['manuals']}"


def action_table(view, args, actions):
    rows = []
    for action in sorted(actions, key=lambda a: a["status"] != "conflict"):
        status = action["status"]
        if not args.verbose and status in ("ok", "absent"):
            continue
        rows.append((view.text(f"[{status}]", STYLES.get(status, "dim")), action["group"], display_path(action["path"], args)))
    return view.table(("Action", "Kind", "Path"), rows) if rows else None


def issues(view, report):
    return [view.text("[issue] " + issue, "bold red") for issue in report["issues"]]


def doctor(view, args, report):
    state = report["summary"]["state"]
    selection, session, ledger = report["selection"], report["runtime_session"], report["ledger"]
    overlay = report["overlay"]
    overlay_path = display_path(overlay["path"], args)
    health = "missing"
    if ledger["exists"]:
        health = "valid" if ledger["valid"] else "invalid"
    selected = list(selection["harnesses"])
    if selection["runtime"] == "herdr":
        selected.extend(TOOLS)
    ready = sum(report["clis"][name]["installed"] for name in selected)
    ok = sum(a["status"] == "ok" for a in report["actions"])
    session_text = (f"In Herdr ({session['terminal_id']})" if session["in_herdr_session"]
                    else "Outside Herdr (HC_TERMINAL_ID is unset)")
    database = display_path(Path(overlay["path"]).with_name("ledger.db"), args)
    grid = [("Scope", scope_line(selection)), ("Session", session_text),
            ("Overlay", view.text(f"{overlay['status']}  {overlay_path}", GREEN if overlay['status'] == 'ok' else YELLOW)),
            ("Ledger", f"{health}  {database} | matrix.md ({ledger['matrix_bytes']} B) | {ledger['open_attempts']} open"),
            ("CLIs", f"{ready}/{len(selected)} selected ready ({', '.join(selected) or 'none'})")]
    for name, info in report["clis"].items():
        if args.verbose or name in selected and args.probe_versions:
            detail = info.get("version") or info.get("version_error") or ""
            grid.append((name, f"{info['path'] or 'missing'} {detail}".rstrip()))
    grid.append(("Files", f"[ok] {ok} up to date"))
    if args.verbose:
        host = report["host"]
        grid.append(("Host", f"{host['os']} {host['arch']} | Python {host['python']}"))
        if host["os"] == "Windows":
            grid.append(("Developer Mode", str(host["windows_developer_mode"])))
        grid.extend((name, selection["origin"][name]) for name in ("runtime", "manuals"))
    blocks = [view.text("Issues", "bold red"), *issues(view, report)] if report["issues"] else []
    blocks.extend((view.text(f"State: {state}", "bold " + STYLES[state]), view.table([], grid)))
    table = action_table(view, args, report["actions"])
    if table is not None:
        blocks.append(table)
    view.panel(f"gongyu doctor v{__version__}", blocks, STYLES[state])
    if state == "converged" and overlay["status"] == "ok" and report["primary_launch_command"]:
        write(view.stream, "Launch: " + printable(report["primary_launch_command"]) + "\n")

    if state == "needs-attention":
        hint = "Resolve the issues above and repeat doctor."
    elif state == "needs-onboarding" and overlay["status"] != "missing":
        hint = f"Complete the Primary Tech Lead binding in {overlay_path}, then repeat apply with the same options."
    elif state != "converged" or health == "missing":
        hint = follow(args, "apply --dry-run")
        if args.herdr_core_home or args.herdr_app_home:
            if hint.startswith("Run "):
                hint = "Confirm the effective Herdr homes for apply. " + hint
            else:
                hint = "Confirm the effective Herdr homes for apply, then preview with " + hint
    elif health == "invalid":
        hint = "Inspect the invalid ledger before recording new work."
    elif not ledger["matrix_bytes"]:
        hint = follow(args, "ledger matrix")
    elif selection["runtime"] == "herdr" and not session["in_herdr_session"]:
        hint = "Open a Herdr GUI terminal and verify permissions before launch."
    else:
        hint = "Verify permissions and follow the role-load check in gongyu show docs/usage.md."
    view.next(hint)


def matrix(view, args, report):
    rows = report["rows"]
    states = Counter(row["state"] for row in rows)
    roles = len({row["role"] for row in rows})
    primary = sum(row["is_primary"] for row in rows)
    active = sum(row["active"] for row in rows)
    score = [f"{len(rows)} {'binding' if len(rows) == 1 else 'bindings'} across {roles} {'role' if roles == 1 else 'roles'}"]
    score.extend(f"{n} {state}" + (f" ({primary} primary)" if state == "qualified" else "")
                 for state, n in states.items())
    score.append(f"{active} open")
    view.line("gongyu ledger matrix" + (f" | {args.role}" if args.role else ""), "bold")
    view.line(" | ".join(score), CYAN)
    if not rows:
        view.next(follow(args, "ledger matrix") if args.role else "gongyu ledger assign --help")
        return

    cells = []
    for row in rows:
        flags = []
        for key, label in FLAGS:
            if row[key]:
                marker = "★ " if label == "primary" and view.utf8 else ""
                flags.append(view.text(marker + label, STYLES[label]))
        identity = [row[key] or "-" for key in ("role", "harness", "route", "model", "effort")]
        cells.append([*identity, view.text(row["state"], STYLES.get(row["state"], "dim")),
                      view.text(", ").join(flags) if flags else "-"])
    view.show(view.table(("Role", "Harness", "Route", "Model", "Effort", "State", "Flags"), cells, rounded=True))
    view.next(follow(args, "ledger open"))


def binding(row):
    return " / ".join(row[key] or "-" for key in ("harness", "route", "model", "effort"))


def elapsed(timestamp, now=None):
    if not isinstance(timestamp, str) or not any(sep in timestamp for sep in ("T", "t", " ")):
        return None
    try:
        started = datetime.fromisoformat(timestamp)
    except ValueError:
        return None
    if started.tzinfo is None:
        started = started.replace(tzinfo=timezone.utc)
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    seconds = max(0, int((current - started).total_seconds()))
    if seconds < 60:
        return f"{seconds}s"
    minutes, rem_s = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes}m {rem_s:02d}s"
    hours, rem_m = divmod(minutes, 60)
    if hours < 24:
        return f"{hours}h {rem_m:02d}m"
    days, rem_h = divmod(hours, 24)
    return f"{days}d {rem_h}h"


def open_work(view, args, report):
    assignments, decisions = report["assignments"], report["decisions"]
    if not assignments and not decisions:
        view.line("0 unassessed assignments, 0 active grants or cooldowns")
    if assignments:
        view.line(f"Unassessed Assignments ({len(assignments)})", "bold cyan")
        for row in assignments:
            view.line(f"  {row['attempt_id']} | task {row['task_id']} | {row['role']}", "bold")
            age = elapsed(row.get("created_at"))
            suffix = f" | elapsed {age}" if age is not None else ""
            view.line(f"    {binding(row['agent'])} | {row['mode']} | {row['trust_level']}{suffix}")
            if args.verbose:
                view.line(f"    Worktree: {row['worktree'] or '-'} | Terminal: {row['terminal_id'] or '-'} | Created: {row['created_at']}")
    if decisions:
        view.line(f"Active Grants & Cooldowns ({len(decisions)})", "bold yellow")
        for row in decisions:
            view.line(f"  #{row['id']} {row['action']} | {row['actor']} | expires {row['expires_at'] or '-'}", "bold")
            if row["target"]:
                view.line("    Target: " + row["target"])
            if row["role"]:
                view.line(f"    {row['role']} | {binding(row)}")
            if row["attempt_id"]:
                view.line("    Attempt: " + row["attempt_id"])
            if args.verbose:
                view.line(f"    Created: {row['created_at']} | Evidence: {row['evidence_ids'] or '-'} | Reason: {row['reason']}")
    hint = "gongyu ledger assign --help"
    if assignments:
        hint = "gongyu ledger assess --help"
    elif decisions:
        hint = follow(args, "ledger matrix")
    view.next(hint)


def receipt(view, args, report):
    if args.ledger_command == "assign":
        row = report["assignment"]
        view.line(f"Assignment {row['attempt_id']} | task {row['task_id']}", "bold green")
        view.line(f"  {row['role']} | {binding(row)} | {row['mode']}")
        hint = "gongyu ledger assess --help"
    elif args.ledger_command == "assess":
        view.line(f"Assessment {report['assessment_id']} | state: {report['state']} (matrix.md updated)", "bold green")
        hint = follow(args, "ledger matrix")
    else:
        action = report["action"]
        view.line(f"Decision {report['decision_id']} | action: {action} (matrix.md updated)", "bold green")
        hint = follow(args, "ledger open" if action in ("approve-grant", "cooldown") else "ledger matrix")
    view.next(hint)


def catalog(view, report):
    rows = []
    for prefix, label in (("docs", "Docs"), ("roles", "Roles"), ("skills", "Skills"), ("herdr", "Herdr Templates")):
        for asset in report["assets"]:
            if asset["id"].startswith(prefix + "/"):
                rows.append((view.text(label, "bold cyan"), asset["id"], asset["description"]))
                label = ""
    view.show(view.table(("Category", "Asset", "Description"), rows, rounded=True))
    view.next("gongyu show docs/setup.md")


def changes(view, args, report):
    applying = args.command == "apply"
    mode, actions = report["summary"]["mode"], report["actions"]
    counts = Counter(a["status"] for a in actions)
    title = "gongyu " + args.command
    if mode == "dry-run":
        title += " --dry-run (no files written)"
    elif mode == "check":
        title += " --check"
    blocks = issues(view, report)
    if applying:
        blocks.append(view.text("Scope: " + scope_line(report["selection"])))
    table = action_table(view, args, actions)
    if table is not None:
        blocks.append(table)
    folded = [f"[{s}] {counts[s]}" for s in ("ok", "absent") if counts[s]]
    subtitle = " | ".join(folded) + " (pass -v to list paths)" if folded and not args.verbose else ""
    failed = bool(report["issues"])
    preview = mode in ("dry-run", "check")
    view.panel(title, blocks, RED if failed else YELLOW if preview else GREEN, subtitle)
    if failed:
        result = "Apply failed" if applying else "Uninstall failed"
        hint = "Resolve the issues above, then preview again with the same options."
    elif applying:
        pending = counts["create"] + counts["update"]
        if preview:
            result = f"Plan: {counts['create']} to create, {counts['update']} to update, 0 conflicts."
            next_command = "doctor --strict"
            if pending:
                next_command = "apply" if mode == "dry-run" else "apply --dry-run"
            hint = follow(args, next_command)
        else:
            unit = "change" if pending == 1 else "changes"
            result = f"Applied {pending} {unit}" if pending else "No changes needed"
            hint = follow(args, "doctor --strict")
            if any(a["group"] == "overlay" and a["status"] == "create" for a in actions):
                hint = "Complete the Primary Tech Lead binding in the new overlay, then repeat apply with the same options."
    elif preview:
        result = f"Uninstall preview | Plan: {counts['remove']} to remove, {counts['skip']} to keep."
        hint = follow(args, "uninstall") if counts["remove"] else "No removal is needed."
    else:
        removed = counts["remove"]
        unit = "entry" if removed == 1 else "entries"
        result = f"Removed {removed} {unit}"
        hint = follow(args, "uninstall --dry-run")
    view.line(result, "bold red" if failed else "bold")
    if not applying:
        view.line("Preserved: " + display_path(home_path(args) / ".agents/local", args).replace(os.sep, "/") + "/")
    view.next(hint)


def render(args, report, stream):
    if "content" in report:
        if stream.isatty() and args.asset.endswith(".md"):
            view = Display(stream, args.color)
            if view.console:
                from rich.markdown import Markdown
                view.show(Markdown(report["content"]))
                return
        write(stream, report["content"])
        return
    mode = args.color
    if "markdown" in report and not stream.isatty():
        if mode != "always":
            write(stream, report["markdown"])
            return
        mode = "never"  # An explicit table in a pipe still carries no terminal controls.
    view = Display(stream, mode)
    if args.command == "doctor":
        doctor(view, args, report)
    elif args.command in ("apply", "uninstall"):
        changes(view, args, report)
    elif args.command == "show":
        catalog(view, report)
    elif args.ledger_command == "matrix":
        matrix(view, args, report)
    elif args.ledger_command == "open":
        open_work(view, args, report)
    else:
        receipt(view, args, report)
