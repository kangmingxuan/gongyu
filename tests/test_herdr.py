import io
import json
import os
import shlex
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from tests import HostCase, OVERLAY
from gongyu import harnesses, herdr, paths
from gongyu.cli import main


def starter(name):
    return herdr.render_template(name, "example", "high")


CLAUDE = harnesses.REGISTRY["claude"].worker_guard_argv
EXCLUSION, *DENIES = harnesses.REGISTRY["copilot"].worker_guard_argv
CLAUDE_GUARDS = shlex.join(CLAUDE)
COPILOT_GUARDS = f"{EXCLUSION} --model x {shlex.join(DENIES)}"


def template(command):
    return f"---\nname: custom\ncommand: {command}\n---\n"


class HerdrTests(HostCase):
    permission_harnesses = ("codex", "claude", "agy", "copilot")

    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, CODEX_HOME=str(self.home / ".codex")))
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
            self.call("apply")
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
            raw = herdr.parse_herdr_template_frontmatter(starter(name))["command"]
            argv = shlex.split(herdr.decode_herdr_scalar(raw))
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
                        self.assertIn(value.removeprefix("--deny-tool="), str(caught.exception))

    def test_canonical_guards_match_literal_tokens(self):
        for command in (rf'"C:\Program Files\Claude.EXE" {CLAUDE_GUARDS}', f"/opt/bin/claude.cmd {CLAUDE_GUARDS}",
                        rf"C:\Tools\copilot.bat {COPILOT_GUARDS}", f"VAR=1 copilot.com {COPILOT_GUARDS}",
                        f"claude --agent tech-lead {CLAUDE_GUARDS} -- prompt", f"claude -p {CLAUDE_GUARDS}",
                        f'claude --model "$MODEL" {CLAUDE_GUARDS}', f"copilot {COPILOT_GUARDS} {EXCLUSION}",
                        f"copilot {EXCLUSION} --model=x {shlex.join(reversed(DENIES))}"):
            with self.subTest(command=command):
                self.assertIsNone(herdr.check_template(template(command)))
                for scalar in ("'" + command.replace("'", "''") + "'", json.dumps(command)):
                    with self.assertRaisesRegex(ValueError, "quoted value runs as one program name"):
                        herdr.check_template(f"---\nname: worker\ncommand: {scalar} # note\n---\n")

    def test_quoted_executables_keep_shell_meaning(self):
        # Herdr 0.1.23 passes the command text to sh as written. A quoted executable alone still runs.
        for command in ('"codex"', "'codex' --no-daemon", '"C:\\Tools\\other.exe" --flag'):
            with self.subTest(command=command):
                self.assertIsNone(herdr.check_template(template(command)))
        with self.assertRaisesRegex(ValueError, "--disallowedTools"):
            herdr.check_template(template('"/opt/bin/claude" --model x'))
        for text in ("---\nname: worker\ncommand: copilot --allow-tool='shell(hc send:*)' # note\n---\n",
                     "---\nname: <active-name>\ncommand: codex # note\n---\n",
                     "---\ncommand: codex # note\n---\n"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                herdr.check_template(text)

    def test_shell_comments_empty_and_unmatched_commands(self):
        for text, error in (
            ("---\nname: w\ncommand: claude --model x # note\n---\n", "--disallowedTools"),
            ("---\nname: w\ncommand: copilot --model x\t# note\n---\n", "--excluded-tools"),
            ("---\nname: w\ncommand: claude # --disallowedTools Agent\n---\n", "--disallowedTools"),
            ('---\nname: w\ncommand: ""\n---\n', "empty command"),
            ("---\nname: w\ncommand: # note\n---\n", "invalid template name or command|empty command"),
            ("---\nname: w\ncommand: |\n---\n", "empty command block"),
            ('---\nname: w\ncommand: "unterminated\n---\n', "unmatched quote"),
            ("---\nname: w\ncommand: claude 'unfinished\n---\n", "unmatched quote"),
        ):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, error):
                herdr.check_template(text)
        for command in ("codex # <model>", "codex # never grant shell(hc send:*)", "codex --flag '#literal'",
                        "codex a#b", '"/opt/My Tools/worker"', r'"C:\Program Files\worker.exe" --x'):
            with self.subTest(command=command):
                self.assertIsNone(herdr.check_template(template(command)))

    def test_command_quoting_matches_captured_herdr_runs(self):
        fixture = Path(__file__).with_name("fixtures") / "herdr-0.1.23-command-quoting.json"
        for case in json.loads(fixture.read_text(encoding="utf-8"))["cases"]:
            with self.subTest(case=case["case"]):
                text = f"---\nname: probe\ncommand: {case['command']}\n---\n"
                if case["exit"] == 0:
                    self.assertIsNone(herdr.check_template(text))
                else:
                    self.assertIn("command not found", case["output"])
                    with self.assertRaisesRegex(ValueError, "quoted value runs as one program name"):
                        herdr.check_template(text)

    def test_rendered_templates_use_unquoted_values(self):
        for name in harnesses.REGISTRY:
            with self.subTest(harness=name):
                header = herdr.render_template(name, "vendor/model:tag", "high").split("\n---\n", 1)[0]
                for line in header.splitlines()[1:]:
                    self.assertNotIn(line.split(": ", 1)[1][:1], ("\"", "'"), line)
        for value in ("", " x", "x ", '"x"', "'x'", "a: b", "a #b", "-x", "a\nb"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                herdr.plain_scalar(value)

    def test_legacy_five_command_guards_remain_accepted(self):
        commands = ("hc run", "hc exec", "hc kill", "hc rm", "hc send --force")
        claude = ("--disallowedTools", "Agent", *(f"Bash({cmd} *)" for cmd in commands))
        copilot = (EXCLUSION, *(f"--deny-tool=shell({cmd}:*)" for cmd in commands))
        for name, guards in (("claude", claude), ("copilot", copilot)):
            with self.subTest(name=name):
                self.assertIsNone(herdr.check_template(template(f"{name} {shlex.join(guards)} --model x")))
        legacy_copilot = f"copilot {EXCLUSION} --model x --mode interactive {shlex.join(copilot[1:])}"
        self.assertIsNone(herdr.check_template(template(legacy_copilot)))

    def test_short_option_ends_claude_disallowed_tools(self):
        for split in ("-m x", "-p", "--model x"):
            with self.subTest(split=split):
                command = f'claude --disallowedTools Agent {split} "Bash(hc exec *)" "Bash(hc send --force *)"'
                self.assertIsNotNone(herdr.check_template(template(command)))

    def test_canonical_check_does_not_infer_other_option_arities(self):
        # Exact guard tokens can double as option values. Doctor cannot prove how a CLI binds them.
        for command in (f"copilot -i {COPILOT_GUARDS}", f"copilot {EXCLUSION} --model x -n {shlex.join(DENIES)}",
                        f"claude --settings {CLAUDE_GUARDS}", f"claude -n {CLAUDE_GUARDS}"):
            with self.subTest(command=command):
                self.assertIsNone(herdr.check_template(template(command)))

    def test_literal_text_and_home_paths_do_not_hide_omissions(self):
        for option in ('--append-system-prompt "Stay in scope!"', '--append-system-prompt "100% coverage"',
                       '--debug="!hooks"', '--add-dir ~/runs', r'--add-dir ~\runs'):
            with self.subTest(option=option):
                command = f"claude --model x {option}"
                with self.assertRaisesRegex(ValueError, "--disallowedTools"):
                    herdr.check_template(template(command))
                self.assertIsNone(herdr.check_template(template(f"{command} {CLAUDE_GUARDS}")))

    def test_definite_omissions_and_misplaced_exclusion_block(self):
        for command, missing in (
            (f"claude --prompt {shlex.quote(CLAUDE_GUARDS)}", "--disallowedTools"),
            (f"claude -- {CLAUDE_GUARDS}", "--disallowedTools"),
            ('claude --model "$MODEL"', "--disallowedTools"),
            (f"copilot -- {COPILOT_GUARDS}", "--excluded-tools"),
            (f"copilot --model first {COPILOT_GUARDS}", "before --model"),
            (f"copilot --model=first {COPILOT_GUARDS}", "before --model"),
            (f"copilot --prompt --model {COPILOT_GUARDS}", "before --model"),
            ("copilot " + COPILOT_GUARDS.replace("hc exec:*", "hc exec *"), "shell(hc exec:*)"),
        ):
            with self.subTest(command=command):
                with self.assertRaises(ValueError) as caught:
                    herdr.check_template(template(command))
                self.assertIn(missing, str(caught.exception))

    def test_noncanonical_guards_recommend_the_starter_form(self):
        rules = shlex.join(CLAUDE[1:])
        variadic = shlex.join(arg.split("=", 1)[1] for arg in DENIES)
        for command in (
            f"claude --disallowedTools=Extra {rules}", f"claude --disallowed-tools=Extra {rules}",
            "claude --disallowedTools " + shlex.quote(",".join(CLAUDE[1:])),
            "claude --disallowedTools " + shlex.join(reversed(CLAUDE[1:])),
            "claude --model Agent --disallowed-tools " + shlex.join(CLAUDE[2:]),
            f"copilot --excluded-tools task run_dynamic_workflow dynamic_workflows_manage --model x {shlex.join(DENIES)}",
            f"copilot {EXCLUSION} --model x --deny-tool {variadic}",
            "copilot " + COPILOT_GUARDS.replace("--deny-tool=", "--allow-tool=", 1),
            "copilot " + COPILOT_GUARDS.replace("--excluded-tools=", "--excluded-tools=extra,"),
        ):
            with self.subTest(command=command):
                self.assertIn("starter form", herdr.check_template(template(command)) or "")

    def test_known_wrappers_warn_only_for_guarded_harness_tokens(self):
        for prefix in ("env VAR=1", "nohup", "timeout 600", "nice -n 10", "caffeinate -i", "arch -arm64",
                       "direnv exec .", "uv run", "bunx --bun", "pnpx", "npx", "wsl -d Ubuntu", "start",
                       "sh -c", "bash -c", "zsh -c", "pwsh -c", "cmd /c", "mise exec --"):
            with self.subTest(prefix=prefix):
                for target in ("claude", "copilot", r"C:\Tools\CLAUDE.ps1"):
                    self.assertIn("wrapper", herdr.check_template(template(f"{prefix} {target}")) or "")
                for target in ("codex", "other", "claude-helper"):
                    self.assertIsNone(herdr.check_template(template(f"{prefix} {target}")))

    def test_missing_guards_block_only_active_runtime_before_writes(self):
        for exe in (r"C:\Tools\COPILOT.exe", '"/opt/bin/claude"', r'"C:\Program Files\claude.cmd"',
                    r"C:\Tools\npm\claude.ps1", "C:claude.exe", "C:copilot.PS1", "~/bin/claude"):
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
        commands = ("claude && other", "copilot | other", "claude > file", "$BIN --model x",
                    "claude $(other)", "claude *.txt", "claude %MODEL%", "sh -c 'claude'",
                    "echo starting && claude",
                    f"claude {CLAUDE_GUARDS} -- prompt && claude --model x",
                    f"copilot {COPILOT_GUARDS} -- prompt | sh",
                    f'claude {CLAUDE_GUARDS} -- "$(other)"', "codex --no-daemon && claude --model x",
                    "agy --model x; copilot --model x", "kimi | sh",
                    'codex "$(other)"', "agy `other`", "claude --disallowedTools=Extra " + shlex.join(CLAUDE[1:]))
        for index, command in enumerate(commands):
            self.put(self.core / f"templates/worker-{index}.md", template(command + " private-value"))
        self.put(self.core / "templates/block.md", "---\nname: example\ncommand: >-\n  claude\n  --model example\n---\n")
        self.put(".agents/local/tech-lead.md", OVERLAY)
        with patch("subprocess.Popen", side_effect=AssertionError("unexpected subprocess")):
            self.call("apply")
            self.set_lead()
            self.call("apply")
            report = self.call("doctor", "--strict")
            self.call("apply", "--check")
            self.assertEqual(report["summary"]["state"], "converged")
            self.assertEqual(report["schema_version"], 4)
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
        skills = {"dispatch-brief", "harness-probe"}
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
            self.call("apply")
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
        self.call("apply")
        self.call("doctor", "--strict")
        template.write_text("---\nname: worker\ncommand: claude\n---\n", encoding="utf-8")
        self.assertIn("worker.md", str(self.call("doctor", "--strict", code=1)["herdr"]["issues"]))
        template.write_bytes(b"not a template\n")
        self.assertIn("frontmatter", str(self.call("apply", code=1)["issues"]))
        template.unlink()
        self.assertTrue(self.call("doctor", "--strict", code=1)["herdr"]["issues"])

    def test_explicit_herdr_without_tools_blocks_before_first_write(self):
        initial = set(self.home.rglob("*"))
        self.which.side_effect = lambda name: name if name == "codex" else None
        self.call("apply", "--runtime", "herdr", code=1)
        self.assertEqual(set(self.home.rglob("*")), initial)

    def test_unsafe_launcher_and_template_block_only_active_runtime(self):
        config = self.home / ".config/herdr-app/programs.json"
        for args in (["copilot", "--allow-tool=shell(hc send:*)"], ["codex", "-m", "<local-model>"], [], [None]):
            self.put(config, json.dumps({"programs": {"example": {"run": args}}}))
            self.assertTrue(self.call("doctor", code=1)["herdr"]["issues"])
            self.call("apply", code=1)
            self.assertFalse((self.home / ".agents").exists())
        config.unlink()
        core = self.root / "core-home"
        path = self.put(core / "templates/worker.md", '---\nname: worker\ncommand: copilot shell(hc send:*)\n---\n')
        self.assertIn("wildcard", str(self.call("doctor", "--herdr-core-home", core, code=1)["herdr"]["issues"]))
        self.assertIsNone(self.call("doctor", "--herdr-core-home", core, "--runtime", "none")["herdr"])
        path.write_text("---\nname: worker\ncommand: codex\n---\nUse <parent> in the task.\n", encoding="utf-8")
        self.assertFalse(self.call("doctor", "--herdr-core-home", core)["herdr"]["issues"])

    def test_herdr_configuration_read_errors_are_findings(self):
        initial = set(self.home.rglob("*"))
        core = self.root / "herdr-core"
        app = self.root / "herdr-app"
        self.put(core / "config.toml", "[unfinished")
        self.put(app / "settings.json", '{"worktrees": false}')
        report = self.call("doctor", "--herdr-core-home", core, "--herdr-app-home", app, "--strict", code=1)
        self.assertEqual(len(report["herdr"]["issues"]), 2)
        self.assertEqual(set(self.home.rglob("*")), initial)
