"""Read user-level permission baselines without loading or executing harness code."""

import ast
import json
import shlex
import tomllib
from dataclasses import dataclass, field

from . import paths
from .guidance import quote


DENIES = ("hc exec", "hc send --force")
REVIEWER_BASELINE = 'approvals_reviewer = "user"'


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
        else:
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


def strings(value):
    return isinstance(value, list) and bool(value) and all(isinstance(token, str) for token in value)


def prefix_matches(pattern, argv):
    return len(pattern) <= len(argv) and all(
        token == option if isinstance(option, str) else token in option
        for option, token in zip(pattern, argv))


def codex_rules(text):
    """Read literal rule declarations. Reject constructs that require evaluation."""
    forbidden = []
    for statement in ast.parse(text).body:
        call = statement.value if isinstance(statement, ast.Expr) else None
        if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name) or len(call.args) > 1:
            raise ValueError("expected a literal rule declaration")
        fields = {kw.arg: ast.literal_eval(kw.value) for kw in call.keywords}
        first = "pattern" if call.func.id == "prefix_rule" else "name"
        if None in fields or len(fields) != len(call.keywords) or call.args and first in fields:
            raise ValueError("invalid rule arguments")
        if call.args:
            fields[first] = ast.literal_eval(call.args[0])
        if call.func.id == "host_executable":
            if set(fields) != {"name", "paths"} or not isinstance(fields["name"], str) or not strings(fields["paths"]):
                raise ValueError("invalid host_executable declaration")
            continue
        if call.func.id != "prefix_rule" or fields.keys() - {
            "pattern", "decision", "justification", "match", "not_match", "canonical_matching",
        }:
            raise ValueError("unsupported rule declaration")
        pattern = fields.get("pattern")
        decision = fields.get("decision", "allow")
        if (not isinstance(pattern, list) or not pattern
                or not all(isinstance(token, str) or strings(token) for token in pattern)
                or decision not in ("allow", "prompt", "forbidden")
                or not isinstance(fields.get("justification", ""), str)
                or not isinstance(fields.get("canonical_matching", False), bool)):
            raise ValueError("invalid prefix_rule declaration")
        for key, expected in (("match", True), ("not_match", False)):
            examples = fields.get(key, [])
            if not isinstance(examples, list):
                raise ValueError("invalid prefix_rule examples")
            for example in examples:
                argv = shlex.split(example) if isinstance(example, str) else example
                if not strings(argv) or prefix_matches(pattern, argv) != expected:
                    raise ValueError("invalid prefix_rule example")
        if decision == "forbidden":
            forbidden.append(pattern)
    return Check(missing=tuple(command for command in DENIES
                               if not any(prefix_matches(pattern, command.split()) for pattern in forbidden)))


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
            encoding = "utf-8-sig" if path.suffix == ".json" else "utf-8"
            check = parse(target.read_text(encoding=encoding))
        except FileNotFoundError:
            issue("missing_file", "Required file is missing.", snippet=snippet)
            return
        except (OSError, ValueError, SyntaxError, RuntimeError, OverflowError, TypeError):
            # Some parser exceptions include source text. Keep user configuration out of the report.
            issue("unreadable_file", "Could not read the supported permission settings or rules.", snippet=snippet)
            return
        if check.missing:
            issue("missing_deny", "Missing universal denies for " + " and ".join(check.missing) + ".",
                  snippet=deny_snippet(harness, check.missing))
        warnings.extend(check.warnings)
        for key, value in check.automated.items():
            target = f"permission-mode {harness} {key}={value}"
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
