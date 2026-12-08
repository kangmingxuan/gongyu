#!/usr/bin/env python3
"""Compose and sync ~/.agents/sources/tech-lead.md + optional ~/.agents/local/tech-lead.md.

Generates read-only per-harness Tech Lead configs (0400 owner-read-only on POSIX;
ReadOnly write-protected attribute on Windows) for:
  - Claude Code: ~/.claude/agents/tech-lead.md
  - Antigravity: ~/.gemini/config/agents/tech-lead.md
  - Codex CLI:   <effective Codex home>/tech-lead.config.toml
  - Copilot CLI: <effective Copilot home>/agents/tech-lead.agent.md

Never creates or modifies user-owned global instructions (~/.agents/AGENTS.md,
~/.claude/CLAUDE.md, ~/.gemini/AGENTS.md, ~/.codex/AGENTS.md, or
~/.copilot/copilot-instructions.md).

Tech Lead source frontmatter uses two nonempty single-line string fields (name
and description), not general YAML. Use an ASCII space after the key's colon.
Surrounding ASCII spaces are separators; preserve the scalar spelling in YAML
outputs. Supported scalars:
  - Double-quoted: a valid JSON string, without Unicode surrogate escapes.
  - Single-quoted: YAML single quotes, with doubled apostrophes for escaping.
  - Plain: starts with an ASCII letter; excludes null, true, false, yes, no,
    on, off, y, n (case-insensitive), colon before whitespace or end of line,
    and whitespace followed by #.
Reject C0/DEL/C1 controls, Unicode line/paragraph separators, surrogates, BOM,
and U+FFFE/U+FFFF in frontmatter lines and decoded scalar content.
CRLF is normalized to LF; leading blank lines after frontmatter are stripped.
Preflight all selected targets before writes. Replacement is atomic per file,
not a transaction across targets. Do not change paths concurrently with sync.
Standard library only; Python 3.11+ on macOS, Linux, and Windows.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import stat
import sys
import tempfile
import tomllib
from pathlib import Path

AGY_TOOLS = (
    "read_file",
    "edit_file",
    "write_file",
    "run_command",
    "manage_task",
    "schedule",
    "search_web",
    "update_steps",
    "ask_question",
)

TECH_LEAD_TARGETS = ("claude", "agy", "codex", "copilot")
ALL_TARGETS = TECH_LEAD_TARGETS
UPSTREAM_CORE_RELS = (
    "sources/tech-lead.md",
    "scripts/sync.py",
    "scripts/audit.py",
    "skills/dispatch-brief/SKILL.md",
)
TECH_LEAD_GENERATED_MARKER = "GENERATED from ~/.agents/sources/tech-lead.md by sync.py"
RETIRED_GLOBAL_GENERATED_MARKER = "GENERATED from ~/.agents/sources/global.md by sync.py"
RETIRED_TECH_LEAD_GENERATED_MARKER = "GENERATED from ~/.agents/sources/tech-lead.md by sync-tech-lead.py"
UNSUPPORTED_FRONTMATTER_CHAR = re.compile(
    r"[\x00-\x1f\x7f-\x9f\u2028\u2029\ud800-\udfff\ufeff\ufffe\uffff]"
)
RAW_SURROGATE_ESCAPE_RE = re.compile(r"(?<!\\)(?:\\\\)*\\u[dD][89a-fA-F][0-9a-fA-F]{2}")


def read_utf8_no_bom(path: Path) -> str:
    raw = path.read_bytes().decode("utf-8").replace("\r\n", "\n")
    if raw.startswith("\ufeff"):
        raise ValueError("line 1: UTF-8 BOM is not supported; save as UTF-8 without BOM")
    return raw


def read_optional_overlay(path: Path) -> tuple[str | None, set[Path]]:
    """Read an optional local overlay file. Missing file returns (None, set())."""
    try:
        os.lstat(path)
    except FileNotFoundError:
        return None, set()
    resolved = path.resolve(strict=True)
    if not resolved.is_file():
        raise ValueError("local overlay must be a regular file")
    entry = path.parent.resolve() / path.name
    raw_bytes = path.read_bytes()
    if is_any_generated_or_retired_output(raw_bytes):
        raise ValueError("owner overlay must not reference a generated output")
    text = raw_bytes.decode("utf-8").replace("\r\n", "\n")
    if text.startswith("\ufeff"):
        raise ValueError("line 1: UTF-8 BOM is not supported; save as UTF-8 without BOM")
    if not text.strip():
        return None, {entry, resolved}
    trimmed = text.strip("\n")
    return trimmed, {entry, resolved}


def compose_markdown(upstream_body: str, local_overlay: str | None) -> str:
    base = upstream_body.rstrip("\n")
    if local_overlay is not None and local_overlay.strip():
        return f"{base}\n\n{local_overlay.strip(chr(10))}\n"
    return f"{base}\n"


def parse_tech_lead_source(path: Path) -> tuple[str, str, str]:
    raw = read_utf8_no_bom(path)
    lines = raw.split("\n")
    if lines[0] != "---":
        raise ValueError("line 1: expected YAML frontmatter starting with '---'")
    try:
        end = lines.index("---", 1)
    except ValueError:
        raise ValueError("line 1: unterminated YAML frontmatter") from None

    fields: dict[str, str] = {}
    for number, line in enumerate(lines[1:end], start=2):
        location = f"line {number}"
        if UNSUPPORTED_FRONTMATTER_CHAR.search(line):
            raise ValueError(f"{location}: unsupported character in frontmatter")
        if not line or line.startswith("#"):
            continue
        if line[0].isspace():
            raise ValueError(f"{location}: indented or continuation frontmatter line")
        if ":" not in line:
            raise ValueError(f"{location}: unsupported frontmatter line")
        key, value = line.split(":", 1)
        if key not in ("name", "description"):
            raise ValueError(f"{location}: unknown frontmatter key")
        if key in fields:
            raise ValueError(f"{location}: duplicate frontmatter key {key!r}")
        if value and not value.startswith(" "):
            raise ValueError(f"{location}: expected a space after {key!r} colon")
        scalar = value.strip(" ")
        if not scalar:
            raise ValueError(f"{location}: empty value for {key!r}")
        if scalar.startswith('"'):
            if not scalar.endswith('"') or len(scalar) < 2:
                raise ValueError(f"{location}: invalid double-quoted scalar for {key!r}")
            if RAW_SURROGATE_ESCAPE_RE.search(scalar[1:-1]):
                raise ValueError(f"{location}: Unicode surrogate escape not allowed for {key!r}")
            try:
                decoded = json.loads(scalar)
            except ValueError:
                raise ValueError(f"{location}: invalid double-quoted scalar for {key!r}") from None
            if (
                not isinstance(decoded, str)
                or not decoded.strip()
                or UNSUPPORTED_FRONTMATTER_CHAR.search(decoded)
            ):
                raise ValueError(f"{location}: unsupported double-quoted value for {key!r}")
        elif scalar.startswith("'"):
            if not scalar.endswith("'") or len(scalar) < 2:
                raise ValueError(f"{location}: invalid single-quoted scalar for {key!r}")
            inner = scalar[1:-1]
            if re.search(r"(?<!')'(?!')", inner.replace("''", "")):
                raise ValueError(f"{location}: unescaped apostrophe in {key!r}")
            if not inner.replace("''", "'").strip():
                raise ValueError(f"{location}: blank value for {key!r}")
        else:
            if not (scalar[0].isascii() and scalar[0].isalpha()):
                raise ValueError(f"{location}: quote non-plain scalar for {key!r}")
            if scalar.lower() in {"null", "true", "false", "yes", "no", "on", "off", "y", "n"}:
                raise ValueError(f"{location}: quote YAML keyword scalar for {key!r}")
            if re.search(r":(?:\s|$)|\s#", scalar):
                raise ValueError(f"{location}: quote scalar containing ':' or '#' for {key!r}")
        fields[key] = scalar

    for key in ("name", "description"):
        if key not in fields:
            raise ValueError(f"missing required frontmatter key: {key}")

    body = "\n".join(lines[end + 1 :]).lstrip("\n")
    if not body.strip():
        raise ValueError("body after frontmatter must not be empty")
    if not body.endswith("\n"):
        body += "\n"
    return fields["name"], fields["description"], body


def render_claude(name: str, description: str, body: str) -> str:
    return (
        f"---\n"
        f"name: {name}\n"
        f"description: {description}\n"
        f"---\n"
        f"<!-- {TECH_LEAD_GENERATED_MARKER} — do not edit directly -->\n"
        f"{body}"
    )


def render_agy(name: str, description: str, body: str) -> str:
    tools_block = "\n".join(f"  - {tool}" for tool in AGY_TOOLS)
    return (
        f"---\n"
        f"name: {name}\n"
        f"description: {description}\n"
        f"mainAgent: true\n"
        f"subagent: false\n"
        f"tools:\n"
        f"{tools_block}\n"
        f"---\n"
        f"<!-- {TECH_LEAD_GENERATED_MARKER} — do not edit directly -->\n"
        f"{body}"
    )


def render_copilot(name: str, description: str, body: str) -> str:
    return (
        f"---\n"
        f"name: {name}\n"
        f"description: {description}\n"
        f"disable-model-invocation: true\n"
        f"---\n"
        f"<!-- {TECH_LEAD_GENERATED_MARKER} — do not edit directly -->\n"
        f"{body}"
    )


def format_toml_multiline(text: str) -> str:
    escaped = text.replace("\\", "\\\\")
    escaped = re.sub(
        r"[\x00-\x08\x0b-\x1f\x7f]",
        lambda match: f"\\u{ord(match.group(0)):04x}",
        escaped,
    )
    escaped = escaped.replace('"""', '""\\"')
    if escaped.endswith('"'):
        escaped = escaped[:-1] + '\\"'
    return f'"""\n{escaped}"""'


def render_codex(body: str) -> str:
    rendered = (
        f"# {TECH_LEAD_GENERATED_MARKER} — do not edit directly\n"
        f"developer_instructions = {format_toml_multiline(body)}\n"
    )
    parsed = tomllib.loads(rendered)
    if parsed.get("developer_instructions") != body:
        raise RuntimeError("Codex TOML round-trip verification failed")
    return rendered


def is_generated_file(key: str, actual: bytes) -> bool:
    try:
        text = actual.decode("utf-8").replace("\r\n", "\n")
        lines = text.split("\n")
        if not lines:
            return False
        if key in ("claude", "agy", "copilot"):
            if lines[0] != "---":
                return False
            end = lines.index("---", 1)
            return (
                end + 1 < len(lines)
                and lines[end + 1] == f"<!-- {TECH_LEAD_GENERATED_MARKER} — do not edit directly -->"
            )
        if key == "codex":
            if lines[0] != f"# {TECH_LEAD_GENERATED_MARKER} — do not edit directly":
                return False
            parsed = tomllib.loads(text)
            return set(parsed) == {"developer_instructions"} and isinstance(
                parsed["developer_instructions"], str,
            )
    except ValueError:
        return False
    return False


def is_retired_global_generated(actual: bytes) -> bool:
    """Detect retired v0.3.x sync.py-generated ~/.agents/AGENTS.md header."""
    try:
        text = actual.decode("utf-8").replace("\r\n", "\n")
    except UnicodeDecodeError:
        return False
    lines = text.split("\n")
    return bool(lines) and lines[0] == f"<!-- {RETIRED_GLOBAL_GENERATED_MARKER} — do not edit directly -->"


def is_any_generated_or_retired_output(actual: bytes) -> bool:
    """Recognize current sync.py or retired v0.2/v0.3 generated outputs (overlay input guard only)."""
    if any(is_generated_file(k, actual) for k in ALL_TARGETS):
        return True
    if is_retired_global_generated(actual):
        return True
    try:
        text = actual.decode("utf-8").replace("\r\n", "\n")
    except UnicodeDecodeError:
        return False
    lines = text.split("\n")
    if not lines:
        return False
    retired_html = f"<!-- {RETIRED_TECH_LEAD_GENERATED_MARKER} — do not edit directly -->"
    retired_toml = f"# {RETIRED_TECH_LEAD_GENERATED_MARKER} — do not edit directly"
    if lines[0] in (retired_html, retired_toml):
        return True
    if lines[0] == "---":
        try:
            end = lines.index("---", 1)
        except ValueError:
            return False
        if end + 1 < len(lines) and lines[end + 1] == retired_html:
            return True
    return False


def set_readonly(path: Path) -> None:
    os.chmod(path, stat.S_IREAD if os.name == "nt" else 0o400)


def is_readonly(mode: int) -> bool:
    if os.name == "nt":
        return not bool(mode & stat.S_IWRITE)
    return stat.S_IMODE(mode) == 0o400


def is_reparse_point(info: os.stat_result) -> bool:
    return bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def is_darwin_system_root_symlink(path: Path) -> bool:
    if sys.platform != "darwin" or path not in (Path("/var"), Path("/tmp"), Path("/etc")):
        return False
    try:
        return os.readlink(path) == f"private/{path.name}"
    except OSError:
        return False


def check_ancestors(root: Path, target: Path) -> None:
    """Inspect root and each ancestor below it without following symlinks."""
    current = root
    for part in (None, *target.parent.relative_to(root).parts):
        if part is not None:
            current = current / part
        try:
            info = os.lstat(current)
        except FileNotFoundError:
            return
        if stat.S_ISLNK(info.st_mode):
            if is_darwin_system_root_symlink(current):
                continue
            raise ValueError(f"unsafe ancestor (symlink, reparse point or non-directory): {current}")
        if is_reparse_point(info) or not stat.S_ISDIR(info.st_mode):
            raise ValueError(f"unsafe ancestor (symlink, reparse point or non-directory): {current}")


def check_full_ancestors(target: Path) -> None:
    """Inspect every ancestor from filesystem anchor down to target.parent without following symlinks."""
    anchor = Path(target.anchor)
    check_ancestors(anchor, target)


def is_volume_case_insensitive(path: Path) -> bool:
    """Detect whether the volume holding path (or its nearest existing parent) is case-insensitive."""
    if os.name == "nt":
        return True
    cur = Path(os.path.abspath(str(path)))
    while True:
        if cur.exists() and cur.name and any(ch.isalpha() for ch in cur.name):
            alt = cur.parent / cur.name.swapcase()
            try:
                return alt.exists() and os.path.samefile(cur, alt)
            except OSError:
                return False
        if cur.parent == cur:
            return False
        cur = cur.parent


def path_norm_key(path: Path, fold_case: bool | None = None) -> str:
    raw = os.path.abspath(str(path))
    if fold_case is None:
        fold_case = is_volume_case_insensitive(path)
    return raw.lower() if fold_case else os.path.normcase(raw)


def is_same_or_under(candidate: Path, reserved: Path) -> bool:
    """Return True iff candidate is identical to or strictly inside reserved (case-aware per volume)."""
    cand_abs = Path(os.path.abspath(str(candidate)))
    res_abs = Path(os.path.abspath(str(reserved)))
    if res_abs.exists():
        cur = cand_abs
        while True:
            if cur.exists():
                try:
                    if os.path.samefile(cur, res_abs):
                        return True
                except OSError:
                    pass
            if cur.parent == cur:
                break
            cur = cur.parent
    fold = is_volume_case_insensitive(res_abs)
    kc = path_norm_key(cand_abs, fold_case=fold)
    kr = path_norm_key(res_abs, fold_case=fold)
    sep = os.sep
    return kc == kr or kc.startswith(kr.rstrip(sep) + sep)


def same_path_identity(a: Path, b: Path) -> bool:
    """Return True if two paths refer to the same file or normalize identically on their volume."""
    if a.exists() and b.exists():
        try:
            return os.path.samefile(a, b)
        except OSError:
            pass
    fold = is_volume_case_insensitive(a) or is_volume_case_insensitive(b)
    return path_norm_key(a, fold_case=fold) == path_norm_key(b, fold_case=fold)


def classify_target(
    key: str, target: Path, home: Path, all_source_paths: list[Path],
    expected: bytes | None, check_only: bool, source_error: str | None = None,
) -> str:
    try:
        check_full_ancestors(target)
        target_entry = target.parent.resolve() / target.name
        if key == "agy":
            alt_agy = target.parent / "tech-lead" / "agent.md"
            try:
                os.lstat(alt_agy)
            except (FileNotFoundError, NotADirectoryError):
                pass
            else:
                return f"conflict: alternate Antigravity agent definition exists ({alt_agy})"
            for shadow_path in (
                home / ".agents/agents/tech-lead.md",
                home / ".agents/agents/tech-lead/agent.md",
            ):
                try:
                    os.lstat(shadow_path)
                except (FileNotFoundError, NotADirectoryError):
                    continue
                return (
                    f"conflict: {shadow_path} shadows agy when run from {home}; "
                    "move or remove it"
                )
        if key == "copilot":
            alt_target = target.parent / "tech-lead.md"
            try:
                os.lstat(alt_target)
            except FileNotFoundError:
                pass
            else:
                return f"conflict: alternate Copilot agent definition exists ({alt_target})"

        try:
            info = os.lstat(target)
        except FileNotFoundError:
            if any(same_path_identity(target_entry, src_p) for src_p in all_source_paths):
                return "conflict: source or overlay overlaps destination"
            if source_error is not None:
                return source_error
            return "missing" if check_only else "create"
        if stat.S_ISLNK(info.st_mode):
            return "conflict: destination is a symlink"
        if is_reparse_point(info):
            return "conflict: non-symlink reparse point"
        if not stat.S_ISREG(info.st_mode):
            return "conflict: destination is not a regular file"
        if any(same_path_identity(target_entry, src_p) for src_p in all_source_paths):
            return "conflict: source or overlay overlaps destination"
        actual = target.read_bytes()
        if not is_generated_file(key, actual):
            return "conflict: independent file (missing or invalid generated header)"
        if source_error is not None:
            return source_error
        assert expected is not None
        if actual != expected:
            return "out-of-date" if check_only else "update"
        if not is_readonly(info.st_mode):
            return "writable" if check_only else "update"
        return "ok" if check_only else "unchanged"
    except (OSError, RuntimeError, ValueError) as exc:
        return f"conflict: {exc}"


def replace_target(target: Path, expected: bytes) -> None:
    """Prepare and lock the candidate BEFORE modifying target on both POSIX and Windows."""
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=".sync-")
    tmp_path = Path(tmp_name)
    unlocked = False
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(expected)
        # Lock candidate read-only BEFORE touching target so any attribute failure leaves target untouched.
        set_readonly(tmp_path)

        if os.name == "nt":
            try:
                info = os.lstat(target)
            except FileNotFoundError:
                info = None
            if info is not None and stat.S_ISREG(info.st_mode) and is_readonly(info.st_mode):
                os.chmod(target, stat.S_IREAD | stat.S_IWRITE)
                unlocked = True

        try:
            os.replace(tmp_path, target)
        except OSError:
            if unlocked:
                set_readonly(target)
            raise
    finally:
        if tmp_path.exists():
            if os.name == "nt":
                try:
                    os.chmod(tmp_path, stat.S_IREAD | stat.S_IWRITE)
                except OSError:
                    pass
            tmp_path.unlink(missing_ok=True)


def reserved_global_instruction_paths(
    home: Path,
    codex_home: Path | None = None,
    copilot_home: Path | None = None,
) -> list[Path]:
    """Return user-owned global instruction pathnames that Gongyu must never turn into directories or overwrite."""
    paths: list[Path] = [
        home / ".agents/AGENTS.md",
        home / ".claude/CLAUDE.md",
        home / ".gemini/AGENTS.md",
        home / ".codex/AGENTS.md",
        home / ".copilot/copilot-instructions.md",
    ]
    if codex_home is not None:
        paths.append(codex_home / "AGENTS.md")
    if copilot_home is not None:
        paths.append(copilot_home / "copilot-instructions.md")
    return paths


def validate_home_not_reserved_global(
    custom_home: Path,
    label: str,
    reserved: list[Path],
) -> None:
    for rpath in reserved:
        if is_same_or_under(custom_home, rpath):
            raise ValueError(
                f"effective {label} home must not overlap reserved global instruction path {rpath}"
            )


def known_reserved_global_paths(
    home: Path,
    home_overridden: bool = False,
    codex_home_arg: Path | None = None,
    copilot_home_arg: Path | None = None,
) -> list[Path]:
    """Return default and known valid custom global instruction pathnames without failing on invalid excluded overrides."""
    paths = reserved_global_instruction_paths(home)
    for harness, arg, env_var, rel_name in (
        ("codex", codex_home_arg, "CODEX_HOME", "AGENTS.md"),
        ("copilot", copilot_home_arg, "COPILOT_HOME", "copilot-instructions.md"),
    ):
        cand = arg
        if cand is None:
            env_val = os.environ.get(env_var) if not home_overridden else None
            if not env_val:
                continue
            cand = Path(env_val)
        try:
            if harness == "codex":
                cand = cand.expanduser()
            if cand.is_absolute():
                paths.append(Path(os.path.abspath(cand)) / rel_name)
        except (OSError, RuntimeError, ValueError):
            continue
    return paths


def resolve_destinations(
    selected: list[str],
    home: Path,
    home_overridden: bool,
    codex_home_arg: Path | None,
    copilot_home_arg: Path | None,
) -> dict[str, Path]:
    agents_root = home / ".agents"
    known_reserved = known_reserved_global_paths(
        home, home_overridden, codex_home_arg, copilot_home_arg,
    )
    eff_codex_home: Path | None = None
    eff_copilot_home: Path | None = None
    destinations: dict[str, Path] = {
        "claude": home / ".claude/agents/tech-lead.md",
        "agy": home / ".gemini/config/agents/tech-lead.md",
    }
    if "codex" in selected:
        codex_home = codex_home_arg
        if codex_home is None:
            env_home = os.environ.get("CODEX_HOME") if not home_overridden else None
            codex_home = Path(env_home) if env_home else home / ".codex"
        codex_home = codex_home.expanduser()
        if not codex_home.is_absolute():
            raise ValueError("effective Codex home must be an absolute path")
        codex_home = Path(os.path.abspath(codex_home))
        if is_same_or_under(codex_home, agents_root):
            raise ValueError(f"effective Codex home must not be inside {agents_root}")
        validate_home_not_reserved_global(codex_home, "Codex", known_reserved)
        eff_codex_home = codex_home
        destinations["codex"] = codex_home / "tech-lead.config.toml"
    if "copilot" in selected:
        copilot_home = copilot_home_arg
        if copilot_home is None:
            env_home = os.environ.get("COPILOT_HOME") if not home_overridden else None
            copilot_home = Path(env_home) if env_home else home / ".copilot"
        if not copilot_home.is_absolute():
            raise ValueError(
                "effective Copilot home must be an absolute path without '~' "
                "(Copilot CLI does not expand '~' in COPILOT_HOME; use an absolute path or omit copilot via --only)"
            )
        copilot_home = Path(os.path.abspath(copilot_home))
        if is_same_or_under(copilot_home, agents_root):
            raise ValueError(f"effective Copilot home must not be inside {agents_root}")
        validate_home_not_reserved_global(copilot_home, "Copilot", known_reserved)
        eff_copilot_home = copilot_home
        destinations["copilot"] = copilot_home / "agents/tech-lead.agent.md"
    all_reserved = known_reserved_global_paths(
        home, home_overridden,
        eff_codex_home if eff_codex_home is not None else codex_home_arg,
        eff_copilot_home if eff_copilot_home is not None else copilot_home_arg,
    )
    for key in selected:
        dest = destinations[key]
        for rpath in all_reserved:
            if is_same_or_under(dest, rpath) or is_same_or_under(rpath, dest):
                raise ValueError(
                    f"planned {key} output ({dest}) overlaps reserved global instruction path {rpath}"
                )
    return destinations


def all_managed_output_paths(
    home: Path,
    home_overridden: bool,
    codex_home_arg: Path | None,
    copilot_home_arg: Path | None,
) -> list[Path]:
    """Return all known generated outputs and upstream core paths regardless of --only selection."""
    agents_root = home / ".agents"
    paths: list[Path] = [
        home / ".claude/agents/tech-lead.md",
        home / ".gemini/config/agents/tech-lead.md",
        home / ".codex/tech-lead.config.toml",
        home / ".copilot/agents/tech-lead.agent.md",
        *(agents_root / rel for rel in UPSTREAM_CORE_RELS),
    ]
    for harness, arg, env_var, rel_out in (
        ("codex", codex_home_arg, "CODEX_HOME", "tech-lead.config.toml"),
        ("copilot", copilot_home_arg, "COPILOT_HOME", "agents/tech-lead.agent.md"),
    ):
        cand = arg
        if cand is None:
            env_val = os.environ.get(env_var) if not home_overridden else None
            if not env_val:
                continue
            cand = Path(env_val)
        try:
            if harness == "codex":
                cand = cand.expanduser()
            if cand.is_absolute():
                paths.append(Path(os.path.abspath(cand)) / rel_out)
        except (OSError, RuntimeError, ValueError):
            # Never let an unresolvable unselected custom home halt an unrelated target (R3-M2).
            continue
    return paths


def sanitize_source_error(exc: Exception) -> str:
    if isinstance(exc, FileNotFoundError):
        return "source or overlay file not found"
    if isinstance(exc, PermissionError):
        return "permission denied reading source or overlay"
    if isinstance(exc, UnicodeDecodeError):
        return "invalid UTF-8 encoding"
    if isinstance(exc, OSError):
        return f"I/O error ({type(exc).__name__})"
    return str(exc)


def evaluate_targets(
    selected: list[str],
    home: Path,
    home_overridden: bool = False,
    tech_lead_source: Path | None = None,
    tech_lead_local: Path | None = None,
    codex_home: Path | None = None,
    copilot_home: Path | None = None,
    check_only: bool = False,
) -> list[tuple[str, Path, bytes, str]]:
    destinations = resolve_destinations(
        selected, home, home_overridden, codex_home, copilot_home,
    )
    managed_paths = all_managed_output_paths(home, home_overridden, codex_home, copilot_home)
    plans: list[tuple[str, Path, bytes, str]] = []
    all_source_paths: list[Path] = []

    tl_loc = tech_lead_local.expanduser() if tech_lead_local else home / ".agents/local/tech-lead.md"

    def check_overlay_not_managed(entries: set[Path]) -> None:
        for ep in entries:
            if any(same_path_identity(ep, mp) for mp in managed_paths):
                raise ValueError("owner overlay resolves to a managed core or generated output")

    tl_parsed: tuple[str, str, str] | None = None
    tl_err: str | None = None
    if selected:
        tl_src = (
            tech_lead_source.expanduser()
            if tech_lead_source
            else home / ".agents/sources/tech-lead.md"
        )
        try:
            check_full_ancestors(tl_loc)
            resolved_src = tl_src.resolve(strict=True)
            if not resolved_src.is_file():
                raise ValueError("Tech Lead source must be a regular file")
            all_source_paths.extend([tl_src.parent.resolve() / tl_src.name, resolved_src])
            name, description, upstream_body = parse_tech_lead_source(tl_src)
            local_tl, local_entries = read_optional_overlay(tl_loc)
            check_overlay_not_managed(local_entries)
            all_source_paths.extend(local_entries)
            composed_body = compose_markdown(upstream_body, local_tl)
            tl_parsed = (name, description, composed_body)
        except (OSError, RuntimeError, ValueError) as exc:
            tl_err = f"conflict: source error: {sanitize_source_error(exc)}"

    try:
        os.lstat(tl_loc)
        all_source_paths.append(tl_loc.parent.resolve() / tl_loc.name)
        all_source_paths.append(tl_loc.resolve(strict=True))
    except OSError:
        pass

    selected_dests = {k: destinations[k] for k in selected}
    planned_conflicts: dict[str, str] = {}
    selected_keys = list(selected_dests.keys())
    for i, k1 in enumerate(selected_keys):
        p1 = selected_dests[k1]
        for k2 in selected_keys[i + 1:]:
            p2 = selected_dests[k2]
            if same_path_identity(p1, p2) or is_same_or_under(p1, p2) or is_same_or_under(p2, p1):
                msg = f"conflict: planned {k1} and {k2} outputs overlap ({p1} vs {p2})"
                planned_conflicts.setdefault(k1, msg)
                planned_conflicts.setdefault(k2, msg)
    if "copilot" in selected_dests:
        cop_alt = selected_dests["copilot"].parent / "tech-lead.md"
        for k, p in selected_dests.items():
            if k == "copilot":
                continue
            if same_path_identity(p, cop_alt) or is_same_or_under(p, cop_alt) or is_same_or_under(cop_alt, p):
                msg = f"conflict: planned {k} output overlaps alternate Copilot agent definition ({cop_alt})"
                planned_conflicts.setdefault("copilot", msg)
                planned_conflicts.setdefault(k, msg)
    if "agy" in selected_dests:
        agy_reserved = (
            home / ".agents/agents/tech-lead.md",
            home / ".agents/agents/tech-lead/agent.md",
            home / ".gemini/config/agents/tech-lead/agent.md",
        )
        for k, p in selected_dests.items():
            if k == "agy":
                continue
            for rpath in agy_reserved:
                if same_path_identity(p, rpath) or is_same_or_under(p, rpath) or is_same_or_under(rpath, p):
                    msg = f"conflict: planned {k} output overlaps reserved Antigravity agent path ({rpath})"
                    planned_conflicts.setdefault("agy", msg)
                    planned_conflicts.setdefault(k, msg)

    for key in selected:
        target = destinations[key]
        if key in planned_conflicts:
            plans.append((key, target, b"", planned_conflicts[key]))
            continue
        expected_bytes: bytes | None = None
        render_err = tl_err
        if render_err is None:
            assert tl_parsed is not None
            name, description, body = tl_parsed
            try:
                if key == "claude":
                    expected_bytes = render_claude(name, description, body).encode("utf-8")
                elif key == "agy":
                    expected_bytes = render_agy(name, description, body).encode("utf-8")
                elif key == "codex":
                    expected_bytes = render_codex(body).encode("utf-8")
                elif key == "copilot":
                    expected_bytes = render_copilot(name, description, body).encode("utf-8")
                else:
                    raise ValueError(f"unsupported target: {key}")
            except (RuntimeError, ValueError) as exc:
                render_err = f"conflict: render failed: {exc}"
        status = classify_target(
            key, target, home, all_source_paths, expected_bytes, check_only, source_error=render_err,
        )
        plans.append((key, target, expected_bytes or b"", status))

    return plans


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--home",
        type=Path,
        help="Override home directory (useful for fixture testing).",
    )
    parser.add_argument(
        "--tech-lead-source",
        type=Path,
        help="Override upstream Tech Lead source (default: <home>/.agents/sources/tech-lead.md).",
    )
    parser.add_argument(
        "--tech-lead-local",
        type=Path,
        help="Override optional machine-local Tech Lead bindings (default: <home>/.agents/local/tech-lead.md).",
    )
    parser.add_argument(
        "--codex-home",
        type=Path,
        help="Override Codex home (default: CODEX_HOME unless --home is given, otherwise <home>/.codex).",
    )
    parser.add_argument(
        "--copilot-home",
        type=Path,
        help="Override Copilot home (must be an absolute path without '~'; default: absolute COPILOT_HOME unless --home is given, otherwise <home>/.copilot).",
    )
    parser.add_argument(
        "--only",
        default=",".join(ALL_TARGETS),
        help=f"Comma-separated subset of targets ({','.join(ALL_TARGETS)}).",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--check",
        action="store_true",
        help="Verify generated files match composed sources and are read-only; do not write.",
    )
    mode.add_argument(
        "--plan",
        action="store_true",
        help="Classify all selected targets; do not write.",
    )
    args = parser.parse_args(argv)

    selected = [item.strip() for item in args.only.split(",") if item.strip()]
    if not selected:
        parser.error("--only must select at least one target")
    unknown = [item for item in selected if item not in ALL_TARGETS]
    if unknown:
        parser.error(f"unknown target(s): {', '.join(unknown)}")
    if len(set(selected)) != len(selected):
        parser.error("--only contains duplicate targets")

    home = Path(os.path.abspath((args.home or Path.home()).expanduser()))
    try:
        plans = evaluate_targets(
            selected=selected,
            home=home,
            home_overridden=args.home is not None,
            tech_lead_source=args.tech_lead_source,
            tech_lead_local=args.tech_lead_local,
            codex_home=args.codex_home,
            copilot_home=args.copilot_home,
            check_only=args.check,
        )
    except ValueError as exc:
        parser.error(str(exc))

    conflict = any(status.startswith("conflict:") for _, _, _, status in plans)
    if args.check or args.plan or conflict:
        for key, target, _, status in plans:
            print(f"[{status}] {key}: {target}")
        if args.check:
            return int(any(status != "ok" for _, _, _, status in plans))
        if conflict and not args.plan:
            print("Preflight failed; no targets modified.", file=sys.stderr)
        return int(conflict)

    failed = False
    for key, target, expected, status in plans:
        if failed:
            status = "not-applied"
        elif status != "unchanged":
            try:
                replace_target(target, expected)
                status = "updated"
            except OSError as exc:
                status = f"error: {exc}"
                failed = True
        print(f"[{status}] {key}: {target}")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
