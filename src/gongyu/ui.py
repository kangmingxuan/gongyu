"""Terminal views of the CLI reports. Raw payloads bypass the presentation layer."""

import codecs
import os
import re
import shutil
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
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
    "fresh": CYAN, "converged": GREEN, "needs-apply": YELLOW, "needs-onboarding": YELLOW,
    "needs-attention": RED, "create": GREEN, "update": YELLOW, "remove": YELLOW,
    "skip": CYAN, "conflict": RED, "qualified": GREEN, "trial": YELLOW, "retired": "dim",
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
    """A line that must stay whole when a panel or table would wrap it."""


def has_command_rows(rows):
    return any(isinstance(row[-1], CommandBlock) for row in rows)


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
    """Use the same literal cells and report sections in both output formats."""

    def __init__(self, stream, mode="auto"):
        self.stream = stream
        self.console = None
        self.paths = set()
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
        if isinstance(block, DeferredTable):
            if block.headers:
                self.records(block.headers, block.rows, wrap_column=block.headers[-1])
            else:
                for label, value in block.rows:
                    self.line(f"{label}  {value}", getattr(value, "style", "") or "", continuation="  ")
        elif not self.console:
            write(self.stream, str(block) + "\n")
        elif self.utf8:
            self.console.print(block, soft_wrap=line)
        else:
            # Markdown and third-party renderables may supply their own glyphs.
            with self.console.capture() as capture:
                self.console.print(block, soft_wrap=line)
            write(self.stream, capture.get())

    def line(self, value, style="", *, continuation=None):
        value = printable(value)
        if self.stream.isatty():
            width = shutil.get_terminal_size((80, 24)).columns
            if cell_width(value) <= width:
                self.show(self.text(value, style), line=True)
                return
            indent = continuation if continuation is not None else value[:len(value) - len(value.lstrip())]
            available = max(1, width - cell_width(indent))
            for path in sorted(self.paths, key=len, reverse=True):
                for match, left, right in path_tokens(value, path):
                    if needs_path_protection(path, value[left:right], available):
                        if any(char.isspace() for char in path):
                            left, right = match.span()
                        before, after = value[:left], value[right:]
                        if before.strip():
                            self.line(before.rstrip(), style, continuation=continuation)
                        self.field("", value[left:right], style=style)
                        if after.strip():
                            self.line(after.lstrip(), style, continuation=continuation)
                        return
            if any(east_asian_width(c) in ("F", "W") for c in value):
                width = max(1, width // 2)
            for line in wrap(value, width=width, break_long_words=False, break_on_hyphens=False,
                             subsequent_indent=indent, replace_whitespace=False, drop_whitespace=True) or [""]:
                self.show(self.text(line, style), line=True)
        else:
            self.show(self.text(value, style), line=True)

    def next(self, value):
        self.command("Next: " + value, "bold cyan")

    def command(self, value, style=""):
        """Print a complete shell command without wrapping."""
        self.show(self.text(value, style), line=True)

    def field(self, label, value, style=""):
        """Keep an identifier or path intact, including any embedded spaces."""
        value = printable(value)
        width = shutil.get_terminal_size((80, 24)).columns
        combined = label + value
        if self.stream.isatty() and cell_width(combined) > width:
            if label.strip():
                self.line(label.rstrip(), style)
            self.show(self.text(value, style), line=True)
        else:
            self.show(self.text(combined, style), line=True)

    def table(self, headers, rows, *, rounded=False, fixed=None, padding=1, defer=True):
        if defer and self.stream.isatty():
            return DeferredTable(headers, rows)
        if self.console:
            from rich import box
            from rich.table import Table
            border = box.ROUNDED if rounded else box.SIMPLE_HEAVY
            table = Table(box=(border if self.utf8 else box.ASCII) if headers else None,
                          show_header=bool(headers), header_style="bold cyan", pad_edge=rounded,
                          padding=(0, padding))
            for index, name in enumerate(headers or [""] * len(rows[0])):
                style = "bold" if index == 0 else ""
                width = fixed.get(name) if fixed else None
                table.add_column(name, overflow="fold", style=style, width=width, no_wrap=width is not None)
            for row in rows:
                table.add_row(*(self.text(v) if isinstance(v, str) else v for v in row))
            return table

        lines = [[printable(v) for v in row] for row in ([headers] if headers else []) + rows]
        widths = [max(len(v) for v in column) for column in zip(*lines)]
        wide = [max(sum(east_asian_width(c) in ("F", "W") for c in value) for value in column)
                for column in zip(*lines)]
        if self.stream.isatty() and sum(widths) + sum(wide) + 2 * (len(widths) - 1) > shutil.get_terminal_size((80, 24)).columns:
            width = shutil.get_terminal_size((80, 24)).columns
            stacked = []
            for row in rows:
                for index, value in enumerate(row):
                    label = (headers[index] + ": ") if headers else ("  " if index else "")
                    value = label + printable(value)
                    target = max(1, width // 2) if any(east_asian_width(c) in ("F", "W") for c in value) else width
                    stacked.extend(wrap(value, width=target, break_long_words=False,
                                        break_on_hyphens=False) or [label.rstrip()])
            return "\n".join(stacked)
        return "\n".join("  ".join(v.ljust(w) for v, w in zip(row, widths)).rstrip() for row in lines)

    def records(self, headers, rows, *, wrap_column):
        commands = has_command_rows(rows)
        if self.stream.isatty() or commands:
            width = self.console.width if commands and self.console else shutil.get_terminal_size((80, 24)).columns
            widths = [max(cell_width(name), *(cell_width(row[i]) for row in rows)) for i, name in enumerate(headers)]
            if sum(widths) + 3 * len(headers) + 1 > width:
                for index, row in enumerate(rows):
                    if isinstance(row[-1], CommandBlock):
                        self.command(row[-1])
                    else:
                        for name, value in zip(headers, row):
                            style = getattr(value, "style", "") or ""
                            if name in ("ID", "Harness", "Route", "Role", "Model", "Effort", "Mode", "Permission mode",
                                        "Asset", "Path", "Evidence", "Actor", "Time"):
                                self.field(f"  {name}: ", value, style=style)
                            else:
                                self.line(f"  {name}: {value}", style)
                    if index + 1 == len(rows) or not isinstance(rows[index + 1][-1], CommandBlock):
                        self.line("")
                return
        if not self.console:
            self.show(self.table(headers, rows, rounded=True, defer=False))
            return
        # Keep identifier cells whole. Give the remaining width to the prose or flags.
        fixed = {name: max(self.text(name).cell_len, max(self.text(row[i]).cell_len for row in rows))
                 for i, name in enumerate(headers) if name != wrap_column}
        minimum = sum(fixed.values()) + len(wrap_column) + len(headers) + 1
        if minimum > self.console.width:
            for row in rows:
                for name, value in zip(headers, row):
                    self.field(f"  {name}: ", value, style=getattr(value, "style", "") or "")
                self.line("")
            return
        padding = int(minimum + 2 * len(headers) <= self.console.width)
        self.show(self.table(headers, rows, rounded=True, fixed=fixed, padding=padding, defer=False))

    def panel(self, title, blocks, style, subtitle=""):
        commands = any(isinstance(block, DeferredTable) and has_command_rows(block.rows) for block in blocks)
        if self.stream.isatty() or commands:
            width = self.console.width if commands and self.console else shutil.get_terminal_size((80, 24)).columns
            def needs_flat(block):
                if isinstance(block, CommandBlock):
                    return True
                if isinstance(block, DeferredTable):
                    columns = list(zip(*block.rows)) if block.rows else []
                    widths = [max(cell_width(value) for value in column) for column in columns]
                    if sum(widths) + 3 * len(widths) + 4 <= width:
                        return False
                    if block.headers:
                        return True
                    return any(needs_path_protection(
                        path, str(value)[left:right],
                        max(1, width - 4 - sum(widths[:index] + widths[index + 1:])
                            - 2 * (len(widths) - 1)))
                               for row in block.rows for index, value in enumerate(row) for path in self.paths
                               for _, left, right in path_tokens(str(value), path))
                value = str(block)
                return cell_width(value) + 4 > width and any(
                    needs_path_protection(path, value[left:right], width - 4)
                    for path in self.paths for _, left, right in path_tokens(value, path))
            if not self.console or any(needs_flat(block) for block in blocks):
                line_types = (str,)
                if self.console:
                    from rich.text import Text
                    line_types = (str, Text)
                self.line(title, "bold")
                for block in blocks:
                    if isinstance(block, CommandBlock):
                        self.command(block)
                    elif isinstance(block, line_types):
                        self.line(str(block), getattr(block, "style", "") or "")
                    else:
                        self.show(block)
                if subtitle:
                    self.line(subtitle)
                return
            blocks = [self.table(block.headers, block.rows, defer=False) if isinstance(block, DeferredTable) else block
                      for block in blocks]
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


def overview(view, groups):
    commands = [(label, ", ".join(names)) for label, names in groups.items()]
    view.panel(f"gongyu v{__version__}", [view.table([], commands)], CYAN)
    view.line("Quick Start", "bold cyan")
    for step in ("gongyu doctor", "gongyu show docs/setup.md", "gongyu apply --dry-run", "gongyu apply"):
        view.command("  " + step)
    view.line("Run 'gongyu <command> --help' for options.")


def error(message, hint, *, notes=()):
    if message.startswith("Unknown asset ID:"):
        message = message.removesuffix(". Run 'gongyu show' to list assets.")
    lines = [f"error: {printable(message)}", *map(printable, notes), f"hint: {hint}"]
    write(sys.stderr, "\n".join(lines) + "\n")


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
        else:
            for mark, command in (("-", before), ("+", after)):
                if command is not None:
                    rows.append(("", "", CommandBlock(f"  {mark} {command}")))
    if view.console and has_command_rows(rows):
        return DeferredTable(headers, rows)
    return view.table(headers, rows, defer=True) if rows else None


def legacy_manuals(view, args, report):
    if report.get("legacy_manuals"):
        yield view.text("Legacy Herdr skills left untouched for owner review and optional cleanup.", "bold cyan")
        for path in report["legacy_manuals"]:
            yield view.text(display_path(path, args))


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
    return [view.text("[issue] " + issue, "bold red") for issue in messages]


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
    if view.stream.isatty():
        view.paths.add(printable(database))
    history = f"{health}  {database}"
    if invalid_ledger:
        history += " | " + ledger_error
    else:
        history += f" | {ledger['open_attempts']} unassessed, {ledger['active_decisions']} active grants/cooldowns"
    if args.verbose:
        history += f" | matrix.md ({ledger['matrix_bytes']} B)"
    grid = scope_rows(selection)
    if selection["runtime"] == "herdr" or args.verbose:
        session_text = (f"Terminal ID reported ({session['terminal_id']})" if session["terminal_id"]
                        else "No terminal ID reported")
        grid.append(("Session", session_text))
    grid.append(("Local config", view.text(f"{OVERLAY_LABELS[overlay['status']]}  {overlay_path}",
                                           GREEN if overlay["status"] == "ok" else YELLOW)))
    for lead in report["leads"] or [None]:
        grid.append(("Tech Lead", binding(lead) if lead else "unset"))
    grid.extend((("Routing history", view.text(history, RED if invalid_ledger else "")),
                 ("CLIs", f"{ready}/{len(selected)} selected ready ({', '.join(selected) or 'none'})")))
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
    grid.append(("Files", f"{installed}, {pending} pending"))
    if args.verbose:
        host = report["host"]
        grid.append(("Host", f"{host['os']} {host['arch']} | Python {host['python']}"))
        if host["os"] == "Windows":
            grid.append(("Developer Mode", str(host["windows_developer_mode"])))
        origins = ("runtime",)
        grid.extend((f"{name.capitalize()} origin", origin_label(selection["origin"][name])) for name in origins)
    blocks = [view.text("Issues", "bold red"), *issues(view, args, report)] if report["issues"] else []
    blocks.extend((view.text(f"Status: {STATUS_LABELS[state]} ({state})", "bold " + STYLES[state]), view.table([], grid, defer=True)))
    if state == "fresh" and counts["create"] and not args.verbose:
        blocks.append(view.text("Use -v to list pending paths or run gongyu apply --dry-run to preview."))
    if overlay["problems"]:
        blocks.append(view.text("Local config problems", "bold yellow"))
        blocks.extend(overlay_problems(view, args, overlay["problems"]))
    for problem in report["lead_problems"]:
        blocks.append(view.text(problem["message"], "bold yellow"))
    herdr_warnings = report["herdr"]["warnings"] if report["herdr"] else []
    permissions = report["permissions"]
    for warning in overlay["warnings"] + herdr_warnings + permissions["warnings"]:
        blocks.append(view.text("Warning: " + warning, "bold yellow"))
    if args.verbose:
        for harness, reason in permissions["not_inspected"].items():
            blocks.append(view.text(f"{harness}: {reason}"))
    if overlay["deviations"]:
        blocks.append(view.text("Owner-Approved Deviations", "bold cyan"))
        for entry in overlay["deviations"]:
            blocks.append(view.text(f"line {entry['line']}: {entry['text']}"))
    table = action_table(view, args, report["actions"], fold_creates=state == "fresh")
    if table is not None:
        blocks.extend((view.text("Static checks", "bold cyan"), table))
    if report["legacy_suggestions"]:
        blocks.append(view.text("Legacy artifacts left untouched for owner review and optional cleanup.", "bold cyan"))
        for item in report["legacy_suggestions"]:
            suffix = f":{item['line']}" if "line" in item else ""
            reference = display_path(item["path"], args) + suffix
            if view.stream.isatty() and suffix:
                view.paths.add(printable(reference))
            blocks.append(view.text(reference))
            command = "Suggested command: " + item["command"]
            blocks.append(CommandBlock(command) if view.stream.isatty() else view.text(command))
    view.panel(f"gongyu doctor v{__version__}", blocks, STYLES[state])
    for issue in permissions["issues"]:
        if "snippet" in issue:
            path = display_path(issue["path"], args)
            if issue["code"] == "unsupported":
                view.line(f"Reference form for {path}")
            else:
                action = (f"create {path} with this baseline" if issue["code"] == "missing_file"
                          else f"repair {path} as needed and merge this baseline into it")
                view.line(f"After owner approval, {action}.")
            write(view.stream, issue["snippet"])
        if "command" in issue:
            view.line("If the owner approves keeping this setting, replace <dur> and <why> and record the grant.")
            view.command(issue["command"])
    if invalid_ledger:
        view.line("Warning: Routing history could not be verified.", "bold yellow")
    for command in report.get("launch_commands", {}).values():
        view.command("Launch: " + command)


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
    view.line("gongyu matrix" + (f" | {args.role}" if args.role else ""), "bold")
    view.line(" | ".join(score), CYAN)
    if notice := report.get("route_notice"):
        view.show(view.text(notice), line=True)
    if not rows:
        return

    identity_keys = ["role", "harness"]
    if args.verbose or any(row["route"] != "default" for row in rows):
        identity_keys.append("route")
    identity_keys.extend(("model", "effort"))
    cells = []
    for row in sorted(rows, key=lambda row: row["role"]):
        flags = []
        for key, label in FLAGS:
            if row[key]:
                marker = "★ " if label == "primary" and view.utf8 else ""
                flags.append(view.text(marker + label, STYLES[label]))
        identity = [row[key] or "-" for key in identity_keys]
        cells.append([*identity, view.text(row["state"], STYLES.get(row["state"], "dim")),
                      view.text(", ").join(flags) if flags else "-"])
    headers = [*(key.capitalize() for key in identity_keys), "State", "Flags"]
    view.records(headers, cells, wrap_column="Flags")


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
        view.line(f"Saved note ({note_target(note)}).", "bold green")
        note_lines(view, [note], indent="  ")
        if not report["known_model"]:
            warning = f"Unknown model {note['model']!r} for {note['harness']}."
            if report["suggestion"] is not None:
                warning += f" Did you mean {report['suggestion']!r}?"
            view.line(warning, "bold yellow")
    elif "target" in report:
        status = "Cleared note" if report["removed"] else "No note found"
        view.line(f"{status} ({note_target(report['target'])}).")
    elif report["notes"]:
        note_lines(view, report["notes"])
    else:
        view.line("No worker notes.")


def open_work(view, args, report):
    current = datetime.now(timezone.utc)
    assignments, decisions = report["assignments"], report["decisions"]
    if not assignments and not decisions:
        view.line("0 unassessed assignments, 0 active grants or cooldowns")
    if assignments:
        view.line(f"Unassessed Assignments ({len(assignments)})", "bold cyan")
        for row in assignments:
            view.line(f"  task {row['task_id']} | {row['role']} | {row['attempt_id']}", "bold")
            age = elapsed(row.get("created_at"), now=current)
            suffix = f" | elapsed {age}" if age is not None else ""
            view.line(f"    {binding(row['agent'])} | {row['mode']} | {row['trust_level']}{suffix}")
            note_lines(view, row["notes"], indent="    ")
            if args.verbose:
                if view.stream.isatty():
                    view.field("    Worktree: ", row['worktree'] or '-')
                    view.field("    Terminal: ", row['terminal_id'] or '-')
                    view.line(f"    Created: {row['created_at']}")
                else:
                    view.line(f"    Worktree: {row['worktree'] or '-'} | Terminal: {row['terminal_id'] or '-'} | Created: {row['created_at']}")

    active_decisions(view, decisions, current=current, verbose=args.verbose, fold_grants=not args.verbose)


def active_decisions(view, decisions, *, current, verbose, fold_grants=False):
    def decision_key(row):
        expiry = display_time(row["expires_at"])
        return expiry is not None, expiry or current, row["decision_id"]

    cooldowns = sorted((row for row in decisions if row["action"] == "cooldown"), key=decision_key)
    grants = sorted((row for row in decisions if row["action"] == "approve-grant"), key=decision_key)
    width = view.console.width if view.console else shutil.get_terminal_size().columns

    def show_decision(row):
        expiry = expiry_text(row["expires_at"], verbose, now=current)
        view.line(f"  #{row['decision_id']} {row['action']} | {row['actor']} | {expiry}", "bold")
        if row["target"]:
            if view.stream.isatty():
                view.field("    Target: ", row["target"])
            else:
                for line in wrap(printable(row["target"]), width=max(width, 13), initial_indent="    Target: ",
                                 subsequent_indent=" " * 12, drop_whitespace=False, break_long_words=False,
                                 break_on_hyphens=False):
                    view.show(view.text(line), line=True)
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
        view.line(f"Active Cooldowns ({len(cooldowns)})", "bold yellow")
        for row in cooldowns:
            show_decision(row)
    if grants:
        view.line(f"Active Grants ({len(grants)})", "bold yellow")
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
    width = min(80, view.console.width if view.console else shutil.get_terminal_size().columns)

    def columns(text):
        return len(text) + sum(east_asian_width(c) in ("F", "W") for c in text)

    def prose(text, style="", *, break_long_words=True):
        text = printable(text)
        # textwrap counts code points. Reserve two cells when wrapping wide characters.
        cells = columns(text)
        size = width // 2 if cells > width and cells > len(text) else width
        for line in wrap(text, width=max(5, size), subsequent_indent="    ", break_on_hyphens=False,
                         break_long_words=break_long_words):
            view.line(line, style)

    def field(label, value):
        text = f"  {label}: {printable(value)}"
        if columns(text) <= width:
            view.line(text)
        else:
            view.line(f"  {label}:")
            view.show(view.text(value), line=True)

    home = custom_home(args)
    if home is not None:
        if view.stream.isatty():
            view.field("Home  ", home)
        else:
            prose(f"Home  {home}")
    events = report["assignments"] + report["assessments"] + report["decisions"] + report["transitions"]
    if not events:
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
        prose(f"{title} | {row['created_at']}", "bold cyan")
        if row["attempt_id"]:
            field("Attempt", row["attempt_id"])
        if row["task_id"]:
            field("Task", row["task_id"])
        if row.get("role"):
            identity = f"{row['role']} | {binding(row)}"
            if columns(printable("  Binding: " + identity)) <= width:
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
                      "bold red" if row["guardrail_breach"] else "")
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
    view.next(report["next"])


def receipt(view, args, report):
    if args.command == "assign":
        row = report["assignment"]
        heading = f"Assignment {row['attempt_id']} | task {row['task_id']}"
        if view.stream.isatty() and cell_width(heading) > shutil.get_terminal_size((80, 24)).columns:
            view.line("Assignment", "bold green")
            view.field("  Attempt: ", row["attempt_id"])
            view.field("  Task: ", row["task_id"])
        else:
            view.line(heading, "bold green")
        view.line(f"  {row['role']} | {binding(row)} | {row['mode']} | {row['trust_level']}")
        note_lines(view, report["notes"], indent="  ")
    elif args.command == "assess":
        view.line(f"Assessment {report['assessment_id']} | state: {report['state']} (matrix.md updated)", "bold green")
        if view.stream.isatty():
            view.field("  Attempt: ", report["attempt_id"])
    else:
        action = report["action"]
        view.line(f"Decision {report['decision_id']} | action: {action} (matrix.md updated)", "bold green")
        if view.stream.isatty():
            view.line(f"  Actor: {report['actor']}")
            if report['attempt_id'] is not None:
                view.field("  Attempt: ", report['attempt_id'])
            if report['target'] is not None:
                view.field("  Target: ", report['target'])
            if report['expires_at'] is not None:
                view.line(f"  Expires: {report['expires_at']}")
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
        view.line(f"{row['name']} ({origin})", "bold")
        if "definition" in row:
            view.line("  " + row["definition"])
            view.line("  Verification: " + row["verification"])
        else:
            view.line("  " + row["description"])


def harness_rows(view, rows, *, compact=False):
    for row in rows:
        guards = row["launch_guards"]
        nested = "launch" if guards["nested_delegation"] else "prompt"
        lifecycle = "launch" if guards["hc_lifecycle"] else "prompt"
        role = "lead and worker" if row["can_lead"] else "worker only"
        capabilities = ", ".join(row["capabilities"]) or "-"
        if compact:
            view.line(f"{row['harness']} | route {row['default_route']} | capabilities {capabilities}")
            continue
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
    view.line("Agent: " + binding(card["identity"]), "bold cyan")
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
    rows = []
    for prefix, label in (("docs", "Docs"), ("roles", "Roles"), ("skills", "Skills"), ("herdr", "Herdr Templates")):
        for asset in report["assets"]:
            if asset["id"].startswith(prefix + "/"):
                rows.append((view.text(label, "bold cyan"), asset["id"], asset["description"]))
                if not view.stream.isatty():
                    label = ""
    view.records(("Category", "Asset", "Description"), rows, wrap_column="Description")


def changes(view, args, report):
    applying = args.command == "apply"
    mode, actions = report["summary"]["mode"], report["actions"]
    counts = Counter(a["status"] for a in actions)
    title = "gongyu " + args.command
    if mode == "dry-run":
        title += " --dry-run (no files written)"
    elif mode == "check":
        title += " --check"
    blocks = issues(view, args, report)
    if applying:
        blocks.append(view.table([], scope_rows(report["selection"]), defer=True))
    table = action_table(view, args, actions)
    if table is not None:
        blocks.append(table)
    blocks.extend(legacy_manuals(view, args, report))
    blocks.extend(view.text(note) for note in report.get("notes", ()))
    blocks.extend(view.text("Warning: " + warning, "bold yellow") for warning in report.get("warnings", ()))
    folded = [f"[{s}] {counts[s]}" for s in ("ok", "absent") if counts[s]]
    subtitle = " | ".join(folded) + " (pass -v to list paths)" if folded and not args.verbose else ""
    failed = bool(report["issues"])
    preview = mode in ("dry-run", "check")
    warning = False
    if applying:
        overlay = report["overlay"]
        if overlay["status"] in ("unresolved-placeholders", "invalid-sections"):
            warning = True
            path = display_path(overlay["path"], args)
            detail = ("unresolved placeholders" if overlay["status"] == "unresolved-placeholders"
                      else "invalid overlay sections")
            roles_written = not (preview or failed) and any(
                a["group"] == "role" and a["status"] in ("create", "update") for a in actions)
            lead = "Roles written, but " if roles_written else ""
            blocks.append(view.text(f"{lead}{path} still has {detail}.", "bold yellow"))
    view.panel(title, blocks, RED if failed else YELLOW if preview or warning else GREEN, subtitle)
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
            result = "No files changed" if warning else "No changes needed"
    elif preview:
        result = f"Uninstall preview | Plan: {counts['remove']} to remove, {counts['skip']} skipped."
    else:
        removed = counts["remove"]
        unit = "entry" if removed == 1 else "entries"
        result = f"Removed {removed} {unit}, {counts['skip']} skipped."
    view.line(result, "bold red" if failed else "bold")
    if not applying and not failed:
        local = home_path(args) / ".agents/local"
        if local.is_dir():
            view.field("Preserved: ", display_path(local, args).replace(os.sep, "/") + "/")


def protect_paths(view, args, report):
    """Register paths and spaced identifiers so wrapping keeps them copyable."""
    if not view.stream.isatty():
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
        elif isinstance(value, str) and key in ("attempt_id", "task_id", "model", "role", "route", "terminal_id"):
            if any(char.isspace() for char in value):
                view.paths.add(printable(value))
    visit(report)


def render(args, report, stream):
    if "content" in report:
        if not args.raw and stream.isatty() and report["id"].endswith(".md"):
            view = Display(stream, args.color)
            if view.console:
                from rich.markdown import Markdown
                view.show(Markdown(report["content"]))
                return
        if args.raw and hasattr(stream, "buffer"):
            stream.flush()
            stream.buffer.write(report["content"].encode("utf-8"))
        else:
            write(stream, report["content"])
        return
    mode = args.color
    if "markdown" in report and not stream.isatty():
        if mode != "always":
            write(stream, report["markdown"])
            return
        mode = "never"  # An explicit table in a pipe still carries no terminal controls.
    view = Display(stream, mode)
    protect_paths(view, args, report)
    if args.command == "log":
        history(view, args, report)
        return
    home = custom_home(args)
    if home is not None:
        view.field("Home  ", home)
    if args.command == "doctor":
        doctor(view, args, report)
    elif args.command in ("apply", "uninstall"):
        changes(view, args, report)
    elif args.command == "show":
        catalog(view, report)
    elif args.command in ("harness", "lead", "worker", "capability"):
        if "leads" in report:
            for lead in report["leads"] or [None]:
                view.line("Tech Lead: " + (binding(lead) if lead else "unset"))
        if "capabilities" in report:
            catalog_rows(view, report["capabilities"])
        elif "capability" in report:
            catalog_rows(view, [report["capability"]])
        elif "harnesses" in report or "settings" in report:
            harness_rows(view, report["harnesses"] if "harnesses" in report else [report["settings"]],
                         compact=stream.isatty() and args.command == "harness" and args.subcommand == "list" and not args.verbose)
        if "workers" in report:
            workers = report["workers"]
            view.line("Herdr workers" if workers else "Herdr workers: none configured")
            if workers:
                view.records(("Harness", "Model", "Effort", "Permission mode"),
                             [(row["harness"], printable(row["model"]), row["effort"], row["permission_mode"] or "—")
                              for row in workers], wrap_column="Model")
    elif args.command == "agent" and args.subcommand == "show":
        for card in report["cards"]:
            agent_card(view, card)
    elif args.command == "role":
        catalog_rows(view, report["roles"] if "roles" in report else [report["role"]])
    elif args.command == "note":
        worker_note_receipt(view, report)
    elif args.command == "acceptance":
        rows = [report["acceptance"]] if "acceptance" in report else report["acceptances"]
        if rows:
            if stream.isatty():
                view.records(("ID", "Harness", "Route", "Mode", "Version", "Result", "Evidence", "Actor", "Time"),
                             [(str(r["id"]), r["harness"], r["route"], r["launch_mode"], r["harness_version"],
                               r["result"], r["report"], r["actor"], r["created_at"]) for r in rows], wrap_column="Evidence")
            else:
                view.show(view.table(["ID", "Harness", "Route", "Mode", "Version", "Result"],
                                 [(str(r["id"]), r["harness"], r["route"], r["launch_mode"], r["harness_version"],
                                   r["result"]) for r in rows]))
        else:
            view.line("No acceptance records.")
    elif args.command == "agent" and args.subcommand == "remove":
        if report.get("dry_run"):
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
            view.line("Removed agent: " + binding(report["agent"]), "bold green")
            view.field("Verified archive: ", report["archive"])
    elif args.command == "matrix":
        matrix(view, args, report)
    elif args.command == "status":
        open_work(view, args, report)
    elif args.command in ("grant", "cooldown") and args.subcommand == "list":
        if report["decisions"]:
            active_decisions(view, report["decisions"], current=datetime.now(timezone.utc), verbose=True)
        else:
            view.line(f"No active {args.command}s.")
    else:
        receipt(view, args, report)
    if args.command not in ("doctor", "apply", "uninstall", "show"):
        for warning in report.get("warnings", ()):
            view.line("Warning: " + warning, "bold yellow")
    step = report["next"]
    if stream.isatty():
        from .guidance import follow
        if args.command in ("harness", "lead", "worker") and args.subcommand == "list":
            step = ""
        elif args.command == "note" and args.subcommand == "list":
            step = follow(args, "status")
        elif args.command == "status" and report.get("assignments") and not args.verbose:
            view.line("Use -v to show full assignment details.")
            step = follow(args, "status -v")
    if "overlay" in report:
        path = report["overlay"]["path"]
        step = step.replace(f" in {path}, then run ", f" in {display_path(path, args)}, then run ", 1)
    if step:
        view.next(step)
