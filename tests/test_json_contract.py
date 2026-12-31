import ast
import io
import json
import os
import re
import sqlite3
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from unittest.mock import patch

from gongyu import __version__, assets, ledger
from gongyu.cli import main
from gongyu.guidance import quote
from tests import HostCase, ROOT


class JsonContractTests(HostCase):
    permission_harnesses = ("codex",)

    def exercise(self):
        command_reports = {}

        def capture(key, *args, code=0):
            report = self.call(*args, code=code)
            if key.startswith(("doctor", "apply")) or key in ("uninstall", "show asset"):
                # Host details, file paths and the human plan vary by platform. Their fields and
                # behavior have dedicated tests. Snapshot the stable parts of these reports.
                for field in ("host", "clis", "actions", "next", "content", "runtime_session", "launch_commands"):
                    report.pop(field, None)
            command_reports[key] = report
            return report

        scope = ("--harnesses", "codex", "--runtime", "none")
        capture("doctor", "doctor", *scope)
        capture("doctor strict", "doctor", "--strict", *scope, code=1)
        capture("apply check", "apply", "--check", *scope, code=1)
        capture("show list", "show")
        capture("show asset", "show", "docs/json.md")
        capture("show error", "show", "invalid-asset", code=2)
        capture("uninstall", "uninstall", "--dry-run")
        capture("uninstall error", "uninstall", "--home", "relative", code=2)
        capture("status missing", "status")
        capture("log missing", "log")
        capture("role list", "role", "list")
        capture("capability list", "capability", "list")
        capture("harness list", "harness", "list")

        capture("apply", "apply", *scope)
        capture("apply dry-run existing ledger", "apply", "--dry-run", *scope)
        capture("apply check existing ledger", "apply", "--check", *scope)
        with patch.object(sqlite3, "sqlite_version_info", (3, 26, 0)):
            capture("apply existing ledger old sqlite", "apply", *scope)
        lead = ("--harness", "codex", "--route", "default", "--model", "example", "--effort", "high")
        capture("lead refusal", "lead", "set", *lead, "--actor", "tech-lead", code=2)
        capture("lead set", "lead", "set", *lead, "--actor", "owner")
        capture("lead list", "lead", "list")
        capture("worker list", "worker", "list")
        capture("agent show", "agent", "show", "--harness", "codex", "--model", "example")
        self.put(".agents/local/tech-lead.md", "## Active Matrix\n")
        capture("doctor strict legacy overlay", "doctor", "--strict", code=1)
        self.put(".agents/local/tech-lead.md", "## Owner-Approved Deviations\n### Decision\n- Scope and date.\n")
        self.call("apply")
        capture("doctor strict ready", "doctor", "--strict")
        capture("acceptance add", "acceptance", "add", "--harness", "codex",
                "--launch-mode", "worker", "--result", "pass", "--report", "drill.md")
        capture("acceptance list", "acceptance", "list")
        probed = self.call("doctor", "--probe-versions", "--strict")
        command_reports["doctor probed acceptances"] = {
            "clis": {name: {key: info[key] for key in ("acceptances", "current_route", "route_verified", "route_hint")}
                     for name, info in probed["clis"].items()
                     if "acceptances" in info}, "version": probed["version"], "schema_version": probed["schema_version"]}

        self.put(".agents/local/tech-lead.md",
                 "## Herdr Templates & Delegation\nDelegation override: DISABLED\n\n"
                 "## Owner-Approved Deviations\n- 2026-01-01 scope A.\n\n"
                 "Dated approval in paragraph form.\n")
        self.call("apply")
        capture("doctor strict overlay warnings", "doctor", "--strict")
        capture("lead remove", "lead", "remove", "--harness", "codex", "--actor", "owner")
        capture("doctor strict unset lead", "doctor", "--strict", code=1)
        capture("role add", "role", "add", "custom", "--definition", "Review contracts",
                "--verification", "Run contract checks")
        capture("capability add", "capability", "add", "evidence", "--description", "Read evidence")
        capture("harness set", "harness", "set", "--harness", "codex", "--route", "edge", "--capability", "evidence")
        assign = ("assign", "--task-id", "task", "--attempt-id", "attempt", "--role", "custom",
                  "--harness", "codex", "--model", "example", "--effort", "default", "--trust-level", "trusted")
        capture("assign", *assign)
        capture("assign error", *assign, "--role", "implementatio", "--attempt-id", "bad", code=2)
        capture("note set", "note", "set", "--harness", "codex", "--note", "Check test output")
        capture("note list", "note", "list")
        plain_status = capture("status", "status")
        self.assertNotIn("terminal", plain_status["assignments"][0])
        with patch.dict(os.environ, HC_TERMINAL_ID=""):
            terminal_status = self.call("status", "--terminals")
        terminal = terminal_status["assignments"][0].pop("terminal")
        self.assertEqual(terminal, {
            "lookup": "unavailable", "address": None, "parent": None, "state": None,
            "status": None, "exit_code": None, "reason": None, "error": "outside_herdr",
        })
        self.assertEqual(terminal_status, plain_status)
        capture("note remove", "note", "remove", "--harness", "codex")
        capture("agent remove error", "agent", "remove", "--actor", "owner", "--reason", "Withdrawn",
                "--harness", "codex", "--model", "example", "--route", "edge", "--effort", "default", code=1)
        capture("assess", "assess", "--attempt-id", "attempt", "--outcome", "pass",
                "--scope-clean", "true")
        capture("cooldown add", "cooldown", "add", "--actor", "tech-lead",
                "--scope", "agent",
                "--harness", "codex", "--model", "example", "--route", "edge", "--effort", "default",
                "--expires-in", "1h", "--reason", "Rate limit")
        capture("cooldown list", "cooldown", "list")
        capture("grant list", "grant", "list")
        capture("matrix", "matrix", "--capability", "evidence")
        capture("log", "log")
        capture("agent remove", "agent", "remove", "--actor", "owner", "--reason", "Withdrawn",
                "--harness", "codex", "--model", "example", "--route", "edge", "--effort", "default")

        # Confirm nested usage failures use the leaf help topic.
        with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()):
            code = main(["capability", "add", "--json"])
        self.assertEqual(code, 2)
        error = json.loads(out.getvalue())
        # argparse wording can vary by Python version.
        error["error"]["message"] = "<parser-message>"
        command_reports["nested usage error"] = error
        return command_reports

    def normalized_reports(self):
        with patch.object(ledger, "now", return_value=datetime(2026, 1, 1, tzinfo=timezone.utc)):
            reports = self.exercise()
        reports["agent remove"]["archive"] = "<verified-archive>"
        for report in reports.values():
            report["version"] = "<release>" if report["version"] == __version__ else report["version"]
            if "next" in report:
                report["next"] = report["next"].replace(quote(str(self.home)), "<home>")
            if "error" in report:
                hint = report["error"]["hint"]
                if "overlay" in report:
                    overlay = report["overlay"]["path"]
                    hint = hint.replace(overlay, overlay.replace(str(self.home), "<home>").replace("\\", "/"))
                report["error"]["hint"] = hint.replace(quote(str(self.home)), "<home>")
            if "overlay" in report:
                report["overlay"]["path"] = report["overlay"]["path"].replace(str(self.home), "<home>").replace("\\", "/")
            for suggestion in report.get("legacy_suggestions", []):
                suggestion["path"] = suggestion["path"].replace(str(self.home), "<home>").replace("\\", "/")
        return reports

    def assert_contract(self, expected, actual):
        if isinstance(expected, dict):
            for key, value in expected.items():
                self.assertIn(key, actual)
                self.assert_contract(value, actual[key])
        elif isinstance(expected, list):
            self.assertEqual(len(expected), len(actual))
            for value, item in zip(expected, actual):
                self.assert_contract(value, item)
        else:
            self.assertIs(type(actual), type(expected))
            self.assertEqual(expected, actual)

    def test_release_smoke_expects_the_current_schema_version(self):
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(["show", "docs/setup.md", "--json"]), 0)
        schema = json.loads(out.getvalue())["schema_version"]
        path = ROOT / ".github/workflows/release.yml"
        if not path.is_file() and not (ROOT / ".git").exists():
            self.skipTest("Source distributions do not include the release workflow.")
        self.assertRegex(path.read_text(encoding="utf-8"), rf'(?<!\d){schema}, "show", version, 0\b')

    def test_documented_error_codes_match_ledger_error_calls(self):
        source = (ROOT / "src/gongyu/ledger.py").read_text(encoding="utf-8")
        emitted = set()
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "LedgerError":
                code = node.args[0]
                branches = (code.body, code.orelse) if isinstance(code, ast.IfExp) else (code,)
                for branch in branches:
                    self.assertIsInstance(branch, ast.Constant, "Use explicit LedgerError code strings")
                    self.assertIsInstance(branch.value, str)
                    emitted.add(branch.value)
        reference = assets.read("docs/json.md").decode("utf-8")
        table = reference.split("### Error Codes", 1)[1].split("## Installation", 1)[0]
        documented = set()
        for line in table.splitlines():
            if line.startswith(("| 1 |", "| 2 |")):
                documented.update(re.findall(r"`([a-z_]+)`", line.split("|")[2]))
        cli_only = {"invalid_usage", "unknown_asset", "io_error", "database_error", "operation_failed",
                    "not_converged", "pending_changes"}
        self.assertFalse(emitted & cli_only)
        self.assertEqual(documented, emitted | cli_only)

    def test_command_reports_match_v5_golden(self):
        fixture = ROOT / "tests/fixtures/json-v5.json"
        expected = json.loads(fixture.read_text(encoding="utf-8"))
        actual = self.normalized_reports()
        self.assertTrue(all(report["schema_version"] == 5 for report in actual.values()))
        self.assertEqual(expected.keys(), actual.keys())
        for command, report in expected.items():
            with self.subTest(command=command):
                self.assert_contract(report, actual[command])
                self.assertNotIn('subcommand', actual[command])

    def test_json_is_one_compact_line_for_read_write_and_error(self):
        for argv, command, code in (
                (["capability", "list"], "capability list", 0),
                (["grant", "add", "--target", "Exact operation \u03a9", "--expires-in", "1h",
                  "--actor", "owner", "--reason", "Approved"], "grant add", 0),
                (["uninstall", "--unknown"], "uninstall", 2)):
            with self.subTest(argv=argv), redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
                self.assertEqual(main([*argv, "--home", str(self.home), "--json"]), code)
                raw = out.getvalue()
                report = json.loads(raw)
                self.assertEqual(raw, json.dumps(report, ensure_ascii=True, separators=(",", ":")) + "\n")
                self.assertEqual(report["command"], command)
                self.assertEqual(report["schema_version"], 5)
                self.assertEqual(report["exit_code"], code)
                self.assertEqual(err.getvalue(), "")
                self.assertNotIn('subcommand', report)
                self.assertNotIn("next", report)
                if code:
                    self.assertEqual(report.keys(), {"schema_version", "command", "version", "exit_code", "error"})
                    self.assertEqual(report["error"].keys(), {"code", "message", "hint"})

    def test_removed_color_option_in_any_position(self):
        cases = ((["--color=auto", "status"], "status"), (["--color", "always", "grant", "list"], "grant list"),
                 (["grant", "--color=never", "list"], "grant list"), (["status", "--color", "unknown"], "status"),
                 (["ledger", "open", "--color"], "ledger open"), (["status", "--", "--color"], "status"))
        with patch("gongyu.cli.run") as dispatch:
            for argv, path in cases:
                for json_before in (True, False):
                    with self.subTest(argv=argv, json_before=json_before), redirect_stdout(io.StringIO()) as out:
                        command = ["--json", *argv] if json_before else [*argv, "--json"]
                        self.assertEqual(main(command), 2)
                        report = json.loads(out.getvalue())
                        self.assertEqual(report["command"], path)
                        error = report["error"]
                        self.assertEqual(error["code"], "invalid_usage")
                        self.assertEqual(error["hint"], "Use --no-color.")
            with redirect_stderr(io.StringIO()) as err:
                self.assertEqual(main(["status", "--color"]), 2)
                self.assertIn("hint: Use --no-color.", err.getvalue())
            dispatch.assert_not_called()

    def test_root_help_groups(self):
        with redirect_stdout(io.StringIO()) as out, self.assertRaises(SystemExit) as stop:
            main(["--help"])
        self.assertEqual(stop.exception.code, 0)
        labels = {
            "Daily": "status, matrix, assign, assess, log, worktree",
            "Decisions": "grant, cooldown, binding, agent",
            "Settings": "harness, acceptance, lead, worker, note, role, capability",
            "Install": "doctor, apply, uninstall, show",
        }
        for section, names in labels.items():
            self.assertRegex(out.getvalue(), rf"(?m)^ +{section} +{names}$")

    def test_legacy_commands_return_migration_hints_without_dispatching(self):
        commands = {
            "ledger open": "status",
            "ledger assign": "assign",
            "ledger assess": "assess",
            "ledger matrix": "matrix",
            "ledger log": "log",
            "ledger agent": "agent show",
            "ledger remove-agent": "agent remove",
            "ledger note": "note",
            "ledger note list": "note list",
            "ledger note set": "note set",
            "ledger note clear": "note remove",
            "ledger acceptance": "acceptance",
            "ledger acceptance list": "acceptance list",
            "ledger acceptance record": "acceptance add",
            "ledger role": "role",
            "ledger role list": "role list",
            "ledger role add": "role add",
            "ledger decide": "grant, gongyu cooldown, or gongyu binding",
            "ledger decide --action unknown": "grant, gongyu cooldown, or gongyu binding",
            "ledger decide --action approve-grant": "grant add",
            "ledger decide --action=cooldown": "cooldown add",
            "ledger decide --action revoke": "grant revoke or gongyu cooldown revoke, according to the decision kind",
            "ledger decide --action promote-primary": "binding promote",
            "ledger decide --action clear-primary": "binding clear-primary",
            "ledger decide --action retire": "binding retire",
            "ledger decide --action retest": "binding retest",
            "config show": "harness list, gongyu lead list, and gongyu worker list",
            "config route": "harness set",
            "config capabilities": "harness set",
            "config lead": "lead",
            "config lead add": "lead set",
            "config lead remove": "lead remove",
            "config worker": "worker",
            "config worker add": "worker add",
            "config worker remove": "worker remove",
            "config capability": "capability",
            "config capability list": "capability list",
            "config capability add": "capability add",
        }
        with patch("gongyu.cli.run") as dispatch:
            for old, current in commands.items():
                with self.subTest(old=old), redirect_stdout(io.StringIO()) as out:
                    self.assertEqual(main([*old.split(), "--home", str(self.home), "--json", "--help"]), 2)
                    report = json.loads(out.getvalue())
                    self.assertEqual(report["error"]["code"], "invalid_usage")
                    self.assertEqual(report["error"]["hint"], f"Use gongyu {current}.")
            dispatch.assert_not_called()
        for group in ("ledger", "config"):
            with self.subTest(group=group), redirect_stderr(io.StringIO()) as err:
                self.assertEqual(main([group]), 2)
                self.assertIn("gongyu --help", err.getvalue())

    def test_legacy_hint_with_output_options_before_the_command_or_operation(self):
        cases = (
            (["ledger", "--json", "open"], "ledger", "open", "status"),
            (["ledger", "--home", str(self.home), "open", "--json"], "ledger", "open", "status"),
            (["--json", "--home", str(self.home), "ledger", "open"], "ledger", "open", "status"),
            (["--no-color", "config", "--home=" + str(self.home), "lead", "--json", "add"],
             "config", "lead add", "lead set"),
            (["ledger", "decide", "--reason", "--json", "--action", "retire", "--json"],
             "ledger", "decide", "binding retire"),
            (["config", "--no-color", "show", "--json"],
             "config", "show", "harness list, gongyu lead list, and gongyu worker list"),
            (["--home", "ledger", "config", "--json", "route"], "config", "route", "harness set"),
        )
        with patch("gongyu.cli.run") as dispatch:
            for argv, command, subcommand, replacement in cases:
                with self.subTest(argv=argv), redirect_stdout(io.StringIO()) as out:
                    self.assertEqual(main(argv), 2)
                    report = json.loads(out.getvalue())
                    self.assertEqual(report["command"], f"{command} {subcommand}")
                    self.assertNotIn('subcommand', report)
                    self.assertEqual(report["error"]["code"], "invalid_usage")
                    self.assertEqual(report["error"]["hint"], f"Use gongyu {replacement}.")
            dispatch.assert_not_called()

    def test_legacy_hint_is_json_even_when_json_token_is_a_value(self):
        cases = (
            (["ledger", "--home", "--json", "open"], "status"),
            (["--home", "--json", "ledger", "open"], "status"),
            (["ledger", "decide", "--action", "retire", "--reason", "--json"], "binding retire"),
            (["ledger", "decide", "--action", "retire", "--reason", "--action", "--", "--json"], "binding retire"),
            (["ledger", "matrix", "--capability", "--json"], "matrix"),
            (["config", "capabilities", "--set", "--json"], "harness set"),
        )
        with patch("gongyu.cli.run") as dispatch:
            for argv, replacement in cases:
                with self.subTest(argv=argv), redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
                    self.assertEqual(main(argv), 2)
                    self.assertEqual(err.getvalue(), "")
                    self.assertEqual(json.loads(out.getvalue())["error"]["hint"], f"Use gongyu {replacement}.")
            dispatch.assert_not_called()
