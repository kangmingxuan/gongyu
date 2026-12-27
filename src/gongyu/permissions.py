"""Read user-level permission baselines without loading or executing harness code."""

import ast
import json
import os
import re
import tokenize
import tomllib
from dataclasses import dataclass, field
from io import StringIO
from pathlib import Path
from unicodedata import normalize

from . import paths
from .guidance import quote


DENIES = ("hc exec", "hc send --force")
REVIEWER_BASELINE = 'approvals_reviewer = "user"'
RULE_PARAMETERS = {
    "prefix_rule": ("pattern", "decision", "match", "not_match", "justification", "canonical_matching"),
    "host_executable": ("name", "paths"),
    "network_rule": ("host", "protocol", "decision", "justification"),
}
DECISIONS = ("allow", "prompt", "forbidden")
RULE_WORDS = {*RULE_PARAMETERS, *(word for fields in RULE_PARAMETERS.values() for word in fields), "True", "False"}
RULE_STRING = re.compile(r"""r?(?:"[^"\\]*"|'[^'\\]*')""")
SHELL_PART = re.compile(r"""'([^']*)'|"([^"]*)"|([^"' \t]+)""")
SHELL_BOUNDARY = re.compile(r"[ \t\n]+|#[^\n]*")


class UnsupportedRule(ValueError):
    def __init__(self, line, construct):
        super().__init__(construct)
        self.line = line


@dataclass
class Check:
    missing: tuple[str, ...] = ()
    automated: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def json_object(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("duplicate JSON key")
    return value


def parse_settings(text):
    def invalid_constant(_):
        raise ValueError("invalid JSON constant")

    value = json.loads(text, object_pairs_hook=json_object, parse_constant=invalid_constant)
    if not isinstance(value, dict):
        raise ValueError("expected a settings object")
    return value


def permission_settings(text):
    settings = parse_settings(text).get("permissions", {})
    if not isinstance(settings, dict):
        raise ValueError("expected an object for permissions")
    denies = settings.get("deny", [])
    if not isinstance(denies, list) or not all(isinstance(item, str) for item in denies):
        raise ValueError("expected a list of strings for permissions.deny")
    return settings, set(denies)


def mode(settings, key, automated):
    if key not in settings:
        return None
    value = settings[key]
    if not isinstance(value, str):
        raise ValueError("expected a string for the permission setting")
    return value if value in automated else None


def claude(text):
    settings, denies = permission_settings(text)
    check = Check()
    for command in DENIES:
        if f"Bash({command} *)" in denies or f"Bash({command}:*)" in denies:
            continue
        if f"Bash({command})" in denies:
            check.warnings.append(f"Claude Bash({command}) matches only the bare command. "
                                  f"After owner approval, use Bash({command} *) to cover arguments.")
        check.missing += (command,)
    if value := mode(settings, "defaultMode", ("auto", "bypassPermissions")):
        check.automated["permissions.defaultMode"] = value
    return check


def agy(text):
    _, denies = permission_settings(text)
    return Check(missing=tuple(command for command in DENIES if f"command({command})" not in denies))


def copilot(text):
    settings = parse_settings(text)
    value = mode(settings, "defaultPermissionMode", ("allow-all", "autopilot", "assisted"))
    return Check(automated={"defaultPermissionMode": value} if value else {})


def codex_config(text):
    settings = tomllib.loads(text)
    policy = settings.get("approval_policy")
    if isinstance(policy, dict) and isinstance(policy.get("granular"), dict):
        del settings["approval_policy"]
    automated = {}
    for key, values in (
        ("approval_policy", ("never",)),
        ("sandbox_mode", ("danger-full-access",)),
        ("approvals_reviewer", ("auto_review", "guardian_subagent")),
    ):
        if value := mode(settings, key, values):
            automated[key] = value
    return Check(automated=automated)


def string_list(value):
    return isinstance(value, list) and all(isinstance(token, str) for token in value)


def literal_args(call, parameters):
    names = [*parameters[:len(call.args)], *(keyword.arg for keyword in call.keywords)]
    if len(call.args) > len(parameters) or len(set(names)) != len(names) or set(names) - set(parameters):
        raise ValueError("invalid rule arguments")
    values = [*call.args, *(keyword.value for keyword in call.keywords)]
    return {name: ast.literal_eval(value) for name, value in zip(names, values)}


def validate_justification(fields):
    if "justification" in fields:
        value = fields["justification"]
        if not isinstance(value, str) or not value.strip():
            raise ValueError("invalid rule justification")


def executable_key(name):
    if os.name == "nt":
        name = name.translate(str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz"))
        if name.endswith((".exe", ".cmd", ".bat", ".com")):
            return name[:-4]
    return name


def host_executable(fields):
    name, declared_paths = fields.get("name"), fields.get("paths")
    if (not isinstance(name, str) or name in ("", ".", "..") or "/" in name or "\\" in name
            or Path(name).name != name or not string_list(declared_paths)):
        raise ValueError("invalid host_executable declaration")
    key = executable_key(name)
    resolved = set()
    for raw in declared_paths:
        if not Path(raw).is_absolute():
            raise ValueError("expected an absolute host_executable path")
        path = os.path.normpath(raw)
        if executable_key(Path(path).name) != key:
            raise ValueError("host_executable basename does not match its name")
        resolved.add(path)
    return key, resolved


def network_rule(fields):
    host = fields.get("host")
    if (not isinstance(host, str) or any(char in host for char in "/?#")
            or fields.get("protocol") not in ("http", "https", "https_connect", "http-connect", "socks5_tcp", "socks5_udp")
            or fields.get("decision") not in (*DECISIONS, "deny")):
        raise ValueError("invalid network_rule declaration")
    host = host.strip()
    if host.startswith("["):
        host, bracket, suffix = host[1:].partition("]")
        port = suffix.removeprefix(":")
        if not bracket or suffix and (not suffix.startswith(":") or not port.isascii() or not port.isdecimal()):
            raise ValueError("invalid bracketed network_rule host")
    elif host.count(":") == 1:
        name, port = host.rsplit(":", 1)
        if name and port.isascii() and port.isdecimal():
            host = name
    host = host.rstrip(".").strip()
    if not host or "*" in host or any(char.isspace() for char in host):
        raise ValueError("invalid network_rule host")


def canonical_key(token):
    return normalize("NFD", normalize("NFD", token).casefold())


def prefix_matches(pattern, argv, canonical):
    return len(pattern) <= len(argv) and all(
        any((canonical_key(option) == canonical_key(token)) if canonical else option == token for option in options)
        for options, token in zip(pattern, argv))


def example_matches(pattern, argv, canonical, host_paths):
    if prefix_matches(pattern, argv, canonical):
        return True
    path = os.path.abspath(argv[0])
    basename = executable_key(Path(path).name)
    if not basename or basename in host_paths and path not in host_paths[basename]:
        return False
    heads = [head for head in pattern[0]
             if executable_key(head) not in host_paths or path in host_paths[executable_key(head)]]
    return prefix_matches([heads, *pattern[1:]], [basename, *argv[1:]], canonical)


def shell_example(text):
    """Split the example like Codex's shlex, without expanding any shell syntax."""
    argv = []
    cursor = 0
    while cursor < len(text):
        if boundary := SHELL_BOUNDARY.match(text, cursor):
            cursor = boundary.end()
            continue
        word = []
        while part := SHELL_PART.match(text, cursor):
            word.append(next(value for value in part.groups() if value is not None))
            cursor = part.end()
        if not word or cursor < len(text) and text[cursor] not in " \t\n":
            raise ValueError("invalid prefix_rule example shell syntax")
        argv.append("".join(word))
    return argv


def prefix_rule(fields, host_paths, line):
    pattern = fields.get("pattern")
    decision = fields.get("decision", "allow")
    canonical = fields.get("canonical_matching", False)
    if (not isinstance(pattern, list) or not pattern
            or not all(isinstance(token, str) or token and string_list(token) for token in pattern)
            or decision not in DECISIONS or not isinstance(canonical, bool)):
        raise ValueError("invalid prefix_rule declaration")
    pattern = [[token] if isinstance(token, str) else token for token in pattern]
    for key, expected in (("match", True), ("not_match", False)):
        examples = fields.get(key, [])
        if not isinstance(examples, list):
            raise ValueError("invalid prefix_rule examples")
        for example in examples:
            argv = shell_example(example) if isinstance(example, str) else example
            if not argv or not string_list(argv):
                raise ValueError("invalid prefix_rule example")
            if argv[0].startswith("//"):
                raise UnsupportedRule(line, "double-slash path in a prefix_rule example")
            if example_matches(pattern, argv, canonical, host_paths) != expected:
                raise ValueError("invalid prefix_rule example")
    return pattern, canonical, decision


def rule_source(raw):
    """Check bytes and token spellings before Python can normalize either."""
    if raw.startswith(b"\xef\xbb\xbf"):
        raise UnsupportedRule(1, "UTF-8 byte order mark")
    raw = raw.replace(b"\r\n", b"\n")
    for line, source in enumerate(raw.split(b"\n"), 1):
        if b"\r" in source:
            raise UnsupportedRule(line, "standalone carriage return")
        if not source.isascii():
            raise UnsupportedRule(line, "non-ASCII byte")
        if re.search(rb"[^\t -~]", source):
            raise UnsupportedRule(line, "ASCII control character")
    text = raw.decode("ascii")
    previous_string = False
    try:
        for token in tokenize.generate_tokens(StringIO(text).readline):
            if token.type in (tokenize.NL, tokenize.COMMENT):
                continue
            line, _ = token.start
            if token.type == tokenize.STRING:
                if previous_string:
                    raise UnsupportedRule(line, "adjacent string literal")
                if not token.string.isprintable() or not RULE_STRING.fullmatch(token.string):
                    raise UnsupportedRule(line, "string literal outside the plain quoted form")
            elif token.type == tokenize.NAME:
                if token.string not in RULE_WORDS:
                    raise UnsupportedRule(line, "identifier outside the known rule and parameter names")
            elif token.type == tokenize.OP:
                if token.string not in ("(", ")", "[", "]", ",", "="):
                    raise UnsupportedRule(line, "operator outside the literal form")
            elif token.type not in (tokenize.NEWLINE, tokenize.ENDMARKER):
                raise UnsupportedRule(line, "token outside the literal form")
            previous_string = token.type == tokenize.STRING
    except tokenize.TokenError as exc:
        raise UnsupportedRule(exc.args[1][0], "incomplete literal rule syntax") from None
    except IndentationError as exc:
        raise UnsupportedRule(exc.lineno or 1, "rule indentation") from None
    return text


def codex_rules(raw):
    """Check supported literal rule declarations without evaluating Starlark."""
    try:
        statements = ast.parse(rule_source(raw)).body
    except SyntaxError as exc:
        raise UnsupportedRule(exc.lineno or 1, "literal rule syntax") from None
    prefixes = []
    host_paths = {}
    for statement in statements:
        line = statement.lineno
        call = statement.value if isinstance(statement, ast.Expr) else None
        if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name):
            raise UnsupportedRule(line, "statement outside the literal rule declarations")
        name = call.func.id
        if name not in RULE_PARAMETERS:
            raise UnsupportedRule(line, "unknown rule declaration")
        try:
            fields = literal_args(call, RULE_PARAMETERS[name])
            validate_justification(fields)
            if name == "host_executable":
                key, declared = host_executable(fields)
                host_paths[key] = declared
            elif name == "network_rule":
                network_rule(fields)
            else:
                prefixes.append((line, fields))
        except ValueError:
            raise UnsupportedRule(line, f"{name} declaration outside the supported literal form") from None
    forbidden = []
    for line, fields in prefixes:
        try:
            pattern, canonical, decision = prefix_rule(fields, host_paths, line)
        except UnsupportedRule:
            raise
        except ValueError:
            raise UnsupportedRule(line, "prefix_rule arguments or examples outside the supported literal form") from None
        if decision == "forbidden":
            forbidden.append((pattern, canonical))
    return Check(missing=tuple(command for command in DENIES if not any(
        prefix_matches(pattern, command.split(), canonical) for pattern, canonical in forbidden)))


def deny_snippet(harness, commands):
    if harness == "codex":
        return "\n".join(f'prefix_rule(pattern = {json.dumps(command.split())}, decision = "forbidden")'
                         for command in commands) + "\n"
    rules = [f"Bash({command} *)" if harness == "claude" else f"command({command})" for command in commands]
    return json.dumps({"permissions": {"deny": rules}}, indent=2) + "\n"


def inspect(homes, selected, grants):
    issues, warnings, not_inspected = [], [], {}

    def check_file(harness, path, parse, snippet):
        def issue(code, message, **extra):
            issues.append(dict(harness=harness, path=str(path), code=code, message=f"{harness} permissions at {path}: "
                               + message, **extra))

        try:
            target = path.resolve(strict=True)
            if paths.regular(target) is None:
                raise FileNotFoundError
            encoding = "utf-8-sig" if path.suffix in (".json", ".toml") else "utf-8"
            check = parse(target.read_bytes() if parse is codex_rules else target.read_text(encoding=encoding))
        except FileNotFoundError:
            issue("missing_file", "Required file is missing.", snippet=snippet)
            return
        except UnsupportedRule as exc:
            issue("unsupported", f"Line {exc.line}: {exc}. After owner approval, rewrite it in the plain form "
                  "shown in the reference snippet.", line=exc.line, snippet=snippet)
            return
        except (OSError, ValueError, SyntaxError, tokenize.TokenError, RuntimeError, OverflowError, TypeError):
            # Some parser exceptions include source text. Keep user configuration out of the report.
            issue("unreadable_file", "Could not read the supported permission settings or rules.", snippet=snippet)
            return
        if check.missing:
            message = "Missing universal denies for " + " and ".join(check.missing) + "."
            if harness == "claude":
                message += (" Doctor recognizes only the reference spellings with a trailing space-star or :*. "
                            "A broad hc send deny also blocks worker callbacks.")
            issue("missing_deny", message, snippet=deny_snippet(harness, check.missing))
        warnings.extend(check.warnings)
        for key, value in check.automated.items():
            target = f"permission-mode: {harness} {key}={value}"
            if target not in grants:
                command = ('gongyu ledger decide --action approve-grant --actor owner '
                           f'--target "{target}" --expires-in <dur> --reason "<why>" --home {quote(str(homes.home))}')
                issue("unacknowledged_mode", f"{key}={value} requires an active owner grant.",
                      target=target, command=command)

    for harness in selected:
        if harness == "claude":
            check_file(harness, homes.home / ".claude/settings.json", claude, deny_snippet(harness, DENIES))
        elif harness == "codex":
            check_file(harness, homes.codex / "rules/default.rules", codex_rules, deny_snippet(harness, DENIES))
            check_file(harness, homes.codex / "config.toml", codex_config, REVIEWER_BASELINE + "\n")
        elif harness == "agy":
            check_file(harness, homes.home / ".gemini/antigravity-cli/settings.json", agy, deny_snippet(harness, DENIES))
            not_inspected[harness] = "Automated approval mode not inspected."
        elif harness == "copilot":
            check_file(harness, homes.copilot / "settings.json", copilot, "{}\n")
        elif harness == "kimi":
            not_inspected[harness] = "Permission settings not inspected."
    return dict(issues=issues, warnings=warnings, not_inspected=not_inspected)
