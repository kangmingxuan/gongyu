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

from tests import HostCase, OVERLAY
from gongyu import __version__, assets, doctor, herdr
from gongyu.cli import main


class DoctorTests(HostCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(Path, "home", return_value=self.home))
        self.enterContext(patch.dict(os.environ, CODEX_HOME="", COPILOT_HOME=""))

    def test_launch_commands_resolve_matching_effort_and_eligible_status(self):
        self.which.side_effect = lambda name: name
        commands = {"claude": ('claude --agent tech-lead --model "example"', ' --effort "high"'),
                    "agy": ('agy --agent tech-lead --model "example"', ' --effort "high"'),
                    "copilot": ('copilot --agent tech-lead --model "example"', ' --reasoning-effort "high"'),
                    "codex": ('codex --no-daemon -p tech-lead -m "example"', ' -c model_reasoning_effort="high"')}
        for harness, (command, suffix) in commands.items():
            for status, effort in (("assigned", False), ("qualified", True), ("primary", True)):
                with self.subTest(harness=harness, status=status):
                    overlay = OVERLAY.replace("codex", harness).replace("assigned", status)
                    if effort:
                        overlay = overlay.replace("`example` |", "`example` (`high`) |")
                    self.put(".agents/local/tech-lead.md", overlay)
                    self.call("apply", "--harnesses", harness, "--runtime", "none")
                    report = self.call("doctor", "--strict")
                    self.assertEqual(report["primary_launch_command"], command + (suffix if effort else ""))
        self.put(".agents/local/tech-lead.md", OVERLAY.replace("assigned", "retired"))
        self.assertNotIn("primary_launch_command", self.call("doctor"))

    def test_primary_bindings_accept_safe_identifiers_and_reject_shell_metacharacters(self):
        for token in ('"', "'", "&", ";", "$", "|", "%", "!", "^"):
            for binding in (f"`model{token}name`", f"`example` (`effort{token}name`)"):
                with self.subTest(binding=binding):
                    self.put(".agents/local/tech-lead.md", OVERLAY.replace("`example`", binding))
                    result = self.call("doctor", "--strict", code=1)
                    self.assertEqual(result["overlay"]["status"], "incomplete-bindings")
                    self.assertNotIn("primary_launch_command", result)
        binding = "`vendor/model-1.0:tag@a+b preview` (`EXTRA_HIGH`)"
        self.put(".agents/local/tech-lead.md", OVERLAY.replace("`example`", binding))
        self.call("apply")
        self.assertEqual(self.call("doctor")["primary_launch_command"],
                         'codex --no-daemon -p tech-lead -m "vendor/model-1.0:tag@a+b preview"'
                         ' -c model_reasoning_effort="extra_high"')

    def test_custom_primary_homes_are_quoted_and_launch_requires_convergence(self):
        self.which.side_effect = lambda name: name
        for harness in ("codex", "copilot"):
            with self.subTest(harness=harness):
                self.put(".agents/local/tech-lead.md", OVERLAY.replace("codex", harness))
                custom = self.home / f"{harness} owner's config"
                flags = ("--harnesses", harness, "--runtime", "none", f"--{harness}-home", str(custom))
                self.assertNotIn("primary_launch_command", self.call("doctor", *flags))
                self.call("apply", *flags)
                launch = self.call("doctor", *flags, "--strict")["primary_launch_command"]
                command = ('codex --no-daemon -p tech-lead -m "example"' if harness == "codex"
                           else 'copilot --agent tech-lead --model "example"')
                literal = "'" + str(custom).replace("'", "''") + "'"
                prefix = f"$env:{harness.upper()}_HOME={literal}; " if os.name == "nt" else (
                    f"{harness.upper()}_HOME={shlex.quote(str(custom))} ")
                self.assertEqual(launch, prefix + command)
                out = io.StringIO()
                with redirect_stdout(out):
                    self.assertEqual(main(["doctor", "--home", str(self.home), *flags, "--color=never"]), 0)
                self.assertIn("Launch: " + launch, out.getvalue())

    def test_windows_custom_launch_escapes_powershell_single_quotes(self):
        home = PureWindowsPath("D:/Home")
        for harness in ("codex", "copilot"):
            with self.subTest(harness=harness):
                custom = home / "Owner's config"
                homes = SimpleNamespace(home=home, codex=custom, copilot=custom)
                with (patch.object(doctor, "os", SimpleNamespace(name="nt", environ={})),
                      patch.object(Path, "home", return_value=home)):
                    command = doctor.launch_command((harness, "example", "high"), homes)
                self.assertTrue(command.startswith(
                    f"$env:{harness.upper()}_HOME='D:\\Home\\Owner''s config'; {harness} "))

    def test_herdr_session_hint_is_nonblocking_and_ledger_diagnostics_are_readonly(self):
        self.put(".agents/local/tech-lead.md", OVERLAY)
        self.which.side_effect = lambda name: name
        self.call("apply", "--runtime", "herdr", "--harnesses", "codex")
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
            self.call("ledger", "assign", "--role", "code-review", "--task-id", "task", "--model", "a", "--harness", "codex",
                      "--effort", "default", "--trust-level", "trusted")
            wal = database.with_suffix(".db-wal")
            self.assertGreater(wal.stat().st_size, 0)
            original = wal.read_bytes()
            self.assertEqual(self.call("doctor", "--strict")["ledger"]["open_attempts"], 1)
            self.assertEqual(wal.read_bytes(), original)
        database.write_bytes(b"corrupt")
        report = self.call("doctor", "--strict")
        self.assertFalse(report["ledger"]["valid"])
        self.assertTrue(report["ledger"]["error"])
        self.assertIn("invalid ledger", report["next"])
        self.put(".agents/local/tech-lead.md", OVERLAY + "\nChanged overlay.\n")
        report = self.call("doctor")
        self.assertEqual(report["summary"]["state"], "needs-apply")
        self.assertIn("invalid ledger", report["next"])

    def test_v06_assigned_installation_without_dynamic_files_reuses_agy_skill_link(self):
        self.which.side_effect = lambda name: name
        overlay = self.put(".agents/local/tech-lead.md", OVERLAY.replace("codex", "agy"))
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
        self.assertNotIn("primary_launch_command", result)
        self.assertIn("gongyu show roles/tech-lead.md", result["next"])
        self.assertIn("gongyu show skills/dispatch-brief/SKILL.md", result["next"])
        self.assertIn("gongyu apply --dry-run --update-core ", result["next"])
        self.assertIn("--update-core", str(self.call("apply", "--check", code=1)["issues"]))
        self.call("apply", "--update-core")
        self.assertTrue(os.path.samestat(before, link.lstat()))
        self.assertEqual(overlay.read_bytes(), OVERLAY.replace("codex", "agy").encode())
        self.assertEqual(json.loads(record.read_bytes())["gongyu_version"], __version__)
        result = self.call("doctor", "--strict")
        self.assertEqual(result["summary"]["state"], "converged")
        self.assertTrue(result["ledger"]["valid"])
        self.assertGreater(result["ledger"]["matrix_bytes"], 0)
        self.call("apply", "--check")
        self.call("uninstall")
        self.assertFalse(os.path.lexists(link))

    def test_state_transitions_and_zero_write_inspections(self):
        fresh = self.call("doctor")
        self.assertEqual(fresh["summary"]["state"], "fresh")
        self.assertNotIn("--update-core", fresh["next"])
        self.assertEqual(self.call("doctor", "--strict", code=1)["summary"]["state"], "fresh")
        self.assertEqual(list(self.home.iterdir()), [])
        self.call("apply")
        self.assertEqual(self.call("doctor")["summary"]["state"], "needs-onboarding")
        self.call("doctor", "--strict", code=1)
        self.put(".agents/local/tech-lead.md", OVERLAY)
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

    def test_visible_unique_assigned_row_in_selected_harness(self):
        self.call("apply")
        for invalid in (OVERLAY.replace("assigned", "trial"), OVERLAY.replace("codex", "agy"),
                        OVERLAY.replace("## Active Matrix", "## Active Matrix notes"),
                        f"<!--\n{OVERLAY}\n-->", f"```md\n{OVERLAY}\n```", OVERLAY + OVERLAY.splitlines()[-1],
                        OVERLAY + "\nMachine: <primary-model>"):
            self.put(".agents/local/tech-lead.md", invalid)
            report = self.call("doctor", "--strict", code=1)
            self.assertNotEqual(report["overlay"]["status"], "ok")
        self.put(".agents/local/tech-lead.md", "`wrapped\n<!--`\n\n" + OVERLAY)
        self.assertEqual(self.call("doctor")["overlay"]["status"], "ok")

    def test_versions_only_on_explicit_request(self):
        with patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0, stdout=b" \r\n", stderr=b"v1\n")) as run:
            self.call("doctor")
            run.assert_not_called()
            self.assertEqual(self.call("doctor", "--probe-versions")["clis"]["codex"]["version"], "v1")
            run.assert_called_once_with(["codex", "--version"], capture_output=True, stdin=subprocess.DEVNULL, timeout=5)
        self.assertEqual(list(self.home.iterdir()), [])

    def test_placeholder_check_uses_visible_markdown(self):
        notes = "<!-- <primary-model> -->\n```sh\n<effort>\n```\n<https://example.com> <mailto:user> <br> <br /> n < 3 -> trial\n"
        self.put(".agents/local/tech-lead.md", OVERLAY + notes)
        self.call("apply")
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

    def test_starter_capability_cells_use_detectable_placeholders(self):
        self.call("apply")
        result = self.call("doctor")
        self.assertTrue(any("<codex-capabilities>" in problem["text"] for problem in result["overlay"]["problems"]))

    def test_each_primary_binding_failure_has_a_problem(self):
        declaration = OVERLAY.splitlines()[2]
        row = OVERLAY.splitlines()[-1]
        cases = (
            (OVERLAY.replace("## Active Matrix", "## Inventory"), None, "", "Active Matrix"),
            (OVERLAY.replace(declaration, ""), 1, "## Active Matrix", "Missing Primary Tech Lead"),
            (OVERLAY.replace(declaration, declaration + "\n" + declaration), 3, declaration, "Multiple Primary Tech Lead"),
            (OVERLAY.replace("·", "=", 1), 3, declaration.replace("·", "="), "Invalid Primary Tech Lead"),
            (OVERLAY.replace("codex", "agy"), 3, declaration.replace("codex", "agy"), "outside the selected"),
            (OVERLAY.replace(row, row.replace("`example`", "`<custom-model>`")), 7,
             row.replace("`example`", "`<custom-model>`"), "agent cell"),
            (OVERLAY.replace("assigned", "<custom-status>"), 7, row.replace("assigned", "<custom-status>"), "status cell"),
            (OVERLAY.replace(row, row.replace("example", "different")), 3, declaration, "No matching"),
            (OVERLAY + row + "\n", 7, row, "Multiple matching"),
            (OVERLAY.replace("assigned", "trial"), 7, row.replace("assigned", "trial"), "assigned, qualified, or primary"),
        )
        for overlay, line, text, reason in cases:
            with self.subTest(reason=reason):
                self.put(".agents/local/tech-lead.md", overlay)
                result = self.call("doctor")
                self.assertEqual(result["summary"]["state"], "needs-onboarding")
                self.assertEqual(result["issues"], [])
                self.assertTrue(any(problem["line"] == line and problem["text"] == text and reason in problem["reason"]
                                    for problem in result["overlay"]["problems"]), result["overlay"])

    def test_cli_examples_in_live_overlay_are_converged(self):
        notes = ('Use `--allow-tool="write(<path>)"`, `--add-dir "<run_dir>"`, `"<brief>"`, '
                 '`<parent_id>`, `<abs_result_file>`, `--model <model>` and `hc read <t>`.\n')
        self.put(".agents/local/tech-lead.md", OVERLAY + notes)
        self.call("apply")
        report = self.call("doctor", "--strict")
        self.assertEqual(report["overlay"]["status"], "ok")
        self.assertEqual(report["summary"]["state"], "converged")

    def test_custom_placeholder_in_any_model_or_effort_is_incomplete(self):
        for overlay in (OVERLAY.replace("`example`", "`<custom-model>`", 1),
                        OVERLAY.replace("`example` |", "`<custom-model>` |"),
                        OVERLAY + "| `agy` · `other` (`<custom-effort>`) | Review | untested | 0 | Trial |\n"):
            with self.subTest(overlay=overlay):
                self.put(".agents/local/tech-lead.md", overlay)
                self.assertEqual(self.call("doctor", "--strict", code=1)["overlay"]["status"], "incomplete-bindings")

    def test_custom_status_placeholder_on_worker_row_is_incomplete(self):
        self.put(".agents/local/tech-lead.md", OVERLAY + "| `agy` · `other` | Review | `<todo>` | 0 | Trial |\n")
        self.call("apply")
        result = self.call("doctor", "--strict", code=1)
        self.assertEqual(result["overlay"]["status"], "incomplete-bindings")
