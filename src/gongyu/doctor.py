"""Read-only host diagnostics and machine-local overlay validation."""

import os
import platform
import re
import shlex
import stat
import sys
import subprocess
from pathlib import Path

from . import apply, assets, harnesses, herdr, ledger, paths, permissions
from .guidance import powershell_literal
from .herdr import PLACEHOLDER
from .ledger_values import ACCEPTANCE_MODES


def strip_markdown_comments_and_fences(text: str) -> str:
    """Remove HTML comments and CommonMark fenced code blocks while respecting inline code spans (including soft wraps)."""
    raw_lines = text.replace("\r\n", "\n").split("\n")
    total_lines = len(raw_lines)
    out_lines: list[str] = [""] * total_lines
    in_fence: tuple[str, int] | None = None
    in_comment = False

    def is_fence_open(line: str) -> tuple[str, int] | None:
        fm = re.match(r"^ {0,3}(`{3,})[^`]*$", line) or re.match(r"^ {0,3}(~{3,}).*$", line)
        if not fm:
            return None
        tok = fm.group(1)
        return tok[0], len(tok)

    def find_closing_ticks(start_li: int, start_col: int, tick_len: int) -> tuple[int, int] | None:
        li = start_li
        col = start_col
        while li < total_lines:
            ln = raw_lines[li]
            if li > start_li:
                if not ln.strip() or is_fence_open(ln) is not None or re.match(r"^ {0,3}#{1,6}(?:[ \t]|$)", ln):
                    return None
            n = len(ln)
            while col < n:
                if ln[col] == "`":
                    c_end = col
                    while c_end < n and ln[c_end] == "`":
                        c_end += 1
                    if c_end - col == tick_len:
                        return li, c_end
                    col = c_end
                else:
                    col += 1
            li += 1
            col = 0
        return None

    li = 0
    col = 0
    buf: list[str] = []
    while li < total_lines:
        cur = raw_lines[li]
        if col == 0:
            if in_fence is not None:
                fence_char, fence_len = in_fence
                if re.match(rf"^ {{0,3}}{re.escape(fence_char)}{{{fence_len},}}[ \t]*$", cur):
                    in_fence = None
                out_lines[li] = ""
                li += 1
                continue
            if not in_comment:
                opened = is_fence_open(cur)
                if opened is not None:
                    in_fence = opened
                    out_lines[li] = ""
                    li += 1
                    continue
        n = len(cur)
        while col < n:
            if in_comment:
                end = cur.find("-->", col)
                if end == -1:
                    col = n
                else:
                    in_comment = False
                    col = end + 3
                continue
            if cur[col] == "`":
                run_end = col
                while run_end < n and cur[run_end] == "`":
                    run_end += 1
                tick_len = run_end - col
                match = find_closing_ticks(li, run_end, tick_len)
                if match is not None:
                    end_li, end_col = match
                    if end_li == li:
                        buf.append(cur[col:end_col])
                        col = end_col
                    else:
                        buf.append(cur[col:])
                        out_lines[li] = "".join(buf)
                        buf = []
                        for mid in range(li + 1, end_li):
                            out_lines[mid] = raw_lines[mid]
                        li = end_li
                        cur = raw_lines[li]
                        n = len(cur)
                        buf.append(cur[:end_col])
                        col = end_col
                else:
                    buf.append(cur[col:run_end])
                    col = run_end
                continue
            if cur.startswith("<!--", col):
                in_comment = True
                col += 4
                continue
            buf.append(cur[col])
            col += 1
        out_lines[li] = "".join(buf)
        buf = []
        li += 1
        col = 0
    return "\n".join(out_lines)


def launch_command(binding, homes):
    harness, model, effort = binding["harness"], binding["model"], binding["effort"]
    argv = harnesses.lead_argv(harness, model, effort)

    def quote(value):
        if re.fullmatch(r"[\w./:@ +\-]+", value):
            return f'"{value}"'
        if os.name == "nt":
            return powershell_literal(value)
        return shlex.quote(value)

    prefix = ""
    if paths.launcher_home_differs(homes, harness, os.environ):
        variable = f"{harness.upper()}_HOME"
        value = str(getattr(homes, harness))
        prefix = (f"$env:{variable}={powershell_literal(value)}; " if os.name == "nt"
                  else f"{variable}={shlex.quote(value)} ")
    model_index = len(harnesses.REGISTRY[harness].lead.argv) + 1
    argv = [(powershell_literal(arg) if os.name == "nt" else shlex.quote(arg))
            if arg.startswith("--deny-tool=") else arg for arg in argv]
    argv[model_index] = quote(model)
    if effort != "default":
        setting, equals, value = argv[-1].rpartition("=")
        argv[-1] = setting + equals + quote(value)
    return prefix + " ".join(argv)


def cli_details(name, executable, probe, homes):
    result = {"installed": executable is not None, "path": executable, "version": None}
    if not probe or not executable:
        return result
    if name in harnesses.REGISTRY:
        try:
            if name == "codex":
                with permissions.codex_probe_environment(homes.codex) as env:
                    result["version"] = harnesses.probe_version(name, env=env)
            else:
                result["version"] = harnesses.probe_version(name)
        except (harnesses.VersionProbeError, permissions.RuleCheckError) as exc:
            result["version_error"] = str(exc)
        except (OSError, RuntimeError):
            if name != "codex":
                raise
            result["version_error"] = "Could not prepare the temporary Codex home for the version probe."
        return result
    try:
        proc = subprocess.run([executable, "--version"], capture_output=True, stdin=subprocess.DEVNULL, timeout=5)
        lines = (proc.stdout.strip() or proc.stderr).decode("utf-8", errors="replace").strip().splitlines()
        if proc.returncode == 0 and lines:
            result["version"] = lines[0][:256]
        else:
            result["version_error"] = f"exit {proc.returncode}, no version available"
    except (OSError, subprocess.SubprocessError) as exc:
        result["version_error"] = type(exc).__name__
    return result


STARTER_PLACEHOLDER_REASON = "Unresolved starter placeholder: "
OVERLAY_LIMIT = 8 * 1024
OVERLAY_SECTIONS = {
    "Harness Notes", "Dispatch Preferences", "Herdr Templates & Delegation",
    "Pending Upstream", "Owner-Approved Deviations",
}
PRESERVE_LEGACY_PROSE = " Keep narrowing prose. Move widenings into Owner-Approved Deviations."
LEGACY_SECTIONS = {
    "Harnesses & Capabilities": (
        "Use Harness Notes for launch and permission notes. Set structured values with gongyu config route "
        "and gongyu config capabilities." + PRESERVE_LEGACY_PROSE,
        "gongyu config --help",
    ),
    "Active Matrix": (
        "Register Tech Leads with gongyu config lead add. Query qualification with gongyu ledger matrix."
        + PRESERVE_LEGACY_PROSE,
        "gongyu config lead add --help",
    ),
    "Current Dispatch Preferences": (
        "Use Dispatch Preferences.", "gongyu show docs/overlays.md",
    ),
    "Local Herdr Templates & Delegation": (
        "Use Herdr Templates & Delegation." + PRESERVE_LEGACY_PROSE, "gongyu show docs/overlays.md",
    ),
    "Local Additions Pending Upstream": (
        "Use Pending Upstream.", "gongyu show docs/overlays.md",
    ),
}
ATX_HEADING = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*)|$)")
SETEXT_UNDERLINE = re.compile(r"^ {0,3}(=+|-+)[ \t]*$")
LIST_ITEM = re.compile(r"^[ \t]*(?:[-+*]|\d{1,9}[.)])[ \t]+")
TABLE_SEPARATOR = re.compile(r"[ \t]*\|?[ \t]*:?-+:?[ \t]*(?:\|[ \t]*:?-+:?[ \t]*)*\|?[ \t]*")
RAW_HTML_START = re.compile(r"^<(pre|script|style|textarea)(?:[ \t>]|$)", re.IGNORECASE)
FRONT_MATTER_KEY = re.compile(r"^[\w-][\w -]*:(?:[ \t]|$)")
DISPATCH_LOG_SCAFFOLD = b"# Local Dispatch Log\n"


def overlay_headings(lines):
    """Return top-level ATX and Setext headings by zero-based source line."""
    headings = {}
    paragraph = []
    can_start = True
    list_indent = 0
    html_end = None
    start = 0
    if lines and lines[0].rstrip() == "---":
        end = next((i for i in range(1, len(lines)) if lines[i].rstrip() in ("---", "...")), 0)
        if end > 1 and all(FRONT_MATTER_KEY.match(line) for line in lines[1:end]):
            start = end + 1
    for index, line in enumerate(lines[start:], start):
        stripped = line.lstrip()
        if html_end:
            if html_end in stripped.lower():
                html_end = None
            continue
        if not stripped:
            paragraph.clear()
            can_start = True
            continue
        expanded = line.expandtabs(4)
        indent = len(expanded) - len(expanded.lstrip())
        if list_indent and indent >= list_indent:
            can_start = False
            continue
        list_indent = 0
        atx = ATX_HEADING.fullmatch(line)
        underline = SETEXT_UNDERLINE.fullmatch(line)
        item = LIST_ITEM.match(line)
        if atx:
            title = re.sub(r"(?:^|[ \t]+)#+[ \t]*$", "", atx[2] or "").strip()
            headings[index] = len(atx[1]), title
        elif underline and paragraph:
            first, _ = paragraph[0]
            headings[first] = (1 if underline[1][0] == "=" else 2,
                               " ".join(text for _, text in paragraph))
        elif item:
            list_indent = len(item[0].expandtabs(4))
        elif stripped.startswith("<"):
            raw = RAW_HTML_START.match(stripped)
            if raw:
                closing_tag = f"</{raw[1].lower()}>"
                if closing_tag not in stripped.lower():
                    html_end = closing_tag
        elif not underline and indent < 4 and not stripped.startswith((">", "|")) and (can_start or paragraph):
            paragraph.append((index, line.strip()))
            continue
        can_start = bool(atx or (underline and paragraph))
        paragraph.clear()
    return headings


def check_overlay(text, *, checked):
    result = {"status": "missing" if checked else "unverified", "problems": [], "warnings": [], "deviations": []}
    if not checked or text is None:
        return result
    source = text.replace("\r\n", "\n").split("\n")
    visible = strip_markdown_comments_and_fences(text).split("\n")
    starter = assets.read("roles/local-tech-lead.md.template").decode("utf-8")
    tokens = set(PLACEHOLDER.findall(strip_markdown_comments_and_fences(starter)))
    headings = overlay_headings(visible)
    seen = set()
    in_deviations = False
    deviation_heading = False
    bullet_indent = 0
    bullet_paragraph = False
    invalid_sections = False

    def problem(index, reason, **fields):
        result["problems"].append({"line": index + 1, "text": source[index], "reason": reason, **fields})

    for index, line in enumerate(visible):
        level, title = headings.get(index, (None, None))
        if level in (1, 2):
            in_deviations = level == 2 and title == "Owner-Approved Deviations"
            deviation_heading = False
            bullet_indent = 0
            bullet_paragraph = False
        if level == 2:
            invalid_sections |= title not in OVERLAY_SECTIONS or title in seen
            if title in LEGACY_SECTIONS:
                replacement, command = LEGACY_SECTIONS[title]
                problem(index, f"Legacy H2 section '{title}'. {replacement}", migration_command=command)
            elif title not in OVERLAY_SECTIONS:
                problem(index, f"Unknown H2 section '{title}'. Use a section from gongyu show docs/overlays.md.")
            elif title in seen:
                problem(index, f"Duplicate H2 section '{title}'. Keep one section.")
            seen.add(title)
        if in_deviations and level != 2:
            expanded = line.expandtabs(4)
            content = expanded.lstrip()
            bullet = LIST_ITEM.match(expanded)
            if level == 3 or bullet:
                result["deviations"].append({"line": index + 1, "text": line.strip()})
                if level == 3:
                    deviation_heading = True
                else:
                    bullet_indent = min(bullet_indent or bullet.end(), bullet.end())
                    bullet_paragraph = bool(expanded[bullet.end():].strip())
            elif not content:
                bullet_paragraph = False
            elif SETEXT_UNDERLINE.fullmatch(line):
                bullet_indent = 0
                bullet_paragraph = False
            elif not deviation_heading:
                indent = len(expanded) - len(content)
                lazy = bullet_paragraph and level is None and not content.startswith((">", "<", "|"))
                if bullet_indent and (indent >= bullet_indent or lazy):
                    bullet_paragraph = True
                else:
                    bullet_indent = 0
                    bullet_paragraph = False
                    result["warnings"].append(
                        f"Owner-Approved Deviations line {index + 1} is outside an H3 or bullet entry. "
                        "Record each approved deviation with its date and scope.")
        for token in dict.fromkeys(PLACEHOLDER.findall(line)):
            if token in tokens:
                problem(index, STARTER_PLACEHOLDER_REASON + token)

    byte_count = len(text.encode("utf-8"))
    if byte_count > OVERLAY_LIMIT:
        result["warnings"].append(f"Overlay is {byte_count} bytes. Keep it at or below 8 KiB because it enters every Tech Lead prompt.")
    if any("|" in header and "|" in separator and TABLE_SEPARATOR.fullmatch(separator)
           for header, separator in zip(visible, visible[1:])):
        result["warnings"].append("Overlay contains a Markdown table. Keep structured state in SQLite.")
    if "Delegation override" in text:
        result["warnings"].append("Restate the legacy Delegation override as an explicit sentence under "
                                  "Herdr Templates & Delegation.")
    result["status"] = ("invalid-sections" if invalid_sections
                        else "unresolved-placeholders" if result["problems"] else "ok")
    return result


def legacy_suggestions(homes, manuals, overlay):
    log = homes.overlay.with_name("dispatch-log.md")
    suggestions = []
    empty_scaffold = False
    try:
        paths.ancestors(log)
        info = paths.entry(log)
        if info is not None and (stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode)):
            suggestions.append((log, False))
            if stat.S_ISREG(info.st_mode) and not paths.is_reparse_point(info) and info.st_size == len(DISPATCH_LOG_SCAFFOLD):
                with log.open("rb") as stream:
                    empty_scaffold = stream.read(len(DISPATCH_LOG_SCAFFOLD) + 1) == DISPATCH_LOG_SCAFFOLD
    except (OSError, ValueError):
        pass
    suggestions.extend((Path(path), Path(path).name != "SKILL.md") for path in manuals)
    result = []
    for path, link in suggestions:
        if path == log and not empty_scaffold:
            runs = log.parent / "runs"
            destination = runs / log.name
            if os.name == "nt":
                command = (f"[System.IO.Directory]::CreateDirectory({powershell_literal(str(runs))}) | Out-Null; "
                           f"Move-Item -LiteralPath {powershell_literal(str(log))} "
                           f"-Destination {powershell_literal(str(destination))}")
            else:
                command = (f"mkdir -p -- {shlex.quote(str(runs))} && "
                           f"mv -n -- {shlex.quote(str(log))} {shlex.quote(str(destination))}")
        elif os.name != "nt":
            command = "rm -- " + shlex.quote(str(path))
        elif link:
            command = "[System.IO.Directory]::Delete(" + powershell_literal(str(path)) + ")"
        else:
            command = "Remove-Item -LiteralPath " + powershell_literal(str(path))
        result.append({"path": str(path), "command": command})
    for problem in overlay["problems"]:
        if "migration_command" in problem:
            result.append({"path": str(homes.overlay), "line": problem["line"],
                           "command": problem["migration_command"]})
    return result


def diagnose(homes, scope, probe=False):
    use_herdr = scope.runtime == "herdr"
    history, leads, latest, workers, grants, routes = ledger.diagnostics(
        homes.overlay.parent, include_acceptances=probe, ownership=herdr.ownership(scope.saved) if use_herdr else None)
    plan = apply.build(homes, scope, inspect=True, launch_state=(history, leads, workers))
    permission_report = permissions.inspect(homes, scope, grants)
    plan.issues.extend(issue["message"] for issue in permission_report["issues"])
    for key in scope.harnesses:
        if not scope.clis[key]:
            plan.issues.append(f"Selected harness is missing from PATH: {key}")
    local = check_overlay(plan.overlay, checked=plan.overlay_checked)
    local["path"] = str(homes.overlay)
    clis = {name: cli_details(name, path, probe, homes) for name, path in scope.clis.items()}
    if probe:
        for name in harnesses.REGISTRY:
            clis[name]["acceptances"] = []
        for row in latest:
            name = row.pop("harness")
            if name in harnesses.REGISTRY:
                observed = clis[name].get("version")
                row["verified"] = (row["result"] == "pass" and bool(observed)
                                   and not ledger.version_changed(row["harness_version"], observed))
                clis[name]["acceptances"].append(row)
        for name in harnesses.REGISTRY:
            info = clis[name]
            route = routes.get(name, "default") if routes is not None else None
            info["current_route"] = route
            passed = {r["launch_mode"] for r in info["acceptances"] if r["route"] == route and r["verified"]}
            verified = {mode: mode in passed for mode in ACCEPTANCE_MODES
                        if mode != "lead" or name in harnesses.LEAD_HARNESSES}
            info["route_verified"] = verified
            if route is not None and not all(verified.values()):
                missing = ", ".join(mode for mode, ok in verified.items() if not ok)
                info["route_hint"] = f"Run harness-probe for {name} on route {route!r} before use ({missing})."
    lead_problems = []
    if workers is None:
        lead_problems.append(dict(harness=None, message="Could not read Tech Leads from the ledger."))
    elif scope.harnesses and not any(key in harnesses.LEAD_HARNESSES for key in scope.harnesses):
        lead_problems.append(dict(harness=None, message="The selected harnesses are worker-only."))
    elif not leads:
        lead_problems.append(dict(harness=None, message="No Tech Lead is registered."))
    for lead in leads:
        key = lead["harness"]
        if key not in scope.harnesses:
            message = f"Tech Lead harness {key} is outside the selected harnesses."
        elif key not in harnesses.LEAD_HARNESSES:
            message = f"Tech Lead harness {key} is worker-only."
        elif not scope.clis[key]:
            message = f"Tech Lead CLI {key} is missing from PATH."
        elif lead["route"] != routes.get(key, "default"):
            message = (f"Tech Lead for {key} uses route {lead['route']!r}. The current route is "
                       f"{routes.get(key, 'default')!r}. Run gongyu config lead add again.")
        elif not ledger.launchable_lead(lead["model"], lead["effort"]):
            message = f"Tech Lead for {key} has an invalid launch model or effort."
        else:
            continue
        lead_problems.append(dict(harness=key, message=message))
    if plan.issues:
        state = "needs-attention"
    elif (scope.saved is None and local["status"] in ("missing", "ok") and all(
        a.status == "create" for a in plan.actions if a.group in ("core", "role", "link", "scope")
    )):
        state = "fresh"
    elif local["status"] != "ok":
        state = "needs-onboarding"
    elif any(a.pending for a in plan.actions):
        state = "needs-apply"
    elif lead_problems:
        state = "needs-onboarding"
    else:
        state = "converged"
    terminal = os.environ.get("HC_TERMINAL_ID") or None
    return {
        "host": {"os": platform.system(), "arch": platform.machine(), "python": platform.python_version(),
                 "python_ok": sys.version_info >= (3, 11), "windows_developer_mode": paths.read_windows_developer_mode()},
        "selection": scope.selection(),
        "clis": clis,
        "actions": [a.report() for a in plan.actions],
        "legacy_manuals": plan.legacy_manuals,
        "legacy_suggestions": legacy_suggestions(homes, plan.legacy_manuals, local),
        "overlay": local,
        "leads": leads,
        "lead_problems": lead_problems,
        **({"launch_commands": {lead["harness"]: launch_command(lead, homes) for lead in leads}}
           if state == "converged" else {}),
        "runtime_session": {"in_herdr_session": bool(terminal), "terminal_id": terminal},
        "ledger": history,
        "permissions": permission_report,
        "shadows": plan.shadows,
        "herdr": {"issues": plan.herdr_issues, "warnings": plan.herdr_warnings} if scope.runtime == "herdr" else None,
        "issues": plan.issues,
        "summary": {"state": state, "converged": state == "converged"},
    }
