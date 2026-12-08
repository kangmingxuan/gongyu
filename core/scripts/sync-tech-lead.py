#!/usr/bin/env python3
"""Sync ~/.agents/sources/tech-lead.md to harness-specific Tech Lead configs.

Generates read-only copies for:
  - Claude Code: ~/.claude/agents/tech-lead.md
  - Antigravity: ~/.gemini/config/agents/tech-lead.md
  - Codex CLI:   <effective Codex home>/tech-lead.config.toml
  - Copilot CLI: <effective Copilot home>/agents/tech-lead.agent.md

The source uses two nonempty single-line string fields (name and description),
not general YAML. Use an ASCII space after the key's colon. Surrounding ASCII
spaces are separators; preserve the scalar spelling in the YAML outputs.
Supported scalars:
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

ALL_TARGETS = ("claude", "agy", "codex", "copilot")
GENERATED_MARKER = "GENERATED from ~/.agents/sources/tech-lead.md by sync-tech-lead.py"
UNSUPPORTED_FRONTMATTER_CHAR = re.compile(
    r"[\x00-\x1f\x7f-\x9f\u2028\u2029\ud800-\udfff\ufeff\ufffe\uffff]"
)


def parse_source(path: Path) -> tuple[str, str, str]:
    raw = path.read_bytes().decode("utf-8").replace("\r\n", "\n")
    if raw.startswith("\ufeff"):
        raise ValueError(f"{path}: line 1: UTF-8 BOM is not supported; save as UTF-8 without BOM")
    lines = raw.split("\n")
    if lines[0] != "---":
        raise ValueError(f"{path}: line 1: expected YAML frontmatter starting with '---'")
    try:
        end = lines.index("---", 1)
    except ValueError:
        raise ValueError(f"{path}: line 1: unterminated YAML frontmatter") from None

    fields: dict[str, str] = {}
    for number, line in enumerate(lines[1:end], start=2):
        location = f"{path}: line {number}"
        if UNSUPPORTED_FRONTMATTER_CHAR.search(line):
            raise ValueError(f"{location}: unsupported character in frontmatter")
        if not line or line.startswith("#"):
            continue
        if line[0].isspace():
            raise ValueError(f"{location}: indented or continuation frontmatter line")
        if ":" not in line:
            raise ValueError(f"{location}: unsupported frontmatter line: {line!r}")
        key, value = line.split(":", 1)
        if key not in ("name", "description"):
            raise ValueError(f"{location}: unknown frontmatter key: {key!r}")
        if key in fields:
            raise ValueError(f"{location}: duplicate frontmatter key: {key!r}")
        if value and not value.startswith(" "):
            raise ValueError(f"{location}: expected a space after the key's colon")
        value = value.strip(" ")
        if not value:
            raise ValueError(f"{location}: empty {key} scalar")
        if value.startswith('"'):
            try:
                decoded = json.loads(value)
            except json.JSONDecodeError:
                valid = False
            else:
                # JSON decoding combines paired surrogate escapes. Reject
                # actual surrogate escapes before that distinction is lost;
                # an escaped backslash followed by "uD800" is just text.
                surrogate_escape = re.search(
                    r"(?<!\\)(?:\\\\)*\\u[dD][89a-fA-F][0-9a-fA-F]{2}", value,
                )
                valid = (
                    isinstance(decoded, str) and decoded != ""
                    and not surrogate_escape
                    and not UNSUPPORTED_FRONTMATTER_CHAR.search(decoded)
                )
        elif value.startswith("'"):
            # Doubled apostrophes cannot decode to empty content.
            valid = len(value) > 2 and re.fullmatch(r"'(?:[^']|'')*'", value)
        else:
            valid = (
                re.match(r"[A-Za-z]", value)
                and value.lower() not in {"null", "true", "false", "yes", "no", "on", "off", "y", "n"}
                and not re.search(r":(?:\s|$)|\s#", value)
            )
        if not valid:
            raise ValueError(f"{location}: {key} must be a supported single-line string scalar")
        fields[key] = value

    missing = [key for key in ("name", "description") if key not in fields]
    if missing:
        raise ValueError(f"{path}: line {end + 1}: missing frontmatter field(s): {', '.join(missing)}")
    return fields["name"], fields["description"], "\n".join(lines[end + 1:]).lstrip("\n")


def render_claude(name: str, description: str, body: str) -> str:
    return (
        "---\n"
        f"name: {name}\n"
        f"description: {description}\n"
        "---\n"
        f"<!-- {GENERATED_MARKER} — do not edit directly -->\n"
        f"{body}"
    )


def render_agy(name: str, description: str, body: str) -> str:
    tools_yaml = "\n".join(f"  - {tool}" for tool in AGY_TOOLS)
    return (
        "---\n"
        f"name: {name}\n"
        f"description: {description}\n"
        "mainAgent: true\n"
        "subagent: false\n"
        "tools:\n"
        f"{tools_yaml}\n"
        "---\n"
        f"<!-- {GENERATED_MARKER} — do not edit directly -->\n"
        f"{body}"
    )


def render_copilot(name: str, description: str, body: str) -> str:
    return (
        "---\n"
        f"name: {name}\n"
        f"description: {description}\n"
        "disable-model-invocation: true\n"
        "---\n"
        f"<!-- {GENERATED_MARKER} — do not edit directly -->\n"
        f"{body}"
    )


def format_toml_multiline(text: str) -> str:
    # TOML strips the first LF after the opening delimiter, so emit an
    # extra LF here. Escape CR as well, because TOML normalizes CRLF.
    escapes = {ord("\\"): "\\\\", ord('"'): r'\"'}
    escapes.update({
        code: f"\\u{code:04x}"
        for code in (*range(0x20), 0x7F)
        if code not in (ord("\n"), ord("\t"))
    })
    return f'"""\n{text.translate(escapes)}"""'


def render_codex(body: str) -> str:
    rendered = (
        f"# {GENERATED_MARKER} — do not edit directly\n"
        "# Activate with: codex -p tech-lead\n"
        f"developer_instructions = {format_toml_multiline(body)}\n"
    )
    parsed = tomllib.loads(rendered)
    if parsed.get("developer_instructions") != body:
        raise RuntimeError("Rendered Codex TOML failed lossless round-trip check")
    return rendered


def is_generated_file(key: str, actual: bytes) -> bool:
    """Recognize the generated header in the target's own format."""
    try:
        text = actual.decode("utf-8").replace("\r\n", "\n")
        lines = text.split("\n")
        if key in ("claude", "agy", "copilot"):
            if lines[0] != "---":
                return False
            end = lines.index("---", 1)
            return (
                end + 1 < len(lines)
                and lines[end + 1] == f"<!-- {GENERATED_MARKER} — do not edit directly -->"
            )
        if key == "codex":
            if lines[0] != f"# {GENERATED_MARKER} — do not edit directly":
                return False
            parsed = tomllib.loads(text)
            return set(parsed) == {"developer_instructions"} and isinstance(
                parsed["developer_instructions"], str,
            )
    except ValueError:
        # Includes invalid UTF-8, missing frontmatter delimiter and invalid TOML.
        return False
    return False


def set_readonly(path: Path) -> None:
    os.chmod(path, stat.S_IREAD if os.name == "nt" else 0o444)


def is_readonly(mode: int) -> bool:
    return not bool(mode & (stat.S_IWRITE if os.name == "nt" else 0o222))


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
            # No descendants can exist below a missing directory.
            return
        if stat.S_ISLNK(info.st_mode):
            if is_darwin_system_root_symlink(current):
                continue
            raise ValueError(f"unsafe ancestor (symlink, reparse point or non-directory): {current}")
        if is_reparse_point(info) or not stat.S_ISDIR(info.st_mode):
            raise ValueError(f"unsafe ancestor (symlink, reparse point or non-directory): {current}")


def classify_target(
    key: str, root: Path, target: Path, home: Path, source_entries: set[Path],
    expected: bytes, check_only: bool,
) -> str:
    try:
        check_ancestors(root, target)
        target_entry = target.parent.resolve() / target.name
        if target_entry in source_entries:
            return "conflict: source overlaps destination"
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
            return "missing" if check_only else "create"
        if stat.S_ISLNK(info.st_mode):
            return "conflict: destination is a symlink"
        if is_reparse_point(info):
            return "conflict: non-symlink reparse point"
        if not stat.S_ISREG(info.st_mode):
            return "conflict: destination is not a regular file"
        actual = target.read_bytes()
        if not is_generated_file(key, actual):
            return "conflict: independent file (missing or invalid generated header)"
        if actual != expected:
            return "out-of-date" if check_only else "update"
        if not is_readonly(info.st_mode):
            return "writable" if check_only else "update"
        return "ok" if check_only else "unchanged"
    except (OSError, RuntimeError, ValueError) as exc:
        return f"conflict: {exc}"


def replace_target(target: Path, expected: bytes) -> None:
    """Prepare the candidate before touching the old entry."""
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=".sync-tech-lead-")
    tmp_path = Path(tmp_name)
    unlocked = False
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(expected)
        if os.name == "nt":
            try:
                info = os.lstat(target)
            except FileNotFoundError:
                info = None
            if info is not None and stat.S_ISREG(info.st_mode) and is_readonly(info.st_mode):
                os.chmod(target, stat.S_IREAD | stat.S_IWRITE)
                unlocked = True
        else:
            set_readonly(tmp_path)

        try:
            os.replace(tmp_path, target)
        except OSError:
            if unlocked:
                set_readonly(target)
            raise
        if os.name == "nt":
            set_readonly(target)
    finally:
        # On Windows the temp file has never been made read-only.
        # POSIX unlink works on a read-only entry in a writable directory.
        tmp_path.unlink(missing_ok=True)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--home",
        type=Path,
        help="Override home directory (useful for fixture testing).",
    )
    parser.add_argument(
        "--source",
        type=Path,
        help="Override canonical source file (default: <home>/.agents/sources/tech-lead.md).",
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
        help="Verify generated files match the source and are read-only; do not write.",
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
    source = args.source.expanduser() if args.source else home / ".agents/sources/tech-lead.md"

    # Select root and path without resolving symlinks before preflight.
    destinations = {
        "claude": (home, home / ".claude/agents/tech-lead.md"),
        "agy": (home, home / ".gemini/config/agents/tech-lead.md"),
    }
    if "codex" in selected:
        codex_home = args.codex_home
        if codex_home is None:
            env_home = os.environ.get("CODEX_HOME") if args.home is None else None
            codex_home = Path(env_home) if env_home else home / ".codex"
        codex_home = codex_home.expanduser()
        if not codex_home.is_absolute():
            parser.error("effective Codex home must be an absolute path")
        codex_home = Path(os.path.abspath(codex_home))
        root = home if codex_home.is_relative_to(home) else Path(codex_home.anchor)
        destinations["codex"] = (root, codex_home / "tech-lead.config.toml")
    if "copilot" in selected:
        copilot_home = args.copilot_home
        if copilot_home is None:
            env_home = os.environ.get("COPILOT_HOME") if args.home is None else None
            copilot_home = Path(env_home) if env_home else home / ".copilot"
        if not copilot_home.is_absolute():
            parser.error(
                "effective Copilot home must be an absolute path without '~' "
                "(Copilot CLI does not expand '~' in COPILOT_HOME; use an absolute path or omit copilot via --only)"
            )
        copilot_home = Path(os.path.abspath(copilot_home))
        root = home if copilot_home.is_relative_to(home) else Path(copilot_home.anchor)
        destinations["copilot"] = (root, copilot_home / "agents/tech-lead.agent.md")

    try:
        resolved_source = source.resolve(strict=True)
        if not resolved_source.is_file():
            raise ValueError(f"{source}: source must be a regular file")
        source_entry = source.parent.resolve() / source.name
        source_entries = {source_entry, resolved_source}
        name, description, body = parse_source(source)
    except (OSError, RuntimeError, ValueError) as exc:
        for key in selected:
            print(f"[conflict: source error: {exc}] {key}: {destinations[key][1]}")
        return 1

    # Delay every renderer until its target is selected.
    renderers = {
        "claude": lambda: render_claude(name, description, body),
        "agy": lambda: render_agy(name, description, body),
        "codex": lambda: render_codex(body),
        "copilot": lambda: render_copilot(name, description, body),
    }
    plans: list[tuple[str, Path, bytes, str]] = []
    for key in selected:
        root, target = destinations[key]
        expected = b""
        try:
            expected = renderers[key]().encode("utf-8")
            status = classify_target(
                key, root, target, home, source_entries, expected, args.check,
            )
        except (RuntimeError, ValueError) as exc:
            status = f"conflict: render failed: {exc}"
        plans.append((key, target, expected, status))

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
