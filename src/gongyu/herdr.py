"""Inspect local Herdr launch configurations without starting a session."""

import json
import re
import stat
import subprocess
import tomllib

from .paths import entry

TOOLS = ("hc", "herdr-app")
PLACEHOLDER = re.compile(r"<(?!(?i:br\s*/?>|(?:https?|mailto):))[A-Za-z][A-Za-z0-9 _./:-]*>")
WILDCARD = re.compile(r"shell\(\s*hc\s+send\s*:\s*\*\s*\)", re.I)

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
        if not line or line.startswith("#"):
            continue
        if line[0].isspace() or ":" not in line:
            return None
        key, val = line.split(":", 1)
        k = key.strip()
        if k in {"name", "description", "command"}:
            if k in fields:
                return None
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


def generate(executable: str) -> bytes:
    result = subprocess.run([executable, "--skill"], capture_output=True, stdin=subprocess.DEVNULL, timeout=15, check=False)
    if result.returncode:
        raise ValueError(f"--skill exited with code {result.returncode}")
    text = result.stdout.decode("utf-8")
    if not text.strip() or text.startswith("\ufeff") or "\0" in text:
        raise ValueError("--skill must return non-empty UTF-8 text without BOM or NUL")
    return text.replace("\r\n", "\n").encode("utf-8")


def check_fields(values):
    if any(WILDCARD.search(value) for value in values):
        raise ValueError("wildcard shell(hc send:*) grant")
    if any(PLACEHOLDER.search(value) for value in values):
        raise ValueError("unresolved configuration placeholder")


def check_template(text):
    fields = parse_herdr_template_frontmatter(text)
    if fields is None:
        raise ValueError("malformed template frontmatter")
    fields = {k: decode_herdr_scalar(v) for k, v in fields.items()}
    if None in fields.values() or not all((fields.get(k) or "").strip() for k in ("name", "command")):
        raise ValueError("invalid template name or command")
    check_fields(fields.values())


def check_programs(text):
    data = json.loads(text)
    if not isinstance(data, dict) or not isinstance(data.get("programs"), dict):
        raise ValueError("expected a programs object")
    for program in data["programs"].values():
        run = program.get("run") if isinstance(program, dict) else None
        if not isinstance(run, list) or not run or not all(isinstance(arg, str) for arg in run) or not run[0].strip():
            raise ValueError("expected a non-empty run array of strings")
        check_fields(run)


def check_settings(text):
    settings = json.loads(text)
    if not isinstance(settings, dict):
        raise ValueError("expected a settings object")
    worktrees = settings.get("worktrees")
    if worktrees is not None:
        if not isinstance(worktrees, dict):
            raise ValueError("expected an object for worktrees")
        directory = worktrees.get("directory")
        if directory is not None and (not isinstance(directory, str) or not directory.strip()):
            raise ValueError("expected a directory path for worktrees.directory")
        if directory:
            check_fields([directory])


def read_target(path, *, directory=False):
    """Follow owner-managed links for inspection. Report broken links as findings."""
    try:
        target = path.resolve(strict=True)
    except FileNotFoundError:
        existing = path
        while entry(existing) is None and existing != existing.parent:
            existing = existing.parent
        existing.resolve(strict=True)  # A dangling link is distinct from an absent optional file.
        return None
    mode = target.stat().st_mode
    if directory and not stat.S_ISDIR(mode):
        raise ValueError("expected a directory")
    if not directory and not stat.S_ISREG(mode):
        raise ValueError("expected a regular file")
    return target


def inspect(homes):
    issues = []
    files = [(homes.herdr_core / "config.toml", tomllib.loads), (homes.herdr_app / "settings.json", check_settings),
             (homes.herdr_app / "programs.json", check_programs)]
    templates = homes.herdr_core / "templates"
    try:
        target = read_target(templates, directory=True)
        if target is not None:
            files.extend((p, check_template) for p in sorted(target.iterdir()) if p.suffix == ".md")
    except (OSError, ValueError, RuntimeError) as exc:
        issues.append(f"{templates}: {exc}")
    for path, validate in files:
        try:
            target = read_target(path)
            if target is not None:
                validate(target.read_text(encoding="utf-8"))
        except (OSError, ValueError, RuntimeError) as exc:
            issues.append(f"{path}: {exc}")
    return issues
