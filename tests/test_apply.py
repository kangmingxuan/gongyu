import json
import os
import tomllib
from unittest.mock import patch

from tests import HostCase, OVERLAY
from gongyu import assets, herdr, paths
from gongyu.guidance import quote


class ApplyTests(HostCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, CODEX_HOME=str(self.home / ".codex")))

    def test_kimi_worker_only_install_and_uninstall(self):
        self.which.side_effect = lambda name: name if name in ("kimi", *herdr.TOOLS) else None
        self.put(".agents/local/tech-lead.md", OVERLAY)
        report = self.call("apply", "--harnesses", "kimi", "--runtime", "herdr")
        self.assertEqual(report["selection"]["harnesses"], ["kimi"])
        self.assertFalse({action["group"] for action in report["actions"]} & {"link", "role"})
        self.assertEqual({path.name for path in self.home.iterdir()}, {".agents"})
        self.call("apply", "--check")
        custom_codex = str(self.root / "codex config")
        for flags in ((), ("--harnesses", "kimi", "--runtime", "herdr", "--codex-home", custom_codex)):
            with self.subTest(flags=flags):
                diagnosed = self.call("doctor", "--strict", *flags, code=1)
                self.assertEqual(diagnosed["summary"]["state"], "needs-onboarding")
                step = diagnosed["next"]
                self.assertIn("add a lead-capable harness", step.lower())
                self.assertIn("gongyu apply --dry-run", step)
                self.assertIn(f"--home {quote(str(self.home))}", step)
                self.assertIn(f"--harnesses {quote('kimi,<lead-capable-harness>')}", step)
                self.assertEqual(step.count("--harnesses"), 1)
                if flags:
                    self.assertIn("--runtime herdr", step)
                    self.assertIn(f"--codex-home {quote(custom_codex)}", step)
                self.assertNotIn("launch_commands", diagnosed)
        rejected = self.call("lead", "set", "--actor", "owner", "--harness", "kimi",
                             "--route", "default", "--model", "example", "--effort", "default", code=1)
        self.assertEqual(rejected["error"]["code"], "invalid_state")
        self.assertIn("Kimi is worker-only", rejected["error"]["message"])

        self.which.side_effect = lambda name: name if name in ("kimi", "codex", *herdr.TOOLS) else None
        self.seed_permission_baseline("codex")
        mixed = self.call("apply", "--harnesses", "kimi,codex")
        self.assertEqual(mixed["selection"]["harnesses"], ["kimi", "codex"])
        roles = [action for action in mixed["actions"] if action["group"] == "role"]
        self.assertEqual([action["path"] for action in roles], [str(self.home / ".codex/tech-lead.config.toml")])
        self.set_lead()
        self.call("apply")
        self.assertTrue(self.call("doctor", "--strict")["summary"]["converged"])
        self.call("uninstall")
        self.assertFalse((self.home / ".codex/tech-lead.config.toml").exists())
        self.assertFalse((self.home / ".agents/gongyu.json").exists())
        self.assertFalse((self.home / ".kimi-code").exists())
        self.assertEqual(self.call("doctor")["summary"]["state"], "fresh")

    def test_crlf_overlay_compiles_to_lf_only_roles(self):
        self.which.side_effect = lambda name: name if name in ("claude", "codex") else None
        source = self.put(".agents/local/tech-lead.md", OVERLAY.replace("\n", "\r\n").encode())
        self.call("apply", "--harnesses", "claude,codex", "--runtime", "none")
        for rel in (".claude/agents/tech-lead.md", ".codex/tech-lead.config.toml"):
            with self.subTest(role=rel):
                generated = (self.home / rel).read_bytes()
                self.assertNotIn(b"\r", generated)
                self.assertIn(b"\n", generated)
                if rel.endswith(".toml"):
                    body = tomllib.loads(generated.decode())["developer_instructions"]
                    self.assertNotIn("\r", body)
                    self.assertIn(OVERLAY, body)
                else:
                    self.assertIn(OVERLAY.encode(), generated)
        self.assertIn(b"\r\n", source.read_bytes())

    def test_generated_overlay_precedence_appears_once(self):
        self.put(".agents/local/tech-lead.md", "## Harness Notes\n\nCheck the local CLI.\n")
        for _ in range(2):
            self.call("apply")
        role = self.home / ".codex/tech-lead.config.toml"
        body = tomllib.loads(role.read_text(encoding="utf-8"))["developer_instructions"]
        self.assertEqual(body.count("## Local Overlay Precedence"), 1)
        self.assertLess(body.index("## Local Overlay Precedence"), body.index("## Harness Notes"))

    def test_create_prose_overlay_and_preserve_local_files_on_reapply(self):
        self.call("apply", "--harnesses", "codex,copilot", "--runtime", "none")
        local = self.home / ".agents/local"
        overlay = local / "tech-lead.md"
        starter = assets.read("roles/local-tech-lead.md.template").decode()
        self.assertEqual(overlay.read_bytes().decode(), starter)
        self.assertIn(overlay.read_bytes().decode().strip(), tomllib.loads(
            (self.home / ".codex/tech-lead.config.toml").read_text(encoding="utf-8"))["developer_instructions"])
        self.put(overlay, OVERLAY)
        self.call("binding", "promote", "--role", "code-review", "--harness", "agy", "--model", "example",
                  "--actor", "owner", "--route", "default", "--effort", "default",
                  "--reason", "owner choice")
        matrix = local / "matrix.md"
        expected = matrix.read_bytes()
        self.assertIn(b"primary", expected)
        matrix.unlink()
        self.call("apply")
        self.assertEqual(matrix.read_bytes(), expected)
        self.put(matrix, "owner snapshot\n")
        self.put(local / "dispatch-log.md", "prior evidence\n")
        private = [overlay, matrix, local / "ledger.db", local / "dispatch-log.md"]
        before = [(p.read_bytes(), p.stat().st_mtime_ns) for p in private]
        self.call("apply", "--harnesses", "all", "--update-core")
        self.call("uninstall")
        self.assertEqual([(p.read_bytes(), p.stat().st_mtime_ns) for p in private], before)

    def test_upgrade_with_core_drift_requires_review_before_scope_migration(self):
        self.seed_permission_baseline("codex")
        self.which.side_effect = lambda name: name
        self.put(".agents/local/tech-lead.md", OVERLAY)
        self.call("apply", "--harnesses", "codex", "--runtime", "herdr")
        policy = self.put(".agents/sources/tech-lead.md", "Previous policy")
        manual = self.put(".agents/skills/hc/SKILL.md", "Owner notes")
        old = dict(schema_version=1, gongyu_version="0.11.0", harnesses=["codex"], runtime="herdr", manuals="generate")
        record = self.put(".agents/gongyu.json", json.dumps(old))
        self.assertIn("--update-core", self.call("doctor")["next"])
        self.call("apply", code=1)
        preview = self.call("apply", "--dry-run", "--update-core")
        self.assertEqual({row["group"] for row in preview["actions"] if row["status"] == "update"}, {"scope", "core"})
        self.assertEqual(json.loads(record.read_bytes()), old)
        self.assertEqual(policy.read_bytes(), b"Previous policy")
        self.call("apply", "--update-core")
        self.assertEqual(policy.read_bytes(), assets.read("roles/tech-lead.md"))
        self.assertEqual(json.loads(record.read_bytes())["schema_version"], 2)
        self.assertEqual(manual.read_bytes(), b"Owner notes")
        self.set_lead()
        self.call("apply")
        self.assertEqual(self.call("doctor", "--strict")["summary"]["state"], "converged")

    def test_concurrent_apply_stops_before_writing_and_can_retry(self):
        with paths.installation_lock(self.home):
            self.assertIn("Another gongyu apply", str(self.call("apply", code=1)["issues"]))
            self.assertEqual(list(self.home.iterdir()), [])
        self.call("apply")

    def test_pending_changes_message_uses_the_count(self):
        self.put(".agents/local/tech-lead.md", OVERLAY)
        report = self.call("apply", "--check", code=1)
        count = report["summary"]["planned_writes"]
        self.assertGreater(count, 1)
        self.assertEqual(report["error"]["message"], f"{count} file changes are pending.")
        self.call("apply")
        role = self.home / ".codex/tech-lead.config.toml"
        role.chmod(0o600)  # Role files are read-only; Windows refuses to delete them otherwise.
        role.unlink()
        report = self.call("apply", "--check", code=1)
        self.assertEqual(report["summary"]["planned_writes"], 1)
        self.assertEqual(report["error"]["message"], "1 file change is pending.")

    def test_two_phase_and_day_n(self):
        self.seed_permission_baseline("codex")
        globals_ = [self.put(name, "Owner rules") for name in (".agents/AGENTS.md", ".claude/CLAUDE.md",
                    ".gemini/AGENTS.md", ".codex/AGENTS.md", ".copilot/copilot-instructions.md")]
        before = set(self.home.rglob("*"))
        self.call("apply", "--dry-run")
        self.call("apply", "--check", code=1)
        self.assertEqual(set(self.home.rglob("*")), before)
        self.call("apply")
        role = self.home / ".codex/tech-lead.config.toml"
        self.assertTrue(paths.is_readonly(role.stat().st_mode))
        self.call("apply", "--check")
        log = self.put(".agents/local/dispatch-log.md", "An earned sample\n")
        self.put(".agents/local/tech-lead.md", OVERLAY)
        self.call("apply", "--check", code=1)
        self.call("apply")
        self.assertIn(OVERLAY, tomllib.loads(role.read_text(encoding="utf-8"))["developer_instructions"])
        self.set_lead()
        self.assertEqual(self.call("doctor", "--strict")["summary"]["state"], "converged")
        source = self.put(".agents/sources/tech-lead.md", "local change")
        self.assertIn("--update-core", str(self.call("apply", code=1)["issues"]))
        self.call("apply", "--update-core")
        self.assertEqual(source.read_bytes(), assets.read("roles/tech-lead.md"))
        self.assertEqual(log.read_bytes(), b"An earned sample\n")
        self.assertTrue(all(path.read_bytes() == b"Owner rules" for path in globals_))
        role.chmod(0o600)
        self.call("apply", "--check", code=1)
        self.call("apply")
        self.assertTrue(paths.is_readonly(role.stat().st_mode))

    def test_independent_late_role_blocks_every_write(self):
        self.which.side_effect = lambda name: name
        role = self.put(".copilot/agents/tech-lead.agent.md", "independent")
        before = set(self.home.rglob("*"))
        for flag in ([], ["--dry-run"], ["--check"], ["--update-core"]):
            self.call("apply", "--harnesses", "codex,copilot", "--runtime", "none", *flag, code=1)
            self.assertEqual(set(self.home.rglob("*")), before)
            self.assertEqual(role.read_bytes(), b"independent")

    def test_missing_cli_and_empty_selection(self):
        self.which.side_effect = lambda n: None
        self.call("apply", code=1)
        self.assertEqual(list(self.home.iterdir()), [])
        self.call("apply", "--harnesses", "codex,copilot", "--runtime", "none")
        self.assertTrue((self.home / ".codex/tech-lead.config.toml").is_file())
        self.assertTrue((self.home / ".copilot/agents/tech-lead.agent.md").is_file())
        self.call("apply", "--check")
        diag = self.call("doctor", "--strict", code=1)
        self.assertEqual(diag["summary"]["state"], "needs-attention")
        self.assertEqual(len([s for s in diag["issues"] if "missing from PATH" in s]), 2)

    def test_unusable_receipt_gives_cause_specific_recovery_and_stays_unchanged(self):
        self.call("apply")
        scope = self.home / ".agents/gongyu.json"
        data = json.loads(scope.read_bytes())
        cases = (
            (json.dumps(dict(data, schema_version=99)), "unsupported installation record version 99",
             "Use a Gongyu release that supports this record"),
            ('{"schema_version": 2,', "unreadable installation record", "restore a verified backup"),
            (json.dumps(dict(data, runtime="other")), "invalid installation record values", "restore a verified backup"),
        )
        for content, reason, step in cases:
            scope.write_text(content, encoding="utf-8")
            before = scope.read_bytes()
            for args in (("apply", "--dry-run"), ("apply",), ("doctor",), ("uninstall", "--dry-run")):
                with self.subTest(reason=reason, args=args):
                    issue = next(i for i in self.call(*args, code=1)["issues"] if str(scope) in i)
                    self.assertIn(reason, issue)
                    self.assertIn(step, issue)
                    self.assertNotIn("..", issue)
                    if "unsupported" not in reason:
                        self.assertNotIn("Gongyu release", issue)
                    self.assertEqual(scope.read_bytes(), before)
            with self.subTest(reason=reason, args="lead set"):
                error = self.call("lead", "set", "--actor", "owner", "--harness", "codex", "--route", "default",
                                  "--model", "example", "--effort", "default", code=1)["error"]["message"]
                self.assertIn(f"Cannot use {scope}: {reason}", error)
                self.assertIn(step, error)

    def test_redirected_receipt_gets_no_restore_advice(self):
        self.call("apply")
        scope = self.home / ".agents/gongyu.json"
        target = self.home / "elsewhere.json"
        target.write_bytes(scope.read_bytes())
        if os.name == "nt" and not paths.can_create_symlinks():
            self.skipTest("Host cannot create symlinks")
        scope.unlink()
        scope.symlink_to(target)
        report = self.call("apply", "--dry-run", code=1)
        self.assertTrue(report["issues"])
        self.assertNotIn("verified backup", json.dumps(report))

    def test_readonly_scope_conflict_blocks_other_writes(self):
        self.call("apply")
        scope = self.home / ".agents/gongyu.json"
        scope.chmod(0o444)
        try:
            data = self.call("apply", "--harnesses", "codex,copilot", code=1)
            self.assertIn({"group": "scope", "path": str(scope), "status": "conflict"}, data["actions"])
            self.assertFalse((self.home / ".copilot").exists())
        finally:
            scope.chmod(0o600)

    def test_shadow_inspection_follows_owner_directory(self):
        if os.name == "nt" and not paths.can_create_symlinks():
            self.skipTest("Host cannot create symlinks")
        (self.home / ".agents").mkdir()
        owner = self.root / "owner-agents"
        owner.mkdir()
        (self.home / ".agents/agents").symlink_to(owner, target_is_directory=True)
        self.call("apply", "--runtime", "none", "--harnesses", "agy")
        self.assertEqual(list(owner.iterdir()), [])
        self.put(owner / "tech-lead.md", "owner role")
        self.assertIn("Active harness shadow", str(self.call("apply", code=1)["issues"]))

    def test_each_active_shadow_blocks(self):
        self.which.side_effect = lambda n: n
        for harness, rel in (("copilot", ".copilot/agents/tech-lead.md"),
                             ("agy", ".gemini/config/agents/tech-lead/agent.md"),
                             ("agy", ".agents/agents/tech-lead.md"), ("agy", ".agents/agents/tech-lead/agent.md")):
            shadow = self.put(rel, "independent definition")
            self.call("apply", "--harnesses", harness, "--runtime", "none", code=1)
            self.assertIn(str(shadow), self.call("doctor", "--harnesses", harness, "--runtime", "none", code=1)["shadows"])
            self.assertFalse((self.home / ".agents/sources").exists())
            shadow.unlink()

    def test_scope_write_failure_restores_all_prior_files(self):
        self.call("apply")
        self.which.side_effect = lambda n: n
        role = self.home / ".codex/tech-lead.config.toml"
        original = role.read_bytes()
        scope = self.home / ".agents/gongyu.json"
        record = scope.read_bytes()
        self.put(".agents/local/tech-lead.md", OVERLAY)
        replace = os.replace

        def fail_record(src, dest):
            if dest == scope:
                raise PermissionError("fixture record write failed")
            replace(src, dest)

        with patch("os.replace", side_effect=fail_record):
            self.call("apply", "--harnesses", "codex,copilot", code=1)
        self.assertEqual(role.read_bytes(), original)
        self.assertTrue(paths.is_readonly(role.stat().st_mode))
        self.assertEqual(record, scope.read_bytes())
        self.assertFalse((self.home / ".copilot").exists())
        self.assertFalse(list(self.home.rglob(".gongyu-*")))
        self.call("apply", "--harnesses", "codex,copilot")

    def test_role_replacement_failure_retains_attributes(self):
        self.call("apply")
        role = self.home / ".codex/tech-lead.config.toml"
        before = role.read_bytes()
        self.put(".agents/local/tech-lead.md", OVERLAY)
        with patch("os.replace", side_effect=PermissionError("fixture replacement failed")):
            self.call("apply", code=1)
        self.assertEqual(role.read_bytes(), before)
        self.assertTrue(paths.is_readonly(role.stat().st_mode))

    def test_missing_symlink_capability_uses_windows_fallback(self):
        with patch.object(paths, "can_create_symlinks", return_value=False) as capability:
            self.call("apply", "--harnesses", "claude", "--runtime", "none", code=0 if os.name == "nt" else 1)
            capability.assert_called_once_with()
            if os.name == "nt":
                self.assertTrue(paths.is_junction((self.home / ".claude/skills/dispatch-brief").lstat()))
            else:
                self.assertEqual(list(self.home.iterdir()), [])

    def test_live_skill_link_creation_readback_and_rollback(self):
        dest = self.home / ".claude/skills/dispatch-brief"
        if os.name == "nt":
            probe = self.root / "probe"
            try:
                probe.symlink_to(self.home, target_is_directory=True)
            except OSError as exc:
                if exc.winerror != 1314:
                    raise
                self.skipTest("Host lacks symlink creation privileges")
            probe.unlink()
        scope_path = self.home / ".agents/gongyu.json"
        write = paths.atomic_file

        def fail_after_links(path, *args):
            if path == scope_path:
                self.assertTrue(dest.is_symlink())
                raise PermissionError("fixture record write failed")
            write(path, *args)

        with patch.object(paths, "atomic_file", side_effect=fail_after_links):
            self.call("apply", "--harnesses", "claude,agy", "--runtime", "none", code=1)
        self.assertEqual(list(self.home.iterdir()), [])
        self.call("apply", "--harnesses", "claude,agy", "--runtime", "none")
        self.assertTrue(dest.is_symlink())
        self.assertEqual(dest.resolve(), self.home / ".agents/skills/dispatch-brief")
        with patch.object(paths, "can_create_symlinks", side_effect=AssertionError("unnecessary gate")):
            self.call("apply", "--check")
        dest.unlink()
        dest.symlink_to(self.root, target_is_directory=True)
        self.call("apply", code=1)

    def test_global_alias_and_hardlinked_file(self):
        self.call("apply")
        source = self.put(".agents/sources/tech-lead.md", "Owner rules")
        reserved = self.home / ".agents/AGENTS.md"
        os.link(source, reserved)
        self.call("apply", "--update-core", code=1)
        self.assertEqual(reserved.read_bytes(), b"Owner rules")
        reserved.unlink()
        try:
            reserved.symlink_to(source)
        except OSError as exc:
            self.skipTest(f"symlink unavailable: {exc}")
        self.call("apply", "--update-core", code=1)
        self.assertEqual(reserved.read_bytes(), b"Owner rules")
