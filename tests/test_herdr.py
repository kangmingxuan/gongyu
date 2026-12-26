import io
import json
import os
import shlex
from contextlib import redirect_stdout
from unittest.mock import patch

from tests import HostCase, OVERLAY
from gongyu import assets, harnesses, herdr, paths
from gongyu.cli import main


def starter(name):
    return herdr.PLACEHOLDER.sub("example", assets.read(f"herdr/templates/{name}.md.template").decode())


def template(command):
    return f"---\nname: custom\ncommand: {json.dumps(command)}\n---\n"


class HerdrTests(HostCase):
    def setUp(self):
        super().setUp()
        self.core = self.home / ("AppData/Roaming/herdr-core" if os.name == "nt" else ".config/herdr-core")
        self.which.side_effect = lambda name: name if name in ("codex", *herdr.TOOLS) else None

    def test_preview_carries_auto_selection_into_apply(self):
        for flag, code in (("--check", 1), ("--dry-run", 0)):
            preview = self.call("apply", flag, "--update-core", code=code)
            self.assertIn("--harnesses codex --runtime herdr --update-core", preview["next"])
        preview = self.call("apply", "--dry-run", "--harnesses", "codex", "--runtime", "herdr")
        self.assertIn("--harnesses codex --runtime herdr", preview["next"])
        self.assertNotIn("--manuals", preview["next"])
        self.which.side_effect = lambda name: name if name in ("claude", "codex") else None
        names = "'claude,codex'" if os.name == "nt" else "claude,codex"
        for flag, code in (("--dry-run", 0), ("--check", 1)):
            preview = self.call("apply", flag, code=code)
            self.assertIn(f"--harnesses {names} --runtime none", preview["next"])
            self.assertNotIn("--manuals", preview["next"])

    def test_blocked_preview_keeps_explicit_options_on_conflict(self):
        self.put(".agents/sources/tech-lead.md", "Owner policy")
        for mode in ("--dry-run", "--check"):
            with self.subTest(mode=mode):
                preview = self.call("apply", mode, "--codex-home", self.root / "custom", code=1)
                self.assertIn("--update-core", " ".join(preview["issues"]))
                step = preview["next"]
                self.assertIn("gongyu apply --dry-run --home", step)
                self.assertIn("--codex-home", step)
                for option in ("--manuals", "--runtime", "--harnesses"):
                    self.assertNotIn(option, step)

    def test_only_single_line_frontmatter_fields_are_accepted(self):
        header = "---\nname: worker\ncommand: example\n"
        for line in ("  continued value", "\tkey: value", "bare text"):
            with self.subTest(line=line), self.assertRaisesRegex(ValueError, "frontmatter"):
                herdr.check_template(header + line + "\n---\n")
        herdr.check_template(header + "# standalone comment\n\n---\n")

    def test_herdr_lifecycle_never_runs_tools(self):
        self.put(".agents/local/tech-lead.md", OVERLAY)
        with patch("subprocess.Popen", side_effect=AssertionError("unexpected subprocess")):
            self.assertEqual(self.call("doctor")["selection"]["runtime"], "herdr")
            self.call("apply", "--dry-run")
            self.call("apply", "--check", code=1)
            self.call("apply")
            self.call("apply", "--check")
            self.call("apply", "--update-core")
            self.set_lead()
            self.call("doctor", "--strict")
            self.call("uninstall")

    def test_filled_starters_and_unrelated_commands(self):
        core = self.root / "core"
        args = ("--herdr-core-home", core)
        empty = {"issues": [], "warnings": []}
        self.assertEqual(self.call("doctor", *args)["herdr"], empty)
        for name in harnesses.REGISTRY:
            self.put(core / f"templates/{name}.md", starter(name).replace("\n", "\r\n"))
        self.put(core / "templates/claude-example.md", template("example --model custom").replace("custom", "claude"))
        self.put(core / "templates/other.md", template("codex -p tech-lead --model $MODEL"))
        self.put(core / "templates/custom.md", template("custom --config $CONFIG"))
        self.put(".config/herdr-app/programs.json", json.dumps({"programs": {"lead": {"run": ["claude"]}}}))
        with patch("subprocess.Popen", side_effect=AssertionError("unexpected subprocess")):
            self.assertEqual(self.call("doctor", *args)["herdr"], empty)

    def test_each_required_guard_is_checked(self):
        for name in ("claude", "copilot"):
            argv = shlex.split(herdr.parse_herdr_template_frontmatter(starter(name))["command"])
            for guard in harnesses.REGISTRY[name].worker_guard_argv:
                values = guard.split("=", 1)[1].split(",") if guard.startswith("--excluded-tools=") else [guard]
                for value in values:
                    with self.subTest(name=name, value=value):
                        changed = argv.copy()
                        if guard == value:
                            changed.remove(guard)
                        else:
                            changed[changed.index(guard)] = guard.replace(value, "extra")
                        with self.assertRaises(ValueError) as caught:
                            herdr.check_template(template(shlex.join(changed)) + starter(name))
                        self.assertIn(value, str(caught.exception))

    def test_guard_quoting_paths_and_supersets(self):
        _, *rules = harnesses.REGISTRY["claude"].worker_guard_argv
        claude = "--disallowed-tools=Extra " + shlex.join(list(reversed(rules)))
        _, *denies = harnesses.REGISTRY["copilot"].worker_guard_argv
        copilot = ("--excluded-tools extra,dynamic_workflows_manage,task,run_dynamic_workflow --model=example "
                   "--deny-tool extra " + " ".join(f'--deny-tool "{arg.split("=", 1)[1]}"' for arg in reversed(denies)))
        for command in (rf'"C:\Program Files\Claude.EXE" {claude}', f"/opt/bin/claude.cmd {claude}",
                        rf"C:\Tools\copilot.bat {copilot}", f"VAR=1 copilot.com {copilot}",
                        f"claude --agent tech-lead {claude} -- prompt"):
            with self.subTest(command=command):
                self.assertIsNone(herdr.check_template(template(command)))
                scalar = "'" + command.replace("'", "''") + "'"
                self.assertIsNone(herdr.check_template(f"---\nname: worker\ncommand: {scalar} # note\n---\n"))

    def test_misplaced_guards_and_decoys(self):
        claude = herdr.parse_herdr_template_frontmatter(starter("claude"))["command"]
        copilot = herdr.parse_herdr_template_frontmatter(starter("copilot"))["command"]
        exclusion = harnesses.COPILOT_AGENT_EXCLUSION
        for command, missing in (
            (claude.replace(" Agent ", " ").replace("--model example", "--model Agent"), "Agent"),
            (claude.replace("--disallowedTools", "-- --disallowedTools"), "--disallowedTools"),
            (claude.replace("--disallowedTools", "--model '--disallowedTools'"), "--disallowedTools"),
            (claude.replace("--disallowedTools", "--append-system-prompt '--disallowedTools'"), "--disallowedTools"),
            (copilot.replace(exclusion, "--model=first " + exclusion), "before --model"),
            (copilot.replace(exclusion, "--model first " + exclusion), "before --model"),
            (copilot.replace(exclusion, "--deny-tool --model first " + exclusion), "before --model"),
            (copilot + " --excluded-tools=extra", "before --model"),
            (copilot.replace("hc run:*", "hc run *"), "shell(hc run:*)"),
            (copilot.replace("--deny-tool=", "--allow-tool=", 1), "shell(hc run:*)"),
            (copilot.replace("--deny-tool=", "-- --deny-tool=", 1), "shell(hc run:*)"),
            (copilot.replace("--deny-tool=", "--prompt --deny-tool=", 1), "shell(hc run:*)"),
        ):
            with self.subTest(command=command):
                with self.assertRaises(ValueError) as caught:
                    herdr.check_template(template(command))
                self.assertIn(missing, str(caught.exception))

    def test_missing_guards_block_only_active_runtime_before_writes(self):
        for exe in (r"C:\Tools\COPILOT.exe", '"/opt/bin/claude"', r'"C:\Program Files\claude.cmd"'):
            with self.subTest(exe=exe):
                self.put(self.core / "templates/custom.md", template(f"{exe} --model private-value"))
                for flags in ((), ("--strict",)):
                    report = self.call("doctor", *flags, code=1)
                    self.assertEqual(report["summary"]["state"], "needs-attention")
                    issue, = report["herdr"]["issues"]
                    self.assertIn("custom.md", issue)
                    self.assertNotIn("private-value", issue)
                    self.assertIn(issue, self.call("apply", code=1)["issues"])
                self.assertIsNone(self.call("doctor", "--runtime", "none")["herdr"])
                self.call("apply", "--runtime", "none", "--dry-run")
                self.assertFalse((self.home / ".agents").exists())

    def test_unverifiable_commands_warn_without_changing_convergence(self):
        commands = ("claude && other", "copilot | other", "claude > file", 'claude "$MODEL"', "$BIN --model x",
                    "claude $(other)", "claude *.txt", "claude %MODEL%", "sh -c 'claude'", "wrapper copilot",
                    "env VAR=1 claude", "mise exec -- claude", "claude # --disallowedTools Agent",
                    "echo starting && claude", "wrapper --verbose -- copilot",
                    "claude 'unfinished", "copilot\n--model example")
        for index, command in enumerate(commands):
            self.put(self.core / f"templates/worker-{index}.md", template(command + " private-value"))
        self.put(self.core / "templates/block.md", "---\nname: example\ncommand: >-\n  claude\n  --model example\n---\n")
        self.put(".agents/local/tech-lead.md", OVERLAY)
        with patch("subprocess.Popen", side_effect=AssertionError("unexpected subprocess")):
            self.call("apply")
            self.set_lead()
            report = self.call("doctor", "--strict")
            self.call("apply", "--check")
            self.assertEqual(report["summary"]["state"], "converged")
            self.assertEqual(report["schema_version"], 3)
            self.assertEqual(report["herdr"]["issues"], [])
            warnings = report["herdr"]["warnings"]
            self.assertEqual(len(warnings), len(commands) + 1)
            self.assertNotIn("private-value", str(warnings))
            self.assertIsNone(self.call("doctor", "--runtime", "none")["herdr"])
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(main(["doctor", "--home", str(self.home), "--color=never"]), 0)
            self.assertIn("Warning:", out.getvalue())
            self.assertIn("worker-0.md", out.getvalue())

    def test_switch_to_herdr_only_installs_and_links_bundled_skills(self):
        self.which.side_effect = lambda name: name
        self.call("apply", "--runtime", "none", "--harnesses", "codex")
        report = self.call("apply", "--runtime", "herdr", "--harnesses", "all")
        self.assertEqual(report["legacy_manuals"], [])
        self.assertEqual(report["selection"]["origin"]["runtime"], "explicit")
        skills = {"dispatch-brief", "capability-probe"}
        for directory in (".agents/skills", ".claude/skills", ".gemini/config/skills"):
            root = self.home / directory
            self.assertEqual({entry.name for entry in root.iterdir()}, skills)
            if directory != ".agents/skills":
                for skill in skills:
                    self.assertTrue(paths.points_to(root / skill, self.home / ".agents/skills" / skill))
        self.assertEqual(self.call("doctor")["selection"]["origin"]["runtime"], "persisted")

    def test_missing_runtime_blocks_all_modes_even_with_existing_manuals(self):
        for tool in herdr.TOOLS:
            self.put(f".agents/skills/{tool}/SKILL.md", "local manual")
        self.call("apply")
        for missing in herdr.TOOLS:
            self.which.side_effect = lambda n: n if n in ("codex", *herdr.TOOLS) and n != missing else None
            for flag in ([], ["--check"], ["--dry-run"]):
                self.assertIn(missing, str(self.call("apply", *flag, code=1)["issues"]))
            self.assertEqual(self.call("doctor", "--strict", code=1)["summary"]["state"], "needs-attention")

    def test_legacy_detection_skips_unreadable_candidates_independently(self):
        unreadable = self.put(".agents/skills/hc/SKILL.md", "owner")
        visible = self.put(".agents/skills/herdr-app/SKILL.md", b"")
        entry = paths.entry

        def restricted(path):
            if path == unreadable:
                raise PermissionError("unreadable")
            return entry(path)

        self.put(".claude/skills", "unsafe ancestor")
        self.put(".agents/local/tech-lead.md", OVERLAY)
        with patch.object(paths, "entry", restricted):
            applied = self.call("apply")
            self.set_lead()
            for report in (applied, self.call("doctor", "--strict"), self.call("apply", "--check")):
                self.assertEqual(report["legacy_manuals"], [str(visible)])
                self.assertFalse(report["issues"])

    def test_owner_configuration_and_templates_can_be_linked(self):
        if os.name == "nt" and not paths.can_create_symlinks():
            self.skipTest("Host cannot create symlinks")
        app = self.home / ".config/herdr-app"
        real = self.root / "dotfiles"
        real.mkdir()
        self.core.parent.mkdir(parents=True, exist_ok=True)
        self.core.symlink_to(real, target_is_directory=True)
        app.mkdir(parents=True)
        settings = self.put(real / "owner.json", "{}")
        (app / "settings.json").symlink_to(settings)
        template = self.put(real / "worker", "---\nname: worker\ncommand: example\n---\n")
        (real / "templates").mkdir()
        (real / "templates/worker.md").symlink_to(template)
        self.put(".agents/local/tech-lead.md", OVERLAY)
        self.call("apply")
        self.set_lead()
        self.call("doctor", "--strict")
        template.write_text("---\nname: worker\ncommand: claude\n---\n", encoding="utf-8")
        self.assertIn("worker.md", str(self.call("doctor", "--strict", code=1)["herdr"]["issues"]))
        template.write_bytes(b"not a template\n")
        self.assertIn("frontmatter", str(self.call("apply", code=1)["issues"]))
        template.unlink()
        self.assertTrue(self.call("doctor", "--strict", code=1)["herdr"]["issues"])

    def test_explicit_herdr_without_tools_blocks_before_first_write(self):
        self.which.side_effect = lambda name: name if name == "codex" else None
        self.call("apply", "--runtime", "herdr", code=1)
        self.assertEqual(list(self.home.iterdir()), [])

    def test_unsafe_launcher_and_template_block_only_active_runtime(self):
        config = self.home / ".config/herdr-app/programs.json"
        for args in (["copilot", "--allow-tool=shell(hc send:*)"], ["codex", "-m", "<local-model>"], [], [None]):
            self.put(config, json.dumps({"programs": {"example": {"run": args}}}))
            self.assertTrue(self.call("doctor", code=1)["herdr"]["issues"])
            self.call("apply", code=1)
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
