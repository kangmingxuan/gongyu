import json
import os
import subprocess
from unittest.mock import patch

from tests import HostCase, OVERLAY
from gongyu import herdr, paths


class HerdrTests(HostCase):
    def setUp(self):
        super().setUp()
        self.which.side_effect = lambda name: name if name in ("codex", *herdr.TOOLS) else None

    def test_preview_carries_auto_selection_into_apply(self):
        with patch.object(herdr, "generate", return_value=b"manual\n"):
            for flag, code in (("--check", 1), ("--dry-run", 0)):
                preview = self.call("apply", flag, "--update-core", code=code)
                self.assertIn("--harnesses codex --runtime herdr --manuals generate --update-core", preview["next"])
            preview = self.call("apply", "--dry-run", "--harnesses", "codex", "--runtime", "herdr")
            self.assertIn("--harnesses codex --runtime herdr --manuals generate", preview["next"])
        self.which.side_effect = lambda name: name if name in ("claude", "codex") else None
        names = "'claude,codex'" if os.name == "nt" else "claude,codex"
        for flag, code in (("--dry-run", 0), ("--check", 1)):
            preview = self.call("apply", flag, code=code)
            self.assertIn(f"--harnesses {names} --runtime none", preview["next"])
            self.assertNotIn("--manuals", preview["next"])

    def test_blocked_preview_keeps_explicit_options_and_leaves_manual_choice_open(self):
        manual = self.put(".agents/skills/hc/SKILL.md", "Owner manual")
        for mode in ("--dry-run", "--check"):
            with self.subTest(mode=mode):
                preview = self.call("apply", mode, "--codex-home", self.root / "custom", code=1)
                self.assertIn("--manuals existing or --manuals generate", " ".join(preview["issues"]))
                step = preview["next"]
                self.assertIn("gongyu apply --dry-run --home", step)
                self.assertIn("--codex-home", step)
                for option in ("--manuals", "--runtime", "--harnesses"):
                    self.assertNotIn(option, step)
                self.assertEqual(manual.read_bytes(), b"Owner manual")

    def test_only_single_line_frontmatter_fields_are_accepted(self):
        header = "---\nname: worker\ncommand: example\n"
        for line in ("  continued value", "\tkey: value", "bare text"):
            with self.subTest(line=line), self.assertRaisesRegex(ValueError, "frontmatter"):
                herdr.check_template(header + line + "\n---\n")
        herdr.check_template(header + "# standalone comment\n\n---\n")

    def test_switch_from_none_generates_manuals_unless_overridden(self):
        self.call("apply", "--runtime", "none")
        with patch.object(herdr, "generate", return_value=b"manual\n") as generate:
            requested = self.call("apply", "--runtime", "herdr", "--manuals", "existing", "--dry-run")
            self.assertEqual(requested["selection"]["origin"]["manuals"], "explicit")
            generate.assert_not_called()
            selection = self.call("apply", "--runtime", "herdr")["selection"]
            self.assertEqual((selection["manuals"], selection["origin"]["manuals"]), ("generate", "auto"))
            self.assertEqual(generate.call_count, 2)
            self.assertEqual(self.call("doctor")["selection"]["origin"]["manuals"], "persisted")

    def test_missing_runtime_blocks_all_modes_even_with_existing_manuals(self):
        for tool in herdr.TOOLS:
            self.put(f".agents/skills/{tool}/SKILL.md", "local manual")
        self.call("apply", "--manuals", "existing")
        for missing in herdr.TOOLS:
            self.which.side_effect = lambda n: n if n in ("codex", *herdr.TOOLS) and n != missing else None
            for flag in ([], ["--check"], ["--dry-run"], ["--manuals", "existing"]):
                self.assertIn(missing, str(self.call("apply", *flag, code=1)["issues"]))
            self.assertEqual(self.call("doctor", "--strict", code=1)["summary"]["state"], "needs-attention")

    def test_owner_manuals_require_explicit_mode_and_repeat_uses_saved_choice(self):
        for choice in ("existing", "generate"):
            with self.subTest(choice=choice):
                self.home = self.root / choice
                self.home.mkdir()
                manual = self.put(".agents/skills/herdr-app/SKILL.md", "Owner manual\n")
                with patch.object(herdr, "generate", return_value=b"# Generated manual\n") as generate:
                    for mode in ((), ("--dry-run",), ("--check",)):
                        report = self.call("apply", *mode, code=1)
                        issue = " ".join(report["issues"])
                        self.assertIn("--manuals existing", issue)
                        self.assertIn("--manuals generate", issue)
                        self.assertIn("uninstall", issue)
                        self.assertIn(str(manual), issue)
                        self.assertFalse((self.home / ".agents/gongyu.json").exists())
                    generate.assert_not_called()
                    self.call("apply", "--manuals", choice)
                    repeated = self.call("apply")
                    self.assertEqual(repeated["selection"]["origin"]["manuals"], "persisted")
                    self.assertEqual(repeated["summary"]["planned_writes"], 0)
                    self.assertEqual(manual.read_bytes(), b"Owner manual\n")
                status = "skip" if choice == "existing" else "remove"
                report = self.call("uninstall", "--dry-run")
                self.assertIn({"group": "manual", "path": str(manual), "status": status}, report["actions"])

    def test_zero_byte_manual_allows_automatic_generation(self):
        manual = self.put(".agents/skills/herdr-app/SKILL.md", b"")
        with patch.object(herdr, "generate", return_value=b"# Generated manual\n"):
            preview = self.call("apply", "--dry-run")
            self.assertEqual(preview["issues"], [])
            self.assertEqual(manual.read_bytes(), b"")
            self.call("apply")
        self.assertEqual(manual.read_bytes(), b"# Generated manual\n")

    def test_owner_configuration_and_templates_can_be_linked(self):
        if os.name == "nt" and not paths.can_create_symlinks():
            self.skipTest("Host cannot create symlinks")
        core = self.home / ("AppData/Roaming/herdr-core" if os.name == "nt" else ".config/herdr-core")
        app = self.home / ".config/herdr-app"
        real = self.root / "dotfiles"
        real.mkdir()
        core.parent.mkdir(parents=True, exist_ok=True)
        core.symlink_to(real, target_is_directory=True)
        app.mkdir(parents=True)
        settings = self.put(real / "owner.json", "{}")
        (app / "settings.json").symlink_to(settings)
        template = self.put(real / "worker", "---\nname: worker\ncommand: example\n---\n")
        (real / "templates").mkdir()
        (real / "templates/worker.md").symlink_to(template)
        self.put(".agents/local/tech-lead.md", OVERLAY)
        self.call("apply", "--manuals", "existing")
        self.call("doctor", "--strict")
        template.write_bytes(b"not a template\n")
        self.assertIn("frontmatter", str(self.call("apply", code=1)["issues"]))
        template.unlink()
        self.assertTrue(self.call("doctor", "--strict", code=1)["herdr"]["issues"])

    def test_manual_generation_detaches_stdin(self):
        with patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0, stdout=b"guide\n")) as run:
            self.assertEqual(herdr.generate("hc"), b"guide\n")
            self.assertIs(run.call_args.kwargs["stdin"], subprocess.DEVNULL)

    def test_manual_generation_and_fast_path(self):
        with patch.object(herdr, "generate", side_effect=lambda n: f"# {n}\n".encode()) as generate:
            report = self.call("apply", "--dry-run")
            self.assertEqual(report["selection"]["runtime"], "herdr")
            self.assertEqual(generate.call_count, 2)
            self.assertEqual(list(self.home.iterdir()), [])
            self.call("apply")
            self.assertEqual(generate.call_count, 4)
            self.put(".agents/local/tech-lead.md", "Local notes\n")
            self.call("apply")
            self.call("apply", "--check")
            self.call("doctor")
            self.assertEqual(generate.call_count, 4)
            self.call("apply", "--update-core")
            self.assertEqual(generate.call_count, 6)
        hc = self.put(".agents/skills/hc/SKILL.md", "")
        with patch.object(herdr, "generate", return_value=b"regenerated\n") as generate:
            self.call("apply")
            generate.assert_called_once_with("hc")
            self.assertEqual(hc.read_bytes(), b"regenerated\n")

    def test_existing_never_executes_tools_even_on_update(self):
        original = self.put(".agents/skills/hc/SKILL.md", "Owner manual\n")
        with patch("subprocess.run", side_effect=AssertionError("unexpected subprocess")):
            self.call("apply", "--manuals", "existing", "--update-core")
            self.call("apply", "--check")
        self.assertEqual(original.read_bytes(), b"Owner manual\n")
        self.assertFalse((self.home / ".agents/skills/herdr-app").exists())

    def test_bad_skill_output_blocks_before_first_write(self):
        for rc, data in ((0, b"  \n"), (0, b"\xff"), (1, b"partial")):
            proc = subprocess.CompletedProcess([], rc, stdout=data, stderr=b"")
            with patch("subprocess.run", return_value=proc):
                self.call("apply", code=1)
                self.assertEqual(list(self.home.iterdir()), [])
        self.which.side_effect = lambda n: n if n == "codex" else None
        self.call("apply", "--runtime", "herdr", code=1)
        self.assertEqual(list(self.home.iterdir()), [])

    def test_unsafe_launcher_and_template_block_only_active_runtime(self):
        config = self.home / ".config/herdr-app/programs.json"
        for args in (["copilot", "--allow-tool=shell(hc send:*)"], ["codex", "-m", "<local-model>"], [], [None]):
            self.put(config, json.dumps({"programs": {"example": {"run": args}}}))
            self.assertTrue(self.call("doctor", code=1)["herdr"]["issues"])
            self.call("apply", "--manuals", "existing", code=1)
            self.assertFalse((self.home / ".agents").exists())
        config.unlink()
        core = self.root / "core-home"
        path = self.put(core / "templates/worker.md", '---\nname: worker\ncommand: "copilot shell(hc send:*)"\n---\n')
        self.assertTrue(self.call("doctor", "--herdr-core-home", core, code=1)["herdr"]["issues"])
        self.assertIsNone(self.call("doctor", "--herdr-core-home", core, "--runtime", "none")["herdr"])
        path.write_text("---\nname: worker\ncommand: codex\n---\nUse <parent> in the task.\n", encoding="utf-8")
        self.assertFalse(self.call("doctor", "--herdr-core-home", core)["herdr"]["issues"])

    def test_herdr_configuration_read_errors_are_findings(self):
        core = self.root / "herdr-core"
        app = self.root / "herdr-app"
        self.put(core / "config.toml", "[unfinished")
        self.put(app / "settings.json", '{"worktrees": false}')
        report = self.call("doctor", "--herdr-core-home", core, "--herdr-app-home", app, "--strict", code=1)
        self.assertEqual(len(report["herdr"]["issues"]), 2)
        self.assertEqual(list(self.home.iterdir()), [])
