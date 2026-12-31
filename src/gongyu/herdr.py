"""Render and inspect Herdr launch configurations without starting a session."""

import json
import re
import shlex
import stat
import tomllib
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from pathlib import Path
from unicodedata import normalize

from . import assets, harnesses
from . import paths
from .paths import entry
from .text import unique_keys

TOOLS = ("hc", "herdr-app")
PROGRAM_KEYS = {key: (key if key != "agy" else "antigravity") + "-tech-lead" for key in harnesses.LEAD_HARNESSES}
PLACEHOLDER = re.compile(r"<(?!(?i:br\s*/?>|(?:https?|mailto):))[A-Za-z][A-Za-z0-9 _./:-]*>")
WILDCARD = re.compile(r"shell\(\s*hc\s+send\s*:\s*\*\s*\)", re.I)
BLOCK_COMMAND = re.compile(r"[|>](?:[+-]?[1-9]?|[1-9][+-])(?:[ \t]+#.*)?")
WINDOWS_VARIABLE = re.compile(r"%[^%\s]+%")
# Common shell, environment, process, and package launchers. Do not interpret their arguments.
WRAPPERS = {"sh", "bash", "zsh", "fish", "cmd", "powershell", "pwsh", "env", "sudo", "mise", "direnv",
            "nohup", "timeout", "nice", "caffeinate", "arch", "uv", "bunx", "pnpx", "npx", "wsl", "start"}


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


def template_command(data: bytes) -> str:
    """Read the literal single-line command from a template snapshot."""
    try:
        fields = parse_herdr_template_frontmatter(data.decode("utf-8"))
    except UnicodeDecodeError:
        raise ValueError("invalid UTF-8") from None
    if fields is None:
        raise ValueError("malformed template frontmatter")
    command = fields.get("command")
    if not command:
        raise ValueError("missing command")
    if "\n" in command or "\r" in command or BLOCK_COMMAND.fullmatch(command):
        raise ValueError("multi-line command")
    return command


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
    """Keep Windows separators. Mark globs and Windows variable references with None."""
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
        elif quote != "'" and (ch == "`" or command.startswith("$(", i - 1)):
            raise ValueError("command substitution")
        else:
            if (not quote and ch in "*?[]{}") or (quote != "'" and WINDOWS_VARIABLE.match(command, i - 1)):
                dynamic = True
            word.append(ch)
    if quote:
        raise ValueError("unterminated quote")
    if word:
        yield None if dynamic else "".join(word)


def executable_name(token):
    basename = re.split(r"[/\\]", token)[-1].lower()
    return re.sub(r"^[a-z]:|\.(exe|cmd|bat|com|ps1)$", "", basename)


def worker_command(command):
    words = command_words(command)
    executable = next((word for word in words if not re.match(r"[A-Za-z_][A-Za-z0-9_]*=", word or "")), None)
    # Scan even prompt text and unguarded harnesses for shell syntax before selecting options.
    args = tuple(words)
    if not executable or "$" in executable:
        raise ValueError("unknown executable or expansion")
    name = executable_name(executable)
    if name in WRAPPERS:
        for word in args:
            target = harnesses.REGISTRY.get(executable_name(word or ""))
            if target and target.worker_guard_argv:
                raise ValueError("wrapper command")
    harness = harnesses.REGISTRY.get(name)
    if not harness or not harness.worker_guard_argv:
        return None, ()
    if "--" in args:
        args = args[:args.index("--")]
    if None in args:
        raise ValueError("shell expansion")
    return harness, args


def check_worker_guards(harness, args, command):
    """Recognize starter tokens without interpreting unrelated harness options."""
    required = harness.worker_guard_argv
    if harness.key == "claude":
        for i, arg in enumerate(args):
            if arg != required[0]:
                continue
            sequence = []
            for item in args[i + 1:]:
                if item.startswith("-"):
                    break
                sequence.append(item)
            sequence_iter = iter(sequence)
            if all(any(item == wanted for item in sequence_iter) for wanted in required[1:]):
                return
        flags = (required[0], "--disallowed-tools")
        items = required[1:]
    elif harness.key == "copilot":
        exclusion, *denies = required
        model = next((i for i, arg in enumerate(args) if arg.partition("=")[0] == "--model"), len(args))
        if exclusion in args:
            if args.index(exclusion) > model:
                raise ValueError(f"required worker launch guard before --model: {exclusion}")
            if all(deny in args for deny in denies):
                return
        flag, _, tools = exclusion.partition("=")
        flags = (flag, denies[0].partition("=")[0])
        items = tools.split(",") + [deny.partition("=")[2] for deny in denies]
    else:
        return "Cannot verify worker launch guards for this harness."
    if not any(arg.partition("=")[0] in flags for arg in args):
        raise ValueError(f"missing worker launch guard: {flags[0]}")
    for item in items:
        if item not in command:
            raise ValueError(f"missing worker launch guard: {item}")
    return "Cannot verify nonstandard worker launch guards. Use the starter form."


QUOTED_COMMAND = ("Herdr passes the command text to sh as written, so this quoted value runs as one "
                  "program name. Write the command line without enclosing quotes.")


def plain_scalar(value):
    """Return value for frontmatter as written. Herdr passes the command text to sh without YAML decoding."""
    if (not value or value != value.strip() or "\n" in value or "\r" in value or value[0] in "\"'#&*!|>%@`-?:,[]{}"
            or value.endswith(":") or re.search(r":[ \t]|[ \t]#", value)):
        raise ValueError(f"cannot write an unquoted template value: {value!r}")
    return value


def check_template(text):
    fields = parse_herdr_template_frontmatter(text)
    if fields is None:
        raise ValueError("malformed template frontmatter")
    raw = fields.get("command", "")
    # Keep explicit YAML blocks intact for the existing field checks. Never interpret them as argv.
    fields = {k: v if "\n" in v else decode_herdr_scalar(v) for k, v in fields.items()}
    if None in fields.values() or not all((fields.get(k) or "").strip() for k in ("name", "command")):
        raise ValueError("invalid template name or command")
    # Herdr 0.1.23 passes the command text to sh as written, so one quoted value is one program name.
    if "\n" not in raw and raw[:1] in ("\"", "'") and re.search(r"\s", fields["command"]):
        raise ValueError(QUOTED_COMMAND)
    check_fields(fields.values())
    try:
        harness, args = worker_command(fields["command"])
    except ValueError as exc:
        return f"Cannot verify worker launch guards ({exc})."
    if harness:
        return check_worker_guards(harness, args, fields["command"])


def reject_nonfinite(value):
    raise ValueError(f"nonfinite JSON number: {value}")


def read_programs(text):
    try:
        data = json.loads(text, object_pairs_hook=unique_keys, parse_float=Decimal, parse_constant=reject_nonfinite)
    except InvalidOperation as exc:
        raise ValueError("unsupported numeric value in programs.json") from exc
    if not isinstance(data, dict) or not isinstance(data.get("programs"), dict):
        raise ValueError("expected a programs object")
    return data


def program_bytes(data):
    try:
        serialized = json.dumps(data, allow_nan=False, default=float, indent=2) + "\n"
    except (OverflowError, ValueError) as exc:
        raise ValueError("programs.json rewrite would lose an unrelated numeric value") from exc
    if read_programs(serialized) != data:
        raise ValueError("programs.json rewrite would lose an unrelated numeric value")
    return serialized.encode("utf-8")


def lead_program(harness, model, effort):
    starter = read_programs(assets.read("herdr/programs.json.template").decode("utf-8"))
    return {**starter["programs"][PROGRAM_KEYS[harness]], "run": harnesses.lead_argv(harness, model, effort)}


def check_programs(text):
    check_program_entries(read_programs(text))


def check_program_entries(data):
    for program in data["programs"].values():
        run = program.get("run") if isinstance(program, dict) else None
        if not isinstance(run, list) or not run or not all(isinstance(arg, str) for arg in run) or not run[0].strip():
            raise ValueError("expected a non-empty run array of strings")
        check_fields(run)


def ownership(record):
    saved = (record or {}).get("herdr_assets", {})
    ownership = {"templates": dict(saved.get("templates", {})), "programs": list(saved.get("programs", []))}
    if digests := saved.get("program_digests"):
        ownership["program_digests"] = dict(digests)
    return ownership


def validate_ownership(saved, *, with_program_digests):
    keys = {"templates", "programs"}
    if with_program_digests:
        keys.add("program_digests")
    if not isinstance(saved, dict) or set(saved) != keys:
        raise ValueError("invalid Herdr ownership record")
    templates, programs = saved["templates"], saved["programs"]
    if not (templates or programs):
        raise ValueError("invalid Herdr ownership record")
    if isinstance(programs, dict) or (isinstance(templates, dict) and any(isinstance(v, list) for v in templates.values())):
        raise ValueError("Unreleased directory-based Herdr receipt. Back up the receipt and Herdr files. "
                         "Move the old receipt aside and review the old launch assets before applying again.")
    if not isinstance(templates, dict):
        raise ValueError("invalid Herdr template ownership")
    if len({name.casefold() for name in templates}) != len(templates):
        raise ValueError("duplicate case-insensitive Herdr template filenames")
    for name, digest in templates.items():
        if not (re.fullmatch(r"[\w.@+ -]+\.md", name) and name.partition("-")[0] in harnesses.REGISTRY):
            raise ValueError("invalid Herdr template filename")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("invalid Herdr template SHA-256")
    if (not isinstance(programs, list) or not all(key in PROGRAM_KEYS.values() for key in programs)
            or len(programs) != len(set(programs))):
        raise ValueError("invalid Herdr launcher keys")
    if not with_program_digests:
        return
    digests = saved["program_digests"]
    if not isinstance(digests, dict) or not digests or any(
        key not in programs or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)
        for key, digest in digests.items()
    ):
        raise ValueError("invalid Herdr launcher digests")


def program_digest(program):
    # Keep object key order and file formatting out of the ownership check.
    try:
        canonical = json.dumps(program, sort_keys=True, separators=(",", ":"), allow_nan=False, default=float)
        if json.loads(canonical, parse_float=Decimal) == program:
            return sha256(canonical.encode("utf-8")).hexdigest()
    except (OverflowError, ValueError):
        pass
    # A Decimal that cannot round-trip cannot match a recorded entry.
    return None


def template_digest(data):
    return sha256(data).hexdigest()


def template_name(harness, model, effort):
    return f"{harness}-{model.replace('/', '-').replace(':', '-')}-{effort}.md"


def template_filename_key(name):
    return normalize("NFC", normalize("NFC", name).casefold())


def render_template(harness, model, effort, permission_mode=None):
    source = assets.read(f"herdr/templates/{harness}.md.template").decode("utf-8").replace("\r\n", "\n")
    header, body = source.removeprefix("---\n").split("\n---\n", 1)
    fields = parse_herdr_template_frontmatter(source)
    description = fields["description"]
    if permission_mode is None:
        permission_mode = harnesses.DEFAULT_WORKER_PERMISSION_MODES.get(harness)
    mode_desc = "inherits user settings" if permission_mode == "inherit" else f"{permission_mode} mode"
    for key, value in (("model", model), ("effort", effort), ("mode-desc", mode_desc)):
        description = description.replace(f"<{harness}-{key}>", value)
    if harness == "kimi":
        description += f" Expected effort is {effort}. Verify the displayed effort before scoring."
    argv = harnesses.worker_argv(harness, model, effort, permission_mode)
    values = {"name": Path(template_name(harness, model, effort)).stem, "description": description,
              "command": shlex.join(argv)}
    for field, value in values.items():
        header = header.replace(f"{field}: {fields[field]}", f"{field}: {plain_scalar(value)}", 1)
    return f"---\n{header}\n---\n{body}"


def check_settings(text, *, home):
    try:
        settings = json.loads(text, object_pairs_hook=unique_keys,
                              parse_float=Decimal, parse_constant=reject_nonfinite)
    except InvalidOperation as exc:
        raise ValueError("unsupported numeric value in settings.json") from exc
    if not isinstance(settings, dict):
        raise ValueError("expected a settings object")
    worktrees = settings.get("worktrees", {})
    if not isinstance(worktrees, dict):
        raise ValueError("expected an object for worktrees")
    directory = worktrees.get("directory")
    if directory is None:
        return None
    if not isinstance(directory, str) or not directory or directory != directory.strip():
        raise ValueError("expected a directory path without outer whitespace for worktrees.directory")
    check_fields([directory])
    try:
        return paths.absolute(directory, tilde=home)
    except ValueError as exc:
        raise ValueError(f"worktrees.directory: {exc}") from exc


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


def worktree_root(home, app_home):
    settings = app_home / "settings.json"
    try:
        target = read_target(settings)
        configured = check_settings(target.read_text(encoding="utf-8"), home=home) if target else None
    except (OSError, ValueError, RuntimeError) as exc:
        raise ValueError(f"{settings}: {exc}") from exc
    return configured if configured is not None else home / ".herdr/worktrees"


def managed_snapshot(path):
    """Inspect link validity, then take one snapshot of an ordinary destination."""
    if read_target(path) is None:
        paths.ancestors(path)
        return None, None
    info = paths.regular(path)
    if info is None:
        raise ValueError(f"Destination changed during inspection: {path}")
    return info, path.read_bytes()


def inspect(homes, *, warnings=None, managed_templates=(), managed_programs=False):
    issues = []
    files = [(homes.herdr_core / "config.toml", tomllib.loads),
             (homes.herdr_app / "settings.json", lambda text: check_settings(text, home=homes.home))]
    if not managed_programs:
        files.append((homes.herdr_app / "programs.json", check_programs))
    templates = homes.herdr_core / "templates"
    try:
        target = read_target(templates, directory=True)
        if target is not None:
            files.extend((p, check_template) for p in sorted(target.iterdir())
                         if p.suffix == ".md" and p.name not in managed_templates)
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
