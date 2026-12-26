"""Inspect local Herdr launch configurations without starting a session."""

import json
import re
import stat
import tomllib

from . import harnesses
from .paths import entry

TOOLS = ("hc", "herdr-app")
PLACEHOLDER = re.compile(r"<(?!(?i:br\s*/?>|(?:https?|mailto):))[A-Za-z][A-Za-z0-9 _./:-]*>")
WILDCARD = re.compile(r"shell\(\s*hc\s+send\s*:\s*\*\s*\)", re.I)
BLOCK_COMMAND = re.compile(r"[|>](?:[+-]?[1-9]?|[1-9][+-])(?:[ \t]+#.*)?")
WRAPPERS = {"sh", "bash", "zsh", "fish", "cmd", "powershell", "pwsh", "env", "sudo", "npx", "mise"}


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
    block = False
    for line in lines[1:end]:
        if not line or line.startswith("#"):
            continue
        if block and line.startswith(" "):
            fields["command"] += "\n" + line
            continue
        if line[0].isspace() or ":" not in line:
            return None
        key, val = line.split(":", 1)
        k = key.strip()
        block = k == "command" and bool(BLOCK_COMMAND.fullmatch(val.strip()))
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


def check_fields(values):
    if any(WILDCARD.search(value) for value in values):
        raise ValueError("wildcard shell(hc send:*) grant")
    if any(PLACEHOLDER.search(value) for value in values):
        raise ValueError("unresolved configuration placeholder")


def command_words(command):
    """Yield literal arguments or None for expansions. Keep Windows path separators."""
    if "\n" in command or "\r" in command:
        raise ValueError("multiline command")
    word = []
    dynamic = False
    quote = None
    i = 0
    while i < len(command):
        ch = command[i]
        i += 1
        if ch == quote:
            quote = None
        elif not quote and ch in "'\"":
            quote = ch
            word.append("")  # Preserve an empty quoted argument.
        elif not quote and ch.isspace():
            if word:
                yield None if dynamic else "".join(word)
                word = []
                dynamic = False
        elif quote != "'" and ch == "\\" and i < len(command) and command[i] in (
                '"\\' if quote else " \t'\""):
            word.append(command[i])
            i += 1
        elif not quote and (ch in "|&;<>()" or (ch == "#" and not word)):
            raise ValueError("shell operator or comment")
        else:
            if (not quote and ch in "*?[]{}~") or (quote != "'" and ch in "$%!`"):
                dynamic = True
            word.append(ch)
    if quote:
        raise ValueError("unterminated quote")
    if word:
        yield None if dynamic else "".join(word)


def executable_name(token):
    return re.sub(r"\.(exe|cmd|bat|com)$", "", re.split(r"[/\\]", token)[-1].lower())


def worker_command(command):
    words = command_words(command)
    executable = next((word for word in words if not re.match(r"[A-Za-z_][A-Za-z0-9_]*=", word or "")), None)
    if not executable:
        raise ValueError("unknown executable or expansion")
    name = executable_name(executable)
    harness = harnesses.REGISTRY.get(name)
    if harness is None:
        if name in WRAPPERS:
            raise ValueError("wrapper command")
        candidate = True
        for word in words:
            if candidate and word and executable_name(word) in harnesses.REGISTRY:
                raise ValueError("wrapper command")
            candidate = word == "--"
        return None, []
    if not harness.worker_guard_argv:
        return None, []
    args = []
    for word in words:
        if word == "--":
            break
        if word is None:
            raise ValueError("shell expansion")
        args.append(word)
    return harness, args


def check_worker_guards(harness, args):
    required = harness.worker_guard_argv
    disallowed = set()
    excluded = set()
    denied = set()
    late_exclusion = False
    model = next((i for i, arg in enumerate(args) if arg.partition("=")[0] == "--model"), len(args))
    options = enumerate(args)
    collecting = False
    for index, arg in options:
        if collecting and not arg.startswith("-"):
            disallowed.add(arg)
            continue
        flag, equals, value = arg.partition("=")
        collecting = flag in ("--disallowedTools", "--disallowed-tools")
        if collecting:
            if equals:
                disallowed.add(value)
        elif flag in ("--excluded-tools", "--deny-tool"):
            if not equals:
                _, value = next(options, (None, ""))
            if flag == "--deny-tool":
                denied.add(value)
            elif index < model:
                excluded.update(value.split(","))
            else:
                late_exclusion = True
        elif flag in ("--model", "--effort", "--permission-mode", "--reasoning-effort", "--mode",
                      "--agent", "--prompt", "-p", "--allow-tool", "--add-dir", "--system-prompt",
                      "--append-system-prompt"):
            if not equals:
                next(options, None)  # A flag used as another option's value is not a guard.

    if harness.key == "claude":
        flag, *rules = required
        for rule in rules:
            if rule not in disallowed:
                raise ValueError(f"missing worker launch guard: {flag} {rule}")
    elif harness.key == "copilot":
        exclusion, *rules = required
        if late_exclusion or not excluded.issuperset(exclusion.split("=", 1)[1].split(",")):
            raise ValueError(f"required worker launch guard before --model: {exclusion}")
        for rule in rules:
            if rule.split("=", 1)[1] not in denied:
                raise ValueError(f"missing worker launch guard: {rule}")


def check_template(text):
    fields = parse_herdr_template_frontmatter(text)
    if fields is None:
        raise ValueError("malformed template frontmatter")
    # Keep explicit YAML blocks intact for the existing field checks. Never interpret them as argv.
    fields = {k: v if "\n" in v else decode_herdr_scalar(v) for k, v in fields.items()}
    if None in fields.values() or not all((fields.get(k) or "").strip() for k in ("name", "command")):
        raise ValueError("invalid template name or command")
    check_fields(fields.values())
    try:
        harness, args = worker_command(fields["command"])
    except ValueError as exc:
        return f"Cannot verify worker launch guards ({exc})."
    if harness:
        check_worker_guards(harness, args)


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


def inspect(homes, *, warnings=None):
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
                result = validate(target.read_text(encoding="utf-8"))
                if validate is check_template and result and warnings is not None:
                    warnings.append(f"{path.name}: {result}")
        except (OSError, ValueError, RuntimeError) as exc:
            issues.append(f"{path}: {exc}")
    return issues
