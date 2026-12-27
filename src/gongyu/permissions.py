"""Read user-level permission baselines without loading or executing harness code."""

import json
import os
import re
import tomllib
from dataclasses import dataclass, field
from subprocess import DEVNULL, TimeoutExpired, run as run_policy_check
from tempfile import TemporaryDirectory

from . import paths
from .guidance import quote
from .ledger import redact


DENIES = ("hc exec", "hc send --force")
REVIEWER_BASELINE = 'approvals_reviewer = "user"'
CODEX_PROBES = (("hc", "exec", "x"), ("hc", "send", "--force", "x", "y"))
CODEX_TIMEOUT = 3
USAGE_ERROR = re.compile(
    r"""^error: (?:unrecognized subcommand ['"](?:execpolicy|check)['"]|unexpected argument ['"]--rules['"])""",
    re.IGNORECASE,
)
ERROR_LOCATION = re.compile(r"^--> .+:(\d+):(\d+)$")


class RuleCheckError(ValueError):
    def __init__(self, code, message, *, line=None):
        super().__init__(message)
        self.code = code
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


def codex_failure(stderr, status):
    lines = [line.strip() for line in stderr.decode("utf-8", errors="replace").splitlines()]
    if any(USAGE_ERROR.match(line) for line in lines):
        return RuleCheckError("unverifiable", "Update Codex on PATH to a version that supports execpolicy check --rules.")
    headline = next((line for line in lines if line.lower().startswith("error:")), "")
    # Rust CLI errors put the native diagnostic after the file-loading summary.
    if headline.lower().startswith("error: failed to parse policy") and "Caused by:" in lines:
        causes = lines[lines.index("Caused by:") + 1:]
        headline = next((line for line in causes if line and not line.startswith(("-->", "|"))), headline)
    detail = redact(headline)[:256] if headline else f"exit status {status}"
    location = next((match for line in lines if (match := ERROR_LOCATION.fullmatch(line))), None)
    line_number = int(location[1]) if location else None
    if location:
        detail = f"line {line_number}, column {location[2]}: {detail}"
    return RuleCheckError("unsupported", f"Codex rejected the rules file ({detail}). "
                          "Review the error and correct the rules after owner approval.", line=line_number)


def permission_file(path):
    target = path.resolve(strict=True)
    stat = paths.regular(target)
    if stat is None:
        raise FileNotFoundError(path)
    return target, stat


def rule_signature(path):
    target, stat = permission_file(path)
    return target, stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def codex_decision(executable, path, argv, env):
    try:
        result = run_policy_check([executable, "execpolicy", "check", "--rules", str(path), *argv],
                                  env=env, stdin=DEVNULL, capture_output=True, shell=False,
                                  timeout=CODEX_TIMEOUT)
    except TimeoutExpired:
        raise RuleCheckError("unverifiable", "Codex execpolicy check timed out. "
                             "Verify that the installed Codex can check the rules file, then retry doctor.") from None
    except OSError:
        raise RuleCheckError("unverifiable", "Could not start Codex execpolicy check. "
                             "Verify that the Codex executable on PATH can run, then retry doctor.") from None
    if result.returncode:
        raise codex_failure(result.stderr, result.returncode)
    try:
        return parse_settings(result.stdout).get("decision")
    except (ValueError, RecursionError):
        raise RuleCheckError("unverifiable", "Codex execpolicy check returned invalid JSON. "
                             "Verify the installed Codex CLI and retry doctor.") from None


def codex_rules(path, executable):
    before = rule_signature(path)
    if executable is None:
        raise RuleCheckError("unverifiable", "Install Codex with execpolicy check support and make it available on PATH.")
    # Windows can route batch files through cmd.exe even when shell=False.
    if os.name == "nt" and executable.lower().endswith((".bat", ".cmd")):
        raise RuleCheckError("unverifiable", "Put the native Codex executable on PATH for a shell-free policy check.")
    missing = []
    failures = []
    # Codex CLI startup writes helper aliases under CODEX_HOME even for execpolicy check.
    # Use its explicit rules-file argument to inspect the effective file without writing to the owner home.
    with TemporaryDirectory(prefix="gongyu-policy-") as scratch:
        env = dict(os.environ, CODEX_HOME=scratch)
        for command, argv in zip(DENIES, CODEX_PROBES):
            try:
                decision = codex_decision(executable, path, argv, env)
            except RuleCheckError as exc:
                failures.append(exc)
                continue
            if decision != "forbidden":
                missing.append(command)
    if rule_signature(path) != before:
        raise RuleCheckError("unverifiable", "The rules file changed during the Codex checks. Retry doctor.")
    if failures:
        raise failures[0]
    return Check(missing=tuple(missing))


def deny_snippet(harness, commands):
    if harness == "codex":
        return "\n".join(f'prefix_rule(pattern = {json.dumps(command.split())}, decision = "forbidden")'
                         for command in commands) + "\n"
    rules = [f"Bash({command} *)" if harness == "claude" else f"command({command})" for command in commands]
    return json.dumps({"permissions": {"deny": rules}}, indent=2) + "\n"


def inspect(homes, scope, grants):
    issues, warnings, not_inspected = [], [], {}

    def check_file(harness, path, inspect_file, snippet):
        def issue(code, message, **extra):
            issues.append(dict(harness=harness, path=str(path), code=code, message=f"{harness} permissions at {path}: "
                               + message, **extra))

        try:
            check = inspect_file(path)
        except FileNotFoundError:
            issue("missing_file", "Required file is missing.", snippet=snippet)
            return
        except RuleCheckError as exc:
            details = {}
            if exc.code == "unsupported":
                details["snippet"] = snippet
                if exc.line is not None:
                    details["line"] = exc.line
            issue(exc.code, str(exc), **details)
            return
        except (OSError, ValueError, RuntimeError):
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

    def check_settings(harness, path, parse, snippet):
        def read_settings(file):
            target, _ = permission_file(file)
            return parse(target.read_text(encoding="utf-8-sig"))

        check_file(harness, path, read_settings, snippet)

    for harness in scope.harnesses:
        if harness == "claude":
            check_settings(harness, homes.home / ".claude/settings.json", claude, deny_snippet(harness, DENIES))
        elif harness == "codex":
            rules = homes.codex / "rules/default.rules"
            check_file(harness, rules, lambda path: codex_rules(path, scope.clis["codex"]), deny_snippet(harness, DENIES))
            check_settings(harness, homes.codex / "config.toml", codex_config, REVIEWER_BASELINE + "\n")
        elif harness == "agy":
            check_settings(harness, homes.home / ".gemini/antigravity-cli/settings.json",
                           agy, deny_snippet(harness, DENIES))
            not_inspected[harness] = "Automated approval mode not inspected."
        elif harness == "copilot":
            check_settings(harness, homes.copilot / "settings.json", copilot, "{}\n")
        elif harness == "kimi":
            not_inspected[harness] = "Permission settings not inspected."
    return dict(issues=issues, warnings=warnings, not_inspected=not_inspected)
