"""Describe the supported harnesses and observe CLI versions for new assignments."""

import os
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import Future, wait
from dataclasses import dataclass
from threading import Thread


@dataclass(frozen=True)
class Lead:
    argv: tuple[str, ...]
    effort: str


@dataclass(frozen=True)
class Harness:
    key: str
    version_pattern: re.Pattern[bytes]
    lead: Lead | None = None
    worker_guard_argv: tuple[str, ...] = ()
    nested_delegation: bool = False
    hc_lifecycle: bool = False


VERSION = (rb"v?([0-9]+\.[0-9]+\.[0-9]+"
           rb"(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"
           rb"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?)")
HC_DENIES = ("hc exec", "hc send --force")
CLAUDE_AGENT_DENY = ("--disallowedTools", "Agent")
# Lets the owner switch a running lead to bypassPermissions with Shift+Tab. Leads only; workers never get it.
CLAUDE_LEAD_BYPASS_SWITCH = "--allow-dangerously-skip-permissions"
COPILOT_AGENT_EXCLUSION = "--excluded-tools=task,run_dynamic_workflow,dynamic_workflows_manage"
COPILOT_HC_DENIES = tuple(f"--deny-tool=shell({command}:*)" for command in HC_DENIES)
REGISTRY = {harness.key: harness for harness in (
    Harness("claude", re.compile(VERSION + rb" \(Claude Code\)"),
            Lead(("--agent", "tech-lead", *CLAUDE_AGENT_DENY, CLAUDE_LEAD_BYPASS_SWITCH, "--model"), "--effort {}"),
            (*CLAUDE_AGENT_DENY, *(f"Bash({command} *)" for command in HC_DENIES)),
            nested_delegation=True, hc_lifecycle=True),
    Harness("agy", re.compile(VERSION),
            Lead(("--agent", "tech-lead", "--model"), "--effort {}")),
    Harness("codex", re.compile(rb"codex-cli " + VERSION),
            Lead(("--no-daemon", "-p", "tech-lead", "-m"), "-c model_reasoning_effort={}")),
    Harness("copilot", re.compile(rb"GitHub Copilot CLI " + VERSION + rb"\.?"),
            Lead(("--agent", "tech-lead", COPILOT_AGENT_EXCLUSION, *COPILOT_HC_DENIES, "--model"), "--reasoning-effort {}"),
            (COPILOT_AGENT_EXCLUSION, *COPILOT_HC_DENIES),
            nested_delegation=True, hc_lifecycle=True),
    Harness("kimi", re.compile(VERSION)),
)}
LEAD_HARNESSES = tuple(key for key, harness in REGISTRY.items() if harness.lead is not None)
WORKER_PERMISSION_MODES = {"claude": ("manual", "acceptEdits", "auto"), "agy": ("accept-edits", "auto", "inherit")}
DEFAULT_WORKER_PERMISSION_MODES = {"claude": "auto", "agy": "auto"}
# These lists mirror the versioned help excerpts in tests/fixtures.
EFFORT_LEVELS = {
    "claude": ("low", "medium", "high", "xhigh", "max"),
    "agy": ("none", "low", "medium", "high", "xhigh", "max"),
    "copilot": ("none", "minimal", "low", "medium", "high", "xhigh", "max"),
}
EFFORT_HELP = ("Use default for the harness default. Run gongyu harness list -v for captured choices. "
               "For Kimi this is the expected configuration value. Verify the displayed effort before scoring.")
VERSION_TIMEOUT = 5
VERSION_OUTPUT_LIMIT = 4096


class VersionProbeError(ValueError):
    pass


def effort_choices(harness):
    levels = EFFORT_LEVELS.get(harness)
    return ["default", *levels] if levels else None


def effort_warning(harness, effort):
    choices = effort_choices(harness)
    if choices is not None and effort not in choices:
        return f"{harness} effort {effort!r} is absent from captured help. Known choices: {', '.join(choices)}."
    return None


def effort_argv(harness, effort):
    lead = REGISTRY[harness].lead
    return lead.effort.format(effort).split() if lead and effort != "default" else []


def lead_argv(harness, model, effort):
    lead = REGISTRY[harness].lead
    if lead is None:
        raise ValueError(f"{harness} is worker-only")
    return [harness, *lead.argv, model, *effort_argv(harness, effort)]


def worker_argv(harness, model, effort, permission_mode=None):
    guards = REGISTRY[harness].worker_guard_argv
    options = effort_argv(harness, effort)
    if permission_mode is None:
        permission_mode = DEFAULT_WORKER_PERMISSION_MODES.get(harness)
    if harness == "claude":
        return [harness, "--model", model, *options, "--permission-mode", permission_mode, *guards]
    if harness == "agy":
        mode = [] if permission_mode == "inherit" else ["--mode", permission_mode]
        return [harness, "--model", model, *options, *mode]
    if harness == "codex":
        return [harness, "--no-daemon", "-m", model, *options]
    if harness == "copilot":
        exclusion, *denies = guards
        return [harness, exclusion, "--model", model, *options, "--mode", "interactive", *denies]
    return [harness, "--yolo", "-m", model]


def parse_version(key, stdout):
    lines = stdout.replace(b"\r\n", b"\n").replace(b"\r", b"\n").split(b"\n")
    first = next((line.strip(b" \t") for line in lines if line.strip(b" \t")), b"")
    match = REGISTRY[key].version_pattern.fullmatch(first)
    return match[1].decode("ascii") if match else None


def resolve_executable(key):
    directories = [part for part in os.get_exec_path() if os.path.isabs(part)]
    if os.name != "nt":
        return shutil.which(key, path=os.pathsep.join(directories))

    # Bare names can search the current directory on Windows even with an explicit PATH.
    # Qualified names avoid that search. Python 3.11 also needs the suffix explicitly.
    suffixes = ("",)
    if sys.version_info < (3, 12):
        pathext = os.environ.get("PATHEXT") or ".COM;.EXE;.BAT;.CMD;.VBS;.JS;.WS;.MSC"
        suffixes = tuple(ext for ext in pathext.split(os.pathsep) if ext)
    return next((path for directory in directories for suffix in suffixes
                 if (path := shutil.which(os.path.join(directory, key + suffix)))), None)


def capture_version(argv, *, env=None):
    """Read a bounded stdout prefix and discard any remaining output before waiting."""
    proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            shell=False, env=env)
    deadline = time.monotonic() + VERSION_TIMEOUT
    output = Future()

    def read_stdout():
        try:
            with proc.stdout as stream:
                prefix = stream.read(VERSION_OUTPUT_LIMIT + 1)
                if len(prefix) > VERSION_OUTPUT_LIMIT:
                    # Keep complete lines only if the capture ends partway through a line.
                    prefix = prefix[:VERSION_OUTPUT_LIMIT]
                    end = max(prefix.rfind(b"\r"), prefix.rfind(b"\n"))
                    prefix = prefix[:end + 1]
                    while stream.read(VERSION_OUTPUT_LIMIT):
                        pass
            output.set_result(prefix)
        except Exception as exc:
            output.set_exception(exc)

    try:
        # The reader owns stdout so inherited handles cannot stall timeout cleanup.
        Thread(target=read_stdout, daemon=True).start()
        completed, _ = wait((output,), timeout=max(0, deadline - time.monotonic()))
        if not completed:
            raise subprocess.TimeoutExpired(argv, VERSION_TIMEOUT)
        try:
            stdout = output.result()
        except Exception as exc:
            raise VersionProbeError("could not read probe output") from exc
        return proc.wait(timeout=max(0, deadline - time.monotonic())), stdout
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def probe_version(key, *, env=None):
    try:
        executable = resolve_executable(key)
        if executable is None or (env is not None and not os.path.isabs(executable)):
            raise VersionProbeError("executable not found on PATH")
        argv = [executable, "--version"]
        status, stdout = capture_version(argv) if env is None else capture_version(argv, env=env)
    except subprocess.TimeoutExpired as exc:
        raise VersionProbeError(f"probe timed out after {VERSION_TIMEOUT} seconds") from exc
    except OSError as exc:
        raise VersionProbeError("could not run the executable") from exc
    if status:
        raise VersionProbeError(f"probe returned exit status {status}")
    version = parse_version(key, stdout)
    if version is None:
        raise VersionProbeError("unrecognized version output")
    return version
