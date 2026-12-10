"""Read-only host diagnostics and machine-local role matrix validation."""

import os
import platform
import re
import shlex
import sys
import subprocess

from . import apply, assets, ledger, paths
from .scope import HARNESSES
from .herdr import PLACEHOLDER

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


PRIMARY_TECH_LEAD_RE = re.compile(
    r"^\s*[-*]\s*\*\*Primary Tech Lead\*\*\s*:\s*(.+?)\s*$",
    re.IGNORECASE,
)
BINDING_PLACEHOLDER = re.compile(r"<[^<>]*>")


def parse_agent_model_spec(raw: str) -> tuple[str, str, str | None] | None:
    """Parse '<harness> · <model> [(<effort>)]' strictly; return (harness, model, effort_lower_or_none)."""
    spec = raw.strip()
    if BINDING_PLACEHOLDER.search(spec):
        return None
    single_wrap = re.fullmatch(r"`([^`]+)`", spec)
    if single_wrap:
        spec = single_wrap.group(1).strip()
    m = re.match(r"^`?([a-zA-Z0-9_-]+)`?\s*(?:·|\s-\s)\s*(.+)$", spec)
    if not m:
        return None
    harness = m.group(1).lower()
    if harness not in HARNESSES:
        return None
    rest = m.group(2).strip()
    m_rest = re.fullmatch(r"`([^`]+)`(?:\s*\(\s*`?([^`()]+?)`?\s*\))?", rest)
    if not m_rest:
        m_rest = re.fullmatch(r"([^`\s()]+)(?:\s*\(\s*`?([^`()]+?)`?\s*\))?", rest)
    if not m_rest:
        return None
    model = m_rest.group(1).strip()
    effort_raw = m_rest.group(2).strip() if m_rest.group(2) is not None else None
    if not re.fullmatch(r"[\w./:@+-]+(?: [\w./:@+-]+)*", model):
        return None
    if effort_raw is not None:
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", effort_raw):
            return None
        effort = effort_raw.lower()
    else:
        effort = None
    return harness, model, effort


def primary_binding(visible_text: str, selected_harnesses: list[str]) -> tuple[str, str, str | None] | None:
    """Resolve the sole visible primary declaration to one eligible row, including its effort."""
    lines = visible_text.split("\n")
    allowed = set(selected_harnesses) if selected_harnesses else set(HARNESSES)

    start_idx: int | None = None
    for idx, line in enumerate(lines):
        if re.match(r"^##[ \t]+Active Matrix[ \t]*$", line):
            start_idx = idx + 1
            break
    if start_idx is None:
        return None

    section_lines: list[str] = []
    for line in lines[start_idx:]:
        if re.match(r"^#{1,2}\s+", line):
            break
        section_lines.append(line)

    declared_specs: list[tuple[str, str, str | None] | None] = []
    for line in section_lines:
        m = PRIMARY_TECH_LEAD_RE.match(line)
        if m:
            declared_specs.append(parse_agent_model_spec(m.group(1)))
    if len(declared_specs) != 1 or declared_specs[0] is None:
        return None
    d_harness, d_model, d_effort = declared_specs[0]
    if d_harness not in allowed:
        return None

    matches = []
    for line in section_lines:
        stripped = line.strip()
        if not stripped.startswith("|") or not stripped.endswith("|"):
            continue
        cells = [c.strip() for c in stripped.strip("|").split("|")]
        if len(cells) < 4:
            continue
        agent_col, status_col = cells[0], cells[2]
        if set(agent_col.replace("-", "").replace(":", "").strip()) == set():
            continue
        row_spec = parse_agent_model_spec(agent_col)
        if row_spec is None:
            if BINDING_PLACEHOLDER.search(agent_col):
                return None
            continue
        if BINDING_PLACEHOLDER.search(status_col):
            return None
        r_harness, r_model, r_effort = row_spec
        if r_harness == d_harness and r_model == d_model and (d_effort is None or r_effort == d_effort):
            matches.append((status_col.strip("` ").lower(), row_spec))
    if len(matches) == 1 and matches[0][0] in ("assigned", "qualified", "primary"):
        return matches[0][1]
    return None


def launch_command(binding):
    harness, model, effort = binding

    def quote(value):
        if re.fullmatch(r"[\w./:@ +\-]+", value):
            return f'"{value}"'
        if os.name == "nt":
            return "'" + value.replace("'", "''") + "'"  # PowerShell literal
        return shlex.quote(value)

    if harness == "codex":
        command = f"codex --no-daemon -p tech-lead -m {quote(model)}"
        return command + (f" -c model_reasoning_effort={quote(effort)}" if effort else "")
    command = f"{harness} --agent tech-lead --model {quote(model)}"
    flag = "--reasoning-effort" if harness == "copilot" else "--effort"
    return command + (f" {flag} {quote(effort)}" if effort else "")


def cli_details(executable, probe):
    result = {"installed": executable is not None, "path": executable, "version": None}
    if not probe or not executable:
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


def diagnose(homes, scope, probe=False):
    plan = apply.build(homes, scope, inspect=True)
    for key in scope.harnesses:
        if not scope.clis[key]:
            plan.issues.append(f"Selected harness is missing from PATH: {key}")
    visible = strip_markdown_comments_and_fences(plan.overlay or "")
    starter = assets.read("roles/local-tech-lead.md.template").decode("utf-8")
    tokens = set(PLACEHOLDER.findall(strip_markdown_comments_and_fences(starter)))
    binding = primary_binding(visible, scope.harnesses)
    if not plan.overlay_checked:
        overlay = "unverified"
    elif plan.overlay is None:
        overlay = "missing"
    elif any(token in visible for token in tokens):
        overlay = "unresolved-placeholders"
    elif binding is None:
        overlay = "incomplete-bindings"
    else:
        overlay = "ok"
    if plan.issues:
        state = "needs-attention"
    elif (scope.saved is None and overlay in ("missing", "ok") and all(
        a.status == "create" for a in plan.actions if a.group in ("core", "role", "link", "scope")
    )):
        state = "fresh"
    elif overlay != "ok":
        state = "needs-onboarding"
    elif any(a.pending for a in plan.actions):
        state = "needs-apply"
    else:
        state = "converged"
    terminal = os.environ.get("HC_TERMINAL_ID") or None
    return {
        "host": {"os": platform.system(), "arch": platform.machine(), "python": platform.python_version(),
                 "python_ok": sys.version_info >= (3, 11), "windows_developer_mode": paths.read_windows_developer_mode()},
        "selection": scope.selection(),
        "clis": {name: cli_details(path, probe) for name, path in scope.clis.items()},
        "actions": [a.report() for a in plan.actions],
        "overlay": {"path": str(homes.overlay), "status": overlay},
        "primary_launch_command": launch_command(binding) if overlay == "ok" else None,
        "runtime_session": {"in_herdr_session": bool(terminal), "terminal_id": terminal},
        "ledger": ledger.diagnostics(homes.overlay.parent),
        "shadows": plan.shadows,
        "herdr": {"issues": plan.herdr_issues} if scope.runtime == "herdr" else None,
        "issues": plan.issues,
        "summary": {"state": state, "converged": state == "converged"},
    }
