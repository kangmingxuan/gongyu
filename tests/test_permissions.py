import io
import json
import os
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from tests import HostCase, OVERLAY, seed_permissions
from gongyu import ledger, permissions
from gongyu.cli import main
from gongyu.guidance import quote


class PermissionParserTests(unittest.TestCase):
    def test_claude_recognizes_deny_spellings_and_warns_for_bare_rules(self):
        for suffix in (" *", ":*", ""):
            with self.subTest(suffix=suffix):
                check = permissions.claude(json.dumps({"permissions": {
                    "deny": [f"Bash(hc exec{suffix})", f"Bash(hc send --force{suffix})"],
                    "defaultMode": "auto",
                }}))
                self.assertEqual(check.missing, ())
                self.assertEqual(check.automated, {"permissions.defaultMode": "auto"})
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

    def test_copilot_detects_each_automated_mode(self):
        for mode in ("allow-all", "autopilot", "assisted", "manual", "allow-all-extra"):
            with self.subTest(mode=mode):
                check = permissions.copilot(json.dumps({"defaultPermissionMode": mode}))
                expected = {} if mode in ("manual", "allow-all-extra") else {"defaultPermissionMode": mode}
                self.assertEqual(check.automated, expected)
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
            (permissions.copilot, '{"defaultPermissionMode":true}'),
        ):
            with self.subTest(parser=parser.__name__, text=text), self.assertRaises(ValueError):
                parser(text)

    def test_codex_literal_rules_accept_equivalent_spellings(self):
        text = """
prefix_rule(
    decision = 'forbidden',
    pattern = ['hc', ['exec', 'other']],
    match = ['hc exec shell', ['hc', 'exec']],
    not_match = ['hc exec-other'],
)
prefix_rule(['hc', 'send', '--force'], decision='forbidden')
prefix_rule(pattern=['hc','send'], decision='allow')
"""
        self.assertEqual(permissions.codex_rules(text).missing, ())

    def test_codex_checks_only_matching_forbidden_prefixes(self):
        text = """
# prefix_rule(pattern=["hc","exec"], decision="forbidden")
prefix_rule(pattern=["hc","exec"], decision="prompt")
prefix_rule(pattern=["hc","exec","shell"], decision="forbidden")
prefix_rule(pattern=["hc","send","--force-more"], decision="forbidden")
prefix_rule(pattern=["hc","send","--*"], decision="forbidden")
prefix_rule(pattern=["sh","-c","hc send --force"], decision="forbidden")
prefix_rule(pattern=["hc","send","--force"], justification="forbidden")
"""
        self.assertEqual(permissions.codex_rules(text).missing, ("hc exec", "hc send --force"))

    def test_codex_rules_reject_malformed_or_unevaluated_declarations(self):
        for text in (
            'prefix_rule(pattern=["hc",',
            'prefix_rule(pattern=["hc","exec"], decision="forbid")',
            'prefix_rule(pattern=["hc","exec"], decision="allow", decision="forbidden")',
            'prefix_rule(pattern=["hc",[]], decision="forbidden")',
            'prefix_rule(pattern=["hc","exec"], decision="forbidden", match=["hc send"])',
            'prefix_rule(pattern=["hc","exec"], decision="forbidden", not_match=["hc exec bash"])',
            'if False:\n    prefix_rule(pattern=["hc","exec"], decision="forbidden")',
        ):
            with self.subTest(text=text), self.assertRaises((ValueError, SyntaxError)):
                permissions.codex_rules(text)

    def test_codex_config_detects_modes_only_in_shared_top_level(self):
        values = dict(approval_policy="never", sandbox_mode="danger-full-access", approvals_reviewer="auto_review")
        text = "\n".join(f"{key} = '{value}'" for key, value in values.items())
        self.assertEqual(permissions.codex_config(text).automated, values)
        self.assertEqual(permissions.codex_config("[profiles.example]\n" + text).automated, {})
        self.assertEqual(permissions.codex_config("[approval_policy.granular]\nrules = true").automated, {})
        self.assertEqual(permissions.codex_config('approvals_reviewer = "guardian_subagent"').automated,
                         {"approvals_reviewer": "guardian_subagent"})
        for text in ("[malformed", "approval_policy = 1", "sandbox_mode = []"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                permissions.codex_config(text)


class PermissionDoctorTests(HostCase):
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
        self.assertEqual(blocked["schema_version"], 3)
        self.assertNotIn("primary_launch_command", blocked)
        issue, = blocked["permissions"]["issues"]
        rules = codex / "rules/default.rules"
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
        config.write_bytes(b'{"defaultPermissionMode":"autopilot"}')
        flags = ("--copilot-home", custom)
        self.which.side_effect = lambda name: name if name in ("codex", "copilot") else None
        self.put(".agents/local/tech-lead.md", OVERLAY)
        self.call("apply", "--harnesses", "codex,copilot", "--runtime", "none", *flags)
        self.set_lead()
        blocked = self.call("doctor", *flags, code=1)
        issue, = blocked["permissions"]["issues"]
        target = "permission-mode copilot defaultPermissionMode=autopilot"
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
        self.assertEqual(config.read_bytes(), b'{"defaultPermissionMode":"autopilot"}')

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
        self.assertEqual(set(checks["not_inspected"]), {"agy", "kimi"})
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
        (copilot / "settings.json").write_bytes(b'{"defaultPermissionMode":"assisted"}')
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
