import io
import json
import os
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing, contextmanager, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path, PureWindowsPath
from subprocess import DEVNULL, CompletedProcess, TimeoutExpired
from types import SimpleNamespace
from unittest.mock import patch

from tests import FORBIDDEN_POLICY, HostCase, OVERLAY, seed_permissions
from gongyu import harnesses, ledger, paths, permissions, ui
from gongyu.cli import main
from gongyu.guidance import quote


REAL_CODEX = harnesses.resolve_executable("codex")
REAL_WHICH = shutil.which
REAL_EXECUTABLE = harnesses.resolve_executable
REAL_VERSION_PROBE = harnesses.probe_version
REAL_POLICY_CHECK = permissions.run_policy_check


class PermissionParserTests(unittest.TestCase):
    def test_claude_recognizes_deny_spellings_and_warns_for_bare_rules(self):
        for suffix in (" *", ":*", ""):
            with self.subTest(suffix=suffix):
                check = permissions.claude(json.dumps({"permissions": {
                    "deny": [f"Bash(hc exec{suffix})", f"Bash(hc send --force{suffix})"],
                    "defaultMode": "auto",
                }}))
                self.assertEqual(check.missing, () if suffix else ("hc exec", "hc send --force"))
                self.assertEqual(check.automated, {})
                self.assertEqual(len(check.warnings), 0 if suffix else 2)
        check = permissions.claude('{"permissions":{"defaultMode":"bypassPermissions"}}')
        self.assertEqual(check.automated, {"permissions.defaultMode": "bypassPermissions"})

    def test_claude_rejects_near_misses_and_checks_only_deny(self):
        check = permissions.claude(json.dumps({"permissions": {
            "deny": ["Bash(hc exec-other *)", "Bash(hc * --force *)", "Bash(hc send --force target *)",
                     "Bash(hc exec:* later)", "Bash(env hc exec *)", "Shell(hc exec *)"],
            "ask": ["Bash(hc exec *)", "Bash(hc send --force *)"],
            "defaultMode": "manual",
        }}))
        self.assertEqual(check.missing, ("hc exec", "hc send --force"))
        self.assertEqual(check.automated, {})

    def test_agy_matches_command_denies(self):
        check = permissions.agy('{"permissions":{"deny":["command(hc exec)","command(hc send --force)"]}}')
        self.assertEqual(check.missing, ())
        check = permissions.agy('{"permissions":{"deny":["command(hc exec *)","command(hc send --force-other)"],'
                                '"allow":["command(hc exec)","command(hc send --force)"]}}')
        self.assertEqual(check.missing, ("hc exec", "hc send --force"))

    def test_agy_detects_top_level_tool_permission(self):
        self.assertEqual(permissions.agy('{"toolPermission":"always-proceed"}').automated,
                         {"toolPermission": "always-proceed"})
        self.assertEqual(permissions.agy('{"permissions":{"toolPermission":"always-proceed"}}').automated, {})

    def test_copilot_checks_agent_and_permission_modes_separately(self):
        for setting, value, flagged in (
            ("defaultPermissionMode", "allow-all", True),
            ("defaultPermissionMode", "autopilot", False),
            ("defaultPermissionMode", "assisted", False),
            ("defaultPermissionMode", "manual", False),
            ("defaultPermissionMode", "allow-all-extra", False),
            ("defaultMode", "autopilot", True),
            ("defaultMode", "interactive", False),
        ):
            with self.subTest(setting=setting, value=value):
                check = permissions.copilot(json.dumps({setting: value}))
                self.assertEqual(check.automated, {setting: value} if flagged else {})
                self.assertEqual(check.missing, ())
        self.assertEqual(permissions.copilot("{}").automated, {})

    def test_json_rejects_malformed_files_and_invalid_checked_fields(self):
        for parser in (permissions.claude, permissions.agy, permissions.copilot):
            for text in ('{"incomplete":', '[]', '{"duplicate":{},"duplicate":{}}', '{"invalid":NaN}'):
                with self.subTest(parser=parser.__name__, text=text), self.assertRaises(ValueError):
                    parser(text)
        for parser, text in (
            (permissions.claude, '{"permissions":{"defaultMode":[]}}'),
            (permissions.agy, '{"permissions":{"deny":[null]}}'),
            (permissions.agy, '{"permissions":[]}'),
            (permissions.agy, '{"toolPermission":true}'),
            (permissions.copilot, '{"defaultPermissionMode":true}'),
            (permissions.copilot, '{"defaultMode":true}'),
        ):
            with self.subTest(parser=parser.__name__, text=text), self.assertRaises(ValueError):
                parser(text)

    def test_codex_config_detects_modes_only_in_shared_top_level(self):
        values = dict(approval_policy="never", sandbox_mode="danger-full-access")
        text = "\n".join(f"{key} = '{value}'" for key, value in values.items())
        self.assertEqual(permissions.codex_config(text).automated, values)
        self.assertEqual(permissions.codex_config("[profiles.example]\n" + text).automated, {})
        self.assertEqual(permissions.codex_config("[approval_policy.granular]\nrules = true").automated, {})
        for reviewer in ("auto_review", "guardian_subagent"):
            self.assertEqual(permissions.codex_config(f'approvals_reviewer = "{reviewer}"').automated, {})
        for text in ("[malformed", "approval_policy = 1", "sandbox_mode = []", "approvals_reviewer = true"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                permissions.codex_config(text)


class PermissionDoctorTests(HostCase):
    approval_target = "permission-mode: codex approval_policy=never"

    def install_codex(self):
        self.seed_permission_baseline("codex")
        self.put(".agents/local/tech-lead.md", OVERLAY)
        self.call("apply", "--harnesses", "codex", "--runtime", "none")
        self.set_lead()

    def grant(self, target, *scope, duration="1h"):
        return self.call("ledger", "decide", "--action", "approve-grant", "--actor", "owner",
                         "--target", target, "--expires-in", duration, "--reason", "Fixture", *scope)

    def test_codex_checks_both_command_vectors_with_resolved_executable(self):
        self.install_codex()
        resolved = str(self.root / "tools with spaces/codex.exe")
        self.which.side_effect = lambda name: resolved if name == "codex" else None
        self.executable.side_effect = None
        self.executable.return_value = resolved
        configured = self.root / "owner Codex config"
        seed_permissions(configured, "codex")
        directory = configured / "rules"
        for name in ("00-first.rules", "z-last.rules", "ignored.RULES", "..rules", ".rules"):
            (directory / name).write_text("# fixture\n", encoding="utf-8")
        (directory / "ignored-directory.rules").mkdir()
        flags = ("--codex-home", configured)
        self.call("apply", *flags)
        self.policy_check.assert_not_called()
        ready = self.call("doctor", "--strict", *flags)
        self.assertTrue(ready["summary"]["converged"])
        self.assertEqual(ready["permissions"]["issues"], [])
        files = [str(directory / name) for name in ("..rules", "00-first.rules", "default.rules", "z-last.rules")]
        prefix = [resolved, "execpolicy", "check", *(arg for file in files for arg in ("--rules", file)), "--"]
        self.assertEqual([entry.args[0] for entry in self.policy_check.call_args_list],
                         [prefix + ["hc", "exec", "x"], prefix + ["hc", "send", "--force", "x", "y"]])
        for entry in self.policy_check.call_args_list:
            options = entry.kwargs
            self.assertEqual(options["stdin"], DEVNULL)
            self.assertTrue(options["capture_output"])
            self.assertFalse(options["shell"])
            self.assertEqual(options["timeout"], harnesses.VERSION_TIMEOUT)
        scratch = Path(self.policy_check.call_args.kwargs["env"]["CODEX_HOME"])
        self.assertNotEqual(scratch, configured)
        self.assertFalse(scratch.exists())

    def test_codex_allow_or_no_match_prints_only_the_missing_deny(self):
        self.install_codex()
        for output in (FORBIDDEN_POLICY.replace(b'"forbidden"', b'"allow"'), b'{"matchedRules":[]}'):
            with self.subTest(output=output):
                self.policy_check.side_effect = [
                    CompletedProcess([], 0, FORBIDDEN_POLICY, b""),
                    CompletedProcess([], 0, output, b""),
                ]
                blocked = self.call("doctor", "--strict", code=1)
                self.assertNotIn("launch_commands", blocked)
                issue, = blocked["permissions"]["issues"]
                self.assertEqual(issue["code"], "missing_deny")
                self.assertEqual(issue["snippet"], permissions.deny_snippet("codex", ("hc send --force",)))

    def test_codex_forbidden_samples_without_sufficient_prefix_report_both_denies(self):
        self.install_codex()
        for matches in (
            [],
            [{"prefixRuleMatch": {"matchedPrefix": ["hc", "exec", "x"], "decision": "forbidden"}}],
            [{"prefixRuleMatch": {"matchedPrefix": ["hc", "exec"], "decision": "allow"}}],
            [{"prefixRuleMatch": {"matchedPrefix": [], "decision": "forbidden"}}],
        ):
            with self.subTest(matches=matches):
                self.policy_check.reset_mock()
                output = json.dumps({"decision": "forbidden", "matchedRules": matches}).encode()
                self.policy_check.return_value = CompletedProcess([], 0, output, b"")
                report = self.call("doctor", "--strict", code=1)
                issue, = report["permissions"]["issues"]
                self.assertEqual(issue["code"], "missing_deny")
                self.assertEqual(issue["snippet"], permissions.deny_snippet("codex", permissions.DENIES))
                self.assertNotIn("launch_commands", report)
                self.assertEqual(self.policy_check.call_count, 2)

    def test_codex_parse_error_reports_diagnostic_and_location_without_excerpt(self):
        self.install_codex()
        file = self.home / ".codex/rules/default.rules"
        stderr = (f"WARNING: unrelated helper warning\nError: failed to parse policy at {file}\n\n"
                  f"Caused by:\n    starlark error: error: Parse error: tabs are not allowed\n"
                  f"     --> {file}:3:21\n      |\n    3 | private source excerpt\n").encode()
        self.policy_check.return_value = CompletedProcess([], 1, b"", stderr)
        issue, = self.call("doctor", "--strict", code=1)["permissions"]["issues"]
        self.assertEqual(issue["code"], "unsupported")
        self.assertEqual(issue["line"], 3)
        self.assertIn("line 3, column 21", issue["message"])
        self.assertIn("tabs are not allowed", issue["message"])
        self.assertNotIn("private source excerpt", str(issue))
        self.assertNotIn("helper warning", str(issue))
        stream = io.StringIO()
        with redirect_stdout(stream):
            self.assertEqual(main(["doctor", "--strict", "--color=never", "--home", str(self.home)]), 1)
        self.assertIn("line 3, column 21", stream.getvalue())
        self.assertIn("Reference form for ", stream.getvalue())

    def test_codex_diagnostic_omits_token_rule_values_and_traceback(self):
        self.install_codex()
        file = self.put(".codex/rules/sibling.rules", "# fixture")
        token = "token=fixture-private-value"
        stderr = (f"Error: failed to parse policy at {file}\n\nCaused by:\n"
                  f"    starlark error: Traceback (most recent call last):\n"
                  f"      * {file}:4, in <module>\n"
                  f"    error: invalid decision: {token} fixture-private-arg\n"
                  f"     --> {file}:4:5\n").encode()
        self.policy_check.return_value = CompletedProcess([], 1, b"", stderr)
        issue, = self.call("doctor", "--strict", code=1)["permissions"]["issues"]
        self.policy_check.assert_called_once()
        self.assertEqual(issue["code"], "unsupported")
        self.assertEqual(issue["path"], str(file))
        self.assertIn("line 4, column 5: invalid rule decision", issue["message"])
        for value in ("fixture-private-value", "fixture-private-arg", "Traceback"):
            self.assertNotIn(value, issue["message"])

    def test_codex_missing_executable_is_unverifiable(self):
        self.install_codex()
        self.which.side_effect = lambda name: None
        issue, = self.call("doctor", "--strict", code=1)["permissions"]["issues"]
        self.assertEqual(issue["code"], "unverifiable")
        self.assertIn("PATH", issue["message"])
        self.policy_check.assert_not_called()

    def test_doctor_does_not_execute_cwd_or_relative_path_codex(self):
        self.install_codex()
        checkout = self.root / "checkout"
        trusted = self.root / "absolute-bin"
        name = "codex.exe" if os.name == "nt" else "codex"
        for directory in (checkout, checkout / "bin", trusted):
            directory.mkdir()
            (directory / name).touch()
            (directory / name).chmod(0o755)
        previous = os.getcwd()
        try:
            os.chdir(checkout)
            with (patch("shutil.which", REAL_WHICH),
                  patch.object(harnesses, "resolve_executable", REAL_EXECUTABLE),
                  patch.dict(os.environ, PATH=os.pathsep.join(("", ".", "bin")), PATHEXT=".EXE;.CMD")):
                issue, = self.call("doctor", "--strict", code=1)["permissions"]["issues"]
                self.assertEqual(issue["code"], "unverifiable")
                self.policy_check.assert_not_called()
                os.environ["PATH"] += os.pathsep + str(trusted)
                report = self.call("doctor", "--strict", code=1)
                issue, = report["permissions"]["issues"]
                self.assertEqual(issue["code"], "unverifiable")
                self.assertIn("relative entries from PATH", issue["message"])
                self.assertNotIn("launch_commands", report)
                stream = io.StringIO()
                with redirect_stdout(stream):
                    self.assertEqual(main(["doctor", "--strict", "--color=never", "--home", str(self.home)]), 1)
                self.assertIn("or remove the checkout candidate", stream.getvalue())
                self.assertNotIn("Launch:", stream.getvalue())
                self.policy_check.assert_not_called()
                (checkout / name).unlink()
                os.environ["PATH"] = str(trusted)
                self.assertTrue(self.call("doctor", "--strict")["summary"]["converged"])
            self.assertEqual([os.path.normcase(entry.args[0][0]) for entry in self.policy_check.call_args_list],
                             [os.path.normcase(trusted / name)] * 2)
        finally:
            os.chdir(previous)

    def test_codex_nonabsolute_resolver_result_is_unverifiable(self):
        self.install_codex()
        self.executable.side_effect = None
        self.executable.return_value = "./codex"
        issue, = self.call("doctor", "--strict", code=1)["permissions"]["issues"]
        self.assertEqual(issue["code"], "unverifiable")
        self.policy_check.assert_not_called()

    def test_windows_codex_batch_file_cannot_run_the_shell_free_check(self):
        with (patch.object(permissions.os, "name", "nt"),
              patch.object(permissions, "codex_rules_snapshot"),
              patch.object(permissions.os.path, "isabs", return_value=True),
              self.assertRaisesRegex(permissions.RuleCheckError, "native Codex executable") as failure):
            permissions.codex_rules("fixture.rules", "codex.cmd", "codex.cmd")
        self.assertEqual(failure.exception.code, "unverifiable")
        self.policy_check.assert_not_called()

    def test_codex_checker_failures_are_unverifiable_with_recovery_guidance(self):
        self.install_codex()
        for outcome, detail in (
            (TimeoutExpired("codex", 5), "timed out after 5 seconds"),
            (OSError("executable missing"), "Could not start"),
            (CompletedProcess([], 0, b"not JSON", b""), "invalid JSON"),
            (CompletedProcess([], 0, b"[]", b""), "invalid JSON"),
            (CompletedProcess([], 2, b"", b"error: unrecognized subcommand 'execpolicy'"), "Update Codex"),
            (CompletedProcess([], 2, b"", b"error: unrecognized subcommand 'check'"), "Update Codex"),
            (CompletedProcess([], 2, b"", b"error: unexpected argument '--rules' found"), "Update Codex"),
        ):
            with self.subTest(detail=detail):
                self.policy_check.reset_mock()
                self.policy_check.side_effect = [outcome]
                report = self.call("doctor", "--strict", code=1)
                issue, = report["permissions"]["issues"]
                self.assertEqual(issue["code"], "unverifiable")
                self.assertIn(detail, issue["message"])
                self.assertNotIn("launch_commands", report)
                self.policy_check.assert_called_once()

    def test_changing_codex_rules_or_directory_membership_are_unverifiable(self):
        self.install_codex()
        sibling = self.put(".codex/rules/sibling.rules", "# fixture")
        for file in (sibling, sibling.with_name("new.rules")):
            with self.subTest(file=file.name):
                def probe(*args, **options):
                    with file.open("ab") as stream:
                        stream.write(b"# edited during check\n")
                    return self.policy_check.return_value

                self.policy_check.side_effect = probe
                issue, = self.call("doctor", "--strict", code=1)["permissions"]["issues"]
                self.assertEqual(issue["code"], "unverifiable")
                self.assertIn("changed during", issue["message"])

    def test_symlinked_codex_default_file_is_ineligible(self):
        if not paths.can_create_symlinks():
            self.skipTest("requires file symlink support")
        self.install_codex()
        default = self.home / ".codex/rules/default.rules"
        target = self.put(".codex/outside.rules", default.read_bytes())
        default.unlink()
        default.symlink_to(target)
        issue, = self.call("doctor", "--strict", code=1)["permissions"]["issues"]
        self.assertEqual(issue["code"], "missing_file")
        self.assertIn("non-symlink", issue["message"])
        self.policy_check.assert_not_called()

    def test_wrong_case_codex_default_file_is_ineligible(self):
        self.install_codex()
        default = self.home / ".codex/rules/default.rules"
        data = default.read_bytes()
        default.unlink()
        default.with_suffix(".RULES").write_bytes(data)
        self.put(".codex/rules/sibling.rules", data)
        issue, = self.call("doctor", "--strict", code=1)["permissions"]["issues"]
        self.assertEqual(issue["code"], "missing_file")
        self.assertIn("exact lowercase name", issue["message"])
        self.policy_check.assert_not_called()

    def test_codex_probe_temp_root_cannot_land_inside_effective_home(self):
        self.install_codex()
        scratch = self.home / ".codex/tmp"
        scratch.mkdir()
        before = scratch.stat().st_mtime_ns
        for cached in (str(scratch), None):
            with (self.subTest(cached=cached), patch.object(tempfile, "tempdir", cached),
                  patch.dict(os.environ, TMPDIR=str(scratch))):
                report = self.call("doctor", "--strict", "--probe-versions", code=1)
                issue, = report["permissions"]["issues"]
                self.assertEqual(issue["code"], "unverifiable")
                self.assertIn("outside", issue["message"])
                self.assertIn("outside", report["clis"]["codex"]["version_error"])
                self.assertEqual(scratch.stat().st_mtime_ns, before)
        self.policy_check.assert_not_called()
        self.version_probe.assert_not_called()

    def test_codex_probe_rejects_case_alias_of_temp_root_inside_home(self):
        self.install_codex()
        scratch = self.home / ".codex/tmp"
        scratch.mkdir()
        alias = self.home / ".CoDeX/tmp"
        if not alias.exists() or not alias.samefile(scratch):
            self.skipTest("requires a case-insensitive temporary filesystem")
        before = scratch.stat().st_mtime_ns
        with patch.object(tempfile, "tempdir", str(alias)):
            report = self.call("doctor", "--strict", "--probe-versions", code=1)
        issue, = report["permissions"]["issues"]
        self.assertEqual(issue["code"], "unverifiable")
        self.assertIn("outside", issue["message"])
        self.assertIn("outside", report["clis"]["codex"]["version_error"])
        self.assertEqual(scratch.stat().st_mtime_ns, before)
        self.policy_check.assert_not_called()
        self.version_probe.assert_not_called()

    @unittest.skipUnless(REAL_CODEX, "requires Codex CLI on PATH")
    def test_real_codex_policy_checker_is_read_only_and_blocks_regressions(self):
        if os.name == "nt" and Path(REAL_CODEX).suffix.lower() in (".bat", ".cmd"):
            self.skipTest("requires native Codex CLI on PATH")
        self.which.side_effect = lambda name: REAL_CODEX if name == "codex" else None
        codex_home = self.root / "owner Codex config"
        seed_permissions(codex_home, "codex")
        rules = codex_home / "rules/default.rules"
        baseline = rules.read_bytes()
        self.put(".agents/local/tech-lead.md", OVERLAY)
        flags = ("--codex-home", codex_home)
        self.call("apply", "--harnesses", "codex", "--runtime", "none", *flags)
        self.set_lead()

        # The configured executable is real, and both the installation and ambient
        # homes are disposable. Keep the rule examples independent of the checkout path.
        home = str(self.home)
        env = dict(HOME=home, USERPROFILE=home, CODEX_HOME=str(codex_home),
                   XDG_CONFIG_HOME=home, XDG_CACHE_HOME=home, XDG_DATA_HOME=home, XDG_STATE_HOME=home)
        with (patch.object(permissions, "run_policy_check", REAL_POLICY_CHECK),
              patch.object(harnesses, "probe_version", REAL_VERSION_PROBE), patch.dict(os.environ, env)):
            for label, content, expected in (
                ("reference baseline", baseline, ()),
                ("tab between tokens", baseline + b'prefix_rule(["git"],\tdecision="allow")\n', ("unsupported",)),
                ("double-slash host path with not_match", baseline +
                 b'host_executable("git", ["//usr/bin/git"])\nprefix_rule(["git","log"], not_match=["/usr/bin/git log"])\n',
                 ("unsupported",)),
                ("named escape", br'prefix_rule(["\N{LATIN SMALL LETTER H}c"], "forbidden")',
                 ("missing_deny", "unsupported")),
                ("surrogate escape", baseline + br'prefix_rule(["git", "\uD800"], "prompt")', ("unsupported",)),
                ("uppercase raw", baseline + b'prefix_rule(["git"], "prompt", justification=R"local")',
                 ("unsupported",)),
                ("ordinary escape accepted by Codex",
                 baseline + br'prefix_rule(["git"], "prompt", justification="slash\\fixture")', ()),
                ("lone carriage return", b"# comment\r" + baseline.rstrip(b"\n").replace(b"\n", b"\r"),
                 ("missing_deny", "unsupported")),
                ("missing second deny", baseline.splitlines()[0] + b"\n", ("missing_deny",)),
            ):
                with self.subTest(label=label):
                    rules.write_bytes(content)
                    before = sorted(p.relative_to(codex_home) for p in codex_home.rglob("*"))
                    report = self.call("doctor", "--strict", *flags, code=int(bool(expected)))
                    issues = report["permissions"]["issues"]
                    if expected:
                        issue, = issues
                        self.assertIn(issue["code"], expected)
                        self.assertNotIn("launch_commands", report)
                    else:
                        self.assertEqual(issues, [])
                    self.assertEqual(rules.read_bytes(), content)
                    self.assertEqual(sorted(p.relative_to(codex_home) for p in codex_home.rglob("*")), before)
            sibling = rules.with_name("sibling.rules")
            rules.write_bytes(baseline)
            sibling.write_text("prefix_rule(", encoding="utf-8")
            issue, = self.call("doctor", "--strict", *flags, code=1)["permissions"]["issues"]
            self.assertEqual(issue["code"], "unsupported")
            self.assertEqual(issue["path"], str(sibling))
            sibling.write_text('prefix_rule(["hc"], "allow")\n', encoding="utf-8")

            def snapshot():
                return {path: (path.stat().st_mtime_ns, path.read_bytes() if path.is_file() else None)
                        for path in (codex_home, *codex_home.rglob("*"))}

            before = snapshot()
            ready = self.call("doctor", "--strict", "--probe-versions", *flags)
            self.assertTrue(ready["summary"]["converged"])
            self.assertIsNotNone(ready["clis"]["codex"]["version"])
            self.assertEqual(snapshot(), before)

    def test_claude_bare_rules_individually_block_until_repaired(self):
        self.which.side_effect = lambda name: name if name == "claude" else None
        self.put(".agents/local/tech-lead.md", OVERLAY)
        self.call("apply", "--harnesses", "claude", "--runtime", "none")
        self.set_lead("claude")
        for command in permissions.DENIES:
            with self.subTest(command=command):
                rules = [f"Bash({prefix}{'' if prefix == command else ' *'})" for prefix in permissions.DENIES]
                self.put(".claude/settings.json", json.dumps({"permissions": {"deny": rules}}))
                blocked = self.call("doctor", "--strict", code=1)["permissions"]
                issue, = blocked["issues"]
                self.assertEqual(issue["code"], "missing_deny")
                self.assertIn(f"Bash({command}) matches only the bare command", blocked["warnings"][0])
                repair, = json.loads(issue["snippet"])["permissions"]["deny"]
                self.assertEqual(repair, f"Bash({command} *)")
                self.put(".claude/settings.json", json.dumps({"permissions": {"deny": [*rules, repair]}}))
                self.assertTrue(self.call("doctor", "--strict")["summary"]["converged"])

    def test_claude_broad_send_deny_explains_reference_spellings_and_callbacks(self):
        self.which.side_effect = lambda name: name if name == "claude" else None
        self.put(".claude/settings.json", '{"permissions":{"deny":["Bash(hc exec *)","Bash(hc send:*)"]}}')
        issue, = self.call("doctor", "--strict", code=1)["permissions"]["issues"]
        self.assertEqual(issue["code"], "missing_deny")
        self.assertIn("reference spellings", issue["message"])
        self.assertIn("blocks worker callbacks", issue["message"])

    def test_doctor_accepts_json_and_toml_bom(self):
        self.install_codex()
        self.which.side_effect = lambda name: name if name in ("codex", "copilot") else None
        self.put(".copilot/settings.json", b'\xef\xbb\xbf{}')
        self.put(".codex/config.toml", b'\xef\xbb\xbfapprovals_reviewer = "user"\n')
        self.call("apply", "--harnesses", "codex,copilot")
        self.assertTrue(self.call("doctor", "--strict")["summary"]["converged"])

    def test_damaged_timestamps_in_the_v2_schema_do_not_authorize(self):
        self.install_codex()
        self.put(".codex/config.toml", 'approval_policy = "never"\n')
        with closing(sqlite3.connect(self.home / ".agents/local/ledger.db")) as db, db:
            for created, expiry in (
                ("2026-12-26T00:00:00.000000Z", "broken"),
                ("2026-12-26T00:00:00.000000Z", "2026-12-27T00:00:00Z"),
                ("2026-12-26T00:00:00.000000Z", "2026-12-28T00:00:00Z"),
                ("2026-12-27T01:00:00.000000Z", "2026-12-28T00:00:00.000000Z"),
                ("2026-00-27T00:00:00.000000Z", "2026-12-28T00:00:00.000000Z"),
                ("2026-12-26T00:00:00+00:00", "2026-12-28T00:00:00.000000Z"),
            ):
                ledger.record_decision(db, None, created, "approve-grant", "owner", "Fixture",
                                       grant_target=self.approval_target, expires_at=expiry)
            self.assertEqual(db.execute("PRAGMA quick_check").fetchone(), ("ok",))
            self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (3,))
        at = datetime(2026, 12, 27, tzinfo=timezone.utc)
        with patch.object(ledger, "now", return_value=at):
            blocked = self.call("doctor", "--strict", code=1)
            self.assertTrue(blocked["ledger"]["valid"])
            self.assertEqual(blocked["ledger"]["active_decisions"], 0)
            self.assertEqual(blocked["permissions"]["issues"][0]["target"], self.approval_target)
            self.grant(self.approval_target)
            self.assertTrue(self.call("doctor", "--strict")["summary"]["converged"])

    def test_attempt_and_binding_grants_do_not_acknowledge_shared_permissions(self):
        self.install_codex()
        self.put(".codex/config.toml", 'approval_policy = "never"\n')
        binding = ("--harness", "codex", "--model", "example", "--role", "code-review")
        attempt = self.call("ledger", "assign", *binding, "--task-id", "fixture", "--effort", "default",
                            "--trust-level", "trusted")["assignment"]["attempt_id"]
        for scope in (("--attempt-id", attempt), binding):
            self.grant(self.approval_target, *scope)
            report = self.call("doctor", "--strict", code=1)
            self.assertEqual(report["permissions"]["issues"][0]["target"], self.approval_target)
        self.grant(self.approval_target)
        self.assertTrue(self.call("doctor", "--strict")["summary"]["converged"])

    def test_damaged_grant_with_only_attempt_scope_still_blocks(self):
        self.install_codex()
        self.put(".codex/config.toml", 'approval_policy = "never"\n')
        attempt = self.call("ledger", "assign", "--harness", "codex", "--model", "example",
                            "--role", "code-review", "--task-id", "fixture", "--effort", "default",
                            "--trust-level", "trusted")["assignment"]["attempt_id"]
        grant = self.grant(self.approval_target, "--attempt-id", attempt)
        with closing(sqlite3.connect(self.home / ".agents/local/ledger.db")) as db, db:
            # Simulate external damage after insertion in this temporary ledger.
            db.execute("DROP TRIGGER immutable_events")
            db.execute("UPDATE events SET binding_id = NULL WHERE id = ?", (grant["decision_id"],))
            self.assertEqual(db.execute("PRAGMA quick_check").fetchone(), ("ok",))
        report = self.call("doctor", "--strict", code=1)
        self.assertTrue(report["ledger"]["valid"])
        self.assertEqual(report["ledger"]["active_decisions"], 1)
        self.assertEqual([issue["target"] for issue in report["permissions"]["issues"]], [self.approval_target])

    def test_non_owner_and_non_grant_rows_cannot_authorize_even_with_tampered_checks(self):
        self.install_codex()
        self.put(".codex/config.toml", 'approval_policy = "never"\nsandbox_mode = "danger-full-access"')
        sandbox_target = "permission-mode: codex sandbox_mode=danger-full-access"
        at = ledger.now()
        before = ledger.timestamp(at - timedelta(minutes=1))
        expiry = ledger.timestamp(at + timedelta(hours=1))
        db_path = self.home / ".agents/local/ledger.db"
        with closing(sqlite3.connect(db_path)) as db, db:
            db.execute("PRAGMA ignore_check_constraints=ON")
            ledger.record_decision(db, None, before, "approve-grant", "tech-lead", "Fixture",
                                   grant_target=self.approval_target, expires_at=expiry)
            ledger.record_decision(db, None, before, "cooldown", "owner", "Fixture", pool_route="code-review",
                                   grant_target=sandbox_target, expires_at=expiry)
        read_database = ledger.read_database

        @contextmanager
        def tampered_checks(path):
            with read_database(path) as db:
                db.execute("PRAGMA ignore_check_constraints=ON")
                yield db

        with patch.object(ledger, "read_database", side_effect=tampered_checks):
            report = self.call("doctor", "--strict", code=1)
        self.assertTrue(report["ledger"]["valid"])
        self.assertEqual(report["ledger"]["active_decisions"], 2)
        self.assertEqual({issue["target"] for issue in report["permissions"]["issues"]},
                         {self.approval_target, sandbox_target})

    def test_ledger_snapshot_error_discards_collected_grants(self):
        self.install_codex()
        self.put(".codex/config.toml", 'approval_policy = "never"\n')
        self.grant(self.approval_target)
        self.assertTrue(self.call("doctor", "--strict")["summary"]["converged"])
        read_database = ledger.read_database

        @contextmanager
        def changed_during_read(path):
            with read_database(path) as db:
                yield db
            raise ValueError("Ledger changed during inspection. Retry the command.")

        with patch.object(ledger, "read_database", side_effect=changed_during_read):
            report = self.call("doctor", "--strict", code=1)
        self.assertFalse(report["ledger"]["valid"])
        self.assertEqual(report["permissions"]["issues"][0]["target"], self.approval_target)

    def test_reviewed_modes_need_no_grants(self):
        self.install_codex()
        self.which.side_effect = lambda name: name
        self.put(".claude/settings.json", '{"permissions":{"defaultMode":"auto",'
                 '"deny":["Bash(hc exec *)","Bash(hc send --force *)"]}}')
        self.put(".copilot/settings.json", '{"defaultPermissionMode":"assisted"}')
        self.call("apply", "--harnesses", "codex,claude,copilot")
        for reviewer in ("auto_review", "guardian_subagent"):
            with self.subTest(reviewer=reviewer):
                self.put(".codex/config.toml", f'approvals_reviewer = "{reviewer}"\n')
                report = self.call("doctor", "--strict")
                self.assertTrue(report["summary"]["converged"])
                self.assertEqual(report["permissions"]["issues"], [])

    def test_each_unreviewed_mode_needs_its_own_grant_and_grants_fold_by_category(self):
        self.install_codex()
        self.put(".codex/config.toml", 'approval_policy = "never"\nsandbox_mode = "danger-full-access"\n')
        sandbox_target = "permission-mode: codex sandbox_mode=danger-full-access"
        self.grant(self.approval_target.replace("mode: ", "mode "), duration="30d")
        report = self.call("doctor", "--strict", code=1)
        self.assertEqual({issue["target"] for issue in report["permissions"]["issues"]},
                         {self.approval_target, sandbox_target})
        self.grant(self.approval_target, duration="30d")
        issue, = self.call("doctor", "--strict", code=1)["permissions"]["issues"]
        self.assertEqual(issue["target"], sandbox_target)
        self.grant(sandbox_target, duration="30d")
        self.assertTrue(self.call("doctor", "--strict")["summary"]["converged"])
        stream = io.StringIO()
        with redirect_stdout(stream):
            self.assertEqual(main(["ledger", "open", "--color=never", "--home", str(self.home)]), 0)
        self.assertIn("permission-mode (2) | expires in", stream.getvalue())

    def test_agy_always_proceed_requires_a_grant(self):
        self.install_codex()
        self.which.side_effect = lambda name: name
        self.put(".gemini/antigravity-cli/settings.json", '{"toolPermission":"always-proceed",'
                 '"permissions":{"deny":["command(hc exec)","command(hc send --force)"]}}')
        self.call("apply", "--harnesses", "codex,agy")
        blocked = self.call("doctor", "--strict", code=1)["permissions"]
        self.assertNotIn("agy", blocked["not_inspected"])
        issue, = blocked["issues"]
        self.assertEqual(issue["code"], "unacknowledged_mode")
        self.assertEqual(issue["target"], "permission-mode: agy toolPermission=always-proceed")
        self.grant(issue["target"])
        self.assertTrue(self.call("doctor", "--strict")["summary"]["converged"])

    def test_codex_config_is_optional_but_must_be_readable_when_present(self):
        self.install_codex()
        config = self.home / ".codex/config.toml"
        config.unlink()
        self.assertTrue(self.call("doctor", "--strict")["summary"]["converged"])

        config.write_text("[not-valid", encoding="utf-8")
        issue, = self.call("doctor", "--strict", code=1)["permissions"]["issues"]
        self.assertEqual((issue["code"], issue["path"]), ("unreadable_file", str(config)))
        self.assertNotIn("snippet", issue)

        original = Path.read_text

        def unreadable(path, *args, **kwargs):
            if path == config:
                raise PermissionError(path)
            return original(path, *args, **kwargs)

        with patch.object(Path, "read_text", unreadable):
            denied, = self.call("doctor", "--strict", code=1)["permissions"]["issues"]
        self.assertEqual(denied, issue)

    def test_permission_issue_paths_use_windows_display_spelling(self):
        home = PureWindowsPath(r"C:\owner home")
        path = str(home / ".claude/settings.json")
        message = f"claude permissions at {path}: Required file is missing."
        report = {"actions": [], "permissions": {"issues": [{"path": path}]}, "issues": [message]}
        view = ui.Display(io.StringIO(), mode="never")
        with (patch.object(ui, "Path", PureWindowsPath), patch.object(ui.os, "sep", "\\"),
              patch.object(ui, "home_path", return_value=home), patch.object(ui, "custom_home", return_value=home)):
            lines = ui.issues(view, SimpleNamespace(verbose=False), report)
        self.assertEqual(lines, [
            "[issue] claude permissions at <home>/.claude/settings.json: Required file is missing.",
        ])

    def test_install_blocking_then_converged_with_printed_snippet(self):
        self.put(".agents/local/tech-lead.md", OVERLAY)
        codex = self.root / "custom codex"
        flags = ("--codex-home", codex)
        codex.mkdir()
        config = codex / "config.toml"
        config.write_bytes(b"")
        self.call("apply", "--harnesses", "codex", "--runtime", "none", *flags)
        self.set_lead()

        blocked = self.call("doctor", "--strict", *flags, code=1)
        self.assertEqual(blocked["summary"]["state"], "needs-attention")
        self.assertEqual(blocked["schema_version"], 4)
        self.assertNotIn("launch_commands", blocked)
        issue, = blocked["permissions"]["issues"]
        rules = codex / "rules/default.rules"
        self.policy_check.assert_not_called()
        self.assertEqual(issue["path"], str(rules))
        self.assertIn(issue["message"], blocked["issues"])
        self.assertFalse(rules.exists())

        rules.parent.mkdir()
        rules.write_bytes(issue["snippet"].encode())
        ready = self.call("doctor", "--strict", *flags)
        self.assertTrue(ready["summary"]["converged"])
        self.assertEqual(ready["permissions"]["issues"], [])
        self.assertEqual(rules.read_text(encoding="utf-8"), issue["snippet"])
        self.assertEqual(config.read_bytes(), b"")

    def test_only_active_exact_grant_unblocks_automated_setting(self):
        self.home = self.root / "owner home"
        self.home.mkdir()
        custom = self.root / "custom copilot"
        seed_permissions(custom, "copilot")
        seed_permissions(self.home / ".codex", "codex")
        config = custom / "settings.json"
        config.write_bytes(b'{"defaultMode":"autopilot"}')
        flags = ("--copilot-home", custom)
        self.which.side_effect = lambda name: name if name in ("codex", "copilot") else None
        self.put(".agents/local/tech-lead.md", OVERLAY)
        self.call("apply", "--harnesses", "codex,copilot", "--runtime", "none", *flags)
        self.set_lead()
        blocked = self.call("doctor", *flags, code=1)
        issue, = blocked["permissions"]["issues"]
        target = "permission-mode: copilot defaultMode=autopilot"
        self.assertEqual(issue["target"], target)
        self.assertEqual(issue["path"], str(config))
        self.assertEqual(issue["code"], "unacknowledged_mode")
        command = ('gongyu ledger decide --action approve-grant --actor owner '
                   f'--target "{target}" --expires-in <dur> --reason "<why>" --home {quote(str(self.home))}')
        self.assertEqual(issue["command"], command)
        stream = io.StringIO()
        with redirect_stdout(stream):
            self.assertEqual(main(["doctor", "--strict", "--color=never", "--home", str(self.home),
                                   "--copilot-home", str(custom)]), 1)
        self.assertIn(command, stream.getvalue().splitlines())

        at = datetime(2026, 12, 27, tzinfo=timezone.utc)
        selector = ("--action", "approve-grant", "--actor", "owner", "--expires-in", "1m", "--reason", "Fixture")
        with patch.object(ledger, "now", return_value=at):
            self.call("ledger", "decide", *selector, "--target", target + "-wrong")
            self.call("doctor", "--strict", *flags, code=1)
            grant = self.call("ledger", "decide", *selector, "--target", target)
            self.assertTrue(self.call("doctor", "--strict", *flags)["summary"]["converged"])
        with patch.object(ledger, "now", return_value=at + timedelta(minutes=1)):
            self.call("doctor", "--strict", *flags, code=1)
        with patch.object(ledger, "now", return_value=at + timedelta(seconds=1)):
            self.call("ledger", "decide", "--action", "revoke", "--actor", "owner",
                      "--decision-id", grant["decision_id"], "--reason", "Fixture")
            self.call("doctor", "--strict", *flags, code=1)
        self.assertEqual(config.read_bytes(), b'{"defaultMode":"autopilot"}')

    def test_selection_and_missing_files_and_verbose_limits(self):
        self.which.side_effect = lambda name: name
        seed_permissions(self.home / ".codex", "codex")
        self.put(".claude/settings.json", '{"permissions":{"deny":"private setting"}}')
        self.put(".agents/local/tech-lead.md", OVERLAY)
        self.call("apply", "--harnesses", "codex,claude,agy,copilot,kimi", "--runtime", "none")
        self.set_lead()
        checks = self.call("doctor", "--strict", code=1)["permissions"]
        self.assertEqual({(issue["harness"], issue["code"]) for issue in checks["issues"]},
                         {("claude", "unreadable_file"), ("agy", "missing_file"), ("copilot", "missing_file")})
        self.assertNotIn("private setting", str(checks))
        self.assertEqual(set(checks["not_inspected"]), {"kimi"})
        for extra in ([], ["-v"]):
            stream = io.StringIO()
            with redirect_stdout(stream):
                self.assertEqual(main(["doctor", "--color=never", "--home", str(self.home), *extra]), 1)
            self.assertEqual("kimi: Permission settings not inspected." in stream.getvalue(), bool(extra))
            self.assertIn('      "Bash(hc exec *)",', stream.getvalue().splitlines())
            self.assertIn("After owner approval", stream.getvalue())
        self.call("apply", "--harnesses", "codex")
        self.assertEqual(self.call("doctor", "--strict")["permissions"],
                         {"issues": [], "warnings": [], "not_inspected": {}})

    def test_ambient_codex_and_copilot_homes_are_used(self):
        self.which.side_effect = lambda name: name if name in ("codex", "copilot") else None
        codex, copilot = self.root / "codex", self.root / "copilot"
        seed_permissions(codex, "codex")
        seed_permissions(copilot, "copilot")
        (codex / "config.toml").write_bytes(b'approval_policy = "never"\n')
        (copilot / "settings.json").write_bytes(b'{"defaultPermissionMode":"allow-all"}')
        with patch.object(Path, "home", return_value=self.home), patch.dict(
            os.environ, CODEX_HOME=str(codex), COPILOT_HOME=str(copilot)
        ):
            stream = io.StringIO()
            with redirect_stdout(stream):
                self.assertEqual(main(["doctor", "--harnesses", "codex,copilot", "--runtime", "none", "--json"]), 1)
        issues = json.loads(stream.getvalue())["permissions"]["issues"]
        self.assertEqual({issue["path"] for issue in issues},
                         {str(codex / "config.toml"), str(copilot / "settings.json")})
        self.assertTrue(all(issue["code"] == "unacknowledged_mode" for issue in issues))
