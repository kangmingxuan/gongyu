import io
import json
import os
import sqlite3
import shlex
import subprocess
from contextlib import closing, redirect_stdout
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace
from unittest.mock import patch

from tests import HostCase, OVERLAY, seed_permissions
from gongyu import __version__, assets, doctor, harnesses, herdr
from gongyu.cli import main
from gongyu.guidance import powershell_literal, quote


class DoctorTests(HostCase):
    permission_harnesses = ("codex", "claude", "agy", "copilot")

    def test_strict_uses_sqlite_lead_and_checks_scope_and_cli(self):
        self.which.side_effect = lambda name: name
        self.put(".agents/local/tech-lead.md", "## Harness Notes\n")
        self.call("apply", "--harnesses", "codex", "--runtime", "none")
        missing = self.call("doctor", "--strict", code=1)
        self.assertEqual(missing["leads"], [])
        self.assertIn("gongyu lead set", missing["next"])
        self.call("harness", "set", "--harness", "codex", "--route", "edge")
        self.set_lead(route="edge", effort="high")
        ready = self.call("doctor", "--strict")
        self.assertEqual(ready["leads"][0], dict(harness="codex", route="edge", model="example", effort="high"))
        self.assertIn('model_reasoning_effort="high"', ready["launch_commands"]["codex"])
        self.call("apply", "--harnesses", "agy")
        unselected = self.call("doctor", "--strict", code=1)
        self.assertIn("gongyu lead remove", unselected["next"])
        self.assertNotIn("launch_commands", unselected)
        self.call("apply", "--harnesses", "codex")
        self.which.side_effect = lambda name: None
        unavailable = self.call("doctor", "--strict", code=1)
        self.assertNotIn("next", unavailable)
        self.assertEqual(unavailable["lead_problems"], [{"harness": "codex", "message": "Tech Lead CLI codex is missing from PATH."}])
        self.assertNotIn("launch_commands", unavailable)

    def test_needs_attention_hint_reruns_doctor_with_same_scope(self):
        codex_home = self.root / "custom codex"
        seed_permissions(codex_home, "codex")
        scope = ("--codex-home", codex_home, "--copilot-home", self.root / "custom copilot",
                 "--herdr-core-home", self.root / "Herdr Core", "--herdr-app-home", self.root / "Herdr App",
                 "--harnesses", "codex", "--runtime", "none")
        flags = ("--home", self.home, *scope)
        suffix = "".join(f" {flag} {quote(str(value))}" for flag, value in zip(flags[::2], flags[1::2]))
        self.put(".agents/local/tech-lead.md", OVERLAY)
        self.call("apply", *scope)
        self.set_lead()
        self.call("doctor", "--strict", *scope)
        with patch("shutil.which", return_value=None), patch("gongyu.harnesses.resolve_executable", return_value=None):
            self.assertEqual(self.call("apply", "--dry-run", *scope)["issues"], [])
            for options in ((), ("--strict",)):
                with self.subTest(options=options):
                    report = self.call("doctor", *options, *scope, code=1)
                    self.assertEqual(report["summary"]["state"], "needs-attention")
                    self.assertIn("Selected harness is missing from PATH: codex", report["issues"])
                    self.assertTrue(report["permissions"]["issues"])
                    self.assertNotIn("next", report)
                    command = " ".join(("gongyu", "doctor", *options)) + suffix
                    self.assertEqual(report["error"]["hint"], "Resolve the reported issues, then run " + command)
        self.call("doctor", "--strict", *scope)

    def test_doctor_joins_overlay_and_lead_guidance_as_sentences(self):
        self.put(".agents/local/tech-lead.md", "## Active Matrix\n")
        self.call("apply")
        report = self.call("doctor", "--strict", code=1)
        self.assertIn("then run gongyu apply --home " + quote(str(self.home))
                      + ". To set a lead for an installed harness, run gongyu lead", report["next"])

    def test_doctor_warns_on_legacy_delegation_and_unlisted_deviation(self):
        overlay = (
            "## Herdr Templates & Delegation\n\n- **Delegation override**: DISABLED\n\n"
            "## Owner-Approved Deviations\n\nOn 2026-01-01 the owner approved X for scope Y.\n"
        )
        self.put(".agents/local/tech-lead.md", overlay)
        self.call("apply")
        self.set_lead()
        report = self.call("doctor", "--strict")
        self.assertEqual(report["overlay"]["deviations"], [])
        warnings = report["overlay"]["warnings"]
        self.assertTrue(any("Delegation override" in warning and "explicit sentence" in warning
                            for warning in warnings), warnings)
        self.assertTrue(any("Owner-Approved Deviations" in warning and "bullet" in warning
                            for warning in warnings), warnings)

    def test_listed_deviation_does_not_hide_unlisted_prose(self):
        overlay = ("## Owner-Approved Deviations\n\n"
                   "- 2026-01-01 scope A.\n\n"
                   "Also on 2026-02-02 the owner approved B.\n")
        report = doctor.check_overlay(overlay, checked=True)
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["deviations"], [{"line": 3, "text": "- 2026-01-01 scope A."}])
        self.assertTrue(any("Owner-Approved Deviations" in warning and "line 5" in warning
                            for warning in report["warnings"]), report)

    def test_deviation_entry_continuations_do_not_warn(self):
        overlay = ("## Owner-Approved Deviations\n\n"
                   "- 2026-01-01 scope A.\n"
                   "  First continuation.\n\n"
                   "  Another paragraph for A.\n\n"
                   "### Decision B\n\n"
                   "2026-02-02 scope B.\n")
        report = doctor.check_overlay(overlay, checked=True)
        self.assertEqual([entry["line"] for entry in report["deviations"]], [3, 8])
        self.assertEqual(report["warnings"], [])

    def test_leading_thematic_break_does_not_hide_legacy_sections(self):
        for overlay, line in (
            ("---\n\n## Active Matrix\n\nNote: keep this.\n\n---\n## Harness Notes\n", 3),
            ("---\n## Active Matrix\nPrimary: codex\n---\n## Harness Notes\n", 2),
        ):
            with self.subTest(overlay=overlay):
                report = doctor.check_overlay(overlay, checked=True)
                self.assertEqual(report["status"], "invalid-sections", report)
                problem, = [problem for problem in report["problems"] if problem["text"] == "## Active Matrix"]
                self.assertEqual((problem["line"], problem["text"]), (line, "## Active Matrix"))
                self.assertIn("gongyu lead", problem["reason"])

    def test_delegation_example_is_an_unresolved_starter_placeholder(self):
        template = assets.read("roles/local-tech-lead.md.template").decode("utf-8")
        report = doctor.check_overlay(template, checked=True)
        line, = [line for line in template.splitlines() if "Ask the owner before approving" in line]
        self.assertTrue(line.startswith("- <") and line.endswith(">"), line)
        self.assertIn(doctor.STARTER_PLACEHOLDER_REASON + line[2:],
                      [problem["reason"] for problem in report["problems"]])

    def test_dispatch_log_suggestion_checks_exact_scaffold_bytes(self):
        for content in (b"# Local Dispatch Log\n", b"# Local Dispatch Log\n\n", b"Earned samples.\n"):
            with self.subTest(content=content):
                log = self.put(".agents/local/dispatch-log.md", content)
                runs = log.parent / "runs"
                report = self.call("doctor")
                command = next(item["command"] for item in report["legacy_suggestions"] if item["path"] == str(log))
                if content == b"# Local Dispatch Log\n":
                    self.assertTrue(command.startswith("Remove-Item " if os.name == "nt" else "rm -- "), command)
                else:
                    self.assertIn("Move-Item " if os.name == "nt" else "mv -n -- ", command)
                    destination = str(runs / log.name)
                    self.assertIn(shlex.quote(destination) if os.name != "nt" else powershell_literal(destination),
                                  command)
                self.assertEqual(log.read_bytes(), content)
                self.assertFalse(runs.exists())

    def test_overlay_prose_warnings_deviations_and_legacy_suggestions(self):
        overlay = (
            "## Harness Notes\n\n```md\n## Ignored\n```\n\n"
            "| A | B |\n| --- | --- |\n| C | D |\n\n"
            "## Owner-Approved Deviations\n### Owner decision\n- 2026-01-01. Scope: example.\n"
            "## Pending Upstream\n" + "Long notes. " * 800
        )
        self.put(".agents/local/tech-lead.md", overlay)
        self.call("apply")
        local = self.home / ".agents/local"
        self.assertFalse((local / "dispatch-log.md").exists())
        old = self.put(".agents/local/dispatch-log.md", "Prior notes.")
        skill = self.put(".agents/skills/hc/SKILL.md", "Prior notes.")
        self.set_lead()
        report = self.call("doctor", "--strict")
        self.assertEqual(len(report["overlay"]["warnings"]), 2)
        self.assertEqual([entry["text"] for entry in report["overlay"]["deviations"]],
                         ["### Owner decision", "- 2026-01-01. Scope: example."])
        for path in (old, skill):
            suggestion = next(item for item in report["legacy_suggestions"] if item["path"] == str(path))
            self.assertTrue(suggestion["command"])
            self.assertEqual(path.read_bytes(), b"Prior notes.")
        self.put(".agents/local/tech-lead.md", "## Harness Notes\n## Harness Notes ##\n## Unknown\n## Active Matrix\n")
        report = self.call("doctor", "--strict", code=1)
        reasons = [problem["reason"] for problem in report["overlay"]["problems"]]
        self.assertEqual(len(reasons), 3)
        for fragment in ("Duplicate", "Unknown", "gongyu lead"):
            self.assertTrue(any(fragment in reason for reason in reasons))

    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(Path, "home", return_value=self.home))
        self.enterContext(patch.dict(os.environ, CODEX_HOME="", COPILOT_HOME=""))

    def test_launch_commands_use_explicit_effort_and_omit_harness_default(self):
        self.which.side_effect = lambda name: name
        commands = {"claude": ('claude --agent tech-lead --disallowedTools Agent --allow-dangerously-skip-permissions --model "example"', ' --effort "high"'),
                    "agy": ('agy --agent tech-lead --model "example"', ' --effort "high"'),
                    "copilot": ('copilot --agent tech-lead --excluded-tools=task,run_dynamic_workflow,dynamic_workflows_manage'
                                " '--deny-tool=shell(hc exec:*)' '--deny-tool=shell(hc send --force:*)' --model \"example\"", ' --reasoning-effort "high"'),
                    "codex": ('codex --no-daemon -p tech-lead -m "example"', ' -c model_reasoning_effort="high"')}
        self.put(".agents/local/tech-lead.md", OVERLAY)
        for harness, (command, suffix) in commands.items():
            self.call("apply", "--harnesses", harness, "--runtime", "none")
            for effort in ("default", "high"):
                with self.subTest(harness=harness, effort=effort):
                    self.set_lead(harness, effort=effort)
                    report = self.call("doctor", "--strict")
                    self.assertEqual(report["launch_commands"][harness], command + (suffix if effort == "high" else ""))

            self.call("lead", "remove", "--harness", harness, "--actor", "owner")

    def test_config_lead_accepts_safe_identifiers_and_rejects_shell_metacharacters(self):
        self.put(".agents/local/tech-lead.md", OVERLAY)
        self.call("apply")
        for token in ('"', "'", "&", ";", "$", "|", "%", "!", "^"):
            for model, effort in ((f"model{token}name", "default"), ("example", f"effort{token}name")):
                with self.subTest(model=model, effort=effort):
                    self.call("lead", "set", "--actor", "owner", "--harness", "codex", "--route", "default",
                              "--model", model, "--effort", effort, code=2)
        for route in ("route&name", "line\nbreak", "-leading"):
            with self.subTest(route=route):
                report = self.call("lead", "set", "--actor", "owner", "--harness", "codex", f"--route={route}",
                                   "--model", "example", "--effort", "default", code=2)
                self.assertIn("--route", report["error"]["message"])
        self.assertEqual(self.call("lead", "list")["leads"], [])
        self.call("harness", "set", "--harness", "codex", "--route", "Proxy/private-1.0:tag@a+b preview")
        report = self.set_lead(route="Proxy/private-1.0:tag@a+b preview",
                               model="vendor/model-1.0:tag@a+b preview", effort="EXTRA_HIGH")
        self.assertEqual(report["leads"][0]["route"], "proxy/private-1.0:tag@a+b preview")
        self.assertEqual(self.call("doctor")["launch_commands"]["codex"],
                         'codex --no-daemon -p tech-lead -m "vendor/model-1.0:tag@a+b preview"'
                         ' -c model_reasoning_effort="extra_high"')

    def test_custom_lead_homes_are_quoted_and_launch_requires_convergence(self):
        self.which.side_effect = lambda name: name
        for harness in ("codex", "copilot"):
            with self.subTest(harness=harness):
                self.put(".agents/local/tech-lead.md", OVERLAY)
                custom = self.home / f"{harness} owner's config"
                seed_permissions(custom, harness)
                flags = ("--harnesses", harness, "--runtime", "none", f"--{harness}-home", str(custom))
                self.assertNotIn("launch_commands", self.call("doctor", *flags))
                self.call("apply", *flags)
                self.set_lead(harness)
                launch = self.call("doctor", *flags, "--strict")["launch_commands"][harness]
                command = ('codex --no-daemon -p tech-lead -m "example"' if harness == "codex"
                           else 'copilot --agent tech-lead --excluded-tools=task,run_dynamic_workflow,dynamic_workflows_manage'
                                " '--deny-tool=shell(hc exec:*)' '--deny-tool=shell(hc send --force:*)' --model \"example\"")
                literal = "'" + str(custom).replace("'", "''") + "'"
                prefix = f"$env:{harness.upper()}_HOME={literal}; " if os.name == "nt" else (
                    f"{harness.upper()}_HOME={shlex.quote(str(custom))} ")
                self.assertEqual(launch, prefix + command)
                out = io.StringIO()
                with redirect_stdout(out):
                    self.assertEqual(main(["doctor", "--home", str(self.home), *flags, "--no-color"]), 0)
                self.assertIn("Launch: " + launch, out.getvalue())

                self.call("lead", "remove", "--harness", harness, "--actor", "owner")

    def test_windows_custom_launch_escapes_powershell_single_quotes(self):
        home = PureWindowsPath("D:/Home")
        custom = home / "Owner's config"
        homes = SimpleNamespace(home=home, codex=custom, copilot=custom)
        commands = {
            "claude": ('claude --agent tech-lead --disallowedTools Agent --allow-dangerously-skip-permissions --model "example"', ' --effort "high"'),
            "agy": ('agy --agent tech-lead --model "example"', ' --effort "high"'),
            "codex": ("$env:CODEX_HOME='D:\\Home\\Owner''s config'; codex --no-daemon -p tech-lead -m \"example\"",
                      ' -c model_reasoning_effort="high"'),
            "copilot": ("$env:COPILOT_HOME='D:\\Home\\Owner''s config'; copilot --agent tech-lead "
                        "--excluded-tools=task,run_dynamic_workflow,dynamic_workflows_manage '--deny-tool=shell(hc exec:*)' '--deny-tool=shell(hc send --force:*)' --model \"example\"",
                        ' --reasoning-effort "high"'),
        }
        for harness, (command, suffix) in commands.items():
            for effort in ("default", "high"):
                with (self.subTest(harness=harness, effort=effort),
                      patch.object(doctor, "os", SimpleNamespace(name="nt", environ={})),
                      patch("gongyu.paths.identity", side_effect=lambda path: path),
                      patch.object(Path, "home", return_value=home)):
                    self.assertEqual(doctor.launch_command(dict(harness=harness, model="example", effort=effort), homes),
                                     command + (suffix if effort == "high" else ""))

    def test_herdr_session_hint_is_nonblocking_and_ledger_diagnostics_are_readonly(self):
        self.put(".agents/local/tech-lead.md", OVERLAY)
        self.which.side_effect = lambda name: name
        self.call("apply", "--runtime", "herdr", "--harnesses", "codex")
        self.set_lead()
        self.call("apply")
        local = self.home / ".agents/local"
        with patch.dict(os.environ, {"HC_TERMINAL_ID": ""}):
            result = self.call("doctor", "--strict")
            self.assertEqual(result["runtime_session"], dict(in_herdr_session=False, terminal_id=None))
            self.assertEqual(result["ledger"], dict(exists=True, valid=True, open_attempts=0,
                             matrix_bytes=(local / "matrix.md").stat().st_size, active_decisions=0))
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(main(["doctor", "--strict", "--home", str(self.home)]), 0)
            self.assertIn("No terminal ID reported", out.getvalue())
            self.assertIn('Launch: codex --no-daemon -p tech-lead -m "example"', out.getvalue())
        with patch.dict(os.environ, {"HC_TERMINAL_ID": "t42"}):
            self.assertEqual(self.call("doctor")["runtime_session"], dict(in_herdr_session=True, terminal_id="t42"))
        database = local / "ledger.db"
        self.assertFalse(database.with_suffix(".db-shm").exists())
        with closing(sqlite3.connect(database)) as live:
            live.execute("SELECT 1 FROM assignments").fetchall()
            self.call("assign", "--role", "code-review", "--task-id", "task", "--model", "a", "--harness", "codex",
                      "--effort", "default", "--trust-level", "trusted")
            wal = database.with_suffix(".db-wal")
            self.assertGreater(wal.stat().st_size, 0)
            original = wal.read_bytes()
            self.assertEqual(self.call("doctor", "--strict")["ledger"]["open_attempts"], 1)
            self.assertEqual(wal.read_bytes(), original)
        database.write_bytes(b"corrupt")
        report = self.call("doctor", "--strict", code=1)
        self.assertFalse(report["ledger"]["valid"])
        self.assertIn(f"{database}: {report['ledger']['error']}", report["issues"])
        self.assertEqual(report["summary"]["state"], "needs-attention")
        self.assertNotIn("next", report)
        self.assertIn("then run gongyu doctor --strict", report["error"]["hint"])
        self.put(".agents/local/tech-lead.md", OVERLAY + "\nChanged overlay.\n")
        report = self.call("doctor", code=1)
        self.assertEqual(report["summary"]["state"], "needs-attention")
        self.assertTrue(report["ledger"]["error"])
        self.assertNotIn("next", report)
        self.assertIn("then run gongyu doctor", report["error"]["hint"])

    def test_v06_assigned_installation_without_dynamic_files_reuses_agy_skill_link(self):
        self.which.side_effect = lambda name: name
        overlay = self.put(".agents/local/tech-lead.md", OVERLAY)
        read = assets.read
        older = {asset: read(asset) + b"\nPrevious release fixture.\n" for asset in
                 ("roles/tech-lead.md", "skills/dispatch-brief/SKILL.md")}
        with patch.object(assets, "read", side_effect=lambda asset: older[asset] if asset in older else read(asset)):
            self.call("apply", "--harnesses", "agy", "--runtime", "none")
        record = self.home / ".agents/gongyu.json"
        self.put(record, json.dumps({**json.loads(record.read_bytes()), "gongyu_version": "0.6.2"}))
        link = self.home / ".gemini/config/skills/dispatch-brief"
        self.assertEqual(link.resolve(strict=True), self.home / ".agents/skills/dispatch-brief")
        before = link.lstat()
        for name in ("matrix.md", "ledger.db"):
            (self.home / ".agents/local" / name).unlink()
        result = self.call("doctor", "--strict", code=1)
        self.assertEqual(result["summary"]["state"], "needs-apply")
        self.assertEqual({a["group"] for a in result["actions"] if a["status"] == "update"}, {"core", "role", "scope"})
        self.assertEqual(result["ledger"], dict(exists=False, valid=False, open_attempts=0, matrix_bytes=0,
                                               active_decisions=0))
        self.assertNotIn("launch_commands", result)
        self.assertIn("gongyu show roles/tech-lead.md", result["next"])
        self.assertIn("gongyu show skills/dispatch-brief/SKILL.md", result["next"])
        self.assertNotIn("gongyu show skills/harness-probe/SKILL.md", result["next"])
        self.assertIn("gongyu apply --dry-run --update-core ", result["next"])
        self.assertIn("--update-core", str(self.call("apply", "--check", code=1)["issues"]))
        self.call("apply", "--update-core")
        self.set_lead("agy")
        self.assertTrue(os.path.samestat(before, link.lstat()))
        self.assertEqual(overlay.read_bytes(), OVERLAY.encode())
        self.assertEqual(json.loads(record.read_bytes())["gongyu_version"], __version__)
        result = self.call("doctor", "--strict")
        self.assertEqual(result["summary"]["state"], "converged")
        self.assertTrue(result["ledger"]["valid"])
        self.assertGreater(result["ledger"]["matrix_bytes"], 0)
        self.call("apply", "--check")
        self.call("uninstall")
        self.assertFalse(os.path.lexists(link))

    def test_core_drift_hint_names_only_the_changed_skill(self):
        self.put(".agents/local/tech-lead.md", OVERLAY)
        self.call("apply")
        self.set_lead()
        asset = "skills/harness-probe/SKILL.md"
        self.put(f".agents/{asset}", assets.read(asset) + b"\nLocal edit.\n")

        report = self.call("doctor", "--strict", code=1)
        self.assertEqual(report["summary"]["state"], "needs-apply")
        self.assertIn(f"gongyu show {asset}", report["next"])
        self.assertNotIn("gongyu show roles/tech-lead.md", report["next"])
        self.assertNotIn("gongyu show skills/dispatch-brief/SKILL.md", report["next"])
        self.assertIn("gongyu apply --dry-run --update-core", report["next"])

    def test_state_transitions_and_zero_write_inspections(self):
        initial = set(self.home.rglob("*"))
        fresh = self.call("doctor")
        self.assertEqual(fresh["summary"]["state"], "fresh")
        self.assertNotIn("--update-core", fresh["next"])
        self.assertEqual(self.call("doctor", "--strict", code=1)["summary"]["state"], "fresh")
        self.assertEqual(set(self.home.rglob("*")), initial)
        self.call("apply")
        self.assertEqual(self.call("doctor")["summary"]["state"], "needs-onboarding")
        self.call("doctor", "--strict", code=1)
        self.put(".agents/local/tech-lead.md", OVERLAY)
        self.set_lead()
        pending = self.call("doctor")
        self.assertEqual(pending["summary"]["state"], "needs-apply")
        self.assertNotIn("--update-core", pending["next"])
        self.call("doctor", "--strict", code=1)
        self.call("apply")
        self.assertEqual(self.call("doctor", "--strict")["summary"]["state"], "converged")
        self.assertEqual(self.call("doctor")["summary"]["state"], "converged")
        self.put(".agents/gongyu.json", "[]")
        self.assertEqual(self.call("doctor", code=1)["summary"]["state"], "needs-attention")
        self.call("doctor", "--strict", code=1)
        self.assertFalse(list(self.home.rglob("__pycache__")))

    def test_versions_only_on_explicit_request(self):
        initial = set(self.home.rglob("*"))
        self.which.side_effect = lambda name: name if name in ("codex", "kimi", *herdr.TOOLS) else None
        versions = {"codex": "0.177.4", "kimi": harnesses.VersionProbeError("unrecognized version output")}

        def probe_version(name, **kwargs):
            version = versions[name]
            if isinstance(version, Exception):
                raise version
            return version

        process = subprocess.CompletedProcess([], 0, stdout=b" \r\n", stderr=b"tool v1\nsecond line\n")
        with (patch.object(harnesses, "probe_version", side_effect=probe_version) as probe,
              patch("subprocess.run", return_value=process) as run):
            self.call("doctor")
            probe.assert_not_called()
            run.assert_not_called()
            clis = self.call("doctor", "--probe-versions")["clis"]
            self.assertEqual(clis["codex"]["version"], "0.177.4")
            self.assertIsNone(clis["kimi"]["version"])
            self.assertEqual(clis["kimi"]["version_error"], "unrecognized version output")
            self.assertEqual([call.args for call in probe.call_args_list], [("codex",), ("kimi",)])
            self.assertEqual([call.args[0] for call in run.call_args_list], [[tool, "--version"] for tool in herdr.TOOLS])
            for tool in herdr.TOOLS:
                self.assertEqual(clis[tool]["version"], "tool v1")
        self.assertEqual(set(self.home.rglob("*")), initial)

    def test_placeholder_check_uses_visible_markdown(self):
        notes = "<!-- <primary-model> -->\n```sh\n<effort>\n```\n<https://example.com> <mailto:user> <br> <br /> n < 3 -> trial\n"
        self.put(".agents/local/tech-lead.md", OVERLAY + notes)
        self.call("apply")
        self.set_lead()
        self.call("doctor", "--strict")
        template = assets.read("roles/local-tech-lead.md.template").decode()
        for token in set(herdr.PLACEHOLDER.findall(doctor.strip_markdown_comments_and_fences(template))):
            with self.subTest(token=token):
                self.put(".agents/local/tech-lead.md", OVERLAY + notes + f"Use `{token}` here.\n")
                result = self.call("doctor", "--strict", code=1)
                self.assertEqual(result["overlay"]["status"], "unresolved-placeholders")
                self.assertEqual(result["summary"]["state"], "needs-onboarding")
                self.assertEqual(result["issues"], [])
                self.assertEqual(result["overlay"]["problems"], [{
                    "line": len((OVERLAY + notes).splitlines()) + 1,
                    "text": f"Use `{token}` here.",
                    "reason": f"Unresolved starter placeholder: {token}",
                }])

    def test_all_legacy_headings_have_migration_hints(self):
        suggestions = {
            "Harnesses & Capabilities": "gongyu harness set",
            "Active Matrix": "gongyu lead",
            "Current Dispatch Preferences": "Use Dispatch Preferences",
            "Local Herdr Templates & Delegation": "Use Herdr Templates & Delegation",
            "Local Additions Pending Upstream": "Use Pending Upstream",
        }
        for heading, hint in suggestions.items():
            with self.subTest(heading=heading):
                self.put(".agents/local/tech-lead.md", f"## {heading}\n")
                report = self.call("doctor", "--strict", code=1)
                self.assertIn(hint, report["overlay"]["problems"][0]["reason"])
                if heading in ("Harnesses & Capabilities", "Active Matrix", "Local Herdr Templates & Delegation"):
                    self.assertIn("Keep narrowing prose. Move widenings into Owner-Approved Deviations.",
                                  report["overlay"]["problems"][0]["reason"])
                self.assertTrue(report["legacy_suggestions"][0]["command"])
                self.assertEqual(report["legacy_suggestions"][0]["line"], 1)

    def test_setext_sections_and_different_fences(self):
        notes = ("Harness Notes\n-------------\n\n"
                 "~~~~ md\n## Ignored\n~~~\n## Also ignored\n~~~~\n\n"
                 "### Free-form title\n")
        self.put(".agents/local/tech-lead.md", notes)
        self.call("apply")
        self.set_lead()
        self.call("doctor", "--strict")
        self.put(".agents/local/tech-lead.md", notes + "\nUnknown\n-------\n")
        report = self.call("doctor", "--strict", code=1)
        self.assertEqual(report["overlay"]["problems"][0]["text"], "Unknown")

    def test_setext_scanner_ignores_non_heading_blocks(self):
        for overlay in ("- item\n  continued line\n---\n", "- item\ncontinued\n---\n",
                        "<details>\n<summary>x</summary>\n---\n", "---\ntitle: x\n---\n",
                        "- item\n\n  another paragraph\nlazy continuation\n---\n",
                        "<pre>\n\nRaw block text\n---\n</pre>\n"):
            with self.subTest(overlay=overlay):
                report = doctor.check_overlay(overlay, checked=True)
                self.assertEqual(report["status"], "ok", report["problems"])
        for overlay in ("---\n\n## Unknown\n\n---\n", "---\ntitle: x\n---\nUnknown\n---\n"):
            with self.subTest(overlay=overlay):
                report = doctor.check_overlay(overlay, checked=True)
                self.assertEqual(report["status"], "invalid-sections", report)

    def test_size_warning_counts_raw_utf8_bytes(self):
        text = "## Harness Notes\r\n\r\n" + "é" * 4000
        text += "x" * (8192 - len(text.encode("utf-8")))
        self.put(".agents/local/tech-lead.md", text)
        self.call("apply")
        self.set_lead()
        self.assertEqual(self.call("doctor", "--strict")["overlay"]["warnings"], [])
        self.put(".agents/local/tech-lead.md", text + "x")
        self.call("apply")
        warnings = self.call("doctor", "--strict")["overlay"]["warnings"]
        self.assertEqual(len(warnings), 1)
        self.assertIn("8193 bytes", warnings[0])

    def test_cli_examples_in_live_overlay_are_converged(self):
        notes = ('Use `--allow-tool="write(<path>)"`, `--add-dir "<run_dir>"`, `"<brief>"`, '
                 '`<parent_id>`, `<abs_result_file>`, `--model <model>` and `hc read <t>`.\n')
        self.put(".agents/local/tech-lead.md", OVERLAY + notes)
        self.call("apply")
        self.set_lead()
        report = self.call("doctor", "--strict")
        self.assertEqual(report["overlay"]["status"], "ok")
        self.assertEqual(report["summary"]["state"], "converged")
