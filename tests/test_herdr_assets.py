import hashlib
import io
import json
import os
import re
import shlex
import sqlite3
import stat
from contextlib import closing, redirect_stdout
from unittest.mock import patch

from tests import HostCase, OVERLAY, ROOT, seed_permissions
from gongyu import apply, assets, harnesses, herdr, ledger, paths, uninstall
from gongyu.cli import main
from gongyu.scope import parse_record


class HerdrAssetTests(HostCase):
    permission_harnesses = ("codex", "claude", "agy", "copilot")

    def setUp(self):
        super().setUp()
        self.which.side_effect = lambda name: name
        self.enterContext(patch.dict(os.environ, CODEX_HOME=str(self.home / ".codex")))
        self.core = self.home / "Herdr Core"
        self.app = self.home / "Herdr App"
        self.programs = self.app / "programs.json"
        self.flags = ("--herdr-core-home", self.core, "--herdr-app-home", self.app)
        self.receipt = self.home / ".agents/gongyu.json"
        self.database = self.home / ".agents/local/ledger.db"
        self.template = self.core / "templates/codex-vendor-example-preview-high.md"
        self.put(".agents/local/tech-lead.md", OVERLAY)

    def worker(self, operation, harness="codex", model="vendor/example:preview", effort="high", *options, code=0):
        return self.call("worker", operation, "--harness", harness,
                         f"--model={model}", f"--effort={effort}", *options, code=code)

    def install(self, *, worker=False, lead="codex"):
        self.call("apply", "--runtime", "herdr", *self.flags)
        self.set_lead(lead)
        if worker:
            self.worker("add")
        self.call("apply", *self.flags)

    def put_owned_template(self, path, contents):
        self.put(path, contents)
        receipt = json.loads(self.receipt.read_bytes())
        receipt["herdr_assets"]["templates"][path.name] = herdr.template_digest(contents)
        self.put(self.receipt, json.dumps(receipt))

    def test_launch_argv_for_all_harnesses(self):
        exclusion, *denies = harnesses.REGISTRY["copilot"].worker_guard_argv
        claude = harnesses.REGISTRY["claude"].worker_guard_argv
        workers = {
            "claude": (["--model", "vendor/example:preview build"], ["--effort", "high"],
                       ["--permission-mode", "auto", *claude]),
            "agy": (["--model", "vendor/example:preview build"], ["--effort", "high"], ["--mode", "auto"]),
            "codex": (["--no-daemon", "-m", "vendor/example:preview build"],
                      ["-c", "model_reasoning_effort=high"], []),
            "copilot": ([exclusion, "--model", "vendor/example:preview build"], ["--reasoning-effort", "high"],
                        ["--mode", "interactive", *denies]),
            "kimi": (["--yolo", "-m", "vendor/example:preview build"], [], []),
        }
        leads = {
            "claude": ["--agent", "tech-lead", "--disallowedTools", "Agent", "--allow-dangerously-skip-permissions", "--model"],
            "agy": ["--agent", "tech-lead", "--model"],
            "codex": ["--no-daemon", "-p", "tech-lead", "-m"],
            "copilot": ["--agent", "tech-lead", exclusion, *denies, "--model"],
        }
        model = "vendor/example:preview build"
        for key, (base, flags, tail) in workers.items():
            for effort, expected in (("high", flags), ("default", [])):
                with self.subTest(harness=key, effort=effort):
                    self.assertEqual(harnesses.worker_argv(key, model, effort), [key, *base, *expected, *tail])
                    if key in leads:
                        self.assertEqual(harnesses.lead_argv(key, model, effort), [key, *leads[key], model, *expected])
        for mode in ("auto", "manual", "acceptEdits"):
            with self.subTest(worker_mode=mode):
                self.assertNotIn(harnesses.CLAUDE_LEAD_BYPASS_SWITCH,
                                 harnesses.worker_argv("claude", model, "high", mode))
        with self.assertRaisesRegex(ValueError, "worker-only"):
            harnesses.lead_argv("kimi", model, "default")

    def test_legacy_owned_guards_and_lead_need_apply_not_error(self):
        from dataclasses import replace

        self.enterContext(patch.dict(os.environ, COPILOT_HOME=str(self.home / ".copilot")))
        old_commands = ("hc run", "hc exec", "hc kill", "hc rm", "hc send --force")
        registry = harnesses.REGISTRY.copy()
        for name in ("claude", "copilot"):
            descriptor = registry[name]
            if name == "claude":
                guards = ("--disallowedTools", "Agent", *(f"Bash({cmd} *)" for cmd in old_commands))
                registry[name] = replace(descriptor, worker_guard_argv=guards)
            else:
                guards = (harnesses.COPILOT_AGENT_EXCLUSION,
                          *(f"--deny-tool=shell({cmd}:*)" for cmd in old_commands))
                lead = replace(descriptor.lead, argv=("--agent", "tech-lead", guards[0], "--model"))
                registry[name] = replace(descriptor, worker_guard_argv=guards, lead=lead)
        with patch.object(harnesses, "REGISTRY", registry):
            self.call("apply", "--runtime", "herdr", *self.flags)
            self.set_lead("copilot")
            self.worker("add", "claude")
            self.worker("add", "copilot")
            self.call("apply", *self.flags)
        report = self.call("doctor", *self.flags)
        self.assertEqual(report["summary"]["state"], "needs-apply")
        self.assertEqual(report["herdr"]["issues"], [])
        self.assertEqual(report["herdr"]["warnings"], [])
        self.assertTrue(any(item["group"] == "herdr-programs" and item["status"] == "update"
                            for item in report["actions"]))
        self.call("apply", *self.flags)
        self.call("doctor", "--strict", *self.flags)

    def test_worker_list_and_captured_permission_modes(self):
        self.assertEqual(self.call("worker", "list")["workers"], [])
        self.call("apply", "--harnesses", "all", "--runtime", "none")
        expected = dict(harness="codex", model="vendor/example:preview", effort="high", permission_mode=None)
        self.worker("add")
        self.assertEqual(self.call("worker", "list")["workers"], [expected])
        duplicate = self.worker("add", effort="HIGH", code=1)
        self.assertIn("already exists", duplicate["error"]["message"])
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(["worker", "list", "--home", str(self.home), "--no-color"]), 0)
        self.assertIn(expected["model"], out.getvalue())
        self.worker("remove")
        self.assertEqual(self.call("worker", "list")["workers"], [])
        self.assertIn("not found", self.worker("remove", code=1)["error"]["message"])
        for value in ("-bad", "bad;model"):
            self.worker("add", model=value, code=2)
        self.worker("add", harness="unsupported", code=2)
        for harness in ("codex", "kimi"):
            error = self.worker("add", harness, "example", "default", "--permission-mode", "auto", code=2)
            self.assertIn(f"--permission-mode is unavailable for {harness}", error["error"]["message"])

        fixtures = ROOT / "tests/fixtures"
        claude = (fixtures / "claude-2.1.358-permission-mode.txt").read_text(encoding="utf-8")
        agy = (fixtures / "agy-1.6.4-mode.txt").read_text(encoding="utf-8")
        for harness, choices, flag in (("claude", claude.split('"')[1::2], "--permission-mode"),
                                       ("agy", agy.partition("(")[2].split(")")[0].split(", "), "--mode")):
            for mode in choices:
                with self.subTest(harness=harness, mode=mode):
                    allowed = mode not in ("bypassPermissions", "dontAsk", "plan")
                    self.worker("add", harness, mode, "default", "--permission-mode", mode, code=0 if allowed else 2)
                    if allowed:
                        args = harnesses.worker_argv(harness, mode, "default", mode)
                        self.assertEqual(args[args.index(flag) + 1], mode)
        self.worker("add", "agy", "inherited", "default", "--permission-mode", "inherit")
        self.assertEqual({w["permission_mode"] for w in self.call("worker", "list")["workers"]},
                         {"acceptEdits", "accept-edits", "auto", "manual", "inherit"})

    def test_programs_create_update_and_preserve_other_keys(self):
        self.call("apply", "--runtime", "herdr", *self.flags)
        self.set_lead(model="launch example")
        expected = ["codex", "--no-daemon", "-p", "tech-lead", "-m", "launch example"]
        preview = self.call("apply", "--check", *self.flags, code=1)
        self.assertIn({"group": "herdr-programs", "path": str(self.programs), "status": "create"}, preview["actions"])
        self.assertFalse(self.programs.exists())
        self.assertEqual(self.call("doctor", "--strict", *self.flags, code=1)["summary"]["state"], "needs-apply")
        self.call("apply", *self.flags)
        data = json.loads(self.programs.read_bytes())
        catalog = json.loads(assets.read("herdr/programs.json.template"))["programs"]
        self.assertEqual(data, {"programs": {"codex-tech-lead": {**catalog["codex-tech-lead"], "run": expected}}})
        starter = {"extra": {"owner": 2}, "programs": {**data["programs"],
                                                       "my-tool": {"run": ["example"], "color": True}}}
        self.put(self.programs, json.dumps(starter))
        if os.name != "nt":
            self.programs.chmod(0o640)
        self.set_lead(model="new example", effort="high")
        self.assertEqual(self.call("doctor", *self.flags)["summary"]["state"], "needs-apply")
        self.call("apply", *self.flags)
        result = json.loads(self.programs.read_bytes())
        self.assertEqual(result["extra"], starter["extra"])
        self.assertEqual(result["programs"]["my-tool"], starter["programs"]["my-tool"])
        self.assertEqual(result["programs"]["codex-tech-lead"]["run"],
                         [*expected[:-1], "new example", "-c", "model_reasoning_effort=high"])
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(self.programs.stat().st_mode), 0o640)
        self.assertEqual(self.call("doctor", "--strict", *self.flags)["summary"]["state"], "converged")

    def test_unrecorded_different_launcher_blocks_all_writes(self):
        self.call("apply", "--runtime", "herdr", *self.flags)
        self.set_lead()
        self.worker("add")
        self.put(self.programs, '{"programs":{"codex-tech-lead":{"run":["custom"]}}}')
        before = {path: path.read_bytes() for path in (self.programs, self.receipt, self.database)}
        for command in ("apply", "doctor"):
            report = self.call(command, *self.flags, code=1)
            issue, = report["issues"]
            self.assertIn("codex-tech-lead", issue)
            self.assertIn("remove or rename", issue.lower())
            self.assertEqual({path: path.read_bytes() for path in before}, before)
            self.assertFalse(self.template.exists())

    def test_batch_launchers_conflict_adoption_and_pruning(self):
        self.call("apply", "--runtime", "herdr", *self.flags)
        self.set_lead("agy")
        self.set_lead("codex")
        data = {"programs": {"codex-tech-lead": {"run": ["custom"]}, "owner": {"run": ["keep"]}}}
        self.put(self.programs, json.dumps(data))
        paths = (self.programs, self.receipt, self.database)
        before = [p.read_bytes() for p in paths]
        report = self.call("apply", *self.flags, code=1)
        self.assertEqual([p.read_bytes() for p in paths], before)
        self.assertEqual([a["status"] for a in report["actions"] if a["group"] == "scope"], ["ok"])
        data["programs"]["codex-tech-lead"] = herdr.lead_program("codex", "example", "default")
        self.put(self.programs, json.dumps(data))
        report = self.call("apply", *self.flags)
        self.assertEqual([a["status"] for a in report["actions"] if a["group"] == "herdr-programs"], ["update"])
        data["programs"]["antigravity-tech-lead"] = herdr.lead_program("agy", "example", "default")
        self.assertEqual(json.loads(self.programs.read_bytes()), data)
        self.assertEqual(len(parse_record(self.receipt.read_bytes())["herdr_assets"]["program_digests"]), 2)
        self.worker("add")
        for harness in ("codex", "agy"):
            self.call("lead", "remove", "--harness", harness, "--actor", "owner")
            report = self.call("apply", *self.flags)
            self.assertEqual([a["status"] for a in report["actions"] if a["group"] == "herdr-programs"], ["update"])
            del data["programs"][herdr.PROGRAM_KEYS[harness]]
            self.assertEqual(json.loads(self.programs.read_bytes()), data)
        self.assertNotIn("program_digests", parse_record(self.receipt.read_bytes())["herdr_assets"])
        self.call("apply", "--check", *self.flags)

    def test_scope_change_preserves_registered_launcher_and_removed_key_is_forgotten(self):
        self.install()
        before = self.programs.read_bytes()
        self.call("apply", *self.flags, "--harnesses", "agy")
        self.assertEqual(self.programs.read_bytes(), before)
        self.assertIn("codex-tech-lead", parse_record(self.receipt.read_bytes())["herdr_assets"]["program_digests"])
        self.call("lead", "remove", "--harness", "codex", "--actor", "owner")
        self.programs.unlink()
        self.call("apply", *self.flags)
        self.assertFalse(self.programs.exists())
        self.assertNotIn("herdr_assets", parse_record(self.receipt.read_bytes()))

    def test_owned_launcher_alone_blocks_lost_or_empty_ledger(self):
        self.install()
        before = self.programs.read_bytes(), self.receipt.read_bytes()
        self.database.unlink()
        for empty in (False, True):
            if empty:
                self.database.write_bytes(ledger.initial_database())
            for command in ("doctor", "apply"):
                report = self.call(command, *self.flags, code=1)
                self.assertTrue(report["issues"])
                self.assertFalse(any(a["status"] in ("update", "remove") for a in report["actions"]
                                     if a["group"] in ("herdr-programs", "scope")))
                self.assertEqual((self.programs.read_bytes(), self.receipt.read_bytes()), before)

    def test_registered_worker_permits_pruning_after_last_agent_removal(self):
        self.install(worker=True)
        self.call("lead", "remove", "--harness", "codex", "--actor", "owner")
        self.call("agent", "remove", "--harness", "codex", "--route", "default", "--model", "example",
                  "--effort", "default", "--actor", "owner", "--reason", "retire lead")
        report = self.call("apply", *self.flags)
        self.assertEqual([a["status"] for a in report["actions"] if a["group"] == "herdr-programs"], ["update"])
        self.assertNotIn("codex-tech-lead", json.loads(self.programs.read_bytes())["programs"])
        self.assertNotIn("program_digests", parse_record(self.receipt.read_bytes())["herdr_assets"])
        self.call("doctor", *self.flags)

    def test_unavailable_ledger_still_checks_owned_launchers_and_program_entries(self):
        self.install(lead="agy")
        receipt = self.receipt.read_bytes()
        edited = json.loads(self.programs.read_bytes())
        edited["programs"]["antigravity-tech-lead"]["run"] = ["custom"]
        unsafe = json.loads(self.programs.read_bytes())
        unsafe["programs"]["other"] = {"run": ["claude", "--allow-tool", "shell(hc send:*)"]}
        cases = (
            (b"corrupt ledger", json.dumps(edited).encode(), "antigravity-tech-lead was edited"),
            (None, json.dumps(unsafe).encode(), "wildcard"),
            (None, b"{", "Expecting property name"),
        )
        for database, original, expected in cases:
            if database is None:
                self.database.unlink(missing_ok=True)
            else:
                self.database.write_bytes(database)
            self.programs.write_bytes(original)
            for command in ("doctor", "apply"):
                with self.subTest(command=command, problem=expected):
                    report = self.call(command, *self.flags, code=1)
                    sections = (report, report["herdr"]) if command == "doctor" else (report,)
                    for section in sections:
                        issues = section["issues"]
                        self.assertTrue(any("ledger.db" in issue for issue in issues), issues)
                        self.assertTrue(any("programs.json" in issue and expected in issue for issue in issues), issues)
                    self.assertEqual(self.programs.read_bytes(), original)
                    self.assertEqual(self.receipt.read_bytes(), receipt)

    def test_unrecorded_equal_launcher_is_adopted_without_rewriting(self):
        self.call("apply", "--runtime", "herdr", *self.flags)
        self.set_lead()
        desired = herdr.lead_program("codex", "example", "default")
        before = json.dumps({"programs": {"codex-tech-lead": desired}}, sort_keys=True).encode()
        self.put(self.programs, before)
        report = self.call("apply", *self.flags)
        self.assertIn({"group": "herdr-programs", "path": str(self.programs), "status": "ok"}, report["actions"])
        self.assertEqual(self.programs.read_bytes(), before)
        receipt = json.loads(self.receipt.read_bytes())
        self.assertEqual((receipt["schema_version"], report["schema_version"]), (4, 5))
        self.assertRegex(receipt["herdr_assets"]["program_digests"]["codex-tech-lead"], r"^[0-9a-f]{64}$")
        self.call("apply", "--check", *self.flags)
        self.call("uninstall", *self.flags)
        self.assertEqual(json.loads(self.programs.read_bytes()), {"programs": {}})

    def test_unrecorded_launcher_with_different_tint_is_not_adopted(self):
        self.call("apply", "--runtime", "herdr", *self.flags)
        self.set_lead("claude")
        desired = herdr.lead_program("claude", "example", "default")
        original = json.dumps({"programs": {"claude-tech-lead": desired}})
        receipt = self.receipt.read_bytes()
        for tint in ("0", "0.1234567890123456789"):
            with self.subTest(tint=tint):
                edited = original.replace('"tint": false', f'"tint": {tint}').encode()
                self.assertIn(f'"tint": {tint}'.encode(), edited)
                self.put(self.programs, edited)
                report = self.call("apply", *self.flags, code=1)
                self.assertIn("Launcher claude-tech-lead is unowned", " ".join(report["issues"]))
                self.assertEqual(self.programs.read_bytes(), edited)
                self.assertEqual(self.receipt.read_bytes(), receipt)

    def test_edited_retained_launcher_blocks_apply_and_is_kept_on_uninstall(self):
        self.install()
        self.set_lead("claude")
        self.call("apply", *self.flags)
        data = json.loads(self.programs.read_bytes())
        edited = data["programs"]["codex-tech-lead"]
        edited["color"] = 0.125
        self.put(self.programs, json.dumps(data))
        receipt = self.receipt.read_bytes()
        for lead in ("codex", "claude", None):
            if lead is None:
                self.call("lead", "remove", "--harness", "codex", "--actor", "owner")
            else:
                self.set_lead(lead, model="another example")
            for command in ("apply", "doctor"):
                report = self.call(command, *self.flags, code=1)
                self.assertIn("codex-tech-lead", " ".join(report["issues"]))
                self.assertIn("edited", " ".join(report["issues"]))
                self.assertEqual(json.loads(self.programs.read_bytes()), data)
                self.assertEqual(self.receipt.read_bytes(), receipt)
        report = self.call("uninstall", *self.flags)
        self.assertIn("codex-tech-lead", " ".join(report["warnings"]))
        self.assertEqual(json.loads(self.programs.read_bytes()), {"programs": {"codex-tech-lead": edited}})

    def test_legacy_launcher_requires_current_match_before_adoption(self):
        self.install(lead="claude")
        self.set_lead()
        self.call("apply", *self.flags)
        receipt = json.loads(self.receipt.read_bytes())
        self.call("lead", "remove", "--harness", "claude", "--actor", "owner")
        receipt["schema_version"] = 3
        keys = ["claude-tech-lead", "codex-tech-lead"]
        receipt["herdr_assets"] = {"templates": {}, "programs": keys}
        legacy = json.dumps(receipt).encode()
        self.put(self.receipt, legacy)
        original = self.programs.read_bytes()
        self.set_lead(model="replacement")
        report = self.call("apply", *self.flags, code=1)
        self.assertIn("codex-tech-lead", " ".join(report["issues"]))
        self.assertEqual(self.receipt.read_bytes(), legacy)
        self.assertEqual(self.programs.read_bytes(), original)
        preview = self.call("uninstall", "--dry-run", *self.flags)
        for key in keys:
            self.assertIn(f"Launcher {key} has no recorded digest", " ".join(preview["warnings"]))
        self.set_lead()
        self.call("apply", *self.flags)
        self.assertEqual(self.programs.read_bytes(), original)
        migrated = parse_record(self.receipt.read_bytes())
        self.assertEqual(migrated["schema_version"], 4)
        self.assertEqual(migrated["herdr_assets"]["programs"], keys)
        self.assertEqual(set(migrated["herdr_assets"]["program_digests"]), {"codex-tech-lead"})
        self.call("apply", "--check", *self.flags)
        mixed = self.call("uninstall", *self.flags)
        self.assertIn("Launcher claude-tech-lead has no recorded digest", " ".join(mixed["warnings"]))
        self.assertEqual(set(json.loads(self.programs.read_bytes())["programs"]), {"claude-tech-lead"})
        self.put(self.programs, original)
        self.put(self.receipt, legacy)
        report = self.call("uninstall", *self.flags)
        for key in keys:
            self.assertIn(f"Launcher {key} has no recorded digest", " ".join(report["warnings"]))
        self.assertEqual(self.programs.read_bytes(), original)

    def test_worker_add_requires_a_receipt_with_the_harness_selected(self):
        for installed in (False, True):
            with self.subTest(installed=installed):
                if installed:
                    self.call("apply", "--harnesses", "claude", "--runtime", "herdr", *self.flags)
                original = self.database.read_bytes() if installed else None
                report = self.worker("add", code=1)
                self.assertEqual(report["error"]["code"], "invalid_state")
                self.assertIn("codex", report["error"]["message"])
                self.assertIn("gongyu apply --harnesses", report["error"]["hint"])
                self.assertEqual(self.call("worker", "list")["workers"], [])
                self.assertEqual(self.database.read_bytes() if self.database.exists() else None, original)

    def test_legacy_out_of_scope_worker_blocks_apply_and_doctor(self):
        self.call("apply", "--harnesses", "claude", "--runtime", "herdr", *self.flags)
        self.set_lead("claude")
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("INSERT INTO workers VALUES ('codex', 'vendor/example:preview', 'high', NULL)")
        config = self.home / ".codex/config.toml"
        original = config.read_bytes()
        self.put(config, "[unclosed\n")
        before = self.receipt.read_bytes()
        for runtime in ("herdr", "none"):
            for command in ("apply", "doctor"):
                report = self.call(command, "--runtime", runtime, *self.flags, code=1)
                if command == "doctor":
                    self.assertNotIn("codex", {row["harness"] for row in report["permissions"]["issues"]})
                issue, = report["issues"]
                self.assertIn("codex", issue)
                self.assertIn("gongyu worker remove", issue)
                self.assertIn("gongyu apply --harnesses claude,codex", issue)
                self.assertNotIn(str(self.template), [a["path"] for a in report["actions"]])
                self.assertFalse(self.template.exists())
                self.assertEqual(self.receipt.read_bytes(), before)
        self.call("apply", "--harnesses", "claude,codex", *self.flags)
        self.assertTrue(self.template.exists())
        report = self.call("doctor", *self.flags, code=1)
        self.assertTrue(any(issue["harness"] == "codex" and issue["path"] == str(config)
                            for issue in report["permissions"]["issues"]))
        self.put(config, original)
        self.call("doctor", "--strict", *self.flags)

    def test_removing_out_of_scope_worker_allows_owned_template_cleanup(self):
        self.install(worker=True, lead="claude")
        saved = parse_record(self.receipt.read_bytes())
        saved["harnesses"] = ["claude"]
        self.put(self.receipt, json.dumps(saved))
        original = self.template.read_bytes()
        blocked = self.call("apply", *self.flags, code=1)
        self.assertIn("outside the selected scope: codex", " ".join(blocked["issues"]))
        self.assertEqual(self.template.read_bytes(), original)
        self.assertEqual(self.worker("remove")["workers"], [])
        self.call("apply", *self.flags)
        self.assertFalse(self.template.exists())

    def test_removing_worker_without_receipt_keeps_template_until_ownership_is_restored(self):
        self.install(worker=True, lead="claude")
        saved = self.receipt.read_bytes()
        self.receipt.unlink()
        flags = ("--harnesses", "claude", "--runtime", "herdr", *self.flags)
        self.call("apply", *flags, code=1)
        self.assertEqual(self.worker("remove")["workers"], [])
        self.assertFalse(self.receipt.exists())
        original = self.template.read_bytes()
        self.call("apply", *flags)
        self.assertEqual(self.template.read_bytes(), original)
        self.put(self.receipt, saved)
        self.call("apply", *flags)
        self.assertFalse(self.template.exists())

    def test_template_refresh_stale_deletion_and_uninstall(self):
        self.call("apply", "--runtime", "herdr", *self.flags)
        self.set_lead()
        model = "vendor/example:preview build"
        self.worker("add", "claude", model, "default", "--permission-mode", "dontAsk", code=2)
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("INSERT INTO workers VALUES (?, ?, ?, ?)", ("claude", model, "default", "dontAsk"))
        self.worker("add", "copilot", "example", "high")
        report = self.call("worker", "list")
        self.assertIn(dict(harness="claude", model=model, effort="default", permission_mode="dontAsk"),
                      report["workers"])
        self.assertIn("uses legacy dontAsk", report["warnings"][0])
        self.call("apply", *self.flags)
        directory = self.core / "templates"
        claude = directory / "claude-vendor-example-preview build-default.md"
        copilot = directory / "copilot-example-high.md"
        for path in (claude, copilot):
            contents = path.read_text(encoding="utf-8")
            fields = herdr.parse_herdr_template_frontmatter(contents)
            self.assertEqual(herdr.decode_herdr_scalar(fields["name"]), path.stem)
            self.assertIsNone(herdr.check_template(contents))
        command = herdr.decode_herdr_scalar(herdr.parse_herdr_template_frontmatter(
            claude.read_text(encoding="utf-8"))["command"])
        self.assertEqual(shlex.split(command)[:5], ["claude", "--model", "vendor/example:preview build",
                                                  "--permission-mode", "dontAsk"])
        claude.unlink()
        self.assertEqual(self.call("doctor", "--strict", *self.flags, code=1)["summary"]["state"], "needs-apply")
        self.call("apply", *self.flags)
        self.assertIsNone(herdr.check_template(claude.read_text(encoding="utf-8")))
        self.worker("remove", "copilot", "example", "high")
        self.assertEqual(self.call("doctor", "--strict", *self.flags, code=1)["summary"]["state"], "needs-apply")
        self.call("apply", *self.flags)
        self.assertFalse(copilot.exists())
        custom = self.put(directory / "custom.md", "---\nname: custom\ncommand: other\n---\n")
        data = json.loads(self.programs.read_bytes())
        data["programs"]["custom"] = {"run": ["owner-program"]}
        self.put(self.programs, json.dumps(data))
        self.call("uninstall", "--dry-run", *self.flags)
        self.assertTrue(claude.exists())
        self.call("uninstall", *self.flags)
        self.assertFalse(claude.exists())
        self.assertTrue(custom.exists())
        self.assertEqual(json.loads(self.programs.read_bytes()), {"programs": {"custom": {"run": ["owner-program"]}}})
        self.assertEqual(len(self.call("worker", "list")["workers"]), 1)
        self.assertEqual(self.worker("remove", "claude", model, "default")["workers"], [])
        self.assertNotIn("warnings", self.call("worker", "list"))

    def test_template_command_preview_lifecycle(self):
        self.install()
        model = "vendor/example:preview build"
        self.worker("add", "codex", model)
        template = self.core / f"templates/{herdr.template_name('codex', model, 'high')}"
        command = "codex --no-daemon -m 'vendor/example:preview build' -c model_reasoning_effort=high"

        def preview(mode, code, status, before, after):
            report = self.call("apply", mode, *self.flags, code=code)
            self.assertEqual(report["schema_version"], 5)
            self.assertNotIn("warnings", report)
            template_action = next(a for a in report["actions"] if a["path"] == str(template))
            self.assertEqual(template_action["status"], status)
            for action in report["actions"]:
                if action is template_action and status != "ok":
                    self.assertEqual(action["before_command"], before)
                    self.assertEqual(action["after_command"], after)
                else:
                    self.assertNotIn("before_command", action)
                    self.assertNotIn("after_command", action)

        def apply_without_preview(status):
            report = self.call("apply", *self.flags)
            template_action = next(a for a in report["actions"] if a["path"] == str(template))
            self.assertEqual(template_action["status"], status)
            self.assertNotIn("warnings", report)
            for action in report["actions"]:
                self.assertNotIn("before_command", action)
                self.assertNotIn("after_command", action)

        preview("--dry-run", 0, "create", None, command)
        self.assertFalse(template.exists())
        apply_without_preview("create")
        original = template.read_bytes()
        preview("--check", 0, "ok", None, None)
        legacy = '"' + command + '"'
        for previous, before in ((original.replace(command.encode(), legacy.encode()), legacy),
                                 (original + b"\nEarlier body.\n", command)):
            self.put_owned_template(template, previous)
            preview("--check", 1, "update", before, command)
            self.assertEqual(template.read_bytes(), previous)
        self.put_owned_template(template, b"---\ncommand: unclosed frontmatter\n")
        apply_without_preview("update")
        self.worker("remove", "codex", model)
        preview("--dry-run", 0, "remove", command, None)
        self.assertEqual(template.read_bytes(), original)
        apply_without_preview("remove")

    def test_template_command_preview_warns_without_echoing_malformed_bytes(self):
        self.install(worker=True)
        for contents, cause in (
                (b"---\ncommand: private-test-text\n", "malformed template frontmatter"),
                (b"---\ncommand: >-\n  private-test-text\n---\n", "multi-line command"),
                (b"---\ncommand: |\n---\nprivate-test-text\n", "multi-line command"),
                (b"---\nname: private-test-text\n---\n", "missing command"),
                (b"---\ncommand: private-test-text\xff\n---\n", "invalid UTF-8")):
            with self.subTest(cause=cause):
                self.put_owned_template(self.template, contents)
                report = self.call("apply", "--dry-run", *self.flags)
                action = next(a for a in report["actions"] if a["path"] == str(self.template))
                self.assertEqual(action["status"], "update")
                self.assertNotIn("before_command", action)
                self.assertTrue(action["after_command"].startswith("codex "))
                self.assertFalse(report["issues"])
                self.assertEqual(len(report["warnings"]), 1)
                self.assertIn(str(self.template), report["warnings"][0])
                self.assertIn(cause, report["warnings"][0])
                self.assertNotIn("private-test-text", json.dumps(report))

    def test_template_command_preview_human_output(self):
        class Terminal(io.StringIO):
            def isatty(self):
                return True

        args = ["apply", "--dry-run", "--home", str(self.home), *map(str, self.flags)]

        def check_preview(expected, *, malformed=False):
            for stream_type, options, width, force_color in (
                    (io.StringIO, ("--no-color",), "40", ""), (io.StringIO, (), "40", "1"),
                    (Terminal, ("--no-color",), "45", ""), (Terminal, (), "45", ""),
                    (Terminal, (), "200", "")):
                stream = stream_type()
                with self.subTest(options=options, tty=stream.isatty(), width=width, force_color=force_color):
                    with redirect_stdout(stream), patch.dict(os.environ, COLUMNS=width, NO_COLOR="",
                                                              TERM="xterm-256color", FORCE_COLOR=force_color):
                        self.assertEqual(main([*args, *options]), 0)
                    if not stream.isatty():
                        self.assertNotIn("\x1b", stream.getvalue())
                    plain = re.sub(r"\x1b\[[0-9;]*m", "", stream.getvalue())
                    self.assertNotIn("<rich.", plain)
                    self.assertIn("Harnesses", plain)
                    self.assertRegex(plain, r"Runtime\s+herdr")
                    lines = [line.strip() for line in plain.splitlines()]
                    if not stream.isatty():
                        harnesses_row = next(i for i, line in enumerate(lines) if line.startswith("Harnesses"))
                        self.assertRegex(lines[harnesses_row + 1], r"^Runtime\s+herdr$", plain)
                    commands = [(i, line) for i, line in enumerate(lines)
                                if line.startswith(("- ", "+ ", "command unchanged;"))]
                    if stream.isatty():
                        row = commands[0][0] - 1
                        self.assertTrue(lines[row].endswith(self.template.name), plain)
                    else:
                        row = next(i for i, line in enumerate(lines) if self.template.name in line)
                    self.assertEqual(commands, list(enumerate(expected, row + 1)))
                    if not stream.isatty() and expected[0].startswith("command unchanged;"):
                        self.assertEqual(lines[row + 2], command)
                    if malformed:
                        self.assertIn("Warning:", plain)
                        self.assertIn(str(self.template), plain)
                        self.assertIn("malformed template frontmatter", " ".join(lines))
                        self.assertNotIn("private-test-text", plain)
                    else:
                        self.assertNotIn("Warning:", plain)

        self.install()
        self.worker("add")
        command = "codex --no-daemon -m vendor/example:preview -c model_reasoning_effort=high"
        check_preview((f"+ {command}",))
        self.call("apply", *self.flags)
        original = self.template.read_bytes()
        earlier = command.replace("codex ", "codex  ", 1) + " --example='a path with spaces'"
        for previous, expected in (
                (original.replace(command.encode(), earlier.encode()), (f"- {earlier}", f"+ {command}")),
                (original + b"\nEarlier body.\n", ("command unchanged; template body changed",))):
            self.put_owned_template(self.template, previous)
            check_preview(expected)
        self.put_owned_template(self.template, b"---\ncommand: private-test-text\n")
        check_preview((f"+ {command}",), malformed=True)
        self.put_owned_template(self.template, original)
        self.worker("remove")
        check_preview((f"- {command}",))

    def test_unowned_collision_and_runtime_none(self):
        self.call("apply", "--runtime", "none", *self.flags)
        self.set_lead()
        self.worker("add")
        target = self.put(self.core / "templates/codex-vendor-example-preview-high.md",
                          "---\nname: custom\ncommand: owner-tool\n---\n")
        original = target.read_bytes()
        self.call("apply", "--check", *self.flags)
        self.assertEqual(self.call("doctor", "--strict", *self.flags)["summary"]["state"], "converged")
        self.assertFalse(self.programs.exists())
        preview = self.call("apply", "--runtime", "herdr", "--dry-run", *self.flags, code=1)
        self.assertIn("unowned", " ".join(preview["issues"]).lower())
        conflict = next(a for a in preview["actions"] if a["path"] == str(target))
        self.assertEqual(conflict["status"], "conflict")
        self.assertNotIn("before_command", conflict)
        self.assertNotIn("after_command", conflict)
        self.assertEqual(self.call("doctor", "--runtime", "herdr", *self.flags, code=1)["summary"]["state"],
                         "needs-attention")
        self.assertEqual(target.read_bytes(), original)

    def test_custom_harness_home_requires_matching_launcher_environment(self):
        self.call("apply", "--runtime", "herdr", *self.flags)
        self.set_lead()
        custom = self.home / "Owner's Codex"
        seed_permissions(custom, "codex")
        flags = ("--codex-home", custom, *self.flags)
        report = self.call("apply", *flags, code=1)
        self.assertIn("CODEX_HOME", " ".join(report["issues"]))
        self.assertFalse(self.programs.exists())
        with patch.dict(os.environ, CODEX_HOME=str(custom)):
            self.call("apply", *flags)
            self.assertEqual(self.call("doctor", "--strict", *flags)["summary"]["state"], "converged")

    def test_existing_ledger_without_workers_is_readable_and_upgrades_on_write(self):
        self.call("apply", "--runtime", "none")
        path = self.home / ".agents/local/ledger.db"
        with closing(sqlite3.connect(path)) as db:
            db.execute("DROP TABLE workers")
        previous = path.read_bytes()
        self.assertEqual(self.call("worker", "list")["workers"], [])
        self.assertEqual(path.read_bytes(), previous)
        self.assertFalse(path.with_suffix(".db-wal").exists())
        self.worker("add")
        self.assertEqual(len(self.call("worker", "list")["workers"]), 1)

    def test_two_identities_mapping_to_one_template_block_before_writes(self):
        self.call("apply", "--runtime", "herdr", *self.flags)
        self.set_lead()
        self.worker("add", model="vendor/example")
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("INSERT INTO workers VALUES ('codex', 'vendor:example', 'high', NULL)")
        blocked = self.call("apply", *self.flags, code=1)
        self.assertIn("same Herdr filename", " ".join(blocked["issues"]))
        self.assertFalse(self.programs.exists())
        self.assertFalse((self.core / "templates").exists())

    def test_worker_add_rejects_filename_collisions(self):
        self.call("apply", "--harnesses", "codex", "--runtime", "none")
        self.worker("add", model="vendor/example")
        for model in ("vendor:example", "Vendor/example"):
            with self.subTest(model=model):
                error = self.worker("add", model=model, code=1)["error"]
                self.assertEqual(error["code"], "invalid_state")
                self.assertIn("same Herdr filename", error["message"])
        self.assertEqual([row["model"] for row in self.call("worker", "list")["workers"]], ["vendor/example"])

    def test_worker_add_rejects_models_herdr_cannot_run(self):
        self.call("apply", "--harnesses", "codex", "--runtime", "none")
        for model in ("Model: Preview", "vendor/model:"):
            with self.subTest(model=model):
                error = self.worker("add", model=model, code=1)["error"]
                self.assertEqual(error["code"], "invalid_state")
                self.assertIn("Herdr cannot run", error["message"])
        self.worker("add", model="vendor/model:tag preview")
        self.assertEqual([row["model"] for row in self.call("worker", "list")["workers"]], ["vendor/model:tag preview"])

    def test_worker_add_rejects_canonically_equivalent_filenames(self):
        composed, decomposed = "\uac00", "\u1100\u1161"
        for order, (first, second) in enumerate(((decomposed, composed), (composed, decomposed))):
            home = self.root / f"order-{order}"
            home.mkdir()
            with self.subTest(first=first), patch.object(self, "home", home):
                self.call("apply", "--harnesses", "codex", "--runtime", "none")
                self.worker("add", model=first)
                before = self.call("worker", "list")["workers"]
                self.assertEqual([row["model"] for row in before], [first])
                error = self.worker("add", model=second, code=1)["error"]
                self.assertEqual(error["code"], "invalid_state")
                self.assertIn("same Herdr filename", error["message"])
                self.assertEqual(self.call("worker", "list")["workers"], before)

    def test_apply_preflight_rejects_existing_canonically_equivalent_filenames(self):
        self.install()
        self.worker("add", model="\uac00")
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("INSERT INTO workers VALUES ('codex', ?, 'high', NULL)", ("\u1100\u1161",))
        receipt = self.receipt.read_bytes()
        with patch.object(paths, "is_volume_case_insensitive", return_value=False):
            report = self.call("apply", "--dry-run", *self.flags, code=1)
        self.assertIn("same Herdr filename", " ".join(report["issues"]))
        self.assertEqual(self.receipt.read_bytes(), receipt)
        self.assertFalse((self.core / "templates").exists())

    def test_effort_guidance_matches_captured_help(self):
        fixtures = ROOT / "tests/fixtures"
        claude = (fixtures / "claude-2.1.358-effort.txt").read_text(encoding="utf-8")
        agy = (fixtures / "agy-1.6.4-effort.txt").read_text(encoding="utf-8")
        copilot = (fixtures / "copilot-1.0.129-reasoning-effort.txt").read_text(encoding="utf-8")
        captures = {"claude": claude.partition("(")[2].partition(")")[0].split(", "),
                    "agy": agy.partition("(")[2].partition(")")[0].split("|"),
                    "copilot": copilot.partition("[possible values: ")[2].partition("]")[0].split(", ")}
        settings = {row["harness"]: row for row in self.call("harness", "list")["harnesses"]}
        for key in harnesses.REGISTRY:
            self.assertEqual(settings[key]["worker_permission_modes"], list(harnesses.WORKER_PERMISSION_MODES.get(key, ())))
            choices = ["default", *captures[key]] if key in captures else None
            with self.subTest(harness=key):
                self.assertEqual(settings[key]["effort_choices"], choices)
        self.call("apply", "--harnesses", ",".join(captures), "--runtime", "none")
        for key in captures:
            self.worker("add", key, "example", "high")
            error = self.worker("add", key, "example", "unlisted", code=2)["error"]
            self.assertEqual(error["code"], "invalid_usage")
            report = self.call("assign", "--task-id", key, "--role", "code-review", "--harness", key,
                               "--model", "example", "--effort", "unlisted", "--trust-level", "trusted")
            self.assertIn("Known choices:", report["warnings"][0])
            decision = ("binding", "retire", "--actor", "owner", "--reason", "Review",
                        "--role", "code-review", "--harness", key, "--model", "other",
                        "--route", "default", "--effort", "unlisted")
            self.assertEqual(self.call(*decision)["warnings"], report["warnings"])
            self.assertNotIn("warnings", self.call(*decision))
            self.assertEqual(self.set_lead(key, effort="unlisted")["warnings"], report["warnings"])
            with closing(sqlite3.connect(self.database)) as db, db:
                db.execute("INSERT INTO workers VALUES (?, 'legacy', 'unlisted', NULL)", (key,))
            self.assertIn("unlisted", [row["effort"] for row in self.call("worker", "list")["workers"]])
            self.worker("remove", key, "legacy", "unlisted")

    def test_kimi_templates_label_expected_effort_even_with_identical_argv(self):
        fields = [herdr.parse_herdr_template_frontmatter(herdr.render_template("kimi", "example", effort))
                  for effort in ("high", "low")]
        self.assertEqual(fields[0]["command"], fields[1]["command"])
        for effort, row in zip(("high", "low"), fields):
            self.assertIn(f"Expected effort is {effort}. Verify the displayed effort before scoring.", row["description"])

    def test_failed_receipt_write_rolls_back_stale_template_deletion(self):
        self.call("apply", "--runtime", "herdr", *self.flags)
        self.set_lead()
        self.worker("add")
        self.call("apply", *self.flags)
        template = self.core / "templates/codex-vendor-example-preview-high.md"
        previous = template.read_bytes()
        self.worker("remove")
        atomic_file = paths.atomic_file

        def fail_receipt(path, data, mode, info):
            if path.name == "gongyu.json":
                raise OSError("test receipt write failed")
            return atomic_file(path, data, mode, info)

        with patch.object(paths, "atomic_file", side_effect=fail_receipt):
            self.call("apply", *self.flags, code=1)
        self.assertEqual(template.read_bytes(), previous)
        self.call("apply", *self.flags)
        self.assertFalse(template.exists())

    def test_receipt_uses_logical_entries_in_live_homes(self):
        self.install(worker=True)
        saved = json.loads(self.receipt.read_bytes())
        self.assertEqual(saved["schema_version"], 4)
        self.assertEqual(saved["herdr_assets"], {
            "templates": {self.template.name: hashlib.sha256(self.template.read_bytes()).hexdigest()},
            "programs": ["codex-tech-lead"],
            "program_digests": {"codex-tech-lead": herdr.program_digest(
                json.loads(self.programs.read_bytes())["programs"]["codex-tech-lead"])},
        })
        alternate = ("--herdr-app-home", self.home / "Other App", "--herdr-core-home", self.home / "Other Core")
        self.call("uninstall", *alternate)
        self.assertTrue(self.template.is_file())
        self.assertIn("codex-tech-lead", json.loads(self.programs.read_bytes())["programs"])

    def test_template_only_installation_keeps_schema_three(self):
        self.call("apply", "--runtime", "herdr", *self.flags)
        self.worker("add")
        self.call("apply", *self.flags)
        receipt = parse_record(self.receipt.read_bytes())
        self.assertEqual(receipt["schema_version"], 3)
        self.assertEqual(receipt["herdr_assets"], {
            "templates": {self.template.name: hashlib.sha256(self.template.read_bytes()).hexdigest()},
            "programs": [],
        })
        self.call("apply", "--check", *self.flags)
        self.call("uninstall", *self.flags)
        self.assertFalse(self.template.exists())

    def test_receipt_rejects_paths_and_unreleased_directory_format(self):
        self.install()
        saved = {**json.loads(self.receipt.read_bytes()), "schema_version": 3}
        valid = {"templates": {"codex-example-default.md": "a" * 64}, "programs": ["codex-tech-lead"]}
        self.assertEqual(parse_record(json.dumps({**saved, "herdr_assets": valid}).encode())["herdr_assets"], valid)
        for template, digest in (("../codex-example.md", "a" * 64), ("codex-example.md", 1),
                                 ("codex-example.md", "invalid"), (r"codex-escape\file.md", "a" * 64)):
            with self.subTest(template=template, digest=digest), self.assertRaises(ValueError):
                parse_record(json.dumps({**saved, "herdr_assets": {**valid, "templates": {template: digest}}}).encode())
        for digests in ({}, ["a" * 64], {"codex-tech-lead": None}, {"codex-tech-lead": "invalid"},
                        {"claude-tech-lead": "a" * 64}):
            with self.subTest(digests=digests), self.assertRaisesRegex(ValueError, "invalid Herdr launcher digests"):
                parse_record(json.dumps({**saved, "schema_version": 4,
                                         "herdr_assets": {**valid, "program_digests": digests}}).encode())
        with self.assertRaisesRegex(ValueError, "invalid Herdr ownership record"):
            parse_record(json.dumps({**saved, "herdr_assets": {
                **valid, "program_digests": {"codex-tech-lead": "a" * 64},
            }}).encode())
        with self.assertRaisesRegex(ValueError, "invalid Herdr ownership record"):
            parse_record(json.dumps({**saved, "schema_version": 4, "herdr_assets": valid}).encode())
        other = self.put(self.home / "Other/templates/codex-personal.md", b"owner file")
        old = {"templates": {str(other.parent): [other.name]}, "programs": {}}
        self.put(self.receipt, json.dumps({**saved, "herdr_assets": old}))
        for command in ("apply", "doctor", "uninstall"):
            report = self.call(command, *self.flags, code=1)
            self.assertIn("directory-based", " ".join(report["issues"]))
            self.assertEqual(other.read_bytes(), b"owner file")

    def test_hash_mismatch_blocks_rewrite_and_stale_deletion_then_warns_on_uninstall(self):
        self.install(worker=True)
        owner = b"---\nname: owner\ncommand: example\n---\nOwner notes\n"
        self.put(self.template, owner)
        for stale in (False, True):
            if stale:
                self.worker("remove")
            for command in ("apply", "doctor"):
                report = self.call(command, *self.flags, code=1)
                self.assertIn("edited", " ".join(report["issues"]).lower())
                self.assertEqual(self.template.read_bytes(), owner)
        removed = self.call("uninstall", *self.flags)
        self.assertIn("edited", " ".join(removed["warnings"]).lower())
        self.assertIn({"group": "herdr-template", "path": str(self.template), "status": "skip"}, removed["actions"])
        self.assertEqual(self.template.read_bytes(), owner)

    def test_create_never_replaces_a_file_that_appears_after_check(self):
        self.install()
        self.worker("add")
        read_target = herdr.read_target

        def create_after_check(path, **kwargs):
            target = read_target(path, **kwargs)
            if path == self.template and target is None:
                self.put(path, b"owner file")
            return target

        with patch.object(herdr, "read_target", side_effect=create_after_check):
            self.call("apply", *self.flags, code=1)
        self.assertEqual(self.template.read_bytes(), b"owner file")

    def test_missing_worker_source_blocks_stale_removals(self):
        self.install(worker=True)
        previous = self.template.read_bytes()
        with closing(sqlite3.connect(self.database)) as db:
            db.execute("DROP TABLE workers")
        for move_database in (False, True):
            if move_database:
                self.database.rename(self.database.with_suffix(".backup"))
            for command in ("apply", "doctor"):
                report = self.call(command, *self.flags, code=1)
                self.assertIn("restore", " ".join(report["issues"]).lower())
                self.assertFalse(any(a["status"] == "remove" for a in report["actions"]))
                self.assertEqual(self.template.read_bytes(), previous)

    def test_recreated_ledger_without_agent_history_blocks_stale_removal(self):
        self.install(worker=True)
        previous = self.template.read_bytes()
        self.database.rename(self.database.with_suffix(".backup"))
        self.call("harness", "set", "--harness", "codex", "--route", "example")
        self.assertEqual(self.call("worker", "list")["workers"], [])
        with closing(sqlite3.connect(self.database)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM agents").fetchone()[0], 0)
        for command in ("doctor", "apply"):
            with self.subTest(command=command):
                report = self.call(command, *self.flags, code=1)
                self.assertIn("restore", " ".join(report["issues"]).lower())
                self.assertFalse(any(a["status"] == "remove" for a in report["actions"]))
                self.assertEqual(self.template.read_bytes(), previous)

    def test_deliberately_empty_worker_list_with_agents_removes_templates(self):
        self.install(worker=True)
        self.worker("remove")
        report = self.call("doctor", "--strict", *self.flags, code=1)
        self.assertEqual(report["summary"]["state"], "needs-apply")
        self.call("apply", *self.flags)
        self.assertFalse(self.template.exists())

    def test_doctor_uses_the_same_lead_snapshot_for_plan_and_launch(self):
        self.install()
        build = apply.build
        leads, workers = ledger.leads, ledger.workers

        def change_after_planning(*args, **kwargs):
            plan = build(*args, **kwargs)
            with patch.object(ledger, "leads", leads), patch.object(ledger, "workers", workers):
                self.set_lead(model="replacement")
                self.worker("add")
            return plan

        with (patch.object(apply, "build", side_effect=change_after_planning),
              patch.object(ledger, "leads", wraps=leads) as read_lead,
              patch.object(ledger, "workers", wraps=workers) as read_workers):
            report = self.call("doctor", "--strict", *self.flags)
            self.assertEqual((read_lead.call_count, read_workers.call_count), (1, 1))
        self.assertEqual(report["leads"][0]["model"], "example")
        self.assertEqual(self.call("doctor", "--strict", *self.flags, code=1)["summary"]["state"], "needs-apply")

    def test_herdr_home_boundaries_apply_only_to_herdr_runtime(self):
        self.install()
        for option in ("--herdr-core-home", "--herdr-app-home"):
            for root in (self.home, self.root, self.home / ".agents/local/Herdr", self.home / ".codex/Herdr"):
                with self.subTest(option=option, root=root):
                    for cmd in ("doctor", "apply"):
                        report = self.call(cmd, *self.flags, option, root, code=1)
                        self.assertIn("Herdr", " ".join(report["issues"]))
        self.call("apply", "--runtime", "none", *self.flags, "--herdr-app-home", self.home)

    def test_herdr_homes_cannot_overlap_unselected_harnesses(self):
        for root in (self.home / ".claude", self.home / ".gemini", self.home / ".copilot",
                     self.home / ".kimi-code"):
            flags = ("--harnesses", "codex", "--runtime", "herdr", *self.flags, "--herdr-app-home", root)
            with self.subTest(root=root):
                before = (root.exists(), set(root.rglob("*")))
                for cmd in ("doctor", "apply"):
                    report = self.call(cmd, *flags, code=1)
                    self.assertIn("Herdr home overlaps", " ".join(report["issues"]))
                self.assertEqual((root.exists(), set(root.rglob("*"))), before)
        flags = ("--harnesses", "codex", "--runtime", "herdr", *self.flags,
                 "--copilot-home", self.core / "external-copilot")
        for cmd in ("doctor", "apply"):
            report = self.call(cmd, *flags, code=1)
            self.assertIn("Herdr home overlaps", " ".join(report["issues"]))

    def test_uninstall_ignores_herdr_roots_without_owned_assets(self):
        args = ("--herdr-app-home", self.home, "--herdr-core-home", self.home / ".codex")
        self.call("apply", "--runtime", "none", *args)
        self.assertEqual(json.loads(self.receipt.read_bytes())["schema_version"], 2)
        self.call("uninstall", *args)
        self.assertFalse(self.receipt.exists())

    def test_uninstall_build_reports_overlap_inside_harness_home(self):
        self.install(worker=True)
        for root in (self.home / ".agents/local/Herdr", self.home / ".codex/Herdr"):
            with self.subTest(root=root):
                owned = self.put(root / "templates" / self.template.name, self.template.read_bytes())
                homes = paths.Homes(self.home, self.home / ".codex", self.home / ".copilot", root, self.app)
                plan = uninstall.build(homes)
                self.assertIn("Herdr home overlaps", " ".join(plan.issues))
                self.assertFalse(any(a.group == "herdr-template" and a.status == "remove" for a in plan.actions))
                self.call("uninstall", *self.flags, "--herdr-core-home", root, code=1)
                self.assertEqual(owned.read_bytes(), self.template.read_bytes())
                self.assertTrue(self.receipt.exists())

    def test_herdr_home_cannot_contain_effective_home_with_external_harness_roots(self):
        codex, copilot = self.root / "external-codex", self.root / "external-copilot"
        homes = paths.Homes(self.home, codex, copilot, self.home, self.app)
        aliases = {self.home / leaf: self.root / ("external-" + leaf[1:])
                   for leaf in (".claude", ".gemini", ".codex", ".copilot", ".kimi-code")}
        resolve = paths.identity

        def resolve_alias(path, **kwargs):
            return resolve(aliases.get(path, path), **kwargs)

        with patch.object(paths, "identity", side_effect=resolve_alias), self.assertRaisesRegex(ValueError, "Herdr home"):
            paths.check_herdr_homes(homes)

    def test_case_colliding_receipt_filenames_are_rejected(self):
        self.install(worker=True)
        saved = json.loads(self.receipt.read_bytes())
        templates = saved["herdr_assets"]["templates"]
        alt = self.template.name.replace("example", "Example")
        templates[alt] = templates[self.template.name]
        raw = json.dumps(saved).encode()
        self.put(self.receipt, raw)
        for cmd in ("doctor", "apply", "uninstall"):
            with self.subTest(cmd=cmd):
                report = self.call(cmd, *self.flags, code=1)
                self.assertIn("case-insensitive", " ".join(report["issues"]))
                self.assertEqual(self.receipt.read_bytes(), raw)
                self.assertTrue(self.template.exists())

    def test_case_colliding_workers_cannot_create_an_invalid_receipt(self):
        self.install()
        self.worker("add", model="example")
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("INSERT INTO workers VALUES ('codex', 'Example', 'high', NULL)")
        before = self.receipt.read_bytes()
        with patch.object(paths, "is_volume_case_insensitive", return_value=False):
            report = self.call("apply", *self.flags, code=1)
        self.assertIn("same Herdr filename", " ".join(report["issues"]))
        self.assertFalse(self.template.parent.exists())
        self.assertEqual(self.receipt.read_bytes(), before)

    def test_read_only_stale_template_blocks_reconciliation(self):
        self.install(worker=True)
        self.worker("remove")
        previous = self.template.read_bytes()
        self.template.chmod(stat.S_IREAD)
        try:
            for cmd in ("doctor", "apply"):
                with self.subTest(cmd=cmd):
                    report = self.call(cmd, *self.flags, code=1)
                    self.assertIn("Read-only destination", " ".join(report["issues"]))
                    self.assertFalse(any(a["status"] == "remove" for a in report["actions"]))
                    self.assertEqual(self.template.read_bytes(), previous)
        finally:
            if self.template.exists():
                self.template.chmod(stat.S_IREAD | stat.S_IWRITE)
        self.call("apply", *self.flags)
        self.assertFalse(self.template.exists())

    def test_read_only_programs_conflict_for_update_and_uninstall(self):
        self.install()
        self.set_lead(model="change")
        previous = self.programs.read_bytes()
        self.programs.chmod(stat.S_IREAD)
        try:
            for cmd in ("apply", "doctor", "uninstall"):
                report = self.call(cmd, *self.flags, code=1)
                self.assertIn("Read-only destination", " ".join(report["issues"]))
                self.assertEqual(self.programs.read_bytes(), previous)
        finally:
            self.programs.chmod(stat.S_IREAD | stat.S_IWRITE)

    def test_program_rewrites_reject_duplicates_nonfinite_and_precision_loss(self):
        self.install()
        original = self.programs.read_text(encoding="utf-8").strip()
        self.set_lead(model="replacement")
        for literal, message in (('"programs":{}', "duplicate JSON key"),
                                 ('"meta":{"duplicate":1,"duplicate":2}', "duplicate JSON key"),
                                 ('"meta":NaN', "nonfinite"),
                                 ('"meta":Infinity', "nonfinite"),
                                 ('"meta":-Infinity', "nonfinite"),
                                 ('"meta":1e400', "numeric"),
                                 ('"meta":0.1234567890123456789', "numeric")):
            with self.subTest(literal=literal):
                previous = (original[:-1] + "," + literal + "}").encode()
                self.put(self.programs, previous)
                for cmd in ("apply", "doctor", "uninstall"):
                    report = self.call(cmd, *self.flags, code=1)
                    self.assertIn(message, " ".join(report["issues"]))
                    self.assertEqual(self.programs.read_bytes(), previous)

    def test_managed_destination_links_are_preserved(self):
        if os.name == "nt" and not paths.can_create_symlinks():
            self.skipTest("Host cannot create file symlinks")
        self.install(worker=True)
        for path in (self.programs, self.template):
            original = path.read_bytes()
            target = self.home / "linked target"
            path.rename(target)
            try:
                path.symlink_to(target)
                for broken in (False, True):
                    if broken:
                        target.unlink()
                    with self.subTest(path=path.name, broken=broken):
                        for cmd in ("apply", "doctor", "uninstall"):
                            report = self.call(cmd, *self.flags, code=1)
                            self.assertIn(str(path), " ".join(report["issues"]))
                            self.assertTrue(path.is_symlink())
                            if broken:
                                self.assertFalse(target.exists())
                            else:
                                self.assertEqual(target.read_bytes(), original)
            finally:
                path.unlink(missing_ok=True)
                target.unlink(missing_ok=True)
                self.put(path, original)

    def test_legacy_herdr_receipt_and_ledger_upgrade_then_uninstall(self):
        self.call("apply", "--runtime", "herdr", *self.flags)
        self.set_lead()
        self.assertEqual(json.loads(self.receipt.read_bytes())["schema_version"], 2)
        manual = self.put(self.core / "templates/manual.md", "---\nname: manual\ncommand: owner\n---\n")
        self.put(self.programs, '{"programs":{"owner":{"run":["owner"]}}}')
        with closing(sqlite3.connect(self.database)) as db:
            db.execute("DROP TABLE workers")
        before = self.database.read_bytes()
        self.assertEqual(self.call("doctor", "--strict", *self.flags, code=1)["summary"]["state"], "needs-apply")
        self.assertEqual(self.database.read_bytes(), before)
        self.call("apply", *self.flags)
        self.worker("add")
        self.call("apply", *self.flags)
        self.call("uninstall", *self.flags)
        self.assertTrue(manual.exists())
        self.assertFalse(self.template.exists())
        self.assertEqual(json.loads(self.programs.read_bytes()), {"programs": {"owner": {"run": ["owner"]}}})

    def test_copilot_home_mismatch_blocks_program_creation(self):
        self.call("apply", "--runtime", "herdr", *self.flags)
        self.set_lead("copilot")
        home = self.home / "Copilot Config"
        with patch.dict(os.environ, COPILOT_HOME=str(self.home / "Another Copilot")):
            blocked = self.call("apply", *self.flags, "--copilot-home", home, code=1)
            self.assertIn("COPILOT_HOME", " ".join(blocked["issues"]))
            self.assertFalse(self.programs.exists())
        with patch.dict(os.environ, COPILOT_HOME=str(home)):
            self.call("apply", *self.flags, "--copilot-home", home)
        self.assertIn("copilot-tech-lead", json.loads(self.programs.read_bytes())["programs"])

    def test_program_creation_and_update_rollback(self):
        self.call("apply", "--runtime", "herdr", *self.flags)
        self.set_lead()
        self.set_lead("agy")
        for update in (False, True):
            with self.subTest(update=update):
                before = self.programs.read_bytes() if update else None
                mode = stat.S_IMODE(self.programs.stat().st_mode) if update else None
                with patch.object(ledger, "sync_catalogs", side_effect=OSError("test transaction failure")):
                    report = self.call("apply", *self.flags, code=1)
                self.assertIn("test transaction failure", " ".join(report["issues"]))
                if update:
                    self.assertEqual(self.programs.read_bytes(), before)
                    self.assertEqual(stat.S_IMODE(self.programs.stat().st_mode), mode)
                else:
                    self.assertFalse(self.programs.exists())
                self.call("apply", *self.flags)
                if not update:
                    if os.name != "nt":
                        self.programs.chmod(0o640)
                    self.set_lead(model="replacement")

    def test_uninstall_with_two_leads_removes_both_owned_keys(self):
        self.install()
        before = json.loads(self.programs.read_bytes())
        before["programs"]["owner"] = {"run": ["owner"]}
        self.put(self.programs, json.dumps(before))
        self.set_lead("claude")
        self.call("apply", *self.flags)
        after = json.loads(self.programs.read_bytes())
        self.assertEqual(after["programs"]["codex-tech-lead"], before["programs"]["codex-tech-lead"])
        self.assertIn("claude-tech-lead", after["programs"])
        self.call("uninstall", *self.flags)
        self.assertEqual(json.loads(self.programs.read_bytes()), {"programs": {"owner": {"run": ["owner"]}}})

    def test_invalid_worker_rows_are_reported_before_writes(self):
        self.install(worker=True)
        for column, value in (("model", b"example"), ("harness", "unknown"), ("effort", "!invalid"),
                              ("permission_mode", "invalid")):
            with self.subTest(column=column):
                with closing(sqlite3.connect(self.database)) as db, db:
                    before = db.execute(f"SELECT {column} FROM workers").fetchone()[0]
                    db.execute(f"UPDATE workers SET {column}=?", (value,))
                try:
                    self.assertEqual(self.call("worker", "list", code=1)["error"]["code"], "invalid_ledger")
                    self.assertEqual(self.worker("add", model="other", code=1)["error"]["code"], "invalid_ledger")
                    report = self.call("doctor", *self.flags, code=1)
                    self.assertIn("worker row", " ".join(report["issues"]).lower())
                    with closing(sqlite3.connect(self.database)) as db:
                        self.assertEqual(db.execute("SELECT COUNT(*) FROM workers").fetchone()[0], 1)
                finally:
                    with closing(sqlite3.connect(self.database)) as db, db:
                        db.execute(f"UPDATE workers SET {column}=?", (before,))

    def test_non_worker_writer_validates_workers_before_clearing_lead(self):
        self.install(worker=True)
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("UPDATE workers SET model=?", (b"example",))
        report = self.call("lead", "remove", "--harness", "codex", "--actor", "owner", code=1)
        self.assertEqual(report["error"]["code"], "invalid_ledger")
        with ledger.read_database(self.database) as db:
            self.assertEqual(ledger.leads(db)[0]["model"], "example")

    def test_render_normalizes_crlf_source(self):
        expected = herdr.render_template("codex", "example", "high")
        original = assets.read("herdr/templates/codex.md.template")
        with patch.object(assets, "read", return_value=original.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")):
            self.assertEqual(herdr.render_template("codex", "example", "high"), expected)

    def test_harness_home_comparison_uses_filesystem_identity(self):
        with patch.object(paths, "identity", return_value=self.home / "resolved"):
            homes = paths.Homes(self.home, self.home / "Codex", self.home / "Copilot", self.core, self.app)
            for harness in ("codex", "copilot"):
                variable = f"{harness.upper()}_HOME"
                self.assertFalse(paths.launcher_home_differs(homes, harness, {variable: str(self.home / "alias")}))

    def test_corrupt_herdr_ledger_has_one_conflict(self):
        self.install()
        self.put(self.database, b"corrupt")
        for cmd in ("apply", "doctor"):
            result = self.call(cmd, *self.flags, code=1)
            self.assertEqual([a for a in result["actions"] if a["group"] == "ledger"], [
                {"group": "ledger", "path": str(self.database), "status": "conflict"},
            ])
            self.assertEqual(len([issue for issue in result["issues"] if str(self.database) in issue]), 1)

    def test_installed_worker_mode_descriptions_match_argv(self):
        self.install()
        cases = (
            ("claude", None, "--permission-mode", "auto", "auto mode"),
            ("claude", "manual", "--permission-mode", "manual", "manual mode"),
            ("agy", None, "--mode", "auto", "auto mode"),
            ("agy", "accept-edits", "--mode", "accept-edits", "accept-edits mode"),
            ("agy", "inherit", "--mode", None, "inherits user settings"),
        )
        for harness, mode, _, _, _ in cases:
            opts = ("--permission-mode", mode) if mode else ()
            self.worker("add", harness, mode or "example", "default", *opts)
        self.call("apply", *self.flags)
        for harness, mode, flag, effective_mode, description in cases:
            name = herdr.template_name(harness, mode or "example", "default")
            with self.subTest(name=name):
                data = (self.core / "templates" / name).read_text(encoding="utf-8")
                fields = herdr.parse_herdr_template_frontmatter(data)
                argv = shlex.split(herdr.decode_herdr_scalar(fields["command"]))
                if effective_mode is None:
                    self.assertNotIn(flag, argv)
                else:
                    self.assertEqual(argv[argv.index(flag) + 1], effective_mode)
                self.assertIn(description, herdr.decode_herdr_scalar(fields["description"]))
