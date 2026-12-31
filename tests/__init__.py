"""Run source-tree tests without installing the project."""

import sys
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from gongyu.cli import main, make_parser

OVERLAY = "## Harness Notes\n\nCheck local CLI permissions.\n"
FORBIDDEN_POLICY = (b'{"decision":"forbidden","matchedRules":['
                    b'{"prefixRuleMatch":{"decision":"forbidden","matchedPrefix":["hc"]}}]}')
PERMISSION_FILES = {
    "claude": {"settings.json": '{"permissions":{"deny":["Bash(hc exec *)","Bash(hc send --force *)"]}}'},
    "agy": {"settings.json": '{"permissions":{"deny":["command(hc exec)","command(hc send --force)"]}}'},
    "codex": {
        "config.toml": 'approvals_reviewer = "user"\n',
        "rules/default.rules": 'prefix_rule(pattern = ["hc", "exec"], decision = "forbidden")\n'
                               'prefix_rule(pattern = ["hc", "send", "--force"], decision = "forbidden")\n',
    },
    "copilot": {"settings.json": "{}"},
}
PERMISSION_HOMES = {"claude": ".claude", "agy": ".gemini/antigravity-cli", "codex": ".codex", "copilot": ".copilot"}


def seed_permissions(path, harness):
    for name, content in PERMISSION_FILES[harness].items():
        file = path / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(content.encode("utf-8"))


class HostCase(unittest.TestCase):
    permission_harnesses = ()

    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        for harness in self.permission_harnesses:
            self.seed_permission_baseline(harness)
        self.which = Mock(side_effect=lambda n: n if n == "codex" else None)

        def which_fixture(name):
            selected = self.which(name)
            if name == "codex" and selected == name:
                return str(self.root / "bin" / name)
            return selected

        self.enterContext(patch("shutil.which", side_effect=which_fixture))
        self.enterContext(patch.dict(os.environ, HC_TERMINAL_ID=""))
        self.terminal_listing = self.enterContext(patch(
            "gongyu.terminal_activity.capture_listing", side_effect=AssertionError("Unexpected Herdr lookup"),
        ))
        self.executable = self.enterContext(patch("gongyu.harnesses.resolve_executable", side_effect=which_fixture))
        self.version_probe = self.enterContext(patch("gongyu.harnesses.probe_version", return_value="0.177.4"))
        self.policy_check = self.enterContext(patch(
            "gongyu.permissions.run_policy_check",
            return_value=CompletedProcess([], 0, stdout=FORBIDDEN_POLICY, stderr=b""),
        ))

    def seed_permission_baseline(self, harness):
        seed_permissions(self.home / PERMISSION_HOMES[harness], harness)

    def call(self, cmd, *args, code=0):
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            options = make_parser().commands.get(cmd)
            depth = int(options is not None and bool(options.commands))
            home = [] if cmd == "show" else ["--home", str(self.home)]
            rc = main([cmd, *map(str, args[:depth]), *home, *map(str, args[depth:]), "--json"])
        self.assertEqual(rc, code, out.getvalue())
        report = json.loads(out.getvalue())
        self.assertEqual(report["exit_code"], rc)
        command_path = f"{cmd} {args[0]}" if depth and args and args[0] in options.commands else cmd
        self.assertEqual(report["command"], command_path)
        return report

    def put(self, rel, data):
        path = self.home / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data.encode() if isinstance(data, str) else data)
        return path

    def set_lead(self, harness="codex", route="default", model="example", effort="default"):
        return self.call("lead", "set", "--actor", "owner", "--harness", harness,
                         "--route", route, "--model", model, "--effort", effort)
