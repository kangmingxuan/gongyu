"""Inspect user-level permission baselines and run Codex's isolated policy checker."""

import json
import os
import re
import stat
import tempfile
import tomllib
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from subprocess import DEVNULL, TimeoutExpired, run as run_policy_check

from . import harnesses, paths
from .guidance import quote


DENIES = ("hc exec", "hc send --force")
CODEX_PROBES = (("hc", "exec", "x"), ("hc", "send", "--force", "x", "y"))
USAGE_ERROR = re.compile(
    r"""^error: (?:unrecognized subcommand ['"](?:execpolicy|check)['"]|unexpected argument ['"]--rules['"])""",
    re.IGNORECASE,
)
ERROR_LOCATION = re.compile(r"^--> (.+):([0-9]{1,9}):([0-9]{1,9})$")


class RuleCheckError(ValueError):
    def __init__(self, code, message, *, path=None, line=None):
        super().__init__(message)
        self.code = code
        self.path = path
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


def permission_settings(settings):
    settings = settings.get("permissions", {})
    if not isinstance(settings, dict):
        raise ValueError("expected an object for permissions")
    denies = settings.get("deny", [])
    if not isinstance(denies, list) or not all(isinstance(item, str) for item in denies):
        raise ValueError("expected a list of strings for permissions.deny")
    return settings, set(denies)


def mode(settings, key, unreviewed):
    if key not in settings:
        return None
    value = settings[key]
    if not isinstance(value, str):
        raise ValueError("expected a string for the permission setting")
    return value if value in unreviewed else None


def claude(text):
    settings, denies = permission_settings(parse_settings(text))
    check = Check()
    for command in DENIES:
        if f"Bash({command} *)" in denies or f"Bash({command}:*)" in denies:
            continue
        if f"Bash({command})" in denies:
            check.warnings.append(f"Claude Bash({command}) matches only the bare command. "
                                  f"After owner approval, use Bash({command} *) to cover arguments.")
        check.missing += (command,)
    if value := mode(settings, "defaultMode", ("bypassPermissions",)):
        check.automated["permissions.defaultMode"] = value
    return check


def agy(text):
    settings = parse_settings(text)
    _, denies = permission_settings(settings)
    check = Check(missing=tuple(command for command in DENIES if f"command({command})" not in denies))
    if value := mode(settings, "toolPermission", ("always-proceed",)):
        check.automated["toolPermission"] = value
    return check


def copilot(text):
    settings = parse_settings(text)
    check = Check()
    if value := mode(settings, "defaultPermissionMode", ("allow-all",)):
        check.automated["defaultPermissionMode"] = value
    if value := mode(settings, "defaultMode", ("autopilot",)):
        check.automated["defaultMode"] = value
    return check


def codex_config(text):
    settings = tomllib.loads(text)
    policy = settings.get("approval_policy")
    if isinstance(policy, dict) and isinstance(policy.get("granular"), dict):
        del settings["approval_policy"]
    automated = {}
    for key, values in (
        ("approval_policy", ("never",)),
        ("sandbox_mode", ("danger-full-access",)),
        ("approvals_reviewer", ()),
    ):
        if value := mode(settings, key, values):
            automated[key] = value
    return Check(automated=automated)


def codex_failure(stderr, status, files):
    lines = [line.strip() for line in stderr.decode("utf-8", errors="replace").splitlines()]
    if any(USAGE_ERROR.match(line) for line in lines):
        return RuleCheckError("unverifiable", "Update Codex on PATH to a version that supports execpolicy check --rules.")
    files_by_name = {str(path): path for path in files}
    location = next((match for line in lines if (match := ERROR_LOCATION.fullmatch(line))
                     and match[1] in files_by_name), None)
    file = files_by_name.get(location[1]) if location else None
    line_number = int(location[2]) if location else None
    detail = f"checker exit status {status}"
    # Report only known categories. Codex diagnostics can contain rule values
    # and command examples, both on source excerpt lines and in the error text.
    for line in lines:
        text = line.lower()
        if text.startswith(("error: failed to parse policy at ", "error: failed to read policy at ")):
            file = file or files_by_name.get(line.partition(" at ")[2])
            detail = "policy parse error" if "failed to parse" in text else "could not read a policy file"
        elif text.startswith(("starlark error: error: parse error: tabs are not allowed",
                              "error: parse error: tabs are not allowed")):
            detail = "tabs are not allowed"
        elif text.startswith("error: invalid decision:"):
            detail = "invalid rule decision"
        elif text.startswith("expected example to not match rule"):
            detail = "negative rule example matched"
        elif text.startswith("expected example to match rule"):
            detail = "positive rule example did not match"
    if location:
        detail = f"line {line_number}, column {location[3]}: {detail}"
    return RuleCheckError("unsupported", f"Codex rejected the rules file ({detail}). "
                          "Review the error and correct the rules after owner approval.", path=file, line=line_number)


def permission_file(path):
    target = path.resolve(strict=True)
    stat = paths.regular(target)
    if stat is None:
        raise FileNotFoundError(path)
    return target, stat


def stat_signature(info):
    return info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def codex_rules_snapshot(default):
    directory = default.parent
    entries = []
    try:
        identity = directory.resolve(strict=True), stat_signature(directory.stat())
        with os.scandir(directory) as members:
            for member in members:
                path = directory / member.name
                # Rust splits on the final dot unless it is the first character.
                if member.name == ".rules" or not member.name.endswith(".rules"):
                    continue
                info = member.stat(follow_symlinks=False)
                if stat.S_ISREG(info.st_mode):
                    entries.append((path, stat_signature(info)))
    except FileNotFoundError:
        if directory.is_dir():
            raise RuleCheckError("unverifiable", "The rules directory changed during inspection. Retry doctor.") from None
        raise RuleCheckError("missing_file", "Required rules/default.rules is missing.") from None
    # Rust sorts the collected paths lexically and does not follow file symlinks.
    entries.sort(key=lambda item: os.fsencode(item[0].name))
    if not any(path.name == default.name for path, _ in entries):
        raise RuleCheckError("missing_file", "Required default.rules must be a regular, non-symlink file "
                             "with that exact lowercase name.")
    return identity, entries


@contextmanager
def codex_probe_environment(home):
    effective = paths.identity(home)
    if tempfile.tempdir is not None:
        candidates = [os.fsdecode(tempfile.tempdir)]
    else:
        # gettempdir() tests candidates by creating a file. Select an explicit
        # directory so Codex home overlap is checked before any such write.
        candidates = [os.environ.get(name) for name in ("TMPDIR", "TEMP", "TMP")]
        if os.name == "nt":
            candidates.extend((os.path.expanduser("~/AppData/Local/Temp"),
                               os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "Temp")))
        else:
            candidates.extend(("/tmp", "/var/tmp", "/usr/tmp"))
    root = next((path for candidate in candidates if candidate and (path := Path(candidate).resolve()).is_dir()
                 and os.access(path, os.W_OK | os.X_OK)), None)
    if root is None or paths.identity(root).is_relative_to(effective):
        raise RuleCheckError("unverifiable", "Select a writable temporary directory outside the effective Codex home "
                             "and retry doctor.")
    # Codex can create startup helper aliases even for read-only subcommands.
    try:
        directory = tempfile.TemporaryDirectory(prefix="gongyu-codex-", dir=root)
    except OSError:
        raise RuleCheckError("unverifiable", "Could not create the temporary Codex home. "
                             "Select a writable temporary directory outside the effective Codex home and retry doctor.") from None
    with directory as scratch:
        yield dict(os.environ, CODEX_HOME=scratch)


def codex_has_deny(executable, files, required, argv, env):
    flags = [arg for path in files for arg in ("--rules", str(path))]
    try:
        result = run_policy_check([executable, "execpolicy", "check", *flags, "--", *argv],
                                  env=env, stdin=DEVNULL, capture_output=True, shell=False,
                                  timeout=harnesses.VERSION_TIMEOUT)
    except TimeoutExpired:
        raise RuleCheckError("unverifiable", f"Codex execpolicy check timed out after {harnesses.VERSION_TIMEOUT} seconds. "
                             "Verify that the installed Codex can check the rules file, then retry doctor.") from None
    except OSError:
        raise RuleCheckError("unverifiable", "Could not start Codex execpolicy check. "
                             "Verify that the Codex executable on PATH can run, then retry doctor.") from None
    if result.returncode:
        raise codex_failure(result.stderr, result.returncode, files)
    try:
        report = parse_settings(result.stdout)
    except (ValueError, RecursionError):
        raise RuleCheckError("unverifiable", "Codex execpolicy check returned invalid JSON. "
                             "Verify the installed Codex CLI and retry doctor.") from None
    matches = report.get("matchedRules")
    if report.get("decision") != "forbidden" or not isinstance(matches, list):
        return False
    for match in matches:
        rule = match.get("prefixRuleMatch") if isinstance(match, dict) else None
        if isinstance(rule, dict) and rule.get("decision") == "forbidden":
            prefix = rule.get("matchedPrefix")
            if isinstance(prefix, list) and prefix and prefix == required[:len(prefix)]:
                return True
    return False


def codex_rules(path, executable, discovered):
    before = codex_rules_snapshot(path)
    if executable is None or not os.path.isabs(executable):
        raise RuleCheckError("unverifiable", "Put a Codex executable with execpolicy check support "
                             "in an absolute directory on PATH.")
    try:
        same_executable = discovered and os.path.isabs(discovered) and (
            discovered == executable or os.path.samefile(discovered, executable)
        )
    except OSError:
        same_executable = False
    if not same_executable:
        raise RuleCheckError("unverifiable", "Bare Codex discovery and the checker do not select the same absolute file. "
                             "Remove '.', empty, and relative entries from PATH, or remove the checkout candidate. "
                             "Then rerun doctor.")
    # Windows can route batch files through cmd.exe even when shell=False.
    if os.name == "nt" and executable.lower().endswith((".bat", ".cmd")):
        raise RuleCheckError("unverifiable", "Put the native Codex executable on PATH for a shell-free policy check.")
    files = [file for file, _ in before[1]]
    missing = []
    try:
        with codex_probe_environment(path.parent.parent) as env:
            for command, argv in zip(DENIES, CODEX_PROBES):
                if not codex_has_deny(executable, files, command.split(), argv, env):
                    missing.append(command)
    finally:
        try:
            unchanged = codex_rules_snapshot(path) == before
        except (OSError, RuleCheckError):
            unchanged = False
        if not unchanged:
            raise RuleCheckError("unverifiable", "The rules files or directory changed during the Codex checks. Retry doctor.")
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
        reference = {} if snippet is None else {"snippet": snippet}
        def issue(code, message, *, issue_path=path, **extra):
            issues.append(dict(harness=harness, path=str(issue_path), code=code, message=f"{harness} permissions at {issue_path}: "
                               + message, **extra))

        try:
            check = inspect_file(path)
        except FileNotFoundError:
            issue("missing_file", "Required file is missing.", **reference)
            return
        except RuleCheckError as exc:
            details = {}
            if exc.code in ("unsupported", "missing_file"):
                details["snippet"] = snippet
                if exc.line is not None:
                    details["line"] = exc.line
            issue(exc.code, str(exc), issue_path=exc.path or path, **details)
            return
        except (OSError, ValueError, RuntimeError):
            # Some parser exceptions include source text. Keep user configuration out of the report.
            issue("unreadable_file", "Could not read the supported permission settings or rules.", **reference)
            return
        if check.missing:
            message = "Missing universal denies for " + " and ".join(check.missing) + "."
            if harness == "codex":
                message += " The checker needs a forbidden prefix that covers the command without the sample arguments."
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

    def check_settings(harness, path, parse, snippet=None, *, optional=False):
        def read_settings(file):
            if optional and paths.entry(file) is None:
                return Check()
            try:
                target, _ = permission_file(file)
                return parse(target.read_text(encoding="utf-8-sig"))
            except FileNotFoundError as exc:
                if not optional:
                    raise
                raise ValueError("Existing settings file could not be read") from exc

        check_file(harness, path, read_settings, snippet)

    for harness in scope.harnesses:
        if harness == "claude":
            check_settings(harness, homes.home / ".claude/settings.json", claude, deny_snippet(harness, DENIES))
        elif harness == "codex":
            rules = homes.codex / "rules/default.rules"
            check_file(harness, rules,
                       lambda path: codex_rules(path, harnesses.resolve_executable("codex"), scope.clis["codex"]),
                       deny_snippet(harness, DENIES))
            check_settings(harness, homes.codex / "config.toml", codex_config, optional=True)
        elif harness == "agy":
            check_settings(harness, homes.home / ".gemini/antigravity-cli/settings.json",
                           agy, deny_snippet(harness, DENIES))
        elif harness == "copilot":
            check_settings(harness, homes.copilot / "settings.json", copilot, "{}\n")
        elif harness == "kimi":
            not_inspected[harness] = "Permission settings not inspected."
    return dict(issues=issues, warnings=warnings, not_inspected=not_inspected)
