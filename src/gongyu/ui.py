"""Terminal views of the CLI reports. Raw payloads bypass the presentation layer."""

import codecs
import os
import re
import shutil
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from itertools import groupby
from pathlib import Path
from textwrap import wrap
from unicodedata import east_asian_width

from . import __version__
from .doctor import STARTER_PLACEHOLDER_REASON
from .herdr import TOOLS
from .ledger import FLAGS
from .text import printable


GREEN, YELLOW, RED, CYAN = "#34d399", "#fbbf24", "#f87171", "#38bdf8"
STYLES = {
    "fresh": YELLOW, "converged": GREEN, "needs-apply": YELLOW, "needs-onboarding": YELLOW,
    "needs-attention": RED, "ok": GREEN, "create": GREEN, "update": YELLOW, "remove": RED,
    "skip": "dim", "conflict": RED, "qualified": GREEN, "trial": YELLOW, "retired": "dim",
    "primary": GREEN, "open": CYAN, "reverify": YELLOW, "cooldown": YELLOW, "excluded": RED,
}
STATUS_LABELS = {
    "fresh": "Not installed", "converged": "Ready", "needs-apply": "Updates pending",
    "needs-onboarding": "Setup incomplete", "needs-attention": "Action needed",
}
OVERLAY_LABELS = {
    "ok": "ok", "missing": "not created yet", "unverified": "unverified",
    "unresolved-placeholders": "needs edits", "invalid-sections": "invalid sections",
}


class DeferredTable:
    def __init__(self, headers, rows):
        self.headers = headers
        self.rows = rows


class CommandBlock(str):
    """A line that must stay whole inside an action list."""


class GroupHeading(str):
    """A heading aligned with the left edge of the report."""


def has_command_rows(rows):
    return any(isinstance(row[-1], CommandBlock) for row in rows)


def color_enabled(stream, no_color):
    return stream.isatty() and not no_color and not os.environ.get("NO_COLOR") and os.environ.get("TERM", "").lower() != "dumb"


def write(stream, text):
    try:
        stream.write(text)
    except UnicodeEncodeError:
        encoding = stream.encoding or "ascii"
        stream.write(text.encode(encoding, "backslashreplace").decode(encoding))


def cell_width(value):
    value = printable(value)
    return len(value) + sum(east_asian_width(c) in ("F", "W") for c in value)


def path_tokens(value, path):
    pattern = (r'''(?<![^\s"'(\[=:])''' + re.escape(path)
               + r'''(?=$|[\s"')\]]|[.,;:]+(?=$|[\s"')\]]))''')
    for match in re.finditer(pattern, value):
        left, right = match.span()
        while left and not value[left - 1].isspace():
            left -= 1
        while right < len(value) and not value[right].isspace():
            right += 1
        yield match, left, right


def needs_path_protection(path, token, width):
    return any(char.isspace() for char in path) or cell_width(token) > width


class Display:
    """Render literal report data with optional terminal styling."""

    def __init__(self, stream, no_color=False):
        self.stream = stream
        self.console = None
        self.paths = set()
        self.pending_gap = False
        self.tty = stream.isatty()
        self.width = shutil.get_terminal_size((80, 24)).columns if self.tty else 80
        self.utf8 = codecs.lookup(getattr(stream, "encoding", None) or "utf-8").name == "utf-8"
        if color_enabled(stream, no_color):
            try:
                from rich import console
            except ImportError:
                return
            colors = "standard" if os.environ.get("TERM", "").lower() == "unknown" else "auto"
            self.console = console.Console(file=stream, force_terminal=True, force_jupyter=False, no_color=False,
                                           color_system=colors, legacy_windows=None,
                                           safe_box=False, markup=False, highlight=False, emoji=False)

    def text(self, value, style=""):
        if self.console:
            from rich.text import Text
            if isinstance(value, Text):
                return value
            return Text(printable(value), style=style)
        return printable(value)

    def show(self, block, *, line=False):
        """Write a prepared renderable, which can contain formatting or line breaks."""
        if isinstance(block, DeferredTable):
            self.records(block.headers, block.rows)
            return
        if self.pending_gap:
            write(self.stream, "\n")
            self.pending_gap = False
        if not self.console:
            write(self.stream, str(block) + "\n")
        elif self.utf8:
            self.console.print(block, soft_wrap=line)
        else:
            # Markdown and third-party renderables may supply their own glyphs.
            with self.console.capture() as capture:
                self.console.print(block, soft_wrap=line)
            write(self.stream, capture.get())

    def line(self, value, style="", *, continuation=None):
        content = self.text(value, style)
        plain = str(content)
        width = min(self.width, 100)
        if not self.tty or cell_width(plain) <= width:
            self.show(content, line=True)
            return
        indent = continuation if continuation is not None else plain[:len(plain) - len(plain.lstrip())]
        available = max(1, width - cell_width(indent))
        for path in sorted(self.paths, key=len, reverse=True):
            for match, left, right in path_tokens(plain, path):
                if needs_path_protection(path, plain[left:right], available):
                    if any(char.isspace() for char in path):
                        left, right = match.span()
                    before, after = plain[:left].rstrip(), plain[right:].lstrip()
                    if before:
                        self.line(content[:len(before)], continuation=continuation)
                    self.show(content[left:right], line=True)
                    if after:
                        self.line(content[len(plain) - len(after):], continuation=continuation)
                    return
        if any(east_asian_width(c) in ("F", "W") for c in plain):
            width = max(1, width // 2)
        lines = wrap(plain, width=width, break_long_words=False, break_on_hyphens=False,
                     subsequent_indent=indent, replace_whitespace=False, drop_whitespace=True) or [""]
        offset = 0
        for index, line in enumerate(lines):
            prefix = indent if index else ""
            segment = line.removeprefix(prefix)
            start = plain.index(segment, offset)
            offset = start + len(segment)
            self.parts(prefix, content[start:offset])

    def joined(self, *values):
        """Assemble literal cells with independent styles."""
        if self.console:
            from rich.text import Text
            return Text().join(self.text(value) for value in values)
        return "".join(printable(value) for value in values)

    def parts(self, *values):
        self.show(self.joined(*values), line=True)

    def heading(self, command, status, style="", *, version=None):
        subject = f"gongyu {command}" if command else "gongyu"
        cells = [self.text(subject, "bold"), "  ", self.text(status, style)]
        if version:
            cells.extend(("  ", self.text("v" + version, "dim")))
        self.parts(*cells)

    def badge(self, status, style):
        symbol, fallback = {GREEN: ("●", "*"), YELLOW: ("▲", "!"), RED: ("✖", "x")}[style]
        return (symbol if self.utf8 else fallback) + " " + status

    def gap(self):
        if self.tty:
            self.pending_gap = True
        else:
            write(self.stream, "\n")

    def group(self, title):
        if self.tty:
            self.gap()
        self.line(title, "bold")

    def next(self, value):
        if self.tty:
            self.gap()
            self.parts(self.text("Next: ", "dim"), self.text(value, CYAN if value.startswith("gongyu ") else ""))
        else:
            self.command("Next: " + value)

    def command(self, value, style=""):
        """Print a complete shell command without wrapping."""
        self.show(self.text(value, style), line=True)

    def field(self, label, value, style=""):
        """Keep an identifier or path intact, including any embedded spaces."""
        if not self.tty:
            self.command(label + printable(value), style)
            return
        if cell_width(label + str(value)) > self.width:
            if label.strip():
                self.command(label.rstrip(), "dim")
            label = ""
        if isinstance(value, str):
            value = self.text(value, style)
        self.parts(self.text(label, "dim"), value)

    def table(self, headers, rows):
        if self.tty:
            return DeferredTable(headers, rows)
        lines = [[printable(value) for value in row] for row in ([headers] if headers else []) + rows]
        widths = [max(len(value) for value in column) for column in zip(*lines)]
        return "\n".join("  ".join([*(v.ljust(w) for v, w in zip(row[:-1], widths)), row[-1]]) for row in lines)

    def records(self, headers, rows):
        if not rows:
            return
        if not self.tty and not has_command_rows(rows):
            self.show(self.table(headers, rows))
            return

        records = [row for row in rows if not isinstance(row[-1], CommandBlock)]
        widths = [max(cell_width(name), *(cell_width(row[i]) for row in records))
                  for i, name in enumerate(headers)]
        width = min(self.width, 100)
        last = headers[-1]
        prefix_width = sum(widths[:-1]) + 2 * len(headers)
        available = width - prefix_width
        if last in ("Capabilities", "Description") and available >= 20:
            widths[-1] = min(widths[-1], available)
        # Move long paths or flags below their row while keeping their text intact.
        continuation = last in ("Flags", "Path") and sum(widths[:-1]) + 2 * (len(headers) - 1) <= width
        last_header_fits = cell_width(last) <= available
        aligned = self.tty and (widths[-1] <= available or continuation)

        def print_row(row, *, header=False):
            cells = ["  "]
            for value, size in zip(row[:-1], widths):
                cells.extend((self.text(value, "dim") if header else value, " " * (size - cell_width(value) + 2)))
            value = row[-1]
            if continuation and (not last_header_fits or cell_width(value) > available):
                self.parts(*cells[:-1])
                if not header:
                    self.field("    " + last + ": ", value)
            elif cell_width(value) > widths[-1]:
                lines = wrap(printable(value), width=widths[-1], break_long_words=False, break_on_hyphens=False)
                self.parts(*cells, lines[0])
                for line in lines[1:]:
                    self.command(" " * prefix_width + line)
            else:
                self.parts(*cells, self.text(value, "dim") if header else value)

        if aligned:
            print_row(headers, header=True)
        for index, row in enumerate(rows):
            if isinstance(row[-1], CommandBlock):
                command = row[-1]
                style = RED if command.startswith("  - ") else GREEN if command.startswith("  + ") else "dim"
                self.command(("  " if self.tty else "") + command, style)
            elif aligned:
                print_row(row)
            else:
                for name, value in zip(headers, row):
                    self.field(f"  {name}: ", value)
            if not aligned and (index + 1 == len(rows) or not isinstance(rows[index + 1][-1], CommandBlock)):
                self.gap()

    def label_rows(self, rows):
        width = max(cell_width(label) for label, _ in rows)
        for label, value in rows:
            column = "  " + label + " " * (width - cell_width(label) + 2)
            if cell_width(column + str(value)) <= min(self.width, 100):
                self.parts(self.text(column, "dim"), value)
            else:
                if label:
                    self.command("  " + label, "dim")
                self.line(self.joined("  ", value))

    def blocks(self, blocks):
        for block in blocks:
            if isinstance(block, GroupHeading):
                self.group(block)
            elif isinstance(block, CommandBlock):
                self.command("  " + block)
            else:
                self.line(self.joined("  ", block))

    def section(self, title, blocks, footer=""):
        self.line(title)
        for block in blocks:
            self.show(block)
        if footer:
            self.line(footer)


def overview(view, groups):
    commands = [(label, ", ".join(names)) for label, names in groups.items()]
    if view.tty:
        view.heading("", "command overview", version=__version__)
        view.gap()
        view.label_rows(commands)
        view.group("Quick Start")
    else:
        view.section(f"gongyu v{__version__}", [view.table([], commands)])
        view.line("Quick Start")
    for step in ("gongyu doctor", "gongyu show docs/setup.md", "gongyu apply --dry-run", "gongyu apply"):
        view.command("  " + step)
    view.line("Run 'gongyu <command> --help' for options.")


def error(message, hint, *, notes=(), command=None, no_color=False):
    if message.startswith("Unknown asset ID:"):
        message = message.removesuffix(". Run 'gongyu show' to list assets.")
    if not sys.stderr.isatty():
        lines = [f"error: {printable(message)}", *map(printable, notes), f"hint: {printable(hint)}"]
        write(sys.stderr, "\n".join(lines) + "\n")
        return
    view = Display(sys.stderr, no_color)
    view.heading(command, view.badge("error", RED), RED)
    view.gap()
    view.line("  " + message, RED)
    for note in notes:
        view.line("  " + note)
    view.gap()
    view.command("Hint: " + hint, "dim")


def home_path(args):
    return Path(args.home).expanduser() if args.home else Path.home()


def custom_home(args):
    if not getattr(args, "home", None):
        return None
    home = home_path(args)
    try:
        return home if home != Path.home() else None
    except RuntimeError:
        return home


def display_path(value, args):
    path = Path(value)
    if not getattr(args, "verbose", False):
        home = home_path(args)
        if path.is_relative_to(home) and ".." not in path.parts:
            prefix = "<home>" if custom_home(args) else "~"
            return (Path(prefix) / path.relative_to(home)).as_posix()
    return str(path)


def origin_label(origin):
    return "saved" if origin == "persisted" else origin


def scope_rows(selection):
    harnesses = ", ".join(selection["harnesses"]) or "(none)"
    origin = selection["origin"]["harnesses"]
    runtime = "none (no worker dispatch)" if selection["runtime"] == "none" else "herdr"
    return [("Harnesses", f"{harnesses} ({origin_label(origin)})"), ("Runtime", runtime)]


def action_table(view, args, actions, *, fold_creates=False):
    headers = ("Action", "Kind", "Path")
    rows = []
    for action in sorted(actions, key=lambda a: a["status"] != "conflict"):
        status = action["status"]
        if not args.verbose and (status in ("ok", "absent") or fold_creates and status == "create"):
            continue
        label = "[skipped]" if status == "skip" else f"[{status}]"
        rows.append((view.text(label, STYLES.get(status, "dim")),
                     action["group"], display_path(action["path"], args)))
        before, after = action.get("before_command"), action.get("after_command")
        if before is not None and before == after:
            rows.append(("", "", CommandBlock("  command unchanged; template body changed")))
            if not view.tty:
                rows.append(("", "", CommandBlock("  " + before)))
        else:
            for mark, command in (("-", before), ("+", after)):
                if command is not None:
                    rows.append(("", "", CommandBlock(f"  {mark} {command}")))
    if has_command_rows(rows):
        return DeferredTable(headers, rows)
    return view.table(headers, rows) if rows else None


def legacy_manuals(view, args, report):
    if report.get("legacy_manuals"):
        yield GroupHeading("Legacy Herdr skills left untouched for owner review and optional cleanup.")
        for path in report["legacy_manuals"]:
            value = display_path(path, args)
            yield CommandBlock(value) if view.tty else view.text(value)


def issues(view, args, report):
    messages = report["issues"]
    home = custom_home(args) if messages and not args.verbose else None
    if home is not None:
        # Prefer full known paths so their spelling matches the action table.
        paths = [a["path"] for a in report["actions"]] + report.get("shadows", [])
        paths.extend(issue["path"] for issue in report.get("permissions", {}).get("issues", []))
        labels = {path: display_path(path, args) for path in paths if Path(path).is_relative_to(home)}
        labels[str(home) + os.sep] = "<home>" + os.sep
        options = "|".join(re.escape(path) for path in sorted(labels, key=len, reverse=True))
        pattern = re.compile(r"""(?<![^\s"'(\[])(?:""" + options + ")")
        messages = [pattern.sub(lambda match: labels[match[0]], message) for message in messages]
    return [view.text("[issue] " + issue, RED) for issue in messages]


def overlay_problems(view, args, problems):
    placeholders = {}
    for problem in problems:
        reason = problem["reason"]
        if reason.startswith(STARTER_PLACEHOLDER_REASON):
            placeholders.setdefault(problem["line"], []).append(reason.removeprefix(STARTER_PLACEHOLDER_REASON))
    shown = set()
    for problem in problems:
        line = problem["line"]
        reason = problem["reason"]
        if reason.startswith(STARTER_PLACEHOLDER_REASON):
            if line in shown:
                continue
            reason = ", ".join(placeholders[line])
            shown.add(line)
        location = f"line {line}: " if line is not None else ""
        source = f" ({problem['text']})" if args.verbose and problem["text"] else ""
        yield view.text(f"{location}{reason}{source}")


def doctor(view, args, report):
    state = report["summary"]["state"]
    selection, session, ledger = report["selection"], report["runtime_session"], report["ledger"]
    overlay = report["overlay"]
    overlay_path = display_path(overlay["path"], args)
    ledger_error = ledger.get("error")
    invalid_ledger = ledger_error is not None
    health = "invalid" if invalid_ledger else "valid" if ledger["valid"] else "missing"
    selected = list(selection["harnesses"])
    if selection["runtime"] == "herdr":
        selected.extend(TOOLS)
    ready = sum(report["clis"][name]["installed"] for name in selected)
    counts = Counter(a["status"] for a in report["actions"])
    database = display_path(Path(overlay["path"]).with_name("ledger.db"), args)
    if view.tty:
        view.paths.add(printable(database))
    history = f"{health}  {database}"
    if invalid_ledger:
        history += " | " + ledger_error
    else:
        history += f" | {ledger['open_attempts']} unassessed, {ledger['active_decisions']} active grants/cooldowns"
    if args.verbose:
        history += f" | matrix.md ({ledger['matrix_bytes']} B)"
    grid = scope_rows(selection)
    missing_terminal = selection["runtime"] == "herdr" and not session["terminal_id"]
    if args.verbose or selection["runtime"] == "herdr" and not (view.tty and missing_terminal):
        session_text = (f"Terminal ID reported ({session['terminal_id']})" if session["terminal_id"]
                        else "No terminal ID reported")
        grid.append(("Session", session_text))
    overlay_style = GREEN if overlay["status"] == "ok" else YELLOW
    overlay_label = OVERLAY_LABELS[overlay["status"]]
    grid.append(("Local config", view.joined(view.text(overlay_label, overlay_style), "  ", overlay_path)))
    for i, lead in enumerate(report["leads"] or [None]):
        grid.append(("" if view.tty and i else "Tech Lead", binding(lead) if lead else "unset"))
    if view.tty:
        history_style = RED if invalid_ledger else GREEN if ledger["valid"] else YELLOW
        history = view.joined(view.text(health, history_style), "  ", database)
    grid.append(("Routing history", history))
    if view.tty:
        if ledger_error:
            grid.append(("", ledger_error))
        else:
            grid.append(("", f"{ledger['open_attempts']} unassessed, {ledger['active_decisions']} active grants/cooldowns"))
        if args.verbose:
            grid.append(("", f"matrix.md ({ledger['matrix_bytes']} B)"))
    grid.append(("CLIs", f"{ready}/{len(selected)} selected ready ({', '.join(selected) or 'none'})"))
    for name, info in report["clis"].items():
        if args.verbose or name in selected and args.probe_versions:
            detail = info.get("version") or info.get("version_error") or ""
            executable = display_path(info["path"], args) if info["path"] else "missing"
            line = f"{executable} {detail}".rstrip()
            if "acceptances" in info:
                route = info["current_route"]
                modes = dict.fromkeys(info["route_verified"], "no acceptance")
                historical = []
                for row in info["acceptances"]:
                    status = row["result"]
                    if status == "pass":
                        status = "stale" if info.get("version") else "unverified"
                        if row["verified"]:
                            status = "verified"
                    if row["route"] == route:
                        modes[row["launch_mode"]] = status
                    else:
                        historical.append(f"{row['route']}/{row['launch_mode']}: {status}")
                if route is None:
                    line += " | current route unknown"
                else:
                    line += " | current: " + ", ".join(f"{route}/{mode}: {status}" for mode, status in modes.items())
                if "route_hint" in info:
                    line += " | " + info["route_hint"]
                if historical:
                    line += " | history: " + ", ".join(historical)
            grid.append((name, line))
    pending = counts["create"] + counts["update"] + counts["remove"]
    installed = "0 installed" if state == "fresh" else f"{counts['ok']} up to date"
    files = f"{installed}, {pending} pending"
    if view.tty and counts["ok"] and not args.verbose:
        files = view.joined(files, view.text(" (-v to list)", "dim"))
    grid.append(("Files", files))
    if args.verbose:
        host = report["host"]
        grid.append(("Host", f"{host['os']} {host['arch']} | Python {host['python']}"))
        if host["os"] == "Windows":
            grid.append(("Developer Mode", str(host["windows_developer_mode"])))
        origins = ("runtime",)
        grid.extend((f"{name.capitalize()} origin", origin_label(selection["origin"][name])) for name in origins)
    blockers = issues(view, args, report)
    if blockers:
        blockers.insert(0, GroupHeading("Issues"))
    problems = []
    if overlay["problems"]:
        problems.append(GroupHeading("Local config problems"))
        problems.extend(overlay_problems(view, args, overlay["problems"]))
    problems.extend(view.text(problem["message"], YELLOW) for problem in report["lead_problems"])
    herdr_warnings = report["herdr"]["warnings"] if report["herdr"] else []
    permissions = report["permissions"]
    for warning in overlay["warnings"] + herdr_warnings + permissions["warnings"]:
        problems.append(view.text("Warning: " + warning, YELLOW))
    details = []
    if args.verbose:
        for harness, reason in permissions["not_inspected"].items():
            details.append(view.text(f"{harness}: {reason}"))
    if overlay["deviations"]:
        if view.tty and not args.verbose:
            details.append(view.text("Owner-approved deviations present (-v to list).", "dim"))
        else:
            details.append(GroupHeading("Owner-Approved Deviations"))
            for entry in overlay["deviations"]:
                details.append(view.text(f"line {entry['line']}: {entry['text']}"))
    table = action_table(view, args, report["actions"], fold_creates=state == "fresh")
    legacy = []
    if report["legacy_suggestions"]:
        legacy.append(GroupHeading("Legacy artifacts left untouched for owner review and optional cleanup."))
        for item in report["legacy_suggestions"]:
            suffix = f":{item['line']}" if "line" in item else ""
            reference = display_path(item["path"], args) + suffix
            legacy.append(CommandBlock(reference) if view.tty else view.text(reference))
            command = "Suggested command: " + item["command"]
            legacy.append(CommandBlock(command) if view.tty else view.text(command))

    status = f"{STATUS_LABELS[state]} ({state})"
    pending_hint = "Use -v to list pending paths or run gongyu apply --dry-run to preview."
    if view.tty:
        if missing_terminal:
            problems.append(view.text("No terminal ID reported. Open a Herdr GUI terminal before dispatch.", YELLOW))
        style = STYLES[state]
        view.heading("doctor", view.badge(status, style), style, version=__version__)
        if blockers or problems or invalid_ledger:
            view.gap()
            view.blocks(blockers + problems)
            if invalid_ledger:
                view.line("  Warning: Routing history could not be verified.", YELLOW)
            permission_details(view, args, permissions)
        view.gap()
        show_home(view, args)
        view.label_rows(grid)
        if state == "fresh" and counts["create"] and not args.verbose:
            view.line("  " + pending_hint, "dim")
        if details:
            view.gap()
            view.blocks(details)
        if table is not None:
            view.group("Static checks")
            view.show(table)
        if legacy:
            view.gap()
            view.blocks(legacy)
    else:
        blocks = [*blockers, "Status: " + status, view.table([], grid)]
        if state == "fresh" and counts["create"] and not args.verbose:
            blocks.append(pending_hint)
        blocks.extend(problems + details)
        if table is not None:
            blocks.extend(("Static checks", table))
        view.section(f"gongyu doctor v{__version__}", blocks + legacy)
        permission_details(view, args, permissions)
        if invalid_ledger:
            view.line("Warning: Routing history could not be verified.")

    commands = report.get("launch_commands", {})
    if view.tty and commands:
        view.group("Launch")
    for command in commands.values():
        view.command(("  " if view.tty else "Launch: ") + command)
    if state == "needs-attention":
        if view.tty:
            view.gap()
        view.command("Hint: " + report["error"]["hint"], "dim")


def permission_details(view, args, permissions):
    indent = "  " if view.tty else ""
    for issue in permissions["issues"]:
        if "snippet" in issue:
            path = display_path(issue["path"], args)
            if issue["code"] == "unsupported":
                view.line(f"{indent}Reference form for {path}")
            else:
                action = (f"create {path} with this baseline" if issue["code"] == "missing_file"
                          else f"repair {path} as needed and merge this baseline into it")
                view.line(f"{indent}After owner approval, {action}.")
            write(view.stream, issue["snippet"])
        if "command" in issue:
            view.line(f"{indent}If the owner approves keeping this setting, replace <dur> and <why> and record the grant.")
            view.command(indent + issue["command"])


def matrix(view, args, report):
    rows = report["rows"]
    states = Counter(row["state"] for row in rows)
    roles = len({row["role"] for row in rows})
    primary = sum(row["is_primary"] for row in rows)
    active = sum(row["active"] for row in rows)
    score = [f"{len(rows)} {'binding' if len(rows) == 1 else 'bindings'} across {roles} {'role' if roles == 1 else 'roles'}"]
    score.extend(f"{n} {state}" + (f" ({primary} primary)" if state == "qualified" else "")
                 for state, n in states.items())
    score.append(f"{active} {'binding' if active == 1 else 'bindings'} with unassessed attempts")
    if view.tty:
        view.heading("matrix", score[0])
        view.gap()
        show_home(view, args)
        if args.role:
            view.field("  Filter: ", args.role)
        view.line("  " + " | ".join(score[1:]))
    else:
        view.line("gongyu matrix" + (f" | {args.role}" if args.role else ""))
        view.line(" | ".join(score))
    if notice := report.get("route_notice"):
        view.line(("  " if view.tty else "") + notice, "dim")
    if not rows:
        return

    identity_keys = ["role", "harness"]
    if view.tty or args.verbose or any(row["route"] != "default" for row in rows):
        identity_keys.append("route")
    identity_keys.extend(("model", "effort"))

    def cells(row, keys):
        flags = []
        for key, label in FLAGS:
            if row[key]:
                marker = "★ " if label == "primary" and view.utf8 else ""
                flags.append(view.text(marker + label, STYLES[label]))
        return [*(row[key] or "-" for key in keys), view.text(row["state"], STYLES.get(row["state"], "dim")),
                view.text(", ").join(flags) if flags else "-"]

    rows = sorted(rows, key=lambda row: row["role"])
    if view.tty:
        identity_keys.remove("role")
        headers = [*(key.capitalize() for key in identity_keys), "State", "Flags"]
        for role, entries in groupby(rows, key=lambda row: row["role"]):
            view.group(role)
            view.records(headers, [cells(row, identity_keys) for row in entries])
    else:
        headers = [*(key.capitalize() for key in identity_keys), "State", "Flags"]
        view.records(headers, [cells(row, identity_keys) for row in rows])


def binding(row):
    return " / ".join(row[key] or "-" for key in ("harness", "route", "model", "effort"))


def elapsed(timestamp, now=None):
    started = display_time(timestamp)
    if started is None:
        return None
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return duration(max(0, int((current - started).total_seconds())))


def display_time(timestamp):
    if not isinstance(timestamp, str) or not any(sep in timestamp for sep in ("T", "t", " ")):
        return None
    try:
        value = datetime.fromisoformat(timestamp)
    except ValueError:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def duration(seconds):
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


def expiry_text(timestamp, verbose, now=None):
    expiry = display_time(timestamp)
    if verbose or expiry is None:
        return f"expires {timestamp or '-'}"
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    remaining = (expiry - current).total_seconds()
    if remaining <= 0:
        return "expired"
    relative = duration(int(remaining)).split()[0]
    utc = expiry.astimezone(timezone.utc)
    return f"expires in {relative} ({utc:%Y-%m-%d %H:%M} UTC)"


def note_target(note):
    return note["harness"] if note["model"] is None else f"{note['harness']} / {note['model']}"


def note_lines(view, notes, *, indent=""):
    for note in notes:
        view.line(f"{indent}Note ({note_target(note)}): {note['note']}")


def worker_note_receipt(view, report):
    if "note" in report:
        note = report["note"]
        view.line(f"Saved note ({note_target(note)}).")
        note_lines(view, [note], indent="  ")
        if not report["known_model"]:
            warning = f"Unknown model {note['model']!r} for {note['harness']}."
            if report["suggestion"] is not None:
                warning += f" Did you mean {report['suggestion']!r}?"
            view.line(warning, YELLOW)
    elif "target" in report:
        status = "Cleared note" if report["removed"] else "No note found"
        view.line(f"{status} ({note_target(report['target'])}).")
    elif report["notes"]:
        note_lines(view, report["notes"])
    elif not view.tty:
        view.line("No worker notes.")


TERMINAL_ERRORS = {
    "outside_herdr": "outside Herdr",
    "hc_not_found": "hc not found",
    "timeout": "lookup timed out",
    "exec_failed": "could not run hc",
    "bad_response": "invalid response from hc",
    "output_too_large": "hc response too large",
    "budget": "lookup time budget exhausted",
}


def herdr_activity(view, terminal):
    lookup = terminal["lookup"]
    style = ""
    if lookup == "found":
        state, status = terminal["state"], terminal["status"]
        detail = f"{terminal['address']} {state}"
        if state == "live" and status is not None:
            detail += f", {status}"
            if status == "blocked":
                style = YELLOW
        parts = []
        if terminal["reason"] is not None:
            parts.append(terminal["reason"])
        if state == "finished" and terminal["exit_code"] is not None:
            parts.append(f"exit {terminal['exit_code']}")
        if parts:
            detail += " (" + ", ".join(parts) + ")"
        if terminal["parent"] is not None:
            detail += f" | parent {terminal['parent']}"
    elif lookup == "none":
        detail = "none labeled"
    elif lookup == "ambiguous":
        detail, style = "ambiguous", YELLOW
    else:
        error = terminal["error"]
        reason = f"hc exited with status {error[5:]}" if error.startswith("exit_") else TERMINAL_ERRORS[error]
        detail = f"unavailable ({reason})"
    view.line("    Herdr: " + detail, style)


def open_work(view, args, report):
    current = datetime.now(timezone.utc)
    assignments, decisions = report["assignments"], report["decisions"]
    if view.tty:
        view.heading("status", f"{len(assignments)} unassessed, {len(decisions)} active grants or cooldowns")
        show_home(view, args, blank=True)
    elif not assignments and not decisions:
        view.line("0 unassessed assignments, 0 active grants or cooldowns")
    if assignments:
        title = f"Unassessed Assignments ({len(assignments)})"
        view.group(title)
        for row in assignments:
            attempt = row.get("short_attempt_id", row["attempt_id"])
            label = f"  task {row['task_id']} | {row['role']} | "
            if view.tty:
                if cell_width(label + attempt) <= view.width:
                    view.parts(label, view.text(attempt, CYAN))
                else:
                    view.line(label.removesuffix(" | "))
                    view.command(attempt, CYAN)
            else:
                view.line(label + attempt)
            age = elapsed(row.get("created_at"), now=current)
            suffix = f" | elapsed {age}" if age is not None else ""
            view.line(f"    {binding(row['agent'])} | {row['mode']} | {row['trust_level']}{suffix}")
            if "terminal" in row:
                herdr_activity(view, row["terminal"])
            note_lines(view, row["notes"], indent="    ")
            if args.verbose:
                if view.tty:
                    view.field("    Worktree: ", row['worktree'] or '-')
                    view.field("    Terminal: ", row['terminal_id'] or '-')
                    view.line(f"    Created: {row['created_at']}")
                else:
                    view.line(f"    Worktree: {row['worktree'] or '-'} | Terminal: {row['terminal_id'] or '-'} | Created: {row['created_at']}")

        if view.tty and not args.verbose:
            view.line("  Use -v to show full assignment details.", "dim")
    active_decisions(view, decisions, current=current, verbose=args.verbose, fold_grants=not args.verbose)
    if not view.tty and assignments and not args.verbose:
        view.line("Use -v to show full assignment details.")


def active_decisions(view, decisions, *, current, verbose, fold_grants=False):
    def decision_key(row):
        expiry = display_time(row["expires_at"])
        return expiry is not None, expiry or current, row["decision_id"]

    cooldowns = sorted((row for row in decisions if row["action"] == "cooldown"), key=decision_key)
    grants = sorted((row for row in decisions if row["action"] == "approve-grant"), key=decision_key)
    def show_decision(row):
        expiry = expiry_text(row["expires_at"], verbose, now=current)
        heading = f"  #{row['decision_id']} {row['action']} | {row['actor']} | "
        if view.tty:
            deadline = display_time(row["expires_at"])
            expiring = deadline is not None and timedelta(0) < deadline - current <= timedelta(days=7)
            view.parts(heading, view.text(expiry, YELLOW if expiring else ""))
        else:
            view.line(heading + expiry)
        if row["target"]:
            view.field("    Target: ", row["target"])
        if row["role"]:
            view.line(f"    {row['role']} | {binding(row)}")
        elif row.get("scope") == "agent":
            view.line("    Agent: " + binding(row))
        elif row.get("scope") == "pool":
            view.line("    Pool: " + pool_label(row["pool"]))
        if row["attempt_id"]:
            view.line("    Attempt: " + row["attempt_id"])
        if verbose:
            view.line(f"    Created: {row['created_at']} | Evidence: {', '.join(map(str, row['evidence_ids'])) or '-'} | Reason: {row['reason']}")

    if cooldowns:
        title = f"Active Cooldowns ({len(cooldowns)})"
        view.group(title)
        for row in cooldowns:
            show_decision(row)
    if grants:
        title = f"Active Grants ({len(grants)})"
        view.group(title)
        visible, folded = [], []
        for row in grants:
            expiry = display_time(row["expires_at"])
            if fold_grants and expiry is not None and expiry - current > timedelta(days=7):
                folded.append((row, expiry))
            else:
                visible.append(row)
        for row in visible:
            show_decision(row)
        if folded:
            view.line(f"  Standing (>7d, {len(folded)} folded; rerun with -v to list):", "dim")
            buckets = {}
            for row, expiry in folded:
                head, separator, _ = printable(row["target"]).partition(": ")
                label = head.strip() if separator and 1 <= len(head.strip()) <= 48 else "unprefixed"
                buckets.setdefault(label, []).append((row, expiry))
            for label, rows in sorted(buckets.items(), key=lambda item: item[1][0][1]):
                first = duration(int((rows[0][1] - current).total_seconds())).split()[0]
                last = duration(int((rows[-1][1] - current).total_seconds())).split()[0]
                remaining = first if first == last else f"{first}..{last}"
                view.line(f"    {label} ({len(rows)}) | expires in {remaining}")


def history(view, args, report):
    tty = view.tty
    width = min(100, view.width)

    def prose(text, style="", *, break_long_words=True):
        if not tty:
            view.line(text, style)
            return
        text = printable(text)
        # textwrap counts code points. Reserve two cells when wrapping wide characters.
        cells = cell_width(text)
        size = width // 2 if cells > width and cells > len(text) else width
        for line in wrap(text, width=max(5, size), subsequent_indent="    ", break_on_hyphens=False,
                         break_long_words=break_long_words):
            view.line(line, style)

    def field(label, value):
        text = f"  {label}: {printable(value)}"
        if tty:
            view.field(f"  {label}: ", value)
        else:
            view.line(text)

    events = report["assignments"] + report["assessments"] + report["decisions"] + report["transitions"]
    if tty:
        count = len(events)
        label = ("event" if count == 1 else "events") if count else "matching events"
        view.heading("log", f"{count} {label}")
        show_home(view, args, blank=True)
    else:
        show_home(view, args)
    if not events and not tty:
        view.line("No matching events.")
    for row in sorted(events, key=lambda item: item["event_id"], reverse=True):
        if "assessment_id" in row:
            title = f"Assessment #{row['assessment_id']} | {row['outcome']}"
        elif "decision_id" in row:
            title = f"Decision #{row['decision_id']} | {row['action']}"
        elif "cause" in row:
            title = f"Transition #{row['event_id']} | {row['from_state']} -> {row['to_state']}"
        else:
            title = "Assignment"
        if tty:
            view.gap()
            view.parts(view.text(title, "bold"), view.text(" | ", "dim"), row["created_at"])
        else:
            view.line(f"{title} | {row['created_at']}")
        if row["attempt_id"]:
            field("Attempt", row["attempt_id"])
        if row["task_id"]:
            field("Task", row["task_id"])
        if row.get("role"):
            identity = f"{row['role']} | {binding(row)}"
            if not tty or cell_width("  Binding: " + identity) <= width:
                field("Binding", identity)
            else:
                for key in ("role", "harness", "route", "model", "effort"):
                    field(key.capitalize(), row[key] or "-")
        if "cause" in row:
            view.line(f"  Observed change caused by event #{row['cause']}")
        if row.get("scope") == "pool":
            field("Pool", pool_label(row["pool"]))
        if row.get("scope") == "agent":
            field("Agent", binding(row))
        if "mode" in row:
            view.line(f"  Mode: {row['mode']} | Trust: {row['trust_level']}")
        if "assessor" in row:
            field("Assessor", row["assessor"])
            clean = row["scope_clean"]
            field("Scope clean", "unknown" if clean is None else str(clean).lower())
            view.line(f"  Guardrail breach: {str(row['guardrail_breach']).lower()}",
                      RED if row["guardrail_breach"] else "")
            if row["supersedes"] is not None:
                view.line(f"  Supersedes assessment #{row['supersedes']}")
        if "actor" in row:
            field("Actor", row["actor"])
            if "revoked_decision_id" in row:
                view.line(f"  Revoked decision #{row['revoked_decision_id']}")
            elif row["target"]:
                prose("  Target: " + row["target"], break_long_words=False)
            if "status" in row:
                status = row["status"]
                if "revoked_by" in row:
                    status += f" by decision #{row['revoked_by']}"
                view.line(f"  Status: {status}")
                view.line(f"  Expires: {row['expires_at'] or '-'}")
        if row.get("reason"):
            reason = row["reason"]
            if not args.verbose and len(reason) > 70:
                reason = reason[:67] + "..."
            prose("  Reason: " + reason)
        if row.get("lesson"):
            prose("  Lesson: " + row["lesson"])


def receipt(view, args, report):
    if args.command == "assign":
        row = report["assignment"]
        if view.tty:
            view.field("  Attempt: ", row["attempt_id"], CYAN if args.assessment_pending else "")
            view.field("  Task: ", row["task_id"])
            view.field("  Binding: ", f"{row['role']} | {binding(row)}")
            view.field("  Mode: ", f"{row['mode']} | {row['trust_level']}")
            note_lines(view, report["notes"], indent="  ")
            return
        heading = f"Assignment {row['attempt_id']} | task {row['task_id']}"
        view.line(heading)
        view.line(f"  {row['role']} | {binding(row)} | {row['mode']} | {row['trust_level']}")
        note_lines(view, report["notes"], indent="  ")
    elif args.command == "assess":
        if view.tty:
            view.field("  Assessment: ", f"#{report['assessment_id']} (matrix.md updated)")
            view.field("  State: ", report["state"], STYLES.get(report["state"], ""))
        else:
            view.line(f"Assessment {report['assessment_id']} | state: {report['state']} (matrix.md updated)")
        view.field("  Attempt: ", report["attempt_id"])
    else:
        action = report["action"]
        if view.tty:
            view.field("  Decision: ", f"#{report['decision_id']} | {action} (matrix.md updated)")
        else:
            view.line(f"Decision {report['decision_id']} | action: {action} (matrix.md updated)")
        view.field("  Actor: ", report["actor"])
        if report['attempt_id'] is not None:
            view.field("  Attempt: ", report['attempt_id'])
        if report['target'] is not None:
            view.field("  Target: ", report['target'])
        if report['expires_at'] is not None:
            view.field("  Expires: ", report["expires_at"])
        if action == "revoke":
            view.line(f"  Revoked decision #{report['revoked_decision_id']}")
        if report.get("scope") == "agent":
            view.line("  Agent: " + binding(report["agent"]))
        if report.get("scope") == "pool":
            view.line("  Pool: " + pool_label(report["pool"]))
        if report["binding"]:
            row = report["binding"]
            label = "Binding created: " if report["binding_created"] else ""
            view.line(f"  {label}{row['role']} | {binding(row)}")


def pool_label(pool):
    return f"{pool['harness']} / {pool['route']}" if pool["harness"] else pool["route"]


def catalog_rows(view, rows):
    for row in rows:
        origin = "built-in" if row["builtin"] else "local"
        if row.get("collision"):
            origin += ", packaged name collision"
        title = f"{row['name']} ({origin})"
        view.group(title)
        if "definition" in row:
            view.line("  " + row["definition"])
            view.line("  Verification: " + row["verification"])
        else:
            view.line("  " + row["description"])


def harness_rows(view, rows):
    for row in rows:
        guards = row["launch_guards"]
        nested = "launch" if guards["nested_delegation"] else "prompt"
        lifecycle = "launch" if guards["hc_lifecycle"] else "prompt"
        role = "lead and worker" if row["can_lead"] else "worker only"
        capabilities = ", ".join(row["capabilities"]) or "-"
        view.line(f"{row['harness']} | route {row['default_route']} | capabilities {capabilities} | "
                  f"{role} | worker guards: nested delegation {nested}, hc exec and force-send {lifecycle}")
        modes = row["worker_permission_modes"]
        if modes:
            view.line("  Worker permission modes: " + ", ".join(modes))
        choices = row["effort_choices"]
        if choices:
            view.line("  Effort choices from captured help: " + ", ".join(choices))
        else:
            view.line("  Effort choices: unverified")


def agent_card(view, card):
    view.line("Agent: " + binding(card["identity"]), "bold")
    view.line("Tech Lead: " + ("yes" if card["is_lead"] else "no"))
    if card["launcher_key"]:
        view.line("Expected launcher: " + card["launcher_key"])
    worker = card["worker"]
    if worker:
        view.line("Worker (shared across routes) | permission mode: " + (worker["permission_mode"] or "—"))
        view.line("Expected template: " + worker["template_name"])
    else:
        view.line("Worker: not registered")
    if card["settings"]:
        harness_rows(view, [card["settings"]])
    note_lines(view, card["notes"])
    for row in card["bindings"]:
        flags = [name for name in ("is_primary", "owner_excluded", "active", "reverify", "cooldown") if row[name]]
        view.line(f"Role: {row['role']} | {row['state']} | last verified: {row['last_verified_at'] or 'never'}"
                  + (" | " + ", ".join(flags) if flags else ""))
        for score in row["assessments"]:
            view.line(f"  Assessment #{score['assessment_id']} | {score['attempt_id']} | {score['outcome']}"
                      f" | {score['created_at']}")
    for row in card["acceptances"]:
        view.line(f"Recorded acceptance: {row['launch_mode']} | {row['result']} | {row['harness_version']}"
                  f" | {row['created_at']}")
    for row in card["decisions"]:
        target = row["target"] or row.get("scope")
        if row.get("pool"):
            target += " " + pool_label(row["pool"])
        if row["role"]:
            target += " | " + row["role"]
        view.line(f"Active {row['action']} #{row['decision_id']} | {target} | expires {row['expires_at']}")


def catalog(view, report):
    assets = report["assets"]
    groups = (("docs", "Docs"), ("roles", "Roles"), ("skills", "Skills"), ("herdr", "Herdr Templates"))
    rows = []
    if view.tty:
        view.heading("show", f"{len(assets)} assets")
    for prefix, label in groups:
        entries = [(asset["id"], asset["description"]) for asset in assets if asset["id"].startswith(prefix + "/")]
        if not entries:
            continue
        if view.tty:
            view.group(label)
            view.records(("Asset", "Description"), entries)
        else:
            rows.extend((label if i == 0 else "", asset, description)
                        for i, (asset, description) in enumerate(entries))
    if not view.tty:
        view.records(("Category", "Asset", "Description"), rows)


def changes(view, args, report):
    applying = args.command == "apply"
    mode, actions = report["summary"]["mode"], report["actions"]
    counts = Counter(a["status"] for a in actions)
    title = "gongyu " + args.command
    if mode == "dry-run":
        title += " --dry-run (no files written)"
    elif mode == "check":
        title += " --check"
    blockers = issues(view, args, report)
    table = action_table(view, args, actions)
    tail = [*legacy_manuals(view, args, report), *(view.text(note) for note in report.get("notes", ()))]
    warnings = [view.text("Warning: " + text, YELLOW) for text in report.get("warnings", ())]
    failed = bool(blockers)
    preview = mode in ("dry-run", "check")
    overlay_warning = None
    if applying:
        overlay = report["overlay"]
        if overlay["status"] in ("unresolved-placeholders", "invalid-sections"):
            path = display_path(overlay["path"], args)
            detail = ("unresolved placeholders" if overlay["status"] == "unresolved-placeholders"
                      else "invalid overlay sections")
            roles_written = not (preview or failed) and any(
                a["group"] == "role" and a["status"] in ("create", "update") for a in actions)
            lead = "Roles written, but " if roles_written else ""
            overlay_warning = view.text(f"{lead}{path} still has {detail}.", YELLOW)
            warnings.append(overlay_warning)
    if failed:
        result = "Preview blocked" if preview else "Apply failed" if applying else "Uninstall failed"
    elif applying:
        pending = counts["create"] + counts["update"] + counts["remove"]
        if preview:
            removals = f", {counts['remove']} to remove" if counts["remove"] else ""
            result = f"Plan: {counts['create']} to create, {counts['update']} to update{removals}, 0 conflicts."
        elif pending:
            unit = "change" if pending == 1 else "changes"
            result = f"Applied {pending} {unit}"
        else:
            result = "No files changed" if overlay_warning else "No changes needed"
    elif preview:
        result = f"Uninstall preview | Plan: {counts['remove']} to remove, {counts['skip']} skipped."
    else:
        removed = counts["remove"]
        unit = "entry" if removed == 1 else "entries"
        result = f"Removed {removed} {unit}, {counts['skip']} skipped."
    if view.tty:
        style = RED if failed else YELLOW if preview or warnings else GREEN
        command = title.removeprefix("gongyu ").removesuffix(" (no files written)")
        outcome = result
        if preview and not failed:
            outcome = "preview (no files written)"
        elif overlay_warning and not failed:
            outcome += " (setup incomplete)"
        view.heading(command, view.badge(outcome, style), style)
        view.gap()
        if blockers or warnings:
            view.blocks(blockers + warnings)
            view.gap()
        show_home(view, args)
        if applying:
            view.label_rows(scope_rows(report["selection"]))
        if preview and not failed:
            view.line("  " + result)
        if not args.verbose:
            folded = [f"{counts[key]} {label}" for key, label in (("ok", "up to date"), ("absent", "absent"))
                      if counts[key]]
            if folded:
                view.line("  " + ", ".join(folded) + " (-v to list)", "dim")
        if table is not None:
            view.gap()
            view.show(table)
        if tail:
            view.gap()
            view.blocks(tail)
    else:
        blocks = list(blockers)
        if applying:
            blocks.append(view.table([], scope_rows(report["selection"])))
        if table is not None:
            blocks.append(table)
        folded = [f"[{key}] {counts[key]}" for key in ("ok", "absent") if counts[key]]
        subtitle = " | ".join(folded) + " (pass -v to list paths)" if folded and not args.verbose else ""
        view.section(title, blocks + tail + warnings, subtitle)
        view.line(result)
    if not applying and not failed:
        local = home_path(args) / ".agents/local"
        if local.is_dir():
            label = "  Preserved: " if view.tty else "Preserved: "
            view.field(label, display_path(local, args).replace(os.sep, "/") + "/")


def protect_paths(view, args, report):
    """Register paths and spaced identifiers so wrapping keeps them copyable."""
    if not view.tty:
        return
    def visit(value, key=""):
        if isinstance(value, dict):
            for name, item in value.items():
                visit(item, name)
        elif isinstance(value, (list, tuple)):
            for item in value:
                visit(item, key)
        elif isinstance(value, str) and value and key in (
                "path", "worktree", "archive", "archive_directory", "matrix", "legacy_manuals", "shadows"):
            view.paths.add(printable(value))
            if Path(value).is_absolute():
                view.paths.add(printable(display_path(value, args)))
        elif isinstance(value, str) and key in ("attempt_id", "short_attempt_id", "task_id", "model", "role", "route",
                                                "terminal_id"):
            if any(char.isspace() for char in value):
                view.paths.add(printable(value))
    visit(report)


def show_home(view, args, *, blank=False):
    if (home := custom_home(args)) is not None:
        if blank:
            view.gap()
        view.field("  Home: " if view.tty else "Home  ", home)


def render_markdown(view, content):
    from rich.markdown import Heading, Markdown, TableElement

    class BorderlessTable(TableElement):
        def __rich_console__(self, console, options):
            for table in super().__rich_console__(console, options):
                table.box = None
                yield table

    class BorderlessHeading(Heading):
        def __rich_console__(self, console, options):
            if self.tag == "h1":
                # Rich 13.7 wraps H1 in a Panel. Keep the centered text.
                title = self.text.copy()
                title.justify = "center"
                yield title
            else:
                yield from super().__rich_console__(console, options)

    class Document(Markdown):
        elements = {**Markdown.elements, "table_open": BorderlessTable, "heading_open": BorderlessHeading}

    view.show(Document(content))


def report_heading(view, args, report):
    command = report["command"]
    counts = {
        "harness list": ("harnesses", "registered harness", "registered harnesses"),
        "lead list": ("leads", "registered lead", "registered leads"),
        "worker list": ("workers", "registered worker", "registered workers"),
        "role list": ("roles", "role", "roles"),
        "capability list": ("capabilities", "capability", "capabilities"),
        "grant list": ("decisions", "active grant", "active grants"),
        "cooldown list": ("decisions", "active cooldown", "active cooldowns"),
        "acceptance list": ("acceptances", "acceptance record", "acceptance records"),
        "note list": ("notes", "worker note", "worker notes"),
    }
    if command in counts:
        key, singular, plural = counts[command]
        count = len(report[key])
        view.heading(command, f"{count} {singular if count == 1 else plural}")
    elif args.command == "assign":
        view.heading(command, view.badge("assigned", GREEN), GREEN)
    elif args.command == "assess":
        view.heading(command, view.badge("assessment recorded", GREEN), GREEN)
    elif command == "grant add":
        view.heading(command, view.badge("grant recorded", GREEN), GREEN)
    elif command == "agent remove":
        if report.get("dry_run"):
            view.heading(command, view.badge("preview (no files written)", YELLOW), YELLOW)
        else:
            view.heading(command, view.badge("agent removed", RED), RED)
    else:
        view.heading(command, view.badge("ok", GREEN), GREEN)


def render(args, report, stream):
    if "content" in report:
        if not args.raw and stream.isatty() and report["id"].endswith(".md"):
            view = Display(stream, args.no_color)
            if view.console:
                render_markdown(view, report["content"])
                return
        if (args.raw or not stream.isatty()) and hasattr(stream, "buffer"):
            stream.flush()
            stream.buffer.write(report["content"].encode("utf-8"))
        else:
            write(stream, report["content"])
        return
    view = Display(stream, args.no_color)
    if args.command == "worktree":
        fields = (("path", "branch", "base", "commit") if args.operation == "add"
                  else ("path", "branch", "commit", "worktree", "branch_ref"))
        for field in fields:
            label = field.replace("_", " ").capitalize()
            view.show(view.text(f"{label}: {report[field]}"), line=True)
        return
    protect_paths(view, args, report)
    command = args.command
    if command == "log":
        history(view, args, report)
        return
    owns_heading = command in ("doctor", "apply", "uninstall", "matrix", "status", "show")
    if view.tty and not owns_heading:
        report_heading(view, args, report)
        for warning in report.get("warnings", ()):
            view.line("  Warning: " + warning, YELLOW)
        view.gap()
        show_home(view, args)
    elif not view.tty:
        show_home(view, args)
    if args.command == "doctor":
        doctor(view, args, report)
    elif args.command in ("apply", "uninstall"):
        changes(view, args, report)
    elif args.command == "show":
        catalog(view, report)
    elif args.command in ("harness", "lead", "worker", "capability"):
        if "leads" in report:
            if view.tty and report["leads"]:
                rows = [tuple(row[key] for key in ("harness", "route", "model", "effort")) for row in report["leads"]]
                view.records(("Harness", "Route", "Model", "Effort"), rows)
            elif not view.tty:
                for lead in report["leads"] or [None]:
                    view.line("Tech Lead: " + (binding(lead) if lead else "unset"))
        if "capabilities" in report:
            catalog_rows(view, report["capabilities"])
        elif "capability" in report:
            catalog_rows(view, [report["capability"]])
        elif "harnesses" in report or "settings" in report:
            rows = report["harnesses"] if "harnesses" in report else [report["settings"]]
            compact = view.tty and args.command == "harness" and args.operation == "list" and not args.verbose
            if compact:
                data = [(row["harness"], row["default_route"], ", ".join(row["capabilities"]) or "-") for row in rows]
                view.records(("Harness", "Route", "Capabilities"), data)
                view.line("  -v to list worker guards and effort choices", "dim")
            else:
                harness_rows(view, rows)
        if "workers" in report:
            workers = report["workers"]
            if not view.tty:
                view.line("Herdr workers" if workers else "Herdr workers: none configured")
            if workers:
                view.records(("Harness", "Model", "Effort", "Permission mode"),
                             [(row["harness"], printable(row["model"]), row["effort"], row["permission_mode"] or "—")
                              for row in workers])
    elif args.command == "agent" and args.operation == "show":
        for card in report["cards"]:
            agent_card(view, card)
    elif args.command == "role":
        catalog_rows(view, report["roles"] if "roles" in report else [report["role"]])
    elif args.command == "note":
        worker_note_receipt(view, report)
    elif args.command == "acceptance":
        rows = [report["acceptance"]] if "acceptance" in report else report["acceptances"]
        if rows:
            view.records(("ID", "Harness", "Route", "Mode", "Version", "Result", "Evidence", "Actor", "Time"),
                         [(str(r["id"]), r["harness"], r["route"], r["launch_mode"], r["harness_version"],
                           r["result"], r["report"], r["actor"], r["created_at"]) for r in rows])
        elif not view.tty:
            view.line("No acceptance records.")
    elif args.command == "agent" and args.operation == "remove":
        if report.get("dry_run"):
            if not view.tty:
                view.line("Removal preview")
            for key in ("harness", "route", "model", "effort"):
                view.field(f"  {key.capitalize()}: ", report["agent"][key])
            view.field("Archive directory: ", report["archive_directory"])
            view.field("Matrix to rebuild: ", report["matrix"])
            view.line(f"Bindings: {len(report['bindings'])}")
            for row in report["bindings"]:
                view.line(f"  Binding #{row['id']} | role: {row['role']} | state: {row['state']}")
            labels = {"assignments": "Assignments", "assessments": "Assessments",
                      "transitions": "Transitions", "decisions": "Decisions",
                      "decision_evidence": "Decision evidence"}
            for name, label in labels.items():
                rows = report["details"][name]
                view.line(f"{label}: {len(rows)}")
                for row in rows:
                    if name == "decision_evidence":
                        view.line(f"  Decision #{row['decision_id']} | assessment #{row['assessment_id']} | order {row['ord']}")
                    else:
                        view.line(f"  Event #{row['event_id']}")
                        if "attempt_id" in row and row["attempt_id"]:
                            view.field("    Attempt: ", row["attempt_id"])
                        if name == "assignments":
                            view.field("    Task: ", row["task_id"])
                        elif name == "assessments":
                            view.line(f"    Outcome: {row['outcome']}")
                        elif name == "decisions":
                            view.line(f"    Action: {row['action']}")
                        elif name == "transitions":
                            view.line(f"    State: {row['from_state']} -> {row['to_state']} | cause #{row['cause']}")
            view.line(f"Worker notes: {len(report['worker_notes'])}")
            for row in report["worker_notes"]:
                view.field("  Harness: ", row["harness"])
                view.field("  Model: ", row["model"])
        else:
            if view.tty:
                view.field("  Agent: ", binding(report["agent"]))
                view.field("  Verified archive: ", report["archive"])
            else:
                view.line("Removed agent: " + binding(report["agent"]))
                view.field("Verified archive: ", report["archive"])
    elif args.command == "matrix":
        matrix(view, args, report)
    elif args.command == "status":
        open_work(view, args, report)
    elif args.command in ("grant", "cooldown") and args.operation == "list":
        if report["decisions"]:
            active_decisions(view, report["decisions"], current=datetime.now(timezone.utc), verbose=True)
        elif not view.tty:
            view.line(f"No active {args.command}s.")
    else:
        receipt(view, args, report)
    if not view.tty and args.command not in ("doctor", "apply", "uninstall", "show"):
        for warning in report.get("warnings", ()):
            view.line("Warning: " + warning, "bold yellow")
    if step := report.get("next"):
        view.next(step)
