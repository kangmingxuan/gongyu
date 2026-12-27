import io
import json
import os
import shlex
import sqlite3
import stat
from contextlib import closing, redirect_stdout
from unittest.mock import patch

from tests import HostCase, OVERLAY, ROOT
from gongyu import assets, harnesses, herdr, paths
from gongyu.cli import main


class HerdrAssetTests(HostCase):
    def setUp(self):
        super().setUp()
        self.which.side_effect = lambda name: name
        self.enterContext(patch.dict(os.environ, CODEX_HOME=str(self.home / ".codex")))
        self.core = self.home / "Herdr Core"
        self.app = self.home / "Herdr App"
        self.programs = self.app / "programs.json"
        self.flags = ("--herdr-core-home", self.core, "--herdr-app-home", self.app)
        self.put(".agents/local/tech-lead.md", OVERLAY)

    def worker(self, operation, harness="codex", model="vendor/example:preview", effort="high", *options, code=0):
        return self.call("config", "worker", operation, "--harness", harness,
                         f"--model={model}", f"--effort={effort}", *options, code=code)

    def test_launch_argv_for_all_harnesses(self):
        exclusion, *denies = harnesses.REGISTRY["copilot"].worker_guard_argv
        claude = harnesses.REGISTRY["claude"].worker_guard_argv
        workers = {
            "claude": (["--model", "vendor/example:preview build"], ["--effort", "high"],
                       ["--permission-mode", "manual", *claude]),
            "agy": (["--model", "vendor/example:preview build"], ["--effort", "high"], []),
            "codex": (["--no-daemon", "-m", "vendor/example:preview build"],
                      ["-c", "model_reasoning_effort=high"], []),
            "copilot": ([exclusion, "--model", "vendor/example:preview build"], ["--reasoning-effort", "high"],
                        ["--mode", "interactive", *denies]),
            "kimi": (["--yolo", "-m", "vendor/example:preview build"], [], []),
        }
        leads = {
            "claude": ["--agent", "tech-lead", "--disallowedTools", "Agent", "--model"],
            "agy": ["--agent", "tech-lead", "--model"],
            "codex": ["--no-daemon", "-p", "tech-lead", "-m"],
            "copilot": ["--agent", "tech-lead", exclusion, "--model"],
        }
        model = "vendor/example:preview build"
        for key, (base, flags, tail) in workers.items():
            for effort, expected in (("high", flags), ("default", [])):
                with self.subTest(harness=key, effort=effort):
                    self.assertEqual(harnesses.worker_argv(key, model, effort), [key, *base, *expected, *tail])
                    if key in leads:
                        self.assertEqual(harnesses.lead_argv(key, model, effort), [key, *leads[key], model, *expected])
        with self.assertRaisesRegex(ValueError, "worker-only"):
            harnesses.lead_argv("kimi", model, "default")

    def test_worker_list_and_captured_permission_modes(self):
        self.assertEqual(self.call("config", "show")["workers"], [])
        expected = dict(harness="codex", model="vendor/example:preview", effort="high", permission_mode=None)
        self.worker("add")
        self.assertEqual(self.call("config", "show")["workers"], [expected])
        duplicate = self.worker("add", effort="HIGH", code=1)
        self.assertIn("already exists", duplicate["error"]["message"])
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(["config", "show", "--home", str(self.home), "--color=never"]), 0)
        self.assertIn(expected["model"], out.getvalue())
        self.worker("remove")
        self.assertEqual(self.call("config", "show")["workers"], [])
        self.assertIn("not found", self.worker("remove", code=1)["error"]["message"])
        for value in ("-bad", "bad;model"):
            self.worker("add", model=value, code=2)
        self.worker("add", harness="unsupported", code=2)
        self.worker("add", "codex", "example", "default", "--permission-mode", "auto", code=2)

        fixtures = ROOT / "tests/fixtures"
        claude = (fixtures / "claude-2.1.358-permission-mode.txt").read_text(encoding="utf-8")
        agy = (fixtures / "agy-1.6.4-mode.txt").read_text(encoding="utf-8")
        for harness, choices, flag in (("claude", claude.split('"')[1::2], "--permission-mode"),
                                       ("agy", agy.partition("(")[2].split(")")[0].split(", "), "--mode")):
            for mode in choices:
                with self.subTest(harness=harness, mode=mode):
                    allowed = mode not in ("bypassPermissions", "plan")
                    self.worker("add", harness, mode, "default", "--permission-mode", mode, code=0 if allowed else 2)
                    if allowed:
                        args = harnesses.worker_argv(harness, mode, "default", mode)
                        self.assertEqual(args[args.index(flag) + 1], mode)
        self.assertEqual({w["permission_mode"] for w in self.call("config", "show")["workers"]},
                         {"acceptEdits", "accept-edits", "auto", "manual", "dontAsk"})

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
        starter = {"extra": {"owner": 2}, "programs": {"my-tool": {"run": ["example"], "color": True},
                                                        "codex-tech-lead": {"run": ["old"]}}}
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

    def test_template_refresh_stale_deletion_and_uninstall(self):
        self.call("apply", "--runtime", "herdr", *self.flags)
        self.set_lead()
        self.worker("add", "claude", "vendor/example:preview build", "default", "--permission-mode", "dontAsk")
        self.worker("add", "copilot", "example", "high")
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
        self.put(claude, "owner edited the generated file")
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
        self.assertEqual(len(self.call("config", "show")["workers"]), 1)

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
        self.assertEqual(self.call("doctor", "--runtime", "herdr", *self.flags, code=1)["summary"]["state"],
                         "needs-attention")
        self.assertEqual(target.read_bytes(), original)

    def test_custom_harness_home_requires_matching_launcher_environment(self):
        self.call("apply", "--runtime", "herdr", *self.flags)
        self.set_lead()
        custom = self.home / "Owner's Codex"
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
        self.assertEqual(self.call("config", "show")["workers"], [])
        self.assertEqual(path.read_bytes(), previous)
        self.assertFalse(path.with_suffix(".db-wal").exists())
        self.worker("add")
        self.assertEqual(len(self.call("config", "show")["workers"]), 1)

    def test_two_identities_mapping_to_one_template_block_before_writes(self):
        self.call("apply", "--runtime", "herdr", *self.flags)
        self.set_lead()
        self.worker("add", model="vendor/example")
        self.worker("add", model="vendor:example")
        blocked = self.call("apply", *self.flags, code=1)
        self.assertIn("same Herdr filename", " ".join(blocked["issues"]))
        self.assertFalse(self.programs.exists())
        self.assertFalse((self.core / "templates").exists())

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
