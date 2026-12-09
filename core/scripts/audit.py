#!/usr/bin/env python3
"""Read-only host convergence auditor for Gongyu.

Inspects installed CLIs, upstream core files, owner overlays under ~/.agents/local/,
generated read-only targets (via sync.py), harness links/imports, deprecated v0.1/v0.2
artifacts, and optional Herdr template/launcher safety without modifying any files
or writing Python bytecode caches on disk.

Standard library only; Python 3.11+ on macOS, Linux, and Windows.
"""

from __future__ import annotations

import sys

# Prevent writing __pycache__/sync.*.pyc during read-only audits before owner approval.
sys.dont_write_bytecode = True

import argparse
import json
import os
import platform
import re
import shutil
import stat
import subprocess
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import sync as sync_mod  # noqa: E402

UPSTREAM_CORE_FILES: tuple[str, ...] = (
    "sources/tech-lead.md",
    "scripts/sync.py",
    "scripts/audit.py",
    "skills/dispatch-brief/SKILL.md",
)

EXECUTABLE_CORE_FILES = frozenset({"scripts/sync.py", "scripts/audit.py"})
ALL_HARNESSES: tuple[str, ...] = ("claude", "agy", "codex", "copilot")
CORE_SKILLS: tuple[str, ...] = ("dispatch-brief",)
HERDR_SKILLS: tuple[str, ...] = ("hc", "herdr-app")

CONFIG_PLACEHOLDERS: tuple[str, ...] = (
    "<primary-harness>",
    "<primary-model>",
    "<claude-lead-model>",
    "<agy-lead-model>",
    "<agy-audit-model>",
    "<codex-primary-model>",
    "<codex-checker-model>",
    "<claude-or-agy-checker-model>",  # Retired v0.3.x Writing & Review placeholder
    "<copilot-model>",
    "<copilot-lead-model>",
    "<effort>",
    "<assigned-or-untested>",
)

ANGLE_PLACEHOLDER_RE = re.compile(r"<[A-Za-z][A-Za-z0-9 _./:-]*>")
WILDCARD_HC_SEND_RE = re.compile(r"shell\(\s*hc\s+send\s*:\s*\*\s*\)")


def detect_default_repo() -> Path | None:
    candidate = SCRIPT_DIR.parent.parent
    if (candidate / "core/sources/tech-lead.md").is_file() and (candidate / "core/scripts/sync.py").is_file():
        return candidate
    return None


def read_windows_developer_mode() -> int | None:
    if os.name != "nt":
        return None
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Windows\CurrentVersion\AppModelUnlock",
        ) as key:
            val, _ = winreg.QueryValueEx(key, "AllowDevelopmentWithoutDevLicense")
            return int(val)
    except OSError:
        return None


def probe_cli(cmd: str, run_version: bool) -> dict[str, Any]:
    found = shutil.which(cmd)
    if not found:
        return {"installed": False, "path": None, "version": None}
    if not run_version:
        return {"installed": True, "path": found, "version": None}
    try:
        proc = subprocess.run(
            [found, "--version"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        combined = f"{proc.stdout}\n{proc.stderr}"
        first_line = next((line.strip() for line in combined.splitlines() if line.strip()), None)
        if proc.returncode == 0 and first_line:
            return {"installed": True, "path": found, "version": first_line}
        return {
            "installed": True,
            "path": found,
            "version": None,
            "version_error": f"exit {proc.returncode}",
        }
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"installed": True, "path": found, "version": None, "version_error": type(exc).__name__}


def is_mode_0755(info: os.stat_result) -> bool:
    if os.name == "nt":
        return True
    return stat.S_IMODE(info.st_mode) == 0o755


def find_placeholders(text: str) -> list[str]:
    return [token for token in CONFIG_PLACEHOLDERS if token in text]


def parse_herdr_template_frontmatter(text: str) -> dict[str, str] | None:
    """Parse name/description/command fields from a Herdr template YAML frontmatter header.

    Returns None when frontmatter is missing or unterminated.
    """
    lines = text.replace("\r\n", "\n").split("\n")
    if not lines or lines[0] != "---":
        return None
    try:
        end = lines.index("---", 1)
    except ValueError:
        return None
    fields: dict[str, str] = {}
    for line in lines[1:end]:
        if ":" not in line:
            continue
        key, val = line.split(":", 1)
        k = key.strip()
        if k in {"name", "description", "command"}:
            fields[k] = val.strip()
    return fields


def decode_herdr_scalar(raw: str) -> str | None:
    """Decode a single-line YAML scalar for Herdr template frontmatter; return None on malformed/unsupported syntax."""
    s = raw.lstrip(" \t")
    if not s or s.startswith("#"):
        return ""
    if s.startswith('"'):
        i = 1
        escaped = False
        end_idx: int | None = None
        while i < len(s):
            ch = s[i]
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                end_idx = i
                break
            i += 1
        if end_idx is None:
            return None
        rest = s[end_idx + 1:]
        if rest and not re.fullmatch(r"[ \t]*(?:[ \t]+#.*)?", rest):
            return None
        try:
            decoded = json.loads(s[: end_idx + 1])
        except json.JSONDecodeError:
            return None
        return decoded if isinstance(decoded, str) else None
    if s.startswith("'"):
        i = 1
        end_idx = None
        while i < len(s):
            if s[i] == "'":
                if i + 1 < len(s) and s[i + 1] == "'":
                    i += 2
                    continue
                end_idx = i
                break
            i += 1
        if end_idx is None:
            return None
        rest = s[end_idx + 1:]
        if rest and not re.fullmatch(r"[ \t]*(?:[ \t]+#.*)?", rest):
            return None
        return s[1:end_idx].replace("''", "'")
    s = re.sub(r"[ \t]+#.*$", "", s).rstrip(" \t")
    if not s:
        return ""
    if s[0] in "|>":
        return None
    if s.lower() in {"null", "~"}:
        return ""
    return s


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


def parse_agent_model_spec(raw: str) -> tuple[str, str, str | None] | None:
    """Parse '<harness> · <model> [(<effort>)]' strictly; return (harness, model, effort_lower_or_none)."""
    spec = raw.strip()
    single_wrap = re.fullmatch(r"`([^`]+)`", spec)
    if single_wrap:
        spec = single_wrap.group(1).strip()
    m = re.match(r"^`?([a-zA-Z0-9_-]+)`?\s*(?:·|\s-\s)\s*(.+)$", spec)
    if not m:
        return None
    harness = m.group(1).lower()
    if harness not in ALL_HARNESSES:
        return None
    rest = m.group(2).strip()
    m_rest = re.fullmatch(r"`([^`]+)`(?:\s*\(\s*`?([^`()]+?)`?\s*\))?", rest)
    if not m_rest:
        m_rest = re.fullmatch(r"([^`\s()]+)(?:\s*\(\s*`?([^`()]+?)`?\s*\))?", rest)
    if not m_rest:
        return None
    model = m_rest.group(1).strip()
    effort_raw = m_rest.group(2).strip() if m_rest.group(2) is not None else None
    if not model or ANGLE_PLACEHOLDER_RE.search(model):
        return None
    if effort_raw is not None:
        if not effort_raw or ANGLE_PLACEHOLDER_RE.search(effort_raw):
            return None
        effort = effort_raw.lower()
    else:
        effort = None
    return harness, model, effort


def has_valid_tech_lead_bindings(text: str, selected_harnesses: list[str]) -> bool:
    """Require exactly one Primary Tech Lead declaration inside Active Matrix resolving unambiguously to one assigned row."""
    lines = strip_markdown_comments_and_fences(text).split("\n")
    allowed = set(selected_harnesses) if selected_harnesses else set(ALL_HARNESSES)

    start_idx: int | None = None
    for idx, line in enumerate(lines):
        if re.match(r"^#{1,3}\s+Active Matrix\b", line):
            start_idx = idx + 1
            break
    if start_idx is None:
        return False

    section_lines: list[str] = []
    for line in lines[start_idx:]:
        if re.match(r"^#{1,3}\s+", line):
            break
        section_lines.append(line)

    declared_specs: list[tuple[str, str, str | None] | None] = []
    for line in section_lines:
        m = PRIMARY_TECH_LEAD_RE.match(line)
        if m:
            declared_specs.append(parse_agent_model_spec(m.group(1)))
    if len(declared_specs) != 1 or declared_specs[0] is None:
        return False
    d_harness, d_model, d_effort = declared_specs[0]
    if d_harness not in allowed:
        return False

    matched_statuses: list[str] = []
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
            continue
        r_harness, r_model, r_effort = row_spec
        if r_harness == d_harness and r_model == d_model and (d_effort is None or r_effort == d_effort):
            matched_statuses.append(status_col.strip("` ").lower())
    return len(matched_statuses) == 1 and matched_statuses[0] == "assigned"


def sanitize_io_detail(exc: Exception) -> str:
    if isinstance(exc, FileNotFoundError):
        return "missing-or-dangling-target"
    if isinstance(exc, PermissionError):
        return "permission-denied"
    if isinstance(exc, UnicodeDecodeError):
        return "invalid-utf8"
    if isinstance(exc, ValueError):
        msg = str(exc)
        if "UTF-8 BOM" in msg:
            return "utf8-bom-not-supported"
        if "unsafe ancestor" in msg:
            return "unsafe-ancestor"
        return "invalid-value"
    return type(exc).__name__


def audit_upstream_core(home: Path, repo: Path | None) -> list[dict[str, Any]]:
    agents_home = home / ".agents"
    rows: list[dict[str, Any]] = []
    for rel in UPSTREAM_CORE_FILES:
        dst = agents_home / rel
        entry: dict[str, Any] = {
            "rel": rel,
            "path": str(dst),
            "ownership": "upstream-core",
        }
        try:
            sync_mod.check_full_ancestors(dst)
        except (OSError, ValueError) as exc:
            entry["status"] = "conflict"
            entry["detail"] = sanitize_io_detail(exc)
            rows.append(entry)
            continue

        try:
            info = os.lstat(dst)
        except FileNotFoundError:
            entry["status"] = "missing"
            rows.append(entry)
            continue
        except OSError as exc:
            entry["status"] = "conflict"
            entry["detail"] = sanitize_io_detail(exc)
            rows.append(entry)
            continue

        if stat.S_ISLNK(info.st_mode) or sync_mod.is_reparse_point(info) or not stat.S_ISREG(info.st_mode):
            entry["status"] = "conflict"
            entry["detail"] = "destination is a symlink, reparse point, or non-regular file"
            rows.append(entry)
            continue

        if repo is None:
            if rel in EXECUTABLE_CORE_FILES and not is_mode_0755(info):
                entry["status"] = "outdated"
                entry["detail"] = "expected mode 0755"
            else:
                entry["status"] = "unverified"
                entry["detail"] = "pass --repo <gongyu-checkout> to verify upstream parity"
            rows.append(entry)
            continue

        src = repo / "core" / rel
        try:
            src_bytes = src.read_bytes()
            dst_bytes = dst.read_bytes()
        except OSError as exc:
            entry["status"] = "conflict"
            entry["detail"] = sanitize_io_detail(exc)
            rows.append(entry)
            continue

        if dst_bytes != src_bytes:
            entry["status"] = "outdated"
            entry["detail"] = "differs from upstream repo"
        elif rel in EXECUTABLE_CORE_FILES and not is_mode_0755(info):
            entry["status"] = "outdated"
            entry["detail"] = "expected mode 0755"
        else:
            entry["status"] = "ok"
        rows.append(entry)
    return rows


def audit_local_overlays(
    home: Path,
    home_overridden: bool,
    selected_harnesses: list[str],
    codex_home: Path | None,
    copilot_home: Path | None,
) -> dict[str, dict[str, Any]]:
    local_dir = home / ".agents/local"
    managed_paths = sync_mod.all_managed_output_paths(home, home_overridden, codex_home, copilot_home)
    result: dict[str, dict[str, Any]] = {}

    for key, filename, required in (
        ("tech_lead", "tech-lead.md", True),
    ):
        path = local_dir / filename
        row: dict[str, Any] = {"path": str(path), "ownership": "owner-local"}
        try:
            sync_mod.check_full_ancestors(path)
        except (OSError, ValueError) as exc:
            row["status"] = "conflict"
            row["detail"] = sanitize_io_detail(exc)
            result[key] = row
            continue

        try:
            os.lstat(path)
        except FileNotFoundError:
            row["status"] = "missing-required" if required else "missing-optional"
            result[key] = row
            continue
        except OSError as exc:
            row["status"] = "conflict"
            row["detail"] = sanitize_io_detail(exc)
            result[key] = row
            continue

        try:
            resolved = path.resolve(strict=True)
            if not resolved.is_file():
                row["status"] = "conflict"
                row["detail"] = "must be a regular file (or symlink to a regular file)"
            elif any(sync_mod.same_path_identity(resolved, mp) for mp in managed_paths):
                row["status"] = "conflict"
                row["detail"] = "owner overlay resolves to a managed core or generated output"
            else:
                text = sync_mod.read_utf8_no_bom(path)
                raw_bytes = path.read_bytes()
                if sync_mod.is_any_generated_or_retired_output(raw_bytes):
                    row["status"] = "conflict"
                    row["detail"] = "owner overlay must not reference a generated output"
                else:
                    found = find_placeholders(text)
                    if found:
                        row["status"] = "unresolved-placeholders"
                        row["placeholders"] = found
                    elif required and not text.strip():
                        row["status"] = "missing-required"
                        row["detail"] = "file is empty"
                    elif required and not has_valid_tech_lead_bindings(text, selected_harnesses):
                        row["status"] = "incomplete-bindings"
                        row["detail"] = (
                            "missing explicit Primary Tech Lead (<harness> · <model>) declaration "
                            "or matching assigned row in '## Active Matrix'"
                        )
                    else:
                        row["status"] = "present"
        except (OSError, RuntimeError, ValueError) as exc:
            row["status"] = "conflict"
            row["detail"] = sanitize_io_detail(exc)
        result[key] = row

    log_path = local_dir / "dispatch-log.md"
    log_row: dict[str, Any] = {"path": str(log_path), "ownership": "machine-local"}
    try:
        sync_mod.check_full_ancestors(log_path)
        info = os.lstat(log_path)
        if stat.S_ISLNK(info.st_mode) or sync_mod.is_reparse_point(info) or not stat.S_ISREG(info.st_mode):
            log_row["status"] = "conflict"
            log_row["detail"] = "expected regular file"
        else:
            log_row["status"] = "present"
    except FileNotFoundError:
        log_row["status"] = "missing"
    except (OSError, ValueError) as exc:
        log_row["status"] = "conflict"
        log_row["detail"] = sanitize_io_detail(exc)
    result["dispatch_log"] = log_row

    runs_path = local_dir / "runs"
    runs_row: dict[str, Any] = {"path": str(runs_path), "ownership": "machine-local"}
    try:
        sync_mod.check_full_ancestors(runs_path)
        info = os.lstat(runs_path)
        if stat.S_ISLNK(info.st_mode) or sync_mod.is_reparse_point(info) or not stat.S_ISDIR(info.st_mode):
            runs_row["status"] = "conflict"
            runs_row["detail"] = "expected regular directory"
        else:
            runs_row["status"] = "present"
    except FileNotFoundError:
        runs_row["status"] = "missing"
    except (OSError, ValueError) as exc:
        runs_row["status"] = "conflict"
        runs_row["detail"] = sanitize_io_detail(exc)
    result["runs_dir"] = runs_row

    return result


def check_symlink(expected_target: Path, link_path: Path, kind: str) -> dict[str, Any]:
    row: dict[str, Any] = {
        "path": str(link_path),
        "expected_target": str(expected_target),
        "kind": kind,
        "ownership": "harness-link",
    }
    try:
        sync_mod.check_full_ancestors(link_path)
    except (OSError, ValueError) as exc:
        row["status"] = "conflict"
        row["detail"] = sanitize_io_detail(exc)
        return row

    try:
        info = os.lstat(link_path)
    except FileNotFoundError:
        row["status"] = "missing"
        return row
    except OSError as exc:
        row["status"] = "conflict"
        row["detail"] = sanitize_io_detail(exc)
        return row

    if not stat.S_ISLNK(info.st_mode):
        row["status"] = "conflict"
        row["detail"] = "destination exists and is not a symlink"
        return row

    try:
        resolved_link = link_path.resolve(strict=True)
        resolved_expected = expected_target.resolve(strict=False)
        # Compare canonical resolved pathnames (not inode identity) so hard-link aliases fail cleanly (R3-M7).
        fold = sync_mod.is_volume_case_insensitive(resolved_expected)
        if sync_mod.path_norm_key(resolved_link, fold_case=fold) == sync_mod.path_norm_key(resolved_expected, fold_case=fold):
            row["status"] = "ok"
        else:
            row["status"] = "wrong-target"
    except OSError as exc:
        row["status"] = "wrong-target"
        row["detail"] = sanitize_io_detail(exc)
    return row


def audit_links(
    home: Path,
    selected_harnesses: list[str],
    herdr_enabled: bool,
) -> list[dict[str, Any]]:
    agents_home = home / ".agents"
    skills: list[str] = list(CORE_SKILLS)
    if herdr_enabled:
        for name in HERDR_SKILLS:
            manual = agents_home / "skills" / name / "SKILL.md"
            try:
                info = os.lstat(manual)
                if stat.S_ISREG(info.st_mode) and not stat.S_ISLNK(info.st_mode):
                    skills.append(name)
            except OSError:
                pass

    rows: list[dict[str, Any]] = []
    if "claude" in selected_harnesses:
        for skill in skills:
            rows.append(check_symlink(agents_home / "skills" / skill, home / ".claude/skills" / skill, "dir"))
    if "agy" in selected_harnesses:
        for skill in skills:
            rows.append(check_symlink(agents_home / "skills" / skill, home / ".gemini/config/skills" / skill, "dir"))
    return rows


def audit_deprecated_and_shadows(
    home: Path,
    selected_harnesses: list[str],
    copilot_home: Path | None,
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    candidates: list[tuple[Path, str, str]] = [
        (home / ".agents/agents/tech-lead.md", "v0.1.0-source-shadow", "Deprecated v0.1.0 Tech Lead source; shadows agy from $HOME"),
        (home / ".agents/agents/tech-lead/agent.md", "v0.1.0-source-shadow", "Deprecated workspace Tech Lead definition; shadows agy from $HOME"),
        (home / ".agents/scripts/sync-tech-lead.py", "v0.2.0-script", "Retired v0.2.0 sync script replaced by ~/.agents/scripts/sync.py"),
    ]
    if "agy" in selected_harnesses:
        candidates.append(
            (home / ".gemini/config/agents/tech-lead/agent.md", "agy-alt-definition", "Alternate Antigravity agent definition (v0.1.0 nested layout) conflicts with tech-lead.md"),
        )
    if "copilot" in selected_harnesses and copilot_home is not None:
        candidates.append(
            (copilot_home / "agents/tech-lead.md", "copilot-alt-definition", "Alternate Copilot agent definition conflicts with tech-lead.agent.md"),
        )

    for path, kind, reason in candidates:
        try:
            os.lstat(path)
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError as exc:
            findings.append({"path": str(path), "kind": kind, "reason": sanitize_io_detail(exc)})
            continue
        findings.append({"path": str(path), "kind": kind, "reason": reason})

    return findings


def audit_handoff_advisories(home: Path) -> list[dict[str, Any]]:
    """Report non-blocking v0.3.x global-instruction handoff notices without blocking strict orchestration convergence."""
    advisories: list[dict[str, Any]] = []
    global_src = home / ".agents/sources/global.md"
    try:
        os.lstat(global_src)
    except (FileNotFoundError, NotADirectoryError):
        pass
    except OSError as exc:
        advisories.append({
            "path": str(global_src),
            "kind": "v0.3.0-global-source",
            "reason": sanitize_io_detail(exc),
        })
    else:
        advisories.append({
            "path": str(global_src),
            "kind": "v0.3.0-global-source",
            "reason": "Optional global handoff notice (non-blocking): Gongyu v0.4.0 no longer manages global AGENTS.md; keep if personal dotfiles or symlinks consume it, or retire per docs/migration.md",
        })

    agents_md = home / ".agents/AGENTS.md"
    try:
        info = os.lstat(agents_md)
        if not stat.S_ISLNK(info.st_mode) and stat.S_ISREG(info.st_mode):
            if sync_mod.is_retired_global_generated(agents_md.read_bytes()):
                advisories.append({
                    "path": str(agents_md),
                    "kind": "v0.3.0-generated-agents-md",
                    "reason": "Optional global handoff notice (non-blocking): file carries the retired v0.3.x sync.py header; Gongyu v0.4.0 no longer refreshes AGENTS.md (leave untouched if owned by a personal generator, or hand off per docs/migration.md)",
                })
    except (FileNotFoundError, NotADirectoryError, OSError):
        pass

    return advisories


def audit_herdr_safety(
    home: Path,
    home_overridden: bool,
    herdr_core_home_arg: Path | None,
    herdr_app_home_arg: Path | None,
) -> dict[str, Any]:
    if herdr_core_home_arg is not None:
        templates_dir = Path(os.path.abspath(herdr_core_home_arg.expanduser())) / "templates"
    elif os.name == "nt":
        if not home_overridden and os.environ.get("APPDATA"):
            templates_dir = Path(os.environ["APPDATA"]) / "herdr-core/templates"
        else:
            templates_dir = home / "AppData/Roaming/herdr-core/templates"
    else:
        templates_dir = home / ".config/herdr-core/templates"

    if herdr_app_home_arg is not None:
        herdr_app_dir = Path(os.path.abspath(herdr_app_home_arg.expanduser()))
    elif not home_overridden and os.environ.get("HERDR_APP_HOME"):
        herdr_app_dir = Path(os.environ["HERDR_APP_HOME"]).expanduser()
    else:
        herdr_app_dir = home / ".config/herdr-app"
    programs_json = herdr_app_dir / "programs.json"

    issues: list[dict[str, Any]] = []
    checked_files = 0

    # Enumerate templates_dir with os.scandir so permission/access errors are never swallowed (R2-M5).
    try:
        os.lstat(templates_dir)
    except FileNotFoundError:
        templates_present = False
    except OSError as exc:
        templates_present = False
        issues.append({"ref": "herdr-templates-dir", "kind": "unreadable", "detail": sanitize_io_detail(exc)})
    else:
        templates_present = True

    if templates_present:
        try:
            with os.scandir(templates_dir) as entries:
                md_paths = sorted(
                    (Path(e.path) for e in entries if e.name.endswith(".md")),
                    key=lambda p: p.name,
                )
        except OSError as exc:
            issues.append({"ref": "herdr-templates-dir", "kind": "unreadable", "detail": sanitize_io_detail(exc)})
            md_paths = []

        for idx, item in enumerate(md_paths, start=1):
            ref = f"template#{idx}"
            checked_files += 1
            try:
                resolved = item.resolve(strict=True)
                if not resolved.is_file():
                    issues.append({"ref": ref, "kind": "unreadable", "detail": "not-a-regular-file"})
                    continue
                text = resolved.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                issues.append({"ref": ref, "kind": "unreadable", "detail": sanitize_io_detail(exc)})
                continue

            fm = parse_herdr_template_frontmatter(text)
            if fm is None:
                issues.append({"ref": ref, "kind": "malformed-template", "detail": "missing-or-unterminated-frontmatter"})
                continue

            name_val = decode_herdr_scalar(fm.get("name", ""))
            cmd_val = decode_herdr_scalar(fm.get("command", ""))
            desc_val = decode_herdr_scalar(fm["description"]) if "description" in fm else ""
            if name_val is None or cmd_val is None or desc_val is None:
                issues.append({"ref": ref, "kind": "malformed-template", "detail": "unsupported-or-malformed-scalar"})
                continue
            if not name_val.strip() or not cmd_val.strip():
                issues.append({"ref": ref, "kind": "malformed-template", "detail": "missing-name-or-command"})
                continue
            if WILDCARD_HC_SEND_RE.search(cmd_val):
                issues.append({
                    "ref": ref,
                    "kind": "wildcard-hc-send",
                    "detail": "Disallowed wildcard shell(hc send:*) grant in template command",
                })

            # Report ONLY affected field names and count — never echo arbitrary <...> private labels (R2-H4).
            bad_fields: list[str] = []
            ph_count = 0
            field_vals = {
                "name": name_val,
                "description": desc_val,
                "command": cmd_val,
            }
            for field in ("name", "description", "command"):
                matches = ANGLE_PLACEHOLDER_RE.findall(field_vals[field])
                if matches:
                    bad_fields.append(field)
                    ph_count += len(matches)
            if bad_fields:
                issues.append({
                    "ref": ref,
                    "kind": "unresolved-placeholders",
                    "fields": bad_fields,
                    "placeholder_count": ph_count,
                })

    try:
        os.lstat(programs_json)
    except FileNotFoundError:
        programs_present = False
    except OSError as exc:
        programs_present = False
        issues.append({"ref": "programs.json", "kind": "unreadable", "detail": sanitize_io_detail(exc)})
    else:
        programs_present = True

    if programs_present:
        checked_files += 1
        try:
            resolved = programs_json.resolve(strict=True)
            if not resolved.is_file():
                issues.append({"ref": "programs.json", "kind": "unreadable", "detail": "not-a-regular-file"})
            else:
                text = resolved.read_text(encoding="utf-8")
                try:
                    parsed = json.loads(text)
                except ValueError:
                    issues.append({"ref": "programs.json", "kind": "invalid-json", "detail": "invalid-json"})
                else:
                    if not isinstance(parsed, dict) or not isinstance(parsed.get("programs"), dict):
                        issues.append({"ref": "programs.json", "kind": "invalid-json", "detail": "missing-programs-object"})
                    else:
                        wildcard_found = False
                        malformed_entry = False
                        ph_count = 0
                        for entry in parsed["programs"].values():
                            if not isinstance(entry, dict):
                                malformed_entry = True
                                continue
                            run_args = entry.get("run")
                            if (
                                not isinstance(run_args, list)
                                or not run_args
                                or not isinstance(run_args[0], str)
                                or not run_args[0].strip()
                                or not all(isinstance(arg, str) for arg in run_args)
                            ):
                                malformed_entry = True
                                continue
                            for arg in run_args:
                                if WILDCARD_HC_SEND_RE.search(arg):
                                    wildcard_found = True
                                ph_count += len(ANGLE_PLACEHOLDER_RE.findall(arg))
                        if malformed_entry:
                            issues.append({
                                "ref": "programs.json",
                                "kind": "malformed-programs-entry",
                                "detail": "program entry missing non-empty run array",
                            })
                        if wildcard_found:
                            issues.append({
                                "ref": "programs.json",
                                "kind": "wildcard-hc-send",
                                "detail": "Disallowed wildcard shell(hc send:*) grant in programs.json run array",
                            })
                        if ph_count > 0:
                            issues.append({
                                "ref": "programs.json",
                                "kind": "unresolved-placeholders",
                                "fields": ["programs.*.run"],
                                "placeholder_count": ph_count,
                            })
        except (OSError, UnicodeDecodeError) as exc:
            issues.append({"ref": "programs.json", "kind": "unreadable", "detail": sanitize_io_detail(exc)})

    return {
        "templates_dir": str(templates_dir),
        "programs_json": str(programs_json),
        "checked_files": checked_files,
        "issues": issues,
    }


def resolve_effective_homes(
    home: Path,
    home_overridden: bool,
    selected_harnesses: list[str],
    codex_home_arg: Path | None,
    copilot_home_arg: Path | None,
) -> tuple[Path | None, Path | None, dict[str, str]]:
    agents_root = home / ".agents"
    known_reserved = sync_mod.known_reserved_global_paths(
        home, home_overridden, codex_home_arg, copilot_home_arg,
    )
    codex_home: Path | None = None
    copilot_home: Path | None = None
    home_errors: dict[str, str] = {}

    if "codex" in selected_harnesses:
        ch = codex_home_arg
        if ch is None:
            env_home = os.environ.get("CODEX_HOME") if not home_overridden else None
            ch = Path(env_home) if env_home else home / ".codex"
        ch = ch.expanduser()
        if not ch.is_absolute():
            raise ValueError("effective Codex home must be an absolute path")
        ch = Path(os.path.abspath(ch))
        try:
            if sync_mod.is_same_or_under(ch, agents_root):
                raise ValueError(f"effective Codex home must not be inside {agents_root}")
            sync_mod.validate_home_not_reserved_global(ch, "Codex", known_reserved)
        except OSError as exc:
            home_errors["codex"] = f"conflict: boundary check failed ({sanitize_io_detail(exc)})"
        else:
            codex_home = ch

    if "copilot" in selected_harnesses:
        cph = copilot_home_arg
        if cph is None:
            env_home = os.environ.get("COPILOT_HOME") if not home_overridden else None
            cph = Path(env_home) if env_home else home / ".copilot"
        if not cph.is_absolute():
            raise ValueError("effective Copilot home must be an absolute path without '~'")
        cph = Path(os.path.abspath(cph))
        try:
            if sync_mod.is_same_or_under(cph, agents_root):
                raise ValueError(f"effective Copilot home must not be inside {agents_root}")
            sync_mod.validate_home_not_reserved_global(cph, "Copilot", known_reserved)
        except OSError as exc:
            home_errors["copilot"] = f"conflict: boundary check failed ({sanitize_io_detail(exc)})"
        else:
            copilot_home = cph

    return codex_home, copilot_home, home_errors


def summarize_audit(
    repo: Path | None,
    selected_harnesses: list[str],
    upstream_core: list[dict[str, Any]],
    local_overlays: dict[str, dict[str, Any]],
    generated: list[dict[str, Any]],
    links: list[dict[str, Any]],
    deprecated_and_shadows: list[dict[str, Any]],
    herdr: dict[str, Any] | None,
) -> dict[str, Any]:
    core_by_rel = {r["rel"]: r["status"] for r in upstream_core}
    tl_src_missing = core_by_rel.get("sources/tech-lead.md") == "missing"
    all_core_missing = all(row["status"] == "missing" for row in upstream_core)

    def is_recognized_migration_generated(row: dict[str, Any]) -> bool:
        st = row["status"]
        if st.startswith("conflict: planned "):
            return False
        return (
            st.startswith("conflict: destination is a symlink")
            or st.startswith("conflict: independent file")
            or "shadows agy" in st
            or "alternate Antigravity agent definition" in st
            or "alternate Copilot agent definition" in st
        )

    def is_expected_missing_source_err(row: dict[str, Any]) -> bool:
        return row["status"].startswith("conflict: source error:") and tl_src_missing

    has_deprecated = len(deprecated_and_shadows) > 0
    has_migration_generated = any(is_recognized_migration_generated(row) for row in generated)
    has_herdr_hard_conflict = herdr is not None and any(
        i["kind"] != "unresolved-placeholders" for i in herdr["issues"]
    )
    has_hard_conflict = (
        any(row["status"] == "conflict" for row in upstream_core)
        or any(row["status"] == "conflict" for row in local_overlays.values())
        or any(
            row["status"].startswith("conflict:")
            and not is_recognized_migration_generated(row)
            and not is_expected_missing_source_err(row)
            for row in generated
        )
        or any(row["status"] in ("conflict", "wrong-target") for row in links)
        or has_herdr_hard_conflict
    )

    any_surviving_local_evidence = (
        local_overlays["tech_lead"]["status"] != "missing-required"
        or local_overlays["dispatch_log"]["status"] != "missing"
        or local_overlays["runs_dir"]["status"] != "missing"
    )
    any_core_update = any(row["status"] in ("missing", "outdated") for row in upstream_core)
    any_core_unverified = any(row["status"] == "unverified" for row in upstream_core)
    any_local_scaffold_missing = (
        local_overlays["dispatch_log"]["status"] == "missing"
        or local_overlays["runs_dir"]["status"] == "missing"
    )
    any_gen_update = any(row["status"] in ("missing", "out-of-date", "writable") for row in generated)
    any_link_update = any(row["status"] == "missing" for row in links)
    no_harnesses_selected = len(selected_harnesses) == 0
    needs_onboarding = (
        no_harnesses_selected
        or local_overlays["tech_lead"]["status"] in ("missing-required", "unresolved-placeholders", "incomplete-bindings")
        or (herdr is not None and any(i["kind"] == "unresolved-placeholders" for i in herdr["issues"]))
    )

    actions: list[str] = []
    if has_hard_conflict:
        state = "conflict"
        actions.append("Resolve reported path, wrong-target link, overlay, or Herdr safety conflicts before running install or sync.")
    elif has_deprecated or has_migration_generated:
        state = "needs-migration"
        actions.append("Follow docs/migration.md to back up and retire deprecated v0.1/v0.2/v0.3 files, preserve ~/.agents/local/tech-lead.md, then install and sync.")
    elif all_core_missing and not any(row["status"] == "ok" for row in generated) and not any_surviving_local_evidence:
        state = "fresh"
        if no_harnesses_selected:
            actions.append("No supported harness CLIs (claude, agy, codex, copilot) were detected on PATH; install at least one or pass --harnesses / --all-harnesses.")
        else:
            actions.append("Follow START-HERE.md: confirm harnesses and Primary Tech Lead, preview install (--dry-run / -DryRun), install core, create ~/.agents/local/tech-lead.md (n=0), and run sync.py.")
    elif any_core_update or any_local_scaffold_missing or any_gen_update or any_link_update:
        state = "needs-update"
        actions.append("Preview install with --force-core --dry-run (or -ForceCore -DryRun) using your approved --harnesses subset to update upstream core and re-sync Tech Lead outputs while preserving ~/.agents/local/.")
        if needs_onboarding:
            actions.append("Create or finalize ~/.agents/local/tech-lead.md (with Active Matrix, an assigned primary Tech Lead, and zero unresolved <...> placeholders) and re-run sync.py.")
    elif needs_onboarding:
        state = "needs-onboarding"
        if no_harnesses_selected:
            actions.append("No supported harness CLIs (claude, agy, codex, copilot) were detected on PATH; install at least one or pass --harnesses / --all-harnesses.")
        else:
            actions.append("Finalize ~/.agents/local/tech-lead.md (include '## Active Matrix' with '- **Primary Tech Lead**: `<harness>` · `<model>`' and a matching assigned row, zero <...> placeholders), then run sync.py and re-verify with audit.py --strict.")
    elif repo is None or any_core_unverified:
        state = "unverified"
        actions.append("Upstream core parity was not checked because no gongyu checkout was provided; re-run with --repo <path-to-gongyu> --strict to certify convergence.")
    else:
        state = "converged"
        actions.append("Host is converged; no writes required.")

    return {
        "state": state,
        "converged": state == "converged",
        "counts": {
            "upstream_core_ok": sum(1 for r in upstream_core if r["status"] == "ok"),
            "upstream_core_total": len(upstream_core),
            "generated_ok": sum(1 for r in generated if r["status"] == "ok"),
            "generated_total": len(generated),
            "links_ok": sum(1 for r in links if r["status"] == "ok"),
            "links_total": len(links),
            "deprecated_or_shadows": len(deprecated_and_shadows),
        },
        "recommended_actions": actions,
    }


def run_audit(
    home: Path,
    home_overridden: bool,
    repo: Path | None,
    harnesses_arg: str | None,
    all_harnesses: bool,
    skip_herdr: bool,
    codex_home_arg: Path | None,
    copilot_home_arg: Path | None,
    herdr_core_home_arg: Path | None,
    herdr_app_home_arg: Path | None,
    probe_versions: bool,
) -> dict[str, Any]:
    if all_harnesses:
        selected_harnesses = list(ALL_HARNESSES)
        harness_selection_mode = "all"
    elif harnesses_arg is not None:
        tokens = [t.strip().lower() for t in harnesses_arg.split(",") if t.strip()]
        if not tokens:
            raise ValueError("--harnesses must name at least one harness")
        unknown = [t for t in tokens if t not in ALL_HARNESSES]
        if unknown:
            raise ValueError(f"unknown harness(es): {', '.join(unknown)}")
        selected_harnesses = list(dict.fromkeys(tokens))
        harness_selection_mode = "explicit"
    else:
        selected_harnesses = [h for h in ALL_HARNESSES if shutil.which(h) is not None]
        harness_selection_mode = "auto-detected"

    py_name = "python3" if os.name != "nt" else "python"
    cli_names: list[str] = [*selected_harnesses, py_name]
    if not skip_herdr:
        cli_names.extend(["hc", "herdr-app"])
    clis = {cmd: probe_cli(cmd, probe_versions) for cmd in dict.fromkeys(cli_names)}
    herdr_gui_detected = (not skip_herdr) and clis["hc"]["installed"] and clis["herdr-app"]["installed"]
    herdr_explicit_home = (not skip_herdr) and (herdr_core_home_arg is not None or herdr_app_home_arg is not None)
    if skip_herdr:
        herdr_enabled = False
        herdr_mode = "skipped"
        herdr_route = "direct-cli"
    elif herdr_gui_detected:
        herdr_enabled = True
        herdr_mode = "gui"
        herdr_route = "herdr-gui"
    elif herdr_explicit_home:
        herdr_enabled = True
        herdr_mode = "config-only"
        herdr_route = "direct-cli"
    else:
        herdr_enabled = False
        herdr_mode = "direct-cli-auto"
        herdr_route = "direct-cli"
    if herdr_gui_detected and os.name == "nt":
        clis["sh.exe"] = probe_cli("sh.exe", probe_versions)

    codex_home, copilot_home, home_errors = resolve_effective_homes(
        home, home_overridden, selected_harnesses, codex_home_arg, copilot_home_arg,
    )

    upstream_core = audit_upstream_core(home, repo)
    local_overlays = audit_local_overlays(home, home_overridden, selected_harnesses, codex_home, copilot_home)

    sync_selected = [h for h in selected_harnesses if h not in home_errors]
    plans = (
        sync_mod.evaluate_targets(
            selected=sync_selected,
            home=home,
            home_overridden=home_overridden,
            codex_home=codex_home if codex_home is not None else codex_home_arg,
            copilot_home=copilot_home if copilot_home is not None else copilot_home_arg,
            check_only=True,
        )
        if sync_selected
        else []
    )
    generated = [
        {"target": key, "path": str(target), "ownership": "generated", "status": status}
        for key, target, _, status in plans
    ]
    for err_harness, err_status in home_errors.items():
        generated.append({"target": err_harness, "path": "", "ownership": "generated", "status": err_status})

    links = audit_links(home, selected_harnesses, herdr_gui_detected)
    deprecated = audit_deprecated_and_shadows(home, selected_harnesses, copilot_home)
    handoff_advisories = audit_handoff_advisories(home)
    herdr = (
        audit_herdr_safety(home, home_overridden, herdr_core_home_arg, herdr_app_home_arg)
        if herdr_enabled
        else None
    )

    summary = summarize_audit(
        repo=repo,
        selected_harnesses=selected_harnesses,
        upstream_core=upstream_core,
        local_overlays=local_overlays,
        generated=generated,
        links=links,
        deprecated_and_shadows=deprecated,
        herdr=herdr,
    )

    return {
        "schema_version": 1,
        "host": {
            "os": platform.system(),
            "arch": platform.machine(),
            "python_version": platform.python_version(),
            "python_ok": sys.version_info >= (3, 11),
            "windows_developer_mode": read_windows_developer_mode(),
            "home": str(home),
            "effective_codex_home": str(codex_home) if codex_home is not None else None,
            "effective_copilot_home": str(copilot_home) if copilot_home is not None else None,
            "repo": str(repo) if repo is not None else None,
        },
        "selection": {
            "harnesses": selected_harnesses,
            "mode": harness_selection_mode,
            "herdr_enabled": herdr_enabled,
            "herdr_mode": herdr_mode,
            "herdr_route": herdr_route,
        },
        "clis": clis,
        "upstream_core": upstream_core,
        "local_overlays": local_overlays,
        "generated": generated,
        "links": links,
        "deprecated_and_shadows": deprecated,
        "handoff_advisories": handoff_advisories,
        "herdr": herdr,
        "summary": summary,
    }


def format_human_report(report: dict[str, Any]) -> str:
    summary = report["summary"]
    counts = summary["counts"]
    lines = [
        f"Gongyu Audit State: {summary['state']} (converged={summary['converged']})",
        f"Host: {report['host']['os']} ({report['host']['arch']}), Python {report['host']['python_version']}",
        f"Harnesses ({report['selection']['mode']}): {', '.join(report['selection']['harnesses']) or 'none'} | Herdr: {report['selection']['herdr_route']} ({report['selection']['herdr_mode']})",
        f"Upstream core: {counts['upstream_core_ok']}/{counts['upstream_core_total']} ok | Generated: {counts['generated_ok']}/{counts['generated_total']} ok | Links: {counts['links_ok']}/{counts['links_total']} ok | Deprecated/shadows: {counts['deprecated_or_shadows']}",
    ]
    for section_label, rows, status_key, path_key in (
        ("Upstream core", report["upstream_core"], "status", "rel"),
        ("Generated", report["generated"], "status", "target"),
        ("Links", report["links"], "status", "path"),
    ):
        non_ok = [r for r in rows if r[status_key] != "ok"]
        if non_ok:
            lines.append(f"  {section_label} issues:")
            for r in non_ok:
                detail = f" ({r['detail']})" if r.get("detail") else ""
                lines.append(f"    - [{r[status_key]}] {r[path_key]}{detail}")
    for key, row in report["local_overlays"].items():
        if row["status"] not in ("present", "missing-optional"):
            extra = f" placeholders={row['placeholders']}" if row.get("placeholders") else ""
            detail = f" ({row['detail']})" if row.get("detail") else ""
            lines.append(f"  Local overlay [{row['status']}]: {key} ({row['path']}){detail}{extra}")
    for item in report["deprecated_and_shadows"]:
        lines.append(f"  Deprecated/shadow [{item['kind']}]: {item['path']} — {item['reason']}")
    for item in report.get("handoff_advisories", []):
        lines.append(f"  Advisory [{item['kind']}]: {item['path']} — {item['reason']}")
    if report["herdr"] and report["herdr"]["issues"]:
        for item in report["herdr"]["issues"]:
            lines.append(f"  Herdr safety [{item['kind']}]: {item['ref']}")
    lines.append("Recommended actions:")
    for act in summary["recommended_actions"]:
        lines.append(f"  - {act}")
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, help="Path to gongyu repository checkout (auto-detected if run from checkout).")
    parser.add_argument("--home", type=Path, help="Override home directory (useful for fixture testing).")
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--harnesses", help="Comma-separated subset of harnesses (claude,agy,codex,copilot).")
    scope.add_argument("--all-harnesses", action="store_true", help="Audit all four harnesses even if a CLI is not on PATH.")
    parser.add_argument("--skip-herdr", action="store_true", help="Exclude Herdr manuals, skill links, and template/launcher safety checks.")
    parser.add_argument("--codex-home", type=Path, help="Override Codex home.")
    parser.add_argument("--copilot-home", type=Path, help="Override Copilot home (absolute path without '~').")
    parser.add_argument("--herdr-core-home", type=Path, help="Override herdr-core config directory (default: ~/.config/herdr-core or %%APPDATA%%/herdr-core).")
    parser.add_argument("--herdr-app-home", type=Path, help="Override herdr-app config directory (default: HERDR_APP_HOME unless --home is given, otherwise ~/.config/herdr-app).")
    parser.add_argument("--probe-versions", action="store_true", help="Opt in to spawning `<cli> --version` subprocesses for selected CLIs.")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Print structured JSON output.")
    parser.add_argument("--strict", action="store_true", help="Exit nonzero unless summary.state == 'converged'.")
    args = parser.parse_args(argv)

    home = Path(os.path.abspath((args.home or Path.home()).expanduser()))
    repo = args.repo.expanduser().resolve() if args.repo else detect_default_repo()
    if args.repo is not None and not (repo / "core/sources/tech-lead.md").is_file():
        parser.error(f"--repo does not look like a gongyu checkout: {repo}")

    try:
        report = run_audit(
            home=home,
            home_overridden=args.home is not None,
            repo=repo,
            harnesses_arg=args.harnesses,
            all_harnesses=args.all_harnesses,
            skip_herdr=args.skip_herdr,
            codex_home_arg=args.codex_home,
            copilot_home_arg=args.copilot_home,
            herdr_core_home_arg=args.herdr_core_home,
            herdr_app_home_arg=args.herdr_app_home,
            probe_versions=args.probe_versions,
        )
    except ValueError as exc:
        parser.error(str(exc))

    if args.as_json:
        print(json.dumps(report, indent=2))
    else:
        print(format_human_report(report))

    if args.strict and not report["summary"]["converged"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
