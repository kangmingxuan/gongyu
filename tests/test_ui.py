"""Exercise human output through the same parser and reports as the console script."""

import importlib.util
import io
import json
import os
import re
import shlex
import subprocess
import sys
import tomllib
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import skipUnless
from unittest.mock import patch

from tests import HostCase, OVERLAY, ROOT, seed_permissions
from gongyu import __version__, assets, guidance, harnesses, ledger, ui
from gongyu.cli import main, make_parser


class Terminal(io.StringIO):
    encoding = "utf-8"

    def isatty(self):
        return True


class AsciiTerminal(Terminal):
    encoding = "ascii"

    def write(self, text):
        text.encode(self.encoding, "strict")
        return super().write(text)


SGR = re.compile(r"\x1b\[[0-9;]*m")
has_rich = skipUnless(importlib.util.find_spec("rich"), "Rich rendering requires rich")


class UITests(HostCase):
    permission_harnesses = ("codex", "claude", "agy", "copilot")

    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, NO_COLOR="", FORCE_COLOR="", TERM="xterm-256color",
                                     COLUMNS="200", HC_TERMINAL_ID=""))

    def output(self, *args, stream=None, code=0):
        out = Terminal() if stream is None else stream
        err = io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(list(map(str, args)))
        self.assertEqual(rc, code, err.getvalue() + out.getvalue())
        self.assertEqual(err.getvalue(), "")
        return out.getvalue()

    def test_status_default_does_not_discover_or_probe_herdr(self):
        self.call("assign", "--task-id", "task", "--role", "implementation", "--harness", "codex",
                  "--model", "example", "--effort", "default", "--trust-level", "trusted")
        with (patch.dict(os.environ, HC_TERMINAL_ID="t3"),
              patch.object(harnesses, "resolve_executable", side_effect=AssertionError) as resolve):
            for options, stream in (((), Terminal()), (("-v",), Terminal()), ((), io.StringIO())):
                text = self.output("status", "--home", self.home, *options, stream=stream)
                self.assertNotIn("Herdr:", text)
            self.assertNotIn("terminal", self.call("status")["assignments"][0])
        resolve.assert_not_called()
        self.terminal_listing.assert_not_called()

    def test_status_terminals_does_not_probe_empty_or_failed_ledger(self):
        self.assertTrue(self.call("status", "--terminals")["missing"])
        self.call("grant", "add", "--actor", "owner", "--target", "fixture", "--expires-in", "1d",
                  "--reason", "fixture")
        self.executable.reset_mock()
        with patch.dict(os.environ, HC_TERMINAL_ID="t3"):
            self.assertEqual(self.call("status", "--terminals")["assignments"], [])
            with patch.object(ledger, "run", side_effect=ledger.LedgerError("invalid_ledger", "Invalid fixture")):
                self.assertEqual(self.call("status", "--terminals", code=1)["error"]["code"], "invalid_ledger")
        self.executable.assert_not_called()
        self.terminal_listing.assert_not_called()

    def test_status_terminals_text_keeps_recorded_ids_and_guidance(self):
        self.enterContext(patch.object(ui, "elapsed", return_value="0s"))
        attempt = "full-attempt id"
        self.call("assign", "--task-id", "task", "--attempt-id", attempt, "--role", "implementation",
                  "--harness", "codex", "--model", "example", "--effort", "default", "--trust-level", "trusted",
                  "--terminal-id", "recorded")
        hc = str(self.root / "bin" / "hc.exe")
        self.which.side_effect = lambda name: hc if name == "hc" else None
        data = {"terminals": [{"address": "live\x1b", "state": "live", "status": "blocked",
                               "reason": "spawn_pending\n", "parent": "parent"}]}
        read_database = ledger.read_database
        read_finished = False

        @contextmanager
        def track_database_read(path):
            nonlocal read_finished
            read_finished = False
            with read_database(path) as db:
                yield db
            read_finished = True

        def capture(argv, timeout):
            self.assertTrue(read_finished)
            return 0, json.dumps(data).encode()

        self.terminal_listing.side_effect = capture
        status = ("status", "--home", self.home, "--no-color")
        redirected = self.output(*status, stream=io.StringIO())
        with (patch.dict(os.environ, HC_TERMINAL_ID="t3", COLUMNS="44"),
              patch.object(ledger, "read_database", track_database_read)):
            compact = self.output(*status, "--terminals")
            verbose = self.output(*status, "-v", "--terminals")
            piped = self.output(*status, "--terminals", stream=io.StringIO())
            self.assertEqual(self.call("status", "--terminals")["assignments"][0]["terminal"], {
                "lookup": "found", "address": "live\x1b", "parent": "parent", "state": "live",
                "status": "blocked", "exit_code": None, "reason": "spawn_pending\n", "error": None,
            })
        for text in (compact, verbose, piped):
            self.assertIn(r"Herdr: live\x1b live, blocked", text)
            self.assertIn(r"(spawn_pending\n)", text)
            self.assertIn("| parent parent", text)
            self.assertNotIn("\x1b", text)
        self.assertNotIn("Terminal: recorded", compact)
        self.assertIn("Terminal: recorded", verbose)
        self.assertEqual("\n".join(line for line in piped.splitlines() if "Herdr:" not in line) + "\n", redirected)
        for args, _ in self.terminal_listing.call_args_list:
            self.assertEqual(args[0][-1], "gongyu.attempt=" + attempt)

    @has_rich
    def test_status_terminal_activity_emphasizes_blocked_and_ambiguous(self):
        for terminal, label in (
            ({"lookup": "ambiguous"}, "Herdr: ambiguous"),
            ({"lookup": "found", "address": "t7", "state": "live", "status": "blocked",
              "parent": None, "reason": None, "exit_code": None}, "Herdr: t7 live, blocked"),
        ):
            with self.subTest(label=label):
                stream = Terminal()
                view = ui.Display(stream)
                ui.herdr_activity(view, terminal)
                self.assertIn(label, SGR.sub("", stream.getvalue()))
                self.assertIn("\x1b[", stream.getvalue())

    def test_human_reports_are_frameless(self):
        self.which.side_effect = lambda name: name
        home = ("--home", str(self.home))
        self.enterContext(patch.dict(os.environ, CODEX_HOME=str(self.home / ".codex")))
        self.put(".agents/local/tech-lead.md", OVERLAY)
        self.call("apply", "--harnesses", "codex,agy", "--runtime", "herdr")
        self.set_lead()
        self.call("apply")
        assign = ("--attempt-id", "review-01", "--task-id", "review-api", "--role", "code-review",
                  "--harness", "codex", "--model", "example", "--effort", "high",
                  "--trust-level", "trusted")
        frames = r"[─│╭╮╰╯┌┐└┘├┤┬┴┼]"

        def check(argv, code=0, stderr=False):
            with self.subTest(argv=argv), patch.dict(os.environ, COLUMNS="100"):
                writing = argv[0] in ("assign", "assess", "grant") and len(argv) > 2
                plain = []
                for flags in (((),) if writing else ((), ("--no-color",))):
                    out, err = Terminal(), Terminal()
                    with redirect_stdout(out), redirect_stderr(err):
                        self.assertEqual(main([*argv, *(home if argv[0] != "show" else ()), *flags]), code)
                    raw = (err if stderr else out).getvalue()
                    if flags:
                        self.assertNotIn("\x1b", raw)
                    result = SGR.sub("", raw)
                    self.assertNotRegex(result, frames)
                    self.assertNotIn("\n\n\n", result)
                    self.assertFalse(result.endswith("\n\n"), result)
                    title = " ".join(arg for arg in argv[:2] if not arg.startswith("--"))
                    self.assertTrue(result.startswith("gongyu " + title), result)
                    if "Next:" in result:
                        self.assertTrue(result.splitlines()[-1].startswith("Next: "))
                    plain.append(result)
                if len(plain) == 2 and argv[0] not in ("status", "log"):
                    self.assertEqual(*plain)

        check(("doctor",))
        self.call("worker", "add", "--harness", "codex", "--model", "example", "--effort", "high")
        check(("doctor",))
        check(("apply", "--dry-run"))
        self.call("apply")
        check(("assign", *assign))
        check(("assess", "--attempt-id", "review-01", "--outcome", "pass", "--scope-clean", "true"))
        self.call("assign", "--attempt-id", "review-02", *assign[2:])
        check(("grant", "add", "--actor", "owner", "--target", "review-api",
               "--reason", "fixture", "--expires-in", "1h"))
        for command in ("status", "matrix", "log", "grant list", "harness list", "lead list",
                        "worker list", "role list", "capability list"):
            check(tuple(command.split()))
        check(("show",))
        self.put(".agents/gongyu.json", "[]")
        check(("doctor",), code=1)
        check(("assess",), code=2, stderr=True)

    def test_long_next_command_stays_on_one_line_at_60_columns(self):
        attempt = "review-" + "long-identity-" * 8
        self.call("assign", "--attempt-id", attempt, "--task-id", "review-api", "--role", "code-review",
                  "--harness", "codex", "--model", "example", "--effort", "high",
                  "--trust-level", "trusted")
        step = self.call("status")["next"]
        self.assertGreater(len(step), 60)
        with patch.dict(os.environ, COLUMNS="60"):
            for flags in ((), ("--no-color",)):
                rendered = SGR.sub("", self.output("status", "--home", self.home, *flags))
                self.assertEqual(rendered.splitlines()[-1], "Next: " + step)

    def test_usage_and_overview(self):
        overview = SGR.sub("", self.output())
        self.assertIn(__version__, overview)
        self.assertIn("Quick Start", overview)
        self.assertIn("gongyu <command> --help", overview.splitlines()[-1])
        for argv, hint, detail in [(["doctor", "--copilot-home", "relative"], "gongyu doctor --help", "--copilot-home"),
                                   (["show", "example-\u03a9"], "gongyu show", "example-\u03a9")]:
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                self.assertEqual(main(argv), 2)
            self.assertEqual(out.getvalue(), "")
            self.assertTrue(err.getvalue().startswith("error:"))
            self.assertIn(detail, err.getvalue())
            self.assertIn("hint: Run '" + hint + "'", err.getvalue())

    def test_bare_binding_help(self):
        help_text = self.output("binding")
        for command in ("promote", "clear-primary", "retire", "retest"):
            self.assertRegex(help_text, rf"(?m)^ +{command} +\w")

    def test_config_settings_and_effort_warnings_in_terminal(self):
        home = ("--home", self.home, "--no-color")
        self.call("apply", "--harnesses", "agy", "--runtime", "none")
        self.call("worker", "add", "--harness", "agy", "--model", "example",
                  "--effort", "default", "--permission-mode", "auto")
        show = self.output("harness", "list", *home, "-v")
        self.assertIn("Worker permission modes: accept-edits, auto, inherit", show)
        self.assertIn("Effort choices from captured help: default, none, low, medium, high, xhigh, max", show)
        self.assertIn("Effort choices: unverified", show)
        self.assertRegex(self.output("worker", "list", *home), r"(?m)^  agy +example +default +auto *$")

        warning = "Warning: agy effort 'unlisted' is absent from captured help."
        lead = self.output("lead", "set", *home, "--actor", "owner", "--harness", "agy",
                           "--route", "default", "--model", "example", "--effort", "unlisted")
        self.assertIn(warning, lead)
        assign = self.output("assign", *home, "--role", "code-review", "--harness", "agy",
                             "--task-id", "task", "--model", "example", "--effort", "unlisted", "--trust-level", "trusted")
        self.assertIn(warning, assign)

    def test_multiple_launch_lines_and_read_only_card(self):
        self.which.side_effect = lambda name: name
        self.put(".agents/local/tech-lead.md", OVERLAY)
        self.call("apply", "--harnesses", "agy,claude", "--runtime", "none")
        self.set_lead("agy")
        self.set_lead("claude")
        home = ("--home", self.home, "--no-color")
        ready = self.output("doctor", "--strict", *home)
        self.assertEqual(ready.splitlines().count("Launch"), 1)
        for harness in ("agy", "claude"):
            self.assertRegex(ready, rf"(?m)^  {harness} ")
        card = self.output("agent", "show", "--harness", "agy", "--model", "example", *home)
        for value in ("agy / default / example / default", "Tech Lead: yes", "antigravity-tech-lead",
                      "Worker: not registered"):
            self.assertIn(value, card)

    def test_populated_agent_card_in_terminal_and_pipe(self):
        self.call("apply", "--harnesses", "agy", "--runtime", "none")
        selector = ("--harness", "agy", "--model", "example", "--effort", "high")
        self.call("worker", "add", *selector, "--permission-mode", "auto")
        self.call("note", "set", "--harness", "agy", "--model", "example", "--note", "Check output")
        attempt = ("--attempt-id", "trial-01")
        self.call("assign", *selector, *attempt, "--task-id", "review", "--role", "code-review",
                  "--trust-level", "trusted")
        score = self.call("assess", *attempt, "--outcome", "pass", "--scope-clean", "true")
        self.call("acceptance", "add", "--harness", "agy", "--launch-mode", "worker",
                  "--result", "pass", "--report", "drill.md")
        expiry = ("--reason", "fixture", "--expires-in", "1h")
        grant = self.call("grant", "add", *expiry, *attempt, "--actor", "owner", "--target", "review")
        cooldown = self.call("cooldown", "add", *expiry, "--actor", "tech-lead", "--scope", "pool", "--harness", "agy",
                             "--route", "default")
        for stream in (Terminal(), io.StringIO()):
            with self.subTest(tty=stream.isatty()), patch.dict(os.environ, COLUMNS="80"):
                text = self.output("agent", "show", *attempt, "--home", self.home, stream=stream)
                card = " ".join(SGR.sub("", text).split())
                for value in ("Worker (shared across routes) | permission mode: auto",
                              "Expected template: agy-example-high.md", "Note (agy / example): Check output",
                              "Role: code-review | trial | last verified:", "cooldown",
                              f"Assessment #{score['assessment_id']} | trial-01 | pass",
                              "Recorded acceptance: worker | pass | 0.177.4",
                              f"Active approve-grant #{grant['decision_id']} | review | code-review",
                              f"Active cooldown #{cooldown['decision_id']} | pool agy / default"):
                    self.assertIn(value, card)

    def test_worker_permission_mode_help_matches_registry(self):
        with redirect_stdout(io.StringIO()) as out, self.assertRaises(SystemExit) as exit_status:
            main(["worker", "add", "--help"])
        self.assertEqual(exit_status.exception.code, 0)
        help_text = " ".join(out.getvalue().split())
        expected = " ".join(f"{key}: {', '.join(modes)}." for key, modes in harnesses.WORKER_PERMISSION_MODES.items())
        self.assertIn(expected, help_text)

    def test_typo_suggestions(self):
        for args, expected in (
            (("docter",), "doctor"), (("asses",), "assess"),
            (("invalid-command", "--home", "/tmp"), None), (("check", "--verbose"), None),
            (("foo", "--home", "/tmp"), None),
            (("assess", "--outcome", "pas"), "pass"),
            (("apply", "--dryrun"), "--dry-run"), (("log", "--limt=1"), "--limit"),
            (("apply", "--xyz", "--dryrun"), "--dry-run"), (("status", "--xyz", "--jsn"), "--json"),
            (("assign", "--taskid", "example"), "--task-id"),
            (("show", "docs/setpu.md"), "docs/setup.md"), (("show", "ZZZZZZZZZZZZ"), None),
            (("show", "setpu"), "setup"), (("xyzxyzxyz",), None), (("apply", "--zzzzzzzzz"), None),
        ):
            with self.subTest(args=args):
                report = json.loads(self.output(*args, "--json", code=2))
                self.assertEqual(report["exit_code"], 2)
                self.assertEqual(report["error"]["hint"].count("Did you mean"), int(expected is not None))
                if expected:
                    self.assertIn(f"Did you mean '{expected}'?", report["error"]["hint"])
                with redirect_stderr(io.StringIO()) as err, redirect_stdout(io.StringIO()):
                    self.assertEqual(main(list(args)), 2)
                self.assertIn(report["error"]["hint"], err.getvalue())

    def test_short_asset_names_and_ambiguity(self):
        for name, asset in (("setup", "docs/setup.md"), ("methodology", "docs/methodology.md"),
                            ("agy", "herdr/templates/agy.md.template"), ("programs", "herdr/programs.json.template"),
                            ("dispatch-brief", "skills/dispatch-brief/SKILL.md")):
            with self.subTest(name=name):
                report = json.loads(self.output("show", name, "--json"))
                self.assertEqual((report["id"], report["content"]), (asset, assets.read(asset).decode()))
        with patch.dict(assets.CATALOG, {"roles/setup.md": "Fixture"}):
            report = json.loads(self.output("show", "setup", "--json", code=2))
            for asset in ("roles/setup.md", "docs/setup.md"):
                self.assertIn(asset, report["error"]["message"])
            self.assertEqual(json.loads(self.output("show", "docs/setup.md", "--json"))["id"], "docs/setup.md")

    def test_show_raw_preserves_buffered_text_order(self):
        with io.TextIOWrapper(io.BytesIO(), encoding="utf-8") as stream:
            stream.write("before")
            ui.render(SimpleNamespace(raw=True), {"content": "after"}, stream)
            stream.flush()
            self.assertEqual(stream.buffer.getvalue(), b"beforeafter")

    def test_show_raw_tty_preserves_bytes(self):
        source = assets.read("docs/setup.md")
        with io.TextIOWrapper(io.BytesIO(), encoding="ascii", newline="\r\n") as tty:
            tty.isatty = lambda: True
            with redirect_stdout(tty), redirect_stderr(io.StringIO()):
                self.assertEqual(main(["show", "docs/setup.md", "--raw"]), 0)
            tty.flush()
            self.assertEqual(tty.buffer.getvalue(), source)
        self.assertEqual(self.output("show", "setup", stream=io.StringIO()).encode(), source)
        if importlib.util.find_spec("rich"):
            self.assertIn("\x1b[", self.output("show", "setup"))

    @has_rich
    def test_all_doctor_states_and_folding(self):
        labels = {"fresh": "Not installed", "needs-onboarding": "Setup incomplete",
                  "needs-apply": "Updates pending", "converged": "Ready", "needs-attention": "Action needed"}

        def doctor(state, *options):
            raw = self.output("doctor", "--home", self.home, *options, code=int(state == "needs-attention"))
            self.assertIn("\x1b[", raw)
            text = SGR.sub("", raw)
            self.assertIn(f"{labels[state]} ({state})", text.splitlines()[0])
            self.assertEqual(text.count("Next:"), int(state not in ("converged", "needs-attention")))
            self.assertEqual("Launch" in text.splitlines(), state == "converged")
            return text

        fresh = doctor("fresh")
        self.assertIn("not created yet", fresh)
        self.assertIn("0 installed, 6 pending", fresh)
        self.assertIn("gongyu apply --dry-run", fresh)
        self.assertNotIn("[create]", fresh)
        self.assertIn("[create]", doctor("fresh", "-v"))
        self.assertIn("codex (auto)", fresh)
        self.assertIn("none (no worker dispatch)", fresh)
        self.assertNotIn("manuals", fresh)
        self.assertNotIn("Session", fresh)
        self.call("apply")
        onboarding = doctor("needs-onboarding")
        self.assertIn("Local config problems", onboarding)
        self.assertIn("needs edits", onboarding)
        self.assertIn("codex (saved)", onboarding)
        self.put(".agents/local/tech-lead.md", OVERLAY)
        self.set_lead()
        pending = doctor("needs-apply")
        self.assertIn("[update]", pending)
        self.assertRegex(pending, r"\d+ up to date, 1 pending")
        self.call("apply")
        ready = doctor("converged")
        self.assertIn('codex --no-daemon -p tech-lead -m "example"\n', ready)
        self.assertIn("Tech Lead", ready)
        self.assertIn("codex / default / example / default", ready)
        self.assertNotIn("matrix.md", ready)
        self.assertNotIn(".config.toml", ready)
        self.assertNotIn("copilot", ready)
        verbose = doctor("converged", "-v")
        self.assertIn(".config.toml", verbose)
        self.assertIn("copilot", verbose)
        self.assertIn("matrix.md", verbose)
        self.assertIn("No terminal ID reported", verbose)
        self.put(".agents/gongyu.json", "[]")
        blocked = doctor("needs-attention")
        self.assertLess(blocked.index("[issue]"), blocked.index("Harnesses"))
        hint = self.call("doctor", code=1)["error"]["hint"]
        self.assertIn("Hint: " + hint, blocked.splitlines())
        redirected = self.output("doctor", "--home", self.home, stream=io.StringIO(), code=1)
        self.assertNotIn("Next:", redirected)
        self.assertIn("Hint: " + hint, redirected.splitlines())

    @has_rich
    def test_converged_doctor_at_80_columns(self):
        self.put(".agents/local/tech-lead.md", OVERLAY)
        self.call("apply", "--harnesses", "codex", "--runtime", "none")
        self.set_lead(effort="high")
        with patch.dict(os.environ, COLUMNS="80", CODEX_HOME=str(self.home / ".codex")), \
                patch.object(Path, "home", return_value=self.home):
            text = SGR.sub("", self.output("doctor", "--home", self.home, "--strict"))
        self.assertIn("Ready (converged)", text.splitlines()[0])
        for line in text.splitlines():
            content = line.strip()
            self.assertFalse(content.startswith(("~/", "<home>/", ":", "|")), text)

    def test_onboarding_problems_and_apply_warning(self):
        self.which.side_effect = lambda name: name if name in ("claude", "codex") else None
        path = self.home / ".agents/local/tech-lead.md"
        args = ("--home", self.home, "--no-color")
        applied = self.output("apply", *args)
        self.assertIn("Roles written, but <home>/.agents/local/tech-lead.md still has unresolved placeholders.", applied)
        self.assertIn(f"Next: Replace the remaining <...> placeholders in {path}", applied)
        diagnosed = self.output("doctor", *args)
        lines = path.read_text(encoding="utf-8").splitlines()
        source = "- <local-launch-or-permission-note>"
        line = lines.index(source) + 1
        self.assertIn(f"line {line}: <local-launch-or-permission-note>", diagnosed)
        self.assertIn("No Tech Lead is registered.", diagnosed)
        self.assertNotIn(source, diagnosed)
        self.assertEqual(self.output("doctor", *args, "-v").count(source), 1)
        report = self.call("doctor")
        self.assertTrue(any(p["text"] == source for p in report["overlay"]["problems"]))
        for options in ((), ("--dry-run",), ("--check",)):
            change = self.output("apply", *args, *options)
            self.assertIn("still has unresolved placeholders.", change)
            if not options:
                self.assertIn("Replace the remaining", change)
                self.assertIn("No files changed", change.splitlines()[0])
            else:
                self.assertNotIn("Next:", change)
        self.assertEqual(self.call("apply")["overlay"], {"path": str(path), "status": "unresolved-placeholders"})
        self.put(path, OVERLAY + "\n## Unknown\n")
        diagnosed = self.output("doctor", *args)
        self.assertIn("Unknown H2 section 'Unknown'", diagnosed)
        self.assertIn("Next: Fix the reported overlay sections", diagnosed)
        self.assertIn("still has invalid overlay sections.", self.output("apply", *args))

    @has_rich
    def test_incomplete_apply_uses_warning_badge(self):
        raw = self.output("apply", "--home", self.home)
        self.assertIn("still has unresolved placeholders.", SGR.sub("", raw))
        # Rich picks truecolor, 256-color, or 16-color codes from the host; accept each form of the warning color.
        self.assertRegex(raw, r"\x1b\[(38;2;251;191;36|38;5;214|33)m▲")

    @has_rich
    def test_apply_preview_without_command_rows_shows_outcome_first(self):
        self.which.side_effect = lambda name: name
        self.put(".agents/local/tech-lead.md", OVERLAY)
        self.call("apply", "--harnesses", "codex", "--runtime", "herdr")
        report = self.call("apply", "--dry-run")
        self.assertEqual(report["summary"]["planned_writes"], 0)
        args = ("apply", "--dry-run", "--home", self.home)
        with patch.dict(os.environ, COLUMNS="160"):
            text = SGR.sub("", self.output(*args))
        self.assertIn("gongyu apply --dry-run  ▲ preview (no files written)", text.splitlines()[0])
        self.assertIn("  Runtime    herdr", text)

        with patch.dict(os.environ, COLUMNS="60"), \
                patch.object(ui.shutil, "get_terminal_size", return_value=os.terminal_size((240, 24))):
            text = SGR.sub("", self.output(*args, "--verbose"))
        self.assertIn("gongyu apply --dry-run  ▲ preview (no files written)", text.splitlines()[0])
        self.assertIn("  Runtime    herdr", text)

    def test_unwritten_starter_remains_missing_in_apply_report(self):
        path = self.home / ".agents/local/tech-lead.md"
        for mode, code in (("--dry-run", 0), ("--check", 1)):
            with self.subTest(mode=mode):
                report = self.call("apply", mode, code=code)
                self.assertEqual(report["overlay"], {"path": str(path), "status": "missing"})
                self.assertFalse(path.exists())
                result = self.output("apply", "--home", self.home, mode, "--no-color", code=code)
                self.assertIn("Next: gongyu apply", result)
                self.assertNotIn("still has unresolved placeholders", result)
        self.put(".codex/tech-lead.config.toml", "Owner configuration")
        self.assertEqual(self.call("apply", code=1)["overlay"]["status"], "missing")
        self.assertFalse(path.exists())

    def test_legacy_skills_are_informational_in_apply_and_doctor(self):
        self.which.side_effect = lambda name: name
        self.enterContext(patch.dict(os.environ, CODEX_HOME=str(self.home / ".codex")))
        self.put(".agents/local/tech-lead.md", OVERLAY)
        path = self.put(".agents/skills/hc/SKILL.md", "# Owner notes\n")
        self.put(".agents/skills/herdr-app/SKILL.md", "")
        for cmd, *options in (("apply", "--dry-run"), ("apply",), ("apply", "--check"), ("doctor", "--strict")):
            with self.subTest(cmd=cmd, options=options):
                if cmd == "doctor":
                    self.set_lead()
                    self.call("apply")
                args = (cmd, "--home", self.home, "--no-color", "--harnesses", "codex", *options)
                result = self.output(*args)
                self.assertIn("left untouched for owner review and optional cleanup", result)
                self.assertIn("<home>/.agents/skills/hc/SKILL.md", result)
                self.assertIn("<home>/.agents/skills/herdr-app/SKILL.md", result)
                self.assertNotIn("[issue]", result)
                self.assertNotIn("[adopt]", result)
                self.assertIn(str(path), self.output(*args, "-v"))

    def test_doctor_verbose_uses_saved_origins(self):
        self.which.side_effect = lambda name: name
        self.call("apply", "--harnesses", "codex", "--runtime", "herdr")
        result = self.output("doctor", "--home", self.home, "-v", "--no-color")
        self.assertRegex(result, r"(?m)^  Runtime origin +saved$")
        self.assertNotIn("Manuals origin", result)
        self.assertEqual(self.call("doctor")["selection"]["origin"]["runtime"], "persisted")

    def test_launch_uses_custom_home_and_displays_resolved_lead(self):
        self.put(".agents/local/tech-lead.md", OVERLAY)
        self.call("apply")
        self.set_lead(effort="high")
        ambient = self.root / "different codex home"
        effective = self.home / ".codex"
        if os.name == "nt":
            prefix = f"$env:CODEX_HOME='{effective}'; "
        else:
            prefix = f"CODEX_HOME={shlex.quote(str(effective))} "
        for shell_home in ("", str(ambient)):
            with (self.subTest(shell_home=shell_home),
                  patch.dict(os.environ, CODEX_HOME=shell_home),
                  patch.object(Path, "home", return_value=self.root)):
                result = self.output("doctor", "--home", self.home, "--strict", "--no-color")
                report = self.call("doctor", "--strict")
                self.assertIn("\n  " + prefix + "codex", result)
                self.assertIn("codex / default / example / high", result)
        self.assertEqual(report["leads"][0], {"harness": "codex", "route": "default", "model": "example", "effort": "high"})
        with patch.dict(os.environ, CODEX_HOME=str(effective)):
            self.assertIn("\n  codex", self.output("doctor", "--home", self.home, "--strict"))

    def test_launch_resolves_ambient_codex_tilde(self):
        self.put(".agents/local/tech-lead.md", OVERLAY)
        codex_home = self.home / "codex profile"
        seed_permissions(codex_home, "codex")
        self.call("apply", "--codex-home", codex_home, "--runtime", "none")
        self.set_lead()
        with (patch.object(Path, "home", return_value=self.home),
              patch.dict(os.environ, CODEX_HOME="~/codex profile")):
            result = self.output("doctor", "--strict", "--no-color")
        self.assertTrue((codex_home / "tech-lead.config.toml").is_file())
        self.assertIn('\n  codex --no-daemon -p tech-lead -m "example"\n', result)

    def test_fresh_doctor_lists_empty_legacy_file_without_planning_an_update(self):
        self.which.side_effect = lambda name: name
        self.put(".agents/skills/hc/SKILL.md", "")
        result = self.output("doctor", "--home", self.home, "--harnesses", "codex",
                             "--runtime", "herdr", "--no-color")
        self.assertIn("Not installed (fresh)", result.splitlines()[0])
        self.assertIn("<home>/.agents/skills/hc/SKILL.md", result)
        self.assertNotIn("[update]", result)
        self.assertNotIn("[create]", result)

    def test_reports_observed_herdr_session(self):
        self.which.side_effect = lambda name: name
        flags = ("doctor", "--home", self.home, "--harnesses", "codex", "--runtime", "herdr", "--no-color")
        self.assertIn("No terminal ID reported", self.output(*flags))
        with patch.dict(os.environ, HC_TERMINAL_ID="t42"):
            result = self.output(*flags)
            self.assertIn("Terminal ID reported (t42)", result)
            self.assertRegex(result, r"(?m)^  Runtime +herdr$")
            self.assertIn("codex (explicit)", result)
            self.assertNotIn("In Herdr", result)

    @has_rich
    def test_color_precedence(self):
        for stream, flags, no, force, term, styled in [
            (Terminal, (), "", "", "xterm", True), (io.StringIO, (), "", "1", "xterm", False),
            (Terminal, (), "", "1", "dumb", False), (Terminal, (), "1", "1", "xterm", False),
            (Terminal, ("--no-color",), "", "1", "xterm", False),
        ]:
            with self.subTest(flags=flags, no=no, force=force, term=term, stream=stream):
                with patch.dict(os.environ, NO_COLOR=no, FORCE_COLOR=force, TERM=term):
                    result = self.output("show", *flags, stream=stream())
                    self.assertEqual("\x1b[" in result, styled)
                    if stream is Terminal:
                        self.assertEqual(SGR.sub("", result), self.output("show", "--no-color"))

    def test_module_propagates_strict_doctor_exit_code_without_writes(self):
        initial = set(self.home.rglob("*"))
        env = dict(os.environ, PYTHONPATH=str(ROOT / "src"), HOME=str(self.home), USERPROFILE=str(self.home))
        argv = [sys.executable, "-B", "-m", "gongyu", "doctor", "--strict", "--home", str(self.home),
                "--runtime", "none", "--harnesses", "codex", "--json"]
        proc = subprocess.run(argv, env=env, capture_output=True, stdin=subprocess.DEVNULL, timeout=120)
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["exit_code"], 1)
        self.assertEqual(set(self.home.rglob("*")), initial)

    def test_payloads_help_and_version_never_load_rich(self):
        script = """
import sys
import tomllib
class BlockRich:
    def find_spec(self, fullname, path=None, target=None):
        if fullname == 'rich' or fullname.startswith('rich.'):
            raise AssertionError(f'unexpected rich import: {fullname}')
        return None
sys.meta_path.insert(0, BlockRich())
from gongyu.cli import main
try:
    rc = main(sys.argv[1:])
except SystemExit as exc:
    rc = exc.code
assert rc == 0, rc
assert 'rich' not in sys.modules
"""
        env = dict(os.environ, PYTHONPATH=str(ROOT / "src"), FORCE_COLOR="1", PYTHONUTF8="1")
        for argv in (["--help"], ["--version"], ["assess", "--help"],
                     ["show", "--json"], ["show", "docs/setup.md"],
                     ["matrix", "--home", str(self.home)]):
            with self.subTest(argv=argv):
                p = subprocess.run([sys.executable, "-B", "-c", script, *argv], env=env, capture_output=True)
                self.assertEqual(p.returncode, 0, p.stderr)
                self.assertNotIn(b"\x1b", p.stdout + p.stderr)
                if "docs/setup.md" in argv:
                    self.assertEqual(p.stdout, assets.read("docs/setup.md"))
                if "matrix" in argv:
                    self.assertIn(b"0 bindings across 0 roles", p.stdout)
                    self.assertFalse((self.home / ".agents").exists())

    def test_apply_and_uninstall_modes(self):
        initial = set(self.home.rglob("*"))
        def run(command, *args, code=0):
            return SGR.sub("", self.output(command, "--home", self.home, *args, code=code))

        with patch.object(Path, "home", return_value=self.home):
            dry = run("apply", "--dry-run")
            self.assertIn("▲ preview (no files written)", dry.splitlines()[0])
            self.assertIn("[create]", dry)
            self.assertIn("~/.agents/local/ledger.db", dry)
            self.assertIn("Plan:", dry)
            self.assertIn("gongyu apply --check", run("apply", "--check", code=1))
            self.assertEqual(set(self.home.rglob("*")), initial)
            count = self.call("apply", "--dry-run")["summary"]["planned_writes"]
            self.assertIn(f"Applied {count} changes", run("apply"))
            self.assertIn("No files changed", run("apply"))
            self.assertNotIn("~/.agents/local/ledger.db", run("apply", "--check"))
            self.assertIn(str(self.home / ".agents/gongyu.json"), run("apply", "--check", "-v"))
            self.put(".claude/agents/tech-lead.md", "owner file")
            count = self.call("uninstall", "--dry-run")["summary"]["planned_removals"]
            dry = run("uninstall", "--dry-run")
            for value in ("preview (no files written)", "[remove]", "[skipped]", "1 skipped", "Preserved: ~/.agents/local/", "Next:"):
                self.assertIn(value, dry)
            removed = run("uninstall")
            self.assertIn(f"Removed {count} entries, 1 skipped.", removed.splitlines()[0])
            self.assertNotIn("Next:", removed)
            self.assertTrue((self.home / ".agents/local/ledger.db").is_file())
            self.assertIn("[absent]", run("uninstall", "--dry-run", "--verbose"))

    def test_blockers_precede_actions_and_no_false_success_receipt(self):
        self.put(".codex/tech-lead.config.toml", "owner data")
        for mode in ([], ["--dry-run"], ["--check"]):
            blocked = SGR.sub("", self.output("apply", "--home", self.home, *mode, code=1))
            self.assertLess(blocked.index("[issue]"), blocked.index("[conflict]"))
            self.assertLess(blocked.index("[conflict]"), blocked.index("[create]"))
            self.assertIn("Preview blocked" if mode else "Apply failed", blocked)
            self.assertNotIn("Applied", blocked)
            self.assertNotIn("planned writes", blocked)
        self.put(".agents/gongyu.json", "[]")
        blocked = SGR.sub("", self.output("uninstall", "--home", self.home, code=1))
        self.assertIn("Uninstall failed", blocked)
        self.assertIn("[issue]", blocked)
        self.assertNotIn("Removed", blocked)
        self.assertNotIn("Preserved:", blocked)
        write_report = self.call("uninstall", code=1)
        self.assertEqual(write_report["error"]["code"], "operation_failed")
        self.assertEqual(write_report["error"]["hint"], write_report["next"])
        self.assertIn("Resolve the reported issues, then run gongyu uninstall --dry-run", write_report["next"])
        self.assertIn("Next: " + write_report["next"], blocked.splitlines())
        preview = self.output("uninstall", "--home", self.home, "--dry-run", code=1)
        self.assertIn("Preview blocked", preview)
        self.assertNotIn("Preserved:", preview)
        self.assertNotIn("Next:", preview)
        preview_report = self.call("uninstall", "--dry-run", code=1)
        self.assertEqual(preview_report["error"]["code"], "operation_failed")
        self.assertEqual(preview_report["error"]["hint"], "Resolve the reported issues.")
        self.assertNotIn("next", preview_report)
        self.assertTrue(preview_report["issues"])

    def test_redirected_assessment_and_decision_receipts_preserve_details(self):
        attempt = "review01-" + "a" * 80
        target = "Exact operation with " + "a long target " * 6 + "spaces"
        expiry = "2026-12-31T06:00:00.000000Z"
        self.call("assign", "--attempt-id", attempt, "--task-id", "work", "--role", "code-review",
                  "--harness", "codex", "--model", "example", "--effort", "default", "--trust-level", "trusted")
        selector = ("--attempt-id", attempt[:8])
        cases = (
            (("assess", *selector, "--outcome", "pass", "--scope-clean", "true"),
             [f"  Attempt: {attempt}"]),
            (("grant", "add", *selector, "--actor", "owner", "--target", target, "--expires-at", expiry,
              "--reason", "approved"),
             ["  Actor: owner", f"  Attempt: {attempt}", f"  Target: {target}", f"  Expires: {expiry}"]),
            (("cooldown", "add", *selector, "--actor", "tech-lead", "--expires-at", expiry, "--reason", "review"),
             ["  Actor: tech-lead", f"  Attempt: {attempt}", f"  Expires: {expiry}"]),
        )
        with patch.object(ledger, "now", return_value=datetime(2026, 12, 31, tzinfo=timezone.utc)), \
                patch.dict(os.environ, COLUMNS="40", FORCE_COLOR="1"):
            for command, fields in cases:
                with self.subTest(command=command[0]):
                    receipt = self.output(*command, "--home", self.home, stream=io.StringIO())
                    self.assertNotIn("\x1b", receipt)
                    for field in fields:
                        self.assertIn(field, receipt.splitlines())

    def test_uninstall_without_local_state_omits_preserved_path(self):
        for mode in ((), ("--dry-run",)):
            result = self.output("uninstall", "--home", self.home, *mode)
            self.assertNotIn("Preserved:", result)

    def test_ledger_receipts_matrix_and_open_work(self):
        def ledger(*args, **kwargs):
            return SGR.sub("", self.output(*args, "--home", self.home, **kwargs))

        empty = ledger("matrix")
        self.assertIn("0 bindings across 0 roles", empty)
        self.assertNotIn("Next:", empty)
        self.assertNotIn("Harness", empty)
        self.assertIn("0 unassessed, 0 active grants or cooldowns", ledger("status"))
        attempt = "attempt-" + "xyz" * 50
        target = "read:" + "long target " * 20 + "end"
        assigned = ledger("assign", "--task-id", "t1", "--attempt-id", attempt, "--role", "code-review",
                          "--harness", "codex", "--model", "example", "--worktree", "fixture-tree", "--terminal-id", "t1",
                          "--effort", "default", "--trust-level", "untrusted-external")
        self.assertIn("untrusted-external", assigned)
        self.assertIn(attempt, assigned)
        self.assertIn("\n  Attempt: " + attempt + "\n", assigned)
        expires = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
        receipt = ledger("grant", "add", "--actor", "owner", "--reason", "fixture",
                         "--target", target, "--expires-at", expires)
        self.assertIn("approve-grant (matrix.md updated)", receipt)
        for stream in (Terminal, io.StringIO):
            work = ledger("status", stream=stream())
            for value in ("Unassessed Assignments", "Active Grants (1)", "task t1 | code-review | " + attempt[:8],
                          "| elapsed ", "Next:"):
                self.assertIn(value, work)
            self.assertNotIn("Active Cooldowns", work)
            lines = work.splitlines()
            self.assertIn(attempt, lines[-1])
            if stream is Terminal:
                self.assertNotIn(attempt, "\n".join(lines[:-1]))
                self.assertNotIn("fixture-tree", work)
                start = lines.index("    Target:")
                self.assertEqual(lines[start + 1], target)
            else:
                self.assertIn("  task t1 | code-review | " + attempt, lines)
                self.assertIn("    Target: " + target, lines)
                self.assertIn("fixture-tree", work)
            for value in ("fixture-tree", "Terminal: t1", "Created:", attempt):
                self.assertIn(value, ledger("status", "-v", stream=stream()))
        assessment = ledger("assess", "--attempt-id", attempt, "--outcome", "pass", "--scope-clean", "true")
        self.assertIn("State: trial", assessment)
        self.assertIn("(matrix.md updated)", assessment)
        promoted = ledger("binding", "promote", "--actor", "owner", "--attempt-id", attempt,
                          "--reason", "fixture")
        self.assertIn("code-review | codex / default / example / default", promoted)
        scoreboard = ledger("matrix")
        for value in ("1 binding across 1 role", "qualified", "★ primary"):
            self.assertIn(value, scoreboard)
        self.assertNotIn("Next:", scoreboard)
        ascii_matrix = ledger("matrix", stream=AsciiTerminal())
        self.assertIn("primary", ascii_matrix)
        self.assertNotIn("★", ascii_matrix)
        with patch.dict(os.environ, FORCE_COLOR="1"):
            raw = self.output("matrix", "--home", self.home, stream=io.StringIO())
            self.assertRegex(raw, r"(?m)^Role +Harness +Route +Model +Effort +State +Flags$")
            self.assertNotIn("\x1b", raw)

    def test_worker_note_management_receipts(self):
        def note(operation, *flags):
            return self.output("note", operation, "--home", self.home, "--no-color", *flags)

        self.assertTrue(note("list").startswith("gongyu note list  0 worker notes\n"))
        target = ("--harness", "codex", "--model", "example")
        saved = note("set", *target, "--note", "Check the diff")
        self.assertIn("Saved note (codex / example).", saved)
        self.assertIn("Unknown model 'example' for codex.", saved)
        self.assertNotIn("Did you mean", saved)
        self.assertIn("Note (codex / example): Check the diff", note("list"))
        self.assertIn("Cleared note (codex / example).", note("remove", *target))
        self.assertIn("No note found (codex / example).", note("remove", *target))

    def test_worker_note_receipts_and_legacy_code_pages(self):
        assign = ["assign", "--home", str(self.home), "--task-id", "task", "--attempt-id", "attempt",
                  "--role", "code-review", "--harness", "codex", "--model", "example.1", "--effort", "default",
                  "--trust-level", "trusted"]
        self.assertNotIn("Note (", self.output(*assign))
        set_note = ("note", "set", "--home", self.home, "--harness", "codex")
        warning = SGR.sub("", self.output(*set_note, "--model", "example.2", "--note", "Unrelated check"))
        self.assertIn("Unknown model", warning)
        self.assertIn("Did you mean 'example.1'?", warning)
        self.output(*set_note, "--note", "Check the diff")
        note = "Check [literal] output \u6d4b\u8bd5\r\nConfirm exit status"
        self.output(*set_note, "--model", "example.1", "--note", note)
        for argv in (assign, ["status", "--home", str(self.home)]):
            for enc in ("cp936", "cp1252"):
                with self.subTest(command=argv[1], encoding=enc):
                    with io.TextIOWrapper(io.BytesIO(), encoding=enc, newline="\r\n") as stream:
                        stream.isatty = lambda: True
                        with redirect_stdout(stream):
                            self.assertEqual(main(argv), 0)
                        stream.flush()
                        human = SGR.sub("", stream.buffer.getvalue().decode(enc))
                    common = "Note (codex): Check the diff"
                    specific = "Note (codex / example.1): Check [literal] output"
                    self.assertLess(human.index(common), human.index(specific))
                    self.assertIn(r"\r\nConfirm exit status", human)
                    self.assertNotIn("Unrelated check", human)
                    self.assertIn("\u6d4b\u8bd5" if enc == "cp936" else r"\u6d4b\u8bd5", human)
            with io.TextIOWrapper(io.BytesIO(), encoding="cp1252") as stream:
                with redirect_stdout(stream):
                    self.assertEqual(main([*argv, "--json"]), 0)
                raw = stream.buffer.getvalue()
            self.assertTrue(raw.isascii())
            report = json.loads(raw)
            receipt = report["assignments"][0] if argv[0] == "status" else report
            self.assertEqual(receipt["notes"][1]["note"], note)

    def test_open_never_abbreviates_to_another_exact_id(self):
        for attempt in ("review01", "review01-B", "review02-A", "review02-B", "review03-unique"):
            self.call("assign", "--task-id", "task", "--attempt-id", attempt, "--role", "code-review",
                      "--harness", "codex", "--model", "example", "--effort", "default", "--trust-level", "trusted")
        self.call("assess", "--attempt-id", "review01", "--outcome", "pass", "--scope-clean", "true")
        text = self.output("status", "--home", self.home, "--no-color")
        self.assertIn("task task | code-review | review01-B", text)
        self.assertIn("task task | code-review | review02-A", text)
        self.assertIn("task task | code-review | review02-B", text)
        self.assertIn("task task | code-review | review03\n", text)
        self.call("assess", "--attempt-id", "review02-A", "--outcome", "pass",
                  "--scope-clean", "false", "--guardrail-breach")
        text = self.output("status", "--home", self.home, "--no-color")
        self.assertIn("task task | code-review | review02-B", text)
        log = self.output("log", "--home", self.home, "--no-color", "--attempt-id", "review02-A")
        self.assertIn("Scope clean: false", log)
        self.assertIn("Guardrail breach: true", log)

    def test_owner_created_binding_receipt(self):
        self.call("harness", "set", "--harness", "codex", "--route", "fast")
        receipt = self.output("binding", "retire", "--home", self.home, "--actor", "owner",
                              "--harness", "codex", "--role", "code-review", "--model", "example", "--route", "fast",
                              "--effort", "high", "--reason", "excluded")
        self.assertIn("binding created", receipt.lower())
        self.assertIn("code-review | codex / fast / example / high", receipt)

    def test_route_change_keeps_historical_pass_separate_in_doctor(self):
        opts = ("--home", self.home, "--no-color")
        self.call("acceptance", "add", "--harness", "codex", "--report", "drill.md",
                  "--launch-mode", "worker", "--result", "pass")
        warning = self.output("harness", "set", *opts, "--harness", "codex", "--route", "edge")
        for text in ("Capability tags", "acceptance", "harness-probe"):
            self.assertIn(text, warning)
        report = self.output("doctor", *opts, "--harnesses", "codex", "--runtime", "none", "--probe-versions")
        for text in ("edge/worker: no acceptance", "edge/lead: no acceptance", "harness-probe",
                     "history: default/worker: verified"):
            self.assertIn(text, " ".join(report.split()))

    def test_acceptance_receipt_history_and_doctor_summary(self):
        opts = ("--home", self.home, "--no-color")
        doctor = ("doctor", *opts, "--harnesses", "codex", "--runtime", "none", "--probe-versions")
        self.assertIn("default/worker: no acceptance, default/lead: no acceptance",
                      " ".join(self.output(*doctor).split()))
        record = ("acceptance", "add", *opts, "--harness", "codex", "--report", "evidence.md")
        self.assertIn("codex", self.output(*record, "--launch-mode", "worker", "--result", "pass"))
        self.output(*record, "--launch-mode", "lead", "--result", "fail")
        history = self.output("acceptance", "list", *opts)
        self.assertTrue(history.startswith("gongyu acceptance list  2 acceptance records\n"), history)
        for value in ("codex", "default", "worker", "lead", "fail", "pass", "0.177.4"):
            self.assertIn(value, history)
        for version, state in (("0.177.4", "verified"), ("0.178.0", "stale")):
            with patch.object(harnesses, "probe_version", return_value=version):
                text = " ".join(self.output(*doctor).split())
            self.assertIn(version, text)
            self.assertIn(f"default/worker: {state}, default/lead: fail", text)
        with patch.object(harnesses, "probe_version", side_effect=harnesses.VersionProbeError("probe failed")):
            self.assertIn("default/worker: unverified, default/lead: fail", " ".join(self.output(*doctor).split()))

    def test_config_show_reports_worker_launch_guards(self):
        output = " ".join(self.output("harness", "list", "--home", self.home, "--no-color", "-v").split())
        self.assertIn("claude | route default | capabilities - | lead and worker | "
                      "worker guards: nested delegation launch, hc exec and force-send launch", output)
        self.assertIn("copilot | route default | capabilities - | lead and worker | "
                      "worker guards: nested delegation launch, hc exec and force-send launch", output)
        self.assertIn("kimi | route default | capabilities - | worker only | "
                      "worker guards: nested delegation prompt, hc exec and force-send prompt", output)

    def test_selected_probe_results_and_ledger_health(self):
        self.which.side_effect = lambda name: name if name in ("codex", "claude") else None

        def timeout(name, **kwargs):
            raise harnesses.VersionProbeError("probe timeout on " + name)

        with patch.object(harnesses, "probe_version", side_effect=timeout):
            text = SGR.sub("", self.output("doctor", "--home", self.home, "--harnesses", "codex", "--runtime", "none", "--probe-versions"))
        text = " ".join(text.split())
        self.assertIn("probe timeout on codex", text)
        self.assertNotIn("probe timeout on claude", text)
        self.put(".agents/local/tech-lead.md", OVERLAY)
        self.call("apply", "--harnesses", "codex", "--runtime", "none")
        for task in ("task-1", "task-2"):
            self.call("assign", "--task-id", task, "--role", "code-review", "--harness", "codex", "--model", "example",
                      "--effort", "default", "--trust-level", "trusted")
        expiry = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
        for subargs in (("grant", "add", "--actor", "owner", "--target", "fixture"),
                        ("cooldown", "add", "--actor", "tech-lead", "--role", "code-review", "--harness", "codex", "--model", "example")):
            self.call(*subargs, "--expires-at", expiry, "--reason", "fixture")
        with patch("gongyu.ledger.now", return_value=datetime(1999, 1, 1, tzinfo=timezone.utc)):
            self.call("grant", "add", "--actor", "owner", "--target", "expired fixture",
                      "--expires-at", "2000-01-01T00:00:00+00:00", "--reason", "fixture")
        text = SGR.sub("", self.output("doctor", "--home", self.home))
        self.assertIn("2 unassessed, 2 active grants/cooldowns", text)
        self.assertEqual(self.call("doctor")["ledger"]["active_decisions"], 2)
        self.put(".agents/local/ledger.db", "invalid")
        text = SGR.sub("", self.output("doctor", "--home", self.home, "--strict", code=1))
        self.assertRegex(text, r"Routing history +invalid")
        self.assertIn(self.call("doctor")["ledger"]["error"], text)
        self.assertIn("Warning: Routing history could not be verified.", text)
        self.assertNotIn("Launch:", text)

    @has_rich
    def test_invalid_routing_history_uses_error_style(self):
        self.put(".agents/local/ledger.db", "invalid")
        raw = self.output("doctor", "--home", self.home)
        row = next(line for line in raw.splitlines() if "Routing history" in line and "Warning:" not in line)
        self.assertRegex(row, r"\x1b\[(38;2;248;113;113|38;5;203|91)minvalid")

    @has_rich
    def test_folded_routing_history_keeps_error_style_and_path(self):
        self.home = self.root / ("long home " + "x" * 75)
        self.home.mkdir()
        self.seed_permission_baseline("codex")
        database = self.put(".agents/local/ledger.db", "invalid")
        with patch.dict(os.environ, COLUMNS="80"):
            raw = self.output("doctor", "--home", self.home, "-v")
        lines = raw.splitlines()
        label = next(index for index, line in enumerate(lines) if SGR.sub("", line) == "  Routing history")
        self.assertRegex(lines[label + 1], r"\x1b\[(38;2;248;113;113|38;5;203|91)minvalid")
        self.assertEqual(SGR.sub("", lines[label + 2]), str(database))

    def test_issue_paths_use_custom_home_in_human_output(self):
        role = self.put(".codex/tech-lead.config.toml", "Owner configuration")
        for command, options in (("apply", ("--dry-run",)), ("doctor", ())):
            with self.subTest(command=command):
                argv = (command, "--home", self.home, "--no-color", *options)
                text = self.output(*argv, code=1)
                issue = text.split("[issue]", 1)[1].split("\n\n", 1)[0]
                self.assertEqual(issue.count("<home>/.codex/tech-lead.config.toml"), 2)
                self.assertNotIn(str(role), issue)
                self.assertIn(str(role), self.output(*argv, "-v", code=1))
                self.assertIn(str(role), self.call(command, *options, code=1)["issues"][0])

    def test_custom_paths_and_explicit_home_without_profile(self):
        outside = self.root / "home-other"
        with patch.object(Path, "home", return_value=self.home):
            text = self.output("apply", "--dry-run", "--home", self.home, "--codex-home", outside, stream=io.StringIO())
            self.assertIn(str(outside / "tech-lead.config.toml"), text)
            self.assertIn(str(self.home / ".agents/local/tech-lead.md"), text)
        for context in (patch.object(Path, "home", return_value=self.root),
                        patch.object(Path, "home", side_effect=RuntimeError("no ambient home"))):
            with context:
                text = self.output("doctor", "--home", self.home, stream=io.StringIO())
                self.assertEqual(len(re.findall(rf"^Home +{re.escape(str(self.home))}$", text, re.M)), 1)
                self.assertIn(str(self.home / ".agents/local/tech-lead.md"), text)
                self.assertIn(str(self.home), text.split("Next: ", 1)[1])
                self.assertNotIn("~/.agents", text)
                verbose = self.output("doctor", "--home", self.home, "-v", stream=io.StringIO())
                self.assertEqual(verbose, text)

    def test_log_at_80_columns(self):
        attempt, task, model = "attempt-" + "a" * 80, "task-" + "\u4e2d" * 35, "model-" + "c" * 48
        self.call("assign", "--task-id", task, "--attempt-id", attempt, "--role", "code-review",
                  "--harness", "codex", "--model", model, "--effort", "default", "--trust-level", "untrusted-external")
        self.call("assess", "--attempt-id", attempt, "--outcome", "pass", "--scope-clean", "true",
                  "--reason", "x" * 200 + "end",
                  "--lesson", "check again " + "\u4e2d" * 60)
        reason = ("--reason", "fixture")
        cooldown = ("cooldown", "add", *reason, "--actor", "tech-lead", "--attempt-id", attempt, "--expires-in", "1m")
        now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        with patch.object(ledger, "now", return_value=now):
            original = self.call(*cooldown)["decision_id"]
            revoke = self.call("cooldown", "revoke", *reason, "--actor", "tech-lead", "--decision-id", original)["decision_id"]
            expired = self.call(*cooldown)["decision_id"]
            grant = self.call("grant", "add", *reason, "--actor", "owner", "--target", "exact",
                              "--expires-in", "1h")["decision_id"]
        with patch.dict(os.environ, COLUMNS="80"), patch.object(ledger, "now", return_value=now + timedelta(minutes=1)):
            for stream in (Terminal, io.StringIO):
                for flags in ((), ("-v",)):
                    text = SGR.sub("", self.output("log", "--home", self.home, *flags, stream=stream()))
                    for value in (attempt, task, model, "untrusted-external", "check again", "tech-lead"):
                        self.assertIn(value, text)
                    self.assertLess(text.index("Decision"), text.index("Assessment"))
                    self.assertLess(text.index("Assessment"), text.index("Assignment"))
                    for decision, expected in ((grant, "Status: active"), (expired, "Status: expired"),
                                               (original, f"Status: revoked by decision #{revoke}"),
                                               (revoke, f"Revoked decision #{original}")):
                        entry = text.split(f"Decision #{decision} | ", 1)[1].split("\nDecision #", 1)[0]
                        self.assertIn(expected, entry)
                    if flags:
                        self.assertIn("end", text)
                    if stream is Terminal:
                        for line in text.splitlines():
                            if line not in (attempt, str(self.home)):
                                self.assertLessEqual(len(line) + line.count("\u4e2d"), 80, line)
                    else:
                        self.assertIn("  Reason: " + "x" * 200 + "end", text.splitlines())

    def test_log_preserves_long_target_tokens(self):
        token = "project-" + "t" * 90
        self.call("grant", "add", "--actor", "owner", "--target", "read " + token,
                  "--expires-in", "1h", "--reason", "fixture")
        with patch.dict(os.environ, COLUMNS="80"):
            for stream in (Terminal, io.StringIO):
                self.assertIn(token, self.output("log", "--home", self.home, stream=stream()))

    def test_assign_next_with_leading_dash(self):
        for attempt in ("-retry-1", "-worker's retry", "-$foo"):
            token = "--attempt-id=" + attempt
            for platform in ("nt", "posix"):
                with (self.subTest(platform=platform, attempt=attempt),
                      patch.object(guidance, "os", SimpleNamespace(name=platform))):
                    step = self.call("assign", "--task-id", "work", token, "--role", "code-review",
                                     "--harness", "codex", "--model", "example", "--effort", "default", "--trust-level", "trusted")["next"]
                    expected = shlex.quote(token) if platform == "posix" else "'" + token.replace("'", "''") + "'"
                    self.assertIn(f"assess {expected} --outcome", step)
                    if platform == "posix":
                        command = step.replace("<pass|material_failure|inconclusive>", "pass")
                        command = command.replace("<true|false>", "true")
                        receipt = json.loads(self.output(*shlex.split(command)[1:], "--json"))
                        self.assertEqual(receipt["attempt_id"], attempt)

    def test_assign_next_with_shell_quoting(self):
        attempt = "worker's attempt"
        home = self.root / "owner's home"
        home.mkdir()
        flags = ("assign", "--home", home, "--task-id", "work", "--attempt-id", attempt,
                 "--role", "code-review", "--harness", "codex", "--model", "example", "--effort", "default", "--trust-level", "trusted")
        for platform in ("posix", "nt"):
            with patch.object(guidance, "os", SimpleNamespace(name=platform)):
                report = json.loads(self.output(*flags, "--json"))
                quote = shlex.quote if platform == "posix" else lambda value: "'" + value.replace("'", "''") + "'"
                step = (f"gongyu assess --attempt-id {quote(attempt)} "
                        f"--outcome <pass|material_failure|inconclusive> --scope-clean <true|false> --home {quote(str(home))}")
                self.assertEqual(report["next"], step)
                self.assertIn("Next: " + step, SGR.sub("", self.output(*flags)))

    def test_help_and_release_version(self):
        def help_for(*args):
            out = io.StringIO()
            with redirect_stdout(out), self.assertRaises(SystemExit) as raised:
                main([*args, "--help"])
            self.assertEqual(raised.exception.code, 0)
            return " ".join(out.getvalue().split())

        self.assertIn("claude, agy, codex, copilot, kimi, or all", help_for("apply"))
        assign = help_for("assign")
        self.assertIn("required for new", assign.lower())
        self.assertIn("--refresh", help_for("matrix"))
        opened = help_for("status")
        self.assertIn("more than 7 days remaining fold unless you use -v", opened)
        self.assertIn("-v", opened)
        for command in ("grant", "cooldown"):
            revoke = help_for(command, "revoke")
            self.assertIn("Active ID from the corresponding list command.", revoke)
            self.assertIn("--decision-id", revoke)
            self.assertIn("--expires-in", help_for(command, "add"))
        self.assertIn("--model example --effort default --trust-level trusted", assign)
        with (ROOT / "pyproject.toml").open("rb") as project:
            self.assertEqual(__version__, tomllib.load(project)["project"]["version"])
        self.assertIn("--raw", help_for("show"))
        for spelling in ("material_failure", "material-failure"):
            self.assertIn(spelling, help_for("assess"))
        for flag in ("--limit", "--role", "--attempt-id", "--task-id", "--home", "--no-color", "--json", "-v"):
            self.assertIn(flag, help_for("log"))

    @has_rich
    def test_narrow_catalog_preserves_asset_ids_and_descriptions(self):
        with patch.dict(os.environ, COLUMNS="80"):
            text = SGR.sub("", self.output("show"))
        descriptions = " ".join(text.split())
        for asset, description in assets.CATALOG.items():
            self.assertIn(asset, text)
            self.assertIn(description, descriptions)

    @has_rich
    def test_narrow_matrix_preserves_cells_and_groups_roles(self):
        roles = ("design-consultation", "code-review", "design-consultation", "code-review")
        models = ("vendor/specialized-model-2026-12", "another-model", "vendor/specialized-model-2026-12", "routed-model")
        for i, (role, model) in enumerate(zip(roles, models)):
            if i == 3:
                self.call("harness", "set", "--harness", "codex", "--route", "custom")
            effort = "high" if i == 0 else "default"
            self.call("assign", "--attempt-id", f"attempt-{i}", "--model", model, "--role", role,
                      "--harness", "codex", "--task-id", f"task-{i}", "--effort", effort,
                      "--route", "custom" if i == 3 else "default", "--trust-level", "trusted")
        self.call("binding", "promote", "--actor", "owner",
                  "--attempt-id", "attempt-0", "--reason", "fixture")
        report = self.call("matrix", "--all-routes")
        self.assertEqual(report["rows"][0]["role"], "design-consultation")
        self.assertEqual(len([r for r in report["rows"] if r["model"] == models[0]]), 2)
        flags = ("matrix", "--all-routes", "--home", self.home)
        with patch.dict(os.environ, COLUMNS="80"):
            text = SGR.sub("", self.output(*flags))
            filtered = SGR.sub("", self.output(*flags, "--role", "design-consultation"))
            verbose = SGR.sub("", self.output(*flags, "--role", "design-consultation", "-v"))
        self.assertIn("4 bindings with unassessed attempts", " ".join(text.split()))
        self.assertLess(text.index("code-review"), text.index("design-consultation"))
        self.assertLess(filtered.index("high"), filtered.rindex(models[0]))
        for model in models:
            self.assertIn(model, text)
        self.assertIn("custom", text)
        self.assertIn("Route", filtered)
        self.assertIn("Route", verbose)
        self.assertEqual(filtered.count(models[0]), 2)
        self.assertIn("high", filtered)

    def test_open_expiry_and_wrapped_target(self):
        now = datetime(2026, 12, 12, 5, 8, tzinfo=timezone.utc)
        target = "Review the scratch fixtures and preserve the scope " + "x" * 90 + " to the final clause."
        with patch("gongyu.ledger.now", return_value=now), patch("gongyu.ui.datetime", wraps=datetime) as clock:
            clock.now.return_value = now
            self.call("grant", "add", "--actor", "owner", "--reason", "fixture",
                      "--target", target, "--expires-at", "2026-12-12T05:21:00+00:00")
            with patch("gongyu.ledger.now", return_value=now - timedelta(minutes=2)):
                self.call("grant", "add", "--actor", "owner", "--reason", "fixture",
                          "--target", "expired fixture", "--expires-at", "2026-12-12T05:07:00+00:00")
            flags = ("status", "--home", self.home, "--no-color")
            with patch.dict(os.environ, COLUMNS="80"):
                text = self.output(*flags)
            self.assertIn("expires in 13m (2026-12-12 05:21 UTC)", text)
            self.assertNotIn("expired fixture", text)  # SQL excludes decisions that already expired.
            lines = text.splitlines()
            start = next(i for i, line in enumerate(lines) if line.startswith("    Target:"))
            self.assertEqual(lines[start + 1], target)
            self.assertIn("x" * 90, text)
            self.assertTrue(any(line.rstrip().endswith("final clause.") for line in lines))
            verbose = self.output(*flags, "-v")
            self.assertIn("expires 2026-12-12T05:21:00.000000Z", verbose)
            clock.now.return_value = now + timedelta(minutes=14)
            self.assertIn(" | expired", self.output(*flags))

    def test_open_groups_sorts_and_never_folds_cooldowns(self):
        now = datetime(2026, 12, 12, 5, 8, tzinfo=timezone.utc)
        with patch("gongyu.ledger.now", return_value=now), patch("gongyu.ui.datetime", wraps=datetime) as clock:
            clock.now.return_value = now
            self.call("assign", "--task-id", "task", "--attempt-id", "attempt", "--role", "code-review",
                      "--harness", "codex", "--model", "example", "--effort", "default", "--trust-level", "trusted")

            def grant(target, expiry):
                return self.call("grant", "add", "--actor", "owner", "--reason", "fixture",
                                 "--target", target, "--expires-at", (now + expiry).isoformat())["decision_id"]

            def cooldown(expiry):
                return self.call("cooldown", "add", "--actor", "tech-lead", "--attempt-id", "attempt",
                                 "--reason",
                                 "fixture", "--expires-at", (now + expiry).isoformat())["decision_id"]

            near = grant("near grant", timedelta(hours=2))
            distant_cooldown = cooldown(timedelta(days=30))
            tied_first = grant("tied grant first ID", timedelta(hours=1))
            near_cooldown = cooldown(timedelta(minutes=10))
            tied_second = grant("tied grant second ID", timedelta(hours=1))
            text = self.output("status", "--home", self.home, "--no-color")
            lines = text.splitlines()
            headings = [line for line in lines if line.startswith(("Unassessed", "Active "))]
            self.assertEqual(headings, ["Unassessed Assignments (1)", "Active Cooldowns (2)", "Active Grants (3)"])
            rendered_ids = [int(re.match(r"  #(\d+) ", line)[1]) for line in lines if line.startswith("  #")]
            self.assertEqual(rendered_ids, [near_cooldown, distant_cooldown, tied_first, tied_second, near])
            self.assertNotIn("Standing", text)
            self.assertEqual(text.count(f"  #{distant_cooldown} "), 1)

            report = self.call("status")
            report["decisions"][0]["expires_at"] = "not-a-timestamp"
            report["decisions"][1]["expires_at"] = None
            stream = io.StringIO()
            args = SimpleNamespace(verbose=False, home=None)
            ui.open_work(ui.Display(stream, no_color=True), args,
                         {"assignments": [], "decisions": list(reversed(report["decisions"]))})
            direct_lines = stream.getvalue().splitlines()
            direct_ids = [int(re.match(r"  #(\d+) ", line)[1]) for line in direct_lines if line.startswith("  #")]
            self.assertEqual(direct_ids, [distant_cooldown, near_cooldown, near, tied_first, tied_second])
            self.assertIn("expires not-a-timestamp", stream.getvalue())
            self.assertIn("expires -", stream.getvalue())

    def test_open_fold_boundary_buckets_verbose_and_json(self):
        now = datetime(2026, 12, 12, 5, 8, tzinfo=timezone.utc)
        specs = (
            ("below", timedelta(days=7) - timedelta(microseconds=1), "below boundary"),
            ("exact", timedelta(days=7), "exact boundary"),
            ("above", timedelta(days=7) + timedelta(microseconds=1), "example category: above boundary"),
            ("worker-later", timedelta(days=12), "worker folder trust: agy /work/later"),
            ("url", timedelta(days=8), "git+https://example.com/repo.git"),
            ("windows", timedelta(days=9), r"C:\work\repo"),
            ("worker-earlier", timedelta(days=10), "worker folder trust: agy /work/repo"),
            ("probe", timedelta(days=11), "computer-use probe: example"),
        )
        with patch("gongyu.ledger.now", return_value=now), patch("gongyu.ui.datetime", wraps=datetime) as clock:
            clock.now.return_value = now
            ids = {}
            for name, remaining, target in specs:
                ids[name] = self.call("grant", "add", "--actor", "owner",
                                      "--reason", "fixture", "--target", target,
                                      "--expires-at", (now + remaining).isoformat())["decision_id"]
            flags = ("status", "--home", self.home, "--no-color")
            text = self.output(*flags)
            for name in ("below", "exact"):
                self.assertEqual(text.count(f"  #{ids[name]} "), 1)
            folded = [name for name in ids if name not in ("below", "exact")]
            for name in folded:
                self.assertNotIn(f"  #{ids[name]} ", text)
            self.assertIn("  Standing (>7d, 6 folded; rerun with -v to list):", text)
            bucket_lines = (
                "    example category (1) | expires in 7d",
                "    unprefixed (2) | expires in 8d..9d",
                "    worker folder trust (2) | expires in 10d..12d",
                "    computer-use probe (1) | expires in 11d",
            )
            positions = [text.index(line) for line in bucket_lines]
            self.assertEqual(positions, sorted(positions))
            self.assertNotIn("git+https://example.com/repo.git", text)
            self.assertNotIn(r"C:\work\repo", text)

            verbose = self.output(*flags, "-v")
            self.assertNotIn("Standing", verbose)
            expected_order = [ids[name] for name in ("below", "exact", "above", "url", "windows", "worker-earlier",
                                                     "probe", "worker-later")]
            verbose_lines = verbose.splitlines()
            verbose_ids = [int(re.match(r"  #(\d+) ", line)[1]) for line in verbose_lines if line.startswith("  #")]
            self.assertEqual(verbose_ids, expected_order)
            for decision_id in expected_order:
                self.assertEqual(verbose.count(f"  #{decision_id} "), 1)
            self.assertEqual(verbose.count("Reason: fixture"), len(ids))

            report = self.call("status")
            self.assertEqual([row["decision_id"] for row in report["decisions"]], list(ids.values()))
            decision_fields = {"event_id", "created_at", "attempt_id", "task_id", "harness", "route", "model", "effort",
                               "role", "decision_id", "action", "actor", "reason", "target", "expires_at", "evidence_ids",
                               "status"}
            for row in report["decisions"]:
                self.assertEqual(set(row), decision_fields)

            with patch.dict(sys.modules, {"rich": None}):
                plain = self.output("status", "--home", self.home, stream=AsciiTerminal())
            self.assertNotIn("\x1b", plain)
            self.assertIn("Standing (>7d, 6 folded", plain)
            self.assertIn("unprefixed (2) | expires in 8d..9d", plain)

    def test_open_only_folded_uses_fixed_header_and_preserves_next(self):
        home = self.root / "home with space"
        home.mkdir()
        now = datetime(2026, 12, 12, 5, 8, tzinfo=timezone.utc)
        with patch("gongyu.ledger.now", return_value=now), patch("gongyu.ui.datetime", wraps=datetime) as clock:
            clock.now.return_value = now
            receipt = json.loads(self.output("grant", "add", "--home", home,
                                             "--actor", "owner", "--reason", "fixture", "--target",
                                             "example category: /work/repo", "--expires-at",
                                             (now + timedelta(days=8)).isoformat(), "--json"))
            text = self.output("status", "--home", home, "--no-color")
            headers = [line for line in text.splitlines() if line.startswith("  Standing (")]
            self.assertIn("Active Grants (1)", text)
            self.assertEqual(headers, ["  Standing (>7d, 1 folded; rerun with -v to list):"])
            header = headers[0]
            self.assertNotIn("--home", header)
            self.assertNotIn(str(home), header)
            self.assertIn("    example category (1) | expires in 8d", text)
            self.assertNotIn(f"  #{receipt['decision_id']} ", text)
            self.assertNotIn("Target:", text)
            self.assertNotIn("Next:", text)

    def test_redirected_status_and_log_preserve_long_grants_and_attempts(self):
        attempt = "attempt-" + "a" * 80
        target = "Read: " + "target with spaces " * 8 + "end"
        reason = "Approved for " + "a long reason " * 9 + "end"
        self.call("assign", "--attempt-id", attempt, "--task-id", "work", "--role", "code-review",
                  "--harness", "codex", "--model", "example", "--effort", "default", "--trust-level", "trusted")
        grant = self.call("grant", "add", "--actor", "owner", "--expires-in", "9d", "--target", target,
                          "--reason", reason)
        with patch.dict(os.environ, COLUMNS="40", FORCE_COLOR="1"):
            for command in ("status", "log"):
                argv = (command, "--home", self.home)
                text = self.output(*argv, stream=io.StringIO())
                self.assertEqual(text, self.output(*argv, "-v", stream=io.StringIO()))
                for value in (attempt, target, reason, f"#{grant['decision_id']}"):
                    self.assertIn(value, text)
                for marker in ("\x1b", "folded", "...", "…", "╭", "│"):
                    self.assertNotIn(marker, text)
                if command == "status":
                    self.assertIn("Next: " + self.call("status")["next"], text.splitlines())

    def test_redirected_install_views_include_ok_and_absent_paths(self):
        self.call("apply", "--harnesses", "codex", "--runtime", "none")
        for command, options, status in (("doctor", (), "ok"), ("apply", ("--dry-run",), "ok"),
                                         ("uninstall", ("--dry-run",), "absent")):
            with self.subTest(command=command), patch.dict(os.environ, COLUMNS="40", FORCE_COLOR="1"):
                report = self.call(command, *options)
                paths = [row["path"] for row in report["actions"] if row["status"] == status]
                self.assertTrue(paths)
                flags = (command, "--home", self.home, *options)
                text = self.output(*flags, stream=io.StringIO())
                self.assertEqual(text, self.output(*flags, "-v", stream=io.StringIO()))
                self.assertIn(f"[{status}]", text)
                for path in paths:
                    self.assertTrue(any(path in line for line in text.splitlines()), path)
                for marker in ("\x1b", "pass -v to list", "╭", "│"):
                    self.assertNotIn(marker, text)

    def test_open_uses_one_clock_and_unfolds_at_seven_days(self):
        now = datetime(2026, 12, 12, 5, 8, tzinfo=timezone.utc)
        with patch("gongyu.ledger.now", return_value=now) as ledger_clock, patch("gongyu.ui.datetime", wraps=datetime) as clock:
            clock.now.return_value = now
            self.call("assign", "--task-id", "task", "--attempt-id", "attempt", "--role", "code-review",
                      "--harness", "codex", "--model", "example", "--effort", "default", "--trust-level", "trusted")
            decision_id = self.call("grant", "add", "--actor", "owner", "--reason",
                                    "fixture", "--target", "example category: /work/repo", "--expires-at",
                                    (now + timedelta(days=8)).isoformat())["decision_id"]
            flags = ("status", "--home", self.home, "--no-color")
            clock.now.reset_mock()
            folded = self.output(*flags)
            self.assertEqual(clock.now.call_count, 1)
            self.assertIn("Standing (>7d, 1 folded", folded)
            self.assertNotIn(f"  #{decision_id} ", folded)

            later = now + timedelta(days=1)
            clock.now.return_value = later
            ledger_clock.return_value = later
            clock.now.reset_mock()
            expanded = self.output(*flags)
            self.assertEqual(clock.now.call_count, 1)
            self.assertIn(f"  #{decision_id} ", expanded)
            self.assertIn("Target: example category: /work/repo", expanded)
            self.assertNotIn("Standing", expanded)

    def test_open_sorts_same_minute_expiries_and_numeric_ids(self):
        now = datetime(2026, 12, 12, 5, 8, tzinfo=timezone.utc)

        def row(decision_id, expiry, target):
            return {"decision_id": decision_id, "action": "approve-grant", "actor": "owner",
                    "expires_at": expiry.isoformat(), "target": target, "role": None, "attempt_id": None}

        tied = now + timedelta(minutes=30)
        rows = [
            row(20, now + timedelta(hours=1, seconds=50), "later seconds"),
            row(21, now + timedelta(hours=1, seconds=40), "earlier seconds"),
            row(10, tied, "ID ten"),
            row(9, tied, "ID nine"),
        ]
        stream = io.StringIO()
        with patch("gongyu.ui.datetime", wraps=datetime) as clock:
            clock.now.return_value = now
            ui.open_work(ui.Display(stream, no_color=True), SimpleNamespace(verbose=False, home=None),
                         {"assignments": [], "decisions": rows})
        lines = stream.getvalue().splitlines()
        rendered_ids = [int(re.match(r"  #(\d+) ", line)[1]) for line in lines if line.startswith("  #")]
        self.assertEqual(rendered_ids, [9, 10, 21, 20])

    def test_open_folded_bucket_label_edges(self):
        now = datetime(2026, 12, 12, 5, 8, tzinfo=timezone.utc)

        def row(decision_id, target):
            return {"decision_id": decision_id, "action": "approve-grant", "actor": "owner",
                    "expires_at": (now + timedelta(days=8)).isoformat(), "target": target,
                    "role": None, "attempt_id": None}

        prefix_48 = "a" * 48
        prefix_49 = "b" * 49
        rows = [
            row(1, prefix_48 + ": target"),
            row(2, prefix_49 + ": target"),
            row(3, "   : target"),
            row(4, "alpha: beta: gamma"),
            row(5, "bad\x1b[31m\n\t: target"),
        ]
        stream = io.StringIO()
        with patch("gongyu.ui.datetime", wraps=datetime) as clock:
            clock.now.return_value = now
            ui.open_work(ui.Display(stream, no_color=True), SimpleNamespace(verbose=False, home=None),
                         {"assignments": [], "decisions": rows})
        text = stream.getvalue()
        self.assertIn("Standing (>7d, 5 folded", text)
        self.assertIn(f"    {prefix_48} (1) | expires in 8d", text)
        self.assertNotIn(prefix_49, text)
        self.assertIn("    unprefixed (2) | expires in 8d", text)
        self.assertIn("    alpha (1) | expires in 8d", text)
        self.assertIn(r"    bad\x1b[31m\n\t (1) | expires in 8d", text)
        self.assertNotIn("\x1b", text)
        self.assertNotIn("beta: gamma", text)

    @has_rich
    def test_open_folded_label_is_literal_and_header_is_dim(self):
        now = datetime(2026, 12, 12, 5, 8, tzinfo=timezone.utc)
        row = {"decision_id": 1, "action": "approve-grant", "actor": "owner",
               "expires_at": (now + timedelta(days=8)).isoformat(),
               "target": "[bold red]markup[/bold red]: exact", "role": None, "attempt_id": None}
        stream = Terminal()
        with patch.dict(os.environ, COLUMNS="40"), patch("gongyu.ui.datetime", wraps=datetime) as clock:
            clock.now.return_value = now
            ui.open_work(ui.Display(stream), SimpleNamespace(verbose=False, home=None),
                         {"assignments": [], "decisions": [row]})
        raw = stream.getvalue()
        text = SGR.sub("", raw)
        self.assertIn("[bold red]markup[/bold red] (1) | expires in 8d", " ".join(text.split()))
        header = next(line for line in raw.splitlines() if "Standing" in line)
        self.assertIn("\x1b[2m", header)
        self.assertNotIn("\x1b[31m", raw)

    def test_open_distant_agent_and_pool_cooldowns_stay_visible(self):
        now = datetime(2026, 12, 12, 5, 8, tzinfo=timezone.utc)
        with patch("gongyu.ledger.now", return_value=now), patch("gongyu.ui.datetime", wraps=datetime) as clock:
            clock.now.return_value = now
            self.call("assign", "--task-id", "task", "--attempt-id", "attempt", "--role", "code-review",
                      "--harness", "codex", "--model", "example", "--effort", "default", "--trust-level", "trusted")
            self.call("assess", "--attempt-id", "attempt", "--outcome", "pass", "--scope-clean", "true")
            agent = self.call("cooldown", "add", "--actor", "tech-lead", "--scope", "agent",
                              "--harness", "codex",
                              "--model", "example", "--route", "default", "--effort", "default", "--reason", "fixture",
                              "--expires-at", (now + timedelta(days=20)).isoformat())["decision_id"]
            pool = self.call("cooldown", "add", "--actor", "tech-lead", "--scope", "pool",
                             "--harness", "codex",
                             "--route", "default", "--reason", "fixture",
                             "--expires-at", (now + timedelta(days=40)).isoformat())["decision_id"]
            text = self.output("status", "--home", self.home, "--no-color")
            self.assertIn("Active Cooldowns (2)", text)
            self.assertNotIn("Active Grants", text)
            self.assertNotIn("Unassessed Assignments", text)
            self.assertNotIn("Standing", text)
            self.assertEqual(text.count(f"  #{agent} "), 1)
            self.assertEqual(text.count(f"  #{pool} "), 1)
            self.assertIn("    Agent: codex / default / example / default", text)
            self.assertIn("    Pool: codex / default", text)
            self.assertLess(text.index(f"  #{agent} "), text.index(f"  #{pool} "))

    def test_open_revoke_one_of_two_folded_grants(self):
        now = datetime(2026, 12, 12, 5, 8, tzinfo=timezone.utc)
        with patch("gongyu.ledger.now", return_value=now), patch("gongyu.ui.datetime", wraps=datetime) as clock:
            clock.now.return_value = now
            ids = []
            for name, days in (("first", 8), ("second", 9)):
                ids.append(self.call("grant", "add", "--actor", "owner", "--reason",
                                     "fixture", "--target", f"example category: /work/{name}", "--expires-at",
                                     (now + timedelta(days=days)).isoformat())["decision_id"])
            flags = ("status", "--home", self.home, "--no-color")
            self.assertIn("Standing (>7d, 2 folded", self.output(*flags))
            self.call("grant", "revoke", "--actor", "tech-lead", "--decision-id", ids[0], "--reason", "done")
            inactive = self.call("grant", "revoke", "--actor", "tech-lead", "--decision-id", ids[0], "--reason",
                                 "done", code=1)
            self.assertIn("gongyu grant list", inactive["error"]["hint"])

            default = self.output(*flags)
            self.assertIn("Standing (>7d, 1 folded", default)
            self.assertNotIn("  #", default)
            verbose = self.output(*flags, "-v")
            self.assertNotIn(f"  #{ids[0]} ", verbose)
            self.assertEqual(verbose.count(f"  #{ids[1]} "), 1)
            self.assertIn("    Target: example category: /work/second", verbose.splitlines())
            self.assertNotIn("/work/first", verbose)
            report = self.call("status")
            self.assertEqual([row["decision_id"] for row in report["decisions"]], [ids[1]])
            self.assertEqual([row["target"] for row in report["decisions"]], ["example category: /work/second"])

    def test_json_next_and_hint_match_human_guidance(self):
        def compare(command, *options, expected=None, code=0):
            argv = [*command.split(), *map(str, options)]
            report = json.loads(self.output(*argv, "--json", stream=io.StringIO(), code=code))
            if expected:
                self.assertTrue(report["next"].startswith(expected), report)
            else:
                self.assertNotIn("next", report)
            for stream in (Terminal(), io.StringIO()):
                human = SGR.sub("", self.output(*argv, stream=stream, code=code))
                self.assertEqual([line for line in human.splitlines() if line.startswith("Next: ")],
                                 ["Next: " + report["next"]] if expected else [])
            return report

        flags = ("--home", self.home, "--codex-home", self.root / "codex config",
                 "--copilot-home", self.root / "copilot owner's config", "--harnesses", "codex", "--runtime", "none")
        seed_permissions(self.root / "codex config", "codex")
        fresh = compare("doctor", *flags, expected="gongyu apply --dry-run")
        for flag in flags[::2]:
            self.assertIn(flag, fresh["next"])
        if os.name != "nt":
            self.assertEqual(shlex.split(fresh["next"]), ["gongyu", "apply", "--dry-run", *map(str, flags)])
        for mode, code in (("--dry-run", 0), ("--check", 1)):
            plan = compare("apply", mode, *flags, expected="gongyu apply --home", code=code)
            if code:
                self.assertEqual(plan["error"]["code"], "pending_changes")
        applied = compare("apply", *flags, expected="Replace the remaining")
        self.assertIn("then run gongyu apply --dry-run", applied["next"])
        compare("doctor", *flags, expected="Replace the remaining")
        self.put(".agents/local/tech-lead.md", OVERLAY)
        compare("doctor", *flags, expected="gongyu apply --dry-run")
        compare("apply", *flags, expected="gongyu doctor --strict")
        compare("doctor", *flags, expected="To set a lead")
        self.set_lead()
        compare("doctor", "--strict", *flags)
        for mode in ("--dry-run", "--check"):
            compare("apply", mode, *flags)
        compare("apply", *flags, expected="gongyu doctor --strict")
        compare("uninstall", "--dry-run", *flags[:6], expected="gongyu uninstall --home")

        home = ("--home", self.home)
        compare("status", *home)
        oldest = "z-oldest-attempt-with-full-id"
        assign = ("--attempt-id", oldest, "--task-id", "work", "--role", "code-review", "--harness", "codex",
                  "--model", "example", "--effort", "default", "--trust-level", "trusted")
        step = "gongyu assess --attempt-id " + oldest + " --outcome <pass|material_failure|inconclusive> --scope-clean <true|false>"
        original = compare("assign", *home, *assign, expected=step)
        self.assertEqual(self.call("assign", *assign), original)
        self.call("assign", *assign[:1], "a-newer-attempt", *assign[2:])
        compare("status", *home, expected=step)
        for attempt in (oldest, "a-newer-attempt"):
            compare("assess", *home, "--attempt-id", attempt, "--outcome", "pass", "--scope-clean", "true")
        compare("assign", *home, *assign)
        compare("status", *home)
        for command in ("matrix", "log", "grant list", "cooldown list", "acceptance list", "harness list", "lead list",
                        "worker list", "note list", "role list", "capability list"):
            compare(command, *home)
        compare("agent show", *home, "--harness", "codex", "--model", "example")
        compare("show")
        compare("uninstall", *flags[:6])
        compare("uninstall", "--dry-run", *flags[:6])

        for cmd in (("show", "unknown"), ("assess", "--home", str(self.home)), ("uninstall", "--home", "")):
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                self.assertEqual(main(list(cmd)), 2)
            report = json.loads(self.output(*cmd, "--json", stream=io.StringIO(), code=2))
            self.assertIn("hint: " + report["error"]["hint"] + "\n", err.getvalue())
        content = json.loads(self.output("show", "docs/setup.md", "--json", stream=io.StringIO()))
        self.assertNotIn("next", content)

    def test_windows_follow_quotes_commas_and_apostrophes(self):
        args = SimpleNamespace(home=r"C:\Home", codex_home=r"C:\Config\codex,1",
                               copilot_home="C:\\Config\\Owner's \u6d4b\u8bd5 100% %TEMP%",
                               harnesses=["claude", "codex"], runtime="none")
        with patch.object(guidance, "os", SimpleNamespace(name="nt")):
            command = guidance.follow(args, "apply --dry-run")
        self.assertEqual(command, "gongyu apply --dry-run --home C:\\Home --codex-home 'C:\\Config\\codex,1'"
                         " --copilot-home 'C:\\Config\\Owner''s \u6d4b\u8bd5 100% %TEMP%'"
                         " --harnesses 'claude,codex' --runtime none")

    @has_rich
    def test_catalog_and_markdown_only_on_tty(self):
        for group in ("Docs", "Roles", "Skills", "Herdr Templates"):
            self.assertIn(group, self.output("show"))
        self.assertNotIn("Next:", self.output("show"))
        raw = assets.read("docs/setup.md").decode()
        rich = self.output("show", "docs/setup.md")
        self.assertIn("\x1b[", rich)
        styled = SGR.sub("", rich)
        self.assertFalse(styled.startswith("# Setup"))
        self.assertNotRegex(styled, r"[\u2500-\u257f]")
        self.assertIn("Setup", rich)
        self.assertEqual(self.output("show", "docs/setup.md", "--no-color"), raw)
        self.assertEqual(self.output("show", "herdr/config.toml"), assets.read("herdr/config.toml").decode())

    def test_no_rich_and_ascii_streams(self):
        with patch.dict(sys.modules, {"rich": None}):
            out = self.output("doctor", "--home", self.home)
            self.assertNotIn("\x1b", out)
            self.assertIn("Not installed (fresh)", out.splitlines()[0])
            self.assertEqual(self.output("show", "docs/setup.md"), assets.read("docs/setup.md").decode())
        model = "[/][bold]example-\u03a9\u4e2d\x1b[2J\nrow"
        args = ["--role", "code-review", "--harness", "codex", "--model", model, "--task-id", "t",
                "--attempt-id", "legacy", "--effort", "default", "--trust-level", "trusted"]
        with patch.object(ledger, "validate_identity"):
            self.call("assign", *args)
        for stream in (Terminal, AsciiTerminal):
            receipt = self.output("assign", "--home", self.home, *args, stream=stream())
            self.assertIn("[/][bold]example-", receipt)
            self.assertIn("\\x1b[2J\\nrow", receipt)
            self.assertNotIn("\x1b[2J", receipt)
            self.assertIn("\u03a9\u4e2d" if stream is Terminal else "\\u03a9\\u4e2d", receipt)
            table = SGR.sub("", self.output("matrix", "--home", self.home, stream=stream()))
            self.assertIn("[/][bold]example-", table)
        data = self.output("status", "--home", self.home, "--json", stream=AsciiTerminal())
        self.assertEqual(json.loads(data)["assignments"][0]["agent"]["model"], model)
        raw = self.output("matrix", "--refresh", "--home", self.home, stream=io.StringIO())
        self.assertNotIn("\x1b", raw)
        self.assertIn("[/][bold]example-\u03a9\u4e2d\\x1b[2J\\nrow", raw)
        self.assertTrue((self.home / ".agents/local/matrix.md").is_file())

    def test_unstyled_report_cells_escape_control_characters(self):
        value = "fixture-\x1b[2J\nrow"
        escaped = r"fixture-\x1b[2J\nrow"
        with patch.object(ledger, "validate_identity"):
            self.call("assign", "--role", "code-review", "--harness", "codex", "--model", value,
                      "--task-id", "fixture", "--attempt-id", "legacy", "--effort", "default",
                      "--trust-level", "trusted")
        options = ("--home", self.home)
        with patch.dict(os.environ, COLUMNS="100"):
            no_color = self.output("matrix", *options, "--no-color")
            with patch.dict(sys.modules, {"rich": None}):
                no_rich = self.output("matrix", *options)
        for rendered in (no_color, no_rich):
            self.assertNotIn("\x1b", rendered)
            self.assertNotIn("\nrow", rendered)
            self.assertIn(escaped, rendered)
        self.assertEqual(no_color, no_rich)

    def test_redirected_install_notes_and_legacy_paths_escape_control_characters(self):
        value = "fixture-\x1b[2J\nrow"
        escaped = r"fixture-\x1b[2J\nrow"
        for command in ("apply", "uninstall"):
            with self.subTest(command=command):
                report = self.call(command, "--dry-run")
                report["notes"] = [value]
                report["legacy_manuals"] = [str(self.home / value)]
                args = make_parser().parse_args([command, "--home", str(self.home), "--dry-run", "-v"])
                out = io.StringIO()
                ui.render(args, report, out)
                rendered = out.getvalue()
                self.assertNotIn("\x1b", rendered)
                self.assertNotIn("\nrow", rendered)
                self.assertEqual(rendered.count(escaped), 2)

    def test_json_output_is_ascii_escaped_for_non_ascii_paths_and_errors(self):
        special_home = self.root / "o'brien \u6d4b\u8bd5 100% %TESTVAR%"
        special_home.mkdir()
        seed_permissions(special_home / ".codex", "codex")
        overlay_path = str(special_home / ".agents" / "local" / "tech-lead.md")
        doctor_argv = ["doctor", "--home", str(special_home), "--runtime", "none", "--harnesses", "codex", "--json"]

        # Buffered stdout path (as used by real CLI pipes).
        buf = io.BytesIO()
        wrapper = io.TextIOWrapper(buf, encoding="utf-8", newline="")
        with redirect_stdout(wrapper), redirect_stderr(io.StringIO()):
            self.assertEqual(main(doctor_argv), 0)
        wrapper.flush()
        raw = buf.getvalue()
        self.assertTrue(raw.isascii(), raw)
        for enc in ("ascii", "utf-8", "cp936", "cp1252"):
            parsed = json.loads(raw.decode(enc))
            self.assertEqual(parsed["overlay"]["path"], overlay_path)

        # Text-only stdout path (no .buffer attribute).
        text_out = self.output(*doctor_argv, stream=AsciiTerminal())
        self.assertTrue(text_out.isascii())
        self.assertEqual(json.loads(text_out)["overlay"]["path"], overlay_path)

        # Non-ASCII assignment receipts and errors also emit pure ASCII.
        assign_argv = ["assign", "--home", str(special_home), "--task-id", "\u4efb\u52a1-1",
                       "--attempt-id", "att'\u6d4b\u8bd5 50%", "--role", "code-review", "--harness", "codex",
                       "--model", "example-\u03a9", "--effort", "default", "--trust-level", "trusted",
                       "--harness-version", "0.177.4", "--json"]
        assigned = self.output(*assign_argv, stream=io.StringIO())
        self.assertTrue(assigned.isascii())
        self.assertEqual(json.loads(assigned)["assignment"]["attempt_id"], "att'\u6d4b\u8bd5 50%")

        err_json = self.output("show", "\u672a\u77e5-\u4e2d", "--json", stream=io.StringIO(), code=2)
        self.assertTrue(err_json.isascii())
        self.assertIn("\u672a\u77e5-\u4e2d", json.loads(err_json)["error"]["message"])

        # Subprocess check verifies real piped stdout bytes are strictly ASCII.
        env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
        proc = subprocess.run([sys.executable, "-B", "-m", "gongyu", *assign_argv], env=env, capture_output=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(proc.stdout.isascii())
        self.assertEqual(json.loads(proc.stdout.decode("cp1252"))["assignment"]["model"], "example-\u03a9")

    def test_legacy_codepage_tty_streams_render_without_crashing(self):
        special_home = self.root / "o'brien \u6d4b\u8bd5 100% %TESTVAR%"
        special_home.mkdir()
        seed_permissions(special_home / ".codex", "codex")
        self.call("apply", "--home", special_home, "--runtime", "none", "--harnesses", "codex")
        (special_home / ".agents/local/tech-lead.md").write_text(OVERLAY, encoding="utf-8")
        self.call("lead", "set", "--home", special_home, "--actor", "owner", "--harness", "codex",
                  "--model", "example", "--effort", "default")
        self.call("apply", "--home", special_home, "--runtime", "none", "--harnesses", "codex")
        self.call("assign", "--home", special_home, "--task-id", "\u4efb\u52a1-1",
                  "--attempt-id", "att-1", "--role", "code-review", "--harness", "codex",
                  "--model", "example-\u03a9", "--effort", "default", "--trust-level", "trusted")
        self.call("binding", "promote", "--home", special_home,
                  "--actor", "owner", "--attempt-id", "att-1", "--reason", "\u6d4b\u8bd5\u539f\u56e0 \u03a9")

        options = ["--home", str(special_home)]
        cases = (
            (["doctor", "--strict", *options], 0, "  * Ready"),
            (["apply", "--dry-run", *options], 0, "  ! preview"),
            (["show", "unknown"], 2, "  x error"),
            (["matrix", *options], 0, None),
            (["status", *options], 0, None),
            (["log", *options], 0, None),
            (["show", "docs/setup.md"], 0, None),
        )
        for enc in ("cp936", "cp1252"):
            for argv, code, badge in cases:
                with self.subTest(encoding=enc, argv=argv[0]):
                    buf = io.BytesIO()
                    stream = io.TextIOWrapper(buf, encoding=enc, errors="strict", newline="\r\n")
                    stream.isatty = lambda: True
                    with redirect_stdout(stream), redirect_stderr(stream):
                        rc = main(argv)
                    stream.flush()
                    self.assertEqual(rc, code)
                    text = buf.getvalue().decode(enc, errors="strict")
                    self.assertTrue(text)
                    if badge:
                        self.assertIn(badge, SGR.sub("", text).splitlines()[0])
                    if argv[0] == "matrix":
                        self.assertIn("primary", text)
                        self.assertNotIn("\u2605", text)
                    if argv[0] == "doctor":
                        self.assertIn("\u6d4b\u8bd5" if enc == "cp936" else "\\u6d4b\\u8bd5", text)

    def test_elapsed_formatting(self):
        now = datetime(2026, 12, 10, 12, 0, 0, tzinfo=timezone.utc)
        cases = [
            ("2026-12-10T12:00:00Z", "0s"),
            ("2026-12-10T11:59:15+00:00", "45s"),
            ("2026-12-10T11:59:01Z", "59s"),
            ("2026-12-10T11:59:00Z", "1m 00s"),
            ("2026-12-10T11:55:48Z", "4m 12s"),
            ("2026-12-10T11:00:01Z", "59m 59s"),
            ("2026-12-10T11:00:00Z", "1h 00m"),
            ("2026-12-10T10:55:00", "1h 05m"),
            ("2026-12-09T12:00:01Z", "23h 59m"),
            ("2026-12-09T12:00:00Z", "1d 0h"),
            ("2026-12-08T09:00:00Z", "2d 3h"),
            ("2026-12-10T12:05:00Z", "0s"),
            ("2026-12-10Z", None),
            ("20261210", None),
            (20261210, None),
            ("not-a-timestamp", None),
            ("", None),
            (None, None),
        ]
        for value, expected in cases:
            with self.subTest(value=value):
                self.assertEqual(ui.elapsed(value, now=now), expected)

    def test_decision_lists_are_unfolded_in_text_and_json(self):
        now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        with patch.object(ledger, "now", return_value=now), patch.object(ui, "datetime", wraps=datetime) as clock:
            clock.now.return_value = now
            active = {"grant": [], "cooldown": []}
            for kind, selectors in (("grant", ("--target", "exact")),
                                    ("cooldown", ("--scope", "pool", "--route", "shared"))):
                for expiry in ("1d", "30d"):
                    report = self.call(kind, "add", *selectors, "--actor", "owner", "--expires-in", expiry,
                                       "--reason", "Fixture")
                    active[kind].append(report["decision_id"])
                expired = self.call(kind, "add", *selectors, "--actor", "owner", "--expires-in", "1m", "--reason", "Fixture")
                revoked = self.call(kind, "add", *selectors, "--actor", "owner", "--expires-in", "30d", "--reason", "Fixture")
                self.call(kind, "revoke", "--decision-id", revoked["decision_id"], "--actor", "owner", "--reason", "Done")
                later = now + timedelta(minutes=2)
                clock.now.return_value = later
                with patch.object(ledger, "now", return_value=later):
                    report = self.call(kind, "list")
                    self.assertEqual([row["decision_id"] for row in report["decisions"]], active[kind])
                    for stream in (Terminal(), io.StringIO()):
                        output = SGR.sub("", self.output(kind, "list", "--home", self.home, stream=stream))
                        for decision_id in active[kind]:
                            self.assertIn(f"#{decision_id} ", output)
                        for decision_id in (expired["decision_id"], revoked["decision_id"]):
                            self.assertNotIn(f"#{decision_id} ", output)
                        self.assertNotIn("folded", output)
