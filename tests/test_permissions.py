import io
import json
import os
import shlex
import sqlite3
import unittest
from contextlib import closing, contextmanager, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace
from unittest.mock import patch

from tests import HostCase, OVERLAY, seed_permissions
from gongyu import ledger, permissions, ui
from gongyu.cli import main
from gongyu.guidance import quote


class PermissionParserTests(unittest.TestCase):
    def check_rules(self, text):
        return permissions.codex_rules(text.encode("ascii"))

    def test_claude_recognizes_deny_spellings_and_warns_for_bare_rules(self):
        for suffix in (" *", ":*", ""):
            with self.subTest(suffix=suffix):
                check = permissions.claude(json.dumps({"permissions": {
                    "deny": [f"Bash(hc exec{suffix})", f"Bash(hc send --force{suffix})"],
                    "defaultMode": "auto",
                }}))
                self.assertEqual(check.missing, () if suffix else ("hc exec", "hc send --force"))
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
        self.assertEqual(self.check_rules(text).missing, ())

    def test_codex_plain_quotes_lowercase_raw_and_crlf_are_supported(self):
        raw = b"""# Literal reference rules\r
prefix_rule([r"hc", 'exec'], "forbidden")\r
prefix_rule(['hc', r'send', "--force"], "forbidden")\r
"""
        self.assertEqual(permissions.codex_rules(raw).missing, ())

    def test_codex_blocks_non_plain_literals_and_comments(self):
        for raw, construct in (
            (b'prefix_rule(["h" "c"], "forbidden")', "adjacent string"),
            (b'prefix_rule(["""hc"""], "forbidden")', "string literal"),
            (b'prefix_rule([r"h\\c"], "forbidden")', "string literal"),
            (b'prefix_rule([u"hc"], "forbidden")', "string literal"),
            (b'prefix_rule([b"hc"], "forbidden")', "string literal"),
            (b'prefix_rule([f"hc"], "forbidden")', "outside"),
            (b'prefix_rule(["h\tc"], "forbidden")', "string literal"),
            (b"# non-ASCII \xc3\xa9\n", "non-ASCII"),
            (b"# control \x0c\n", "ASCII control"),
        ):
            with self.subTest(raw=raw), self.assertRaisesRegex(permissions.UnsupportedRule, construct):
                permissions.codex_rules(raw)

    def test_codex_positional_declarations_and_absolute_examples(self):
        executable = Path.cwd() / "bin/hc"
        examples = [f"{shlex.quote(executable.as_posix())} exec fixture"]
        text = f"""
prefix_rule(["hc", "exec"], "forbidden", {json.dumps(examples)}, [], "Fixture", True)
prefix_rule(["hc", "send", "--force"], "forbidden", [["hc", "send", "--force", "fixture"]],
            [[{json.dumps(executable.as_posix())}, "send", "fixture"]])
host_executable("hc", [{json.dumps(executable.as_posix())}])
host_executable(name="git", paths=[])
"""
        self.assertEqual(self.check_rules(text).missing, ())

    def test_codex_examples_apply_host_paths_and_canonical_matching(self):
        declared = (Path.cwd() / "bin/hc").as_posix()
        other = (Path.cwd() / "other/hc").as_posix()
        declaration = f'host_executable("hc", [{json.dumps(declared)}])'
        prefix = 'prefix_rule(["HC", "EXEC"], "forbidden", canonical_matching=True'
        match = json.dumps([[declared, "exec"]])
        not_match = json.dumps([[other, "exec"]])
        text = f"{prefix}, match={match}, not_match={not_match})\n{declaration}"
        self.assertEqual(self.check_rules(text).missing, ("hc send --force",))
        with self.assertRaises(ValueError):
            self.check_rules(f"{prefix}, match={not_match})\n{declaration}")

    def test_codex_example_comments_only_start_at_token_boundaries(self):
        text = """
prefix_rule(["git", "abc#def"], match=["git abc#def # tail"], not_match=["git abc #def"])
prefix_rule(["git", "#fixture"], match=["git '#fixture'"], not_match=["git #fixture"])
"""
        self.assertEqual(self.check_rules(text).missing, permissions.DENIES)

    def test_codex_network_rules_validate_without_command_coverage(self):
        baseline = permissions.deny_snippet("codex", permissions.DENIES)
        network = 'network_rule(host="example.com", protocol="https", decision="allow", justification="Fixture")\n'
        self.assertEqual(self.check_rules(baseline + network).missing, ())
        self.assertEqual(self.check_rules(network).missing, permissions.DENIES)
        for text in (
            'network_rule("https://example.com", "https", "allow")',
            'network_rule("*.example.com", "https", "allow")',
            'network_rule("[::1]:abc", "https", "allow")',
            'network_rule("example.com", "unknown", "allow")',
            'network_rule("example.com", "https", "unknown")',
            'network_rule("example.com", "https", "allow", "")',
        ):
            with self.subTest(text=text), self.assertRaises(ValueError):
                self.check_rules(baseline + text)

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
        self.assertEqual(self.check_rules(text).missing, ("hc exec", "hc send --force"))

    def test_codex_rules_reject_malformed_or_unevaluated_declarations(self):
        for text in (
            'prefix_rule(pattern=["hc",',
            'prefix_rule(pattern=["hc","exec"], decision="forbid")',
            'prefix_rule(pattern=["hc","exec"], decision="allow", decision="forbidden")',
            'prefix_rule(pattern=["hc",[]], decision="forbidden")',
            'prefix_rule(pattern=["hc","exec"], decision="forbidden", match=["hc send"])',
            'prefix_rule(pattern=["hc","exec"], decision="forbidden", not_match=["hc exec bash"])',
            'prefix_rule(pattern=["git"], decision="prompt", justification="")',
            'prefix_rule(pattern=["git"], decision="prompt", justification=" ")',
            'prefix_rule(pattern=["git"], decision="prompt", canonical_matching="true")',
            'prefix_rule(["git", "ab" "cd"], "prompt")',
            'prefix_rule([u"git"], "prompt")',
            'host_executable(name="git", paths=["git"])',
            'host_executable(name="bin/git", paths=[])',
            'host_executable(name="", paths=[])',
            f'host_executable(name="git", paths=[{json.dumps((Path.cwd() / "bin/other").as_posix())}])',
            'if False:\n    prefix_rule(pattern=["hc","exec"], decision="forbidden")',
        ):
            with self.subTest(text=text), self.assertRaises((ValueError, SyntaxError)):
                self.check_rules(text)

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
    approval_target = "permission-mode: codex approval_policy=never"

    def install_codex(self):
        self.seed_permission_baseline("codex")
        self.put(".agents/local/tech-lead.md", OVERLAY)
        self.call("apply", "--harnesses", "codex", "--runtime", "none")
        self.set_lead()

    def grant(self, target, *scope, duration="1h"):
        return self.call("ledger", "decide", "--action", "approve-grant", "--actor", "owner",
                         "--target", target, "--expires-in", duration, "--reason", "Fixture", *scope)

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

    def test_doctor_accepts_json_and_toml_bom_but_rejects_rules_bom(self):
        self.install_codex()
        self.which.side_effect = lambda name: name if name in ("codex", "copilot") else None
        self.put(".copilot/settings.json", b'\xef\xbb\xbf{}')
        self.put(".codex/config.toml", b'\xef\xbb\xbfapprovals_reviewer = "user"\n')
        self.call("apply", "--harnesses", "codex,copilot")
        self.assertTrue(self.call("doctor", "--strict")["summary"]["converged"])
        self.put(".codex/rules/default.rules", b"\xef\xbb\xbf" +
                 permissions.deny_snippet("codex", permissions.DENIES).encode())
        issue, = self.call("doctor", "--strict", code=1)["permissions"]["issues"]
        self.assertEqual(issue["code"], "unsupported")
        self.assertEqual(issue["line"], 1)
        self.assertTrue(issue["path"].endswith("default.rules"))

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
            self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (2,))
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

    def test_codex_unsupported_rules_block_with_line_and_rewrite_guidance(self):
        self.install_codex()
        baseline = permissions.deny_snippet("codex", permissions.DENIES).encode()
        for text, line, construct in (
            (br'prefix_rule(["\N{LATIN SMALL LETTER H}c"], "forbidden")', 1, "string literal"),
            (baseline + b'host_executable(name="..", paths=[])', 3, "host_executable"),
            (baseline + b'host_executable(name=".", paths=[])', 3, "host_executable"),
            (baseline + b'host_executable(name="bin/git", paths=[])', 3, "host_executable"),
            (baseline + b'prefix_rule(["git"], "prompt", justification=R"local")', 3, "string literal"),
            (baseline + (chr(0xff50) + 'refix_rule(["git"], "prompt")').encode(), 3, "non-ASCII"),
            (baseline + br'prefix_rule(["git", "\uD800"], "prompt")', 3, "string literal"),
            (b"# comment\r" + baseline.rstrip(b"\n").replace(b"\n", b"\r"), 1, "carriage return"),
            (baseline + b'prefix_rule(["git", "log"], match=["//usr/bin/git log"])', 3, "double-slash"),
        ):
            with self.subTest(construct=construct, line=line):
                self.put(".codex/rules/default.rules", text)
                blocked = self.call("doctor", "--strict", code=1)
                self.assertNotIn("primary_launch_command", blocked)
                issue, = blocked["permissions"]["issues"]
                self.assertEqual(issue["code"], "unsupported")
                self.assertEqual(issue["line"], line)
                self.assertIn(construct, issue["message"])
                self.assertIn("plain form", issue["message"])
        stream = io.StringIO()
        with redirect_stdout(stream):
            self.assertEqual(main(["doctor", "--strict", "--color=never", "--home", str(self.home)]), 1)
        self.assertIn("Line 3: double-slash", stream.getvalue())
        self.assertIn("Reference form for ", stream.getvalue())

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

    def test_each_mode_needs_its_own_grant_and_standing_grants_fold_by_category(self):
        self.install_codex()
        self.put(".codex/config.toml", 'approval_policy = "never"\napprovals_reviewer = "auto_review"\n')
        review_target = "permission-mode: codex approvals_reviewer=auto_review"
        self.grant(self.approval_target.replace("mode: ", "mode "), duration="30d")
        report = self.call("doctor", "--strict", code=1)
        self.assertEqual({issue["target"] for issue in report["permissions"]["issues"]},
                         {self.approval_target, review_target})
        self.grant(self.approval_target, duration="30d")
        issue, = self.call("doctor", "--strict", code=1)["permissions"]["issues"]
        self.assertEqual(issue["target"], review_target)
        self.grant(review_target, duration="30d")
        self.assertTrue(self.call("doctor", "--strict")["summary"]["converged"])
        stream = io.StringIO()
        with redirect_stdout(stream):
            self.assertEqual(main(["ledger", "open", "--color=never", "--home", str(self.home)]), 0)
        self.assertIn("permission-mode (2) | expires in", stream.getvalue())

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
        target = "permission-mode: copilot defaultPermissionMode=autopilot"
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
