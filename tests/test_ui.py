"""Exercise human output through the same parser and reports as the console script."""

import importlib.util
import io
import json
import os
import re
import shlex
import subprocess
import sys
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import skipUnless
from unittest.mock import patch

from tests import HostCase, OVERLAY, ROOT
from gongyu import __version__, assets, guidance, ui
from gongyu.cli import main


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

    def test_usage_and_overview(self):
        overview = SGR.sub("", self.output())
        self.assertIn(__version__, overview)
        self.assertIn("Quick Start", overview)
        for argv, hint, detail in [(["ledger"], "gongyu ledger --help", "matrix"),
                                   (["apply", "--color", "--json"], "gongyu apply --help", "--color"),
                                   (["doctor", "--copilot-home", "relative"], "gongyu doctor --help", "--copilot-home"),
                                   (["show", "example-\u03a9"], "gongyu show", "example-\u03a9")]:
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                self.assertEqual(main(argv), 2)
            self.assertEqual(out.getvalue(), "")
            self.assertTrue(err.getvalue().startswith("error:"))
            self.assertIn(detail, err.getvalue())
            self.assertIn("hint: Run '" + hint + "'", err.getvalue())

    @has_rich
    def test_all_doctor_states_and_folding(self):
        def doctor(state, *options):
            raw = self.output("doctor", "--home", self.home, *options, code=int(state == "needs-attention"))
            self.assertIn("\x1b[", raw)
            text = SGR.sub("", raw)
            self.assertIn("╭", text)
            self.assertIn("State: " + state, text)
            self.assertEqual(text.count("Next:"), 1)
            self.assertEqual("Launch:" in text, state == "converged")
            self.assertIn("HC_TERMINAL_ID", text)
            return text

        fresh = doctor("fresh")
        self.assertIn("missing", fresh)
        self.assertIn("Static checks", fresh)
        self.call("apply")
        onboarding = doctor("needs-onboarding")
        self.assertIn("Overlay problems", onboarding)
        self.assertIn("Unresolved starter placeholder", onboarding)
        self.put(".agents/local/tech-lead.md", OVERLAY)
        self.assertIn("[update]", doctor("needs-apply"))
        self.call("apply")
        ready = doctor("converged")
        self.assertIn('Launch: codex --no-daemon -p tech-lead -m "example"\n', ready)
        self.assertIn("matrix.md", ready)
        self.assertNotIn(".config.toml", ready)
        self.assertNotIn("copilot", ready)
        verbose = doctor("converged", "-v")
        self.assertIn(".config.toml", verbose)
        self.assertIn("copilot", verbose)
        self.put(".agents/gongyu.json", "[]")
        blocked = doctor("needs-attention")
        self.assertLess(blocked.index("[issue]"), blocked.index("Scope"))

    @has_rich
    def test_color_precedence(self):
        for stream, mode, no, force, term, styled in [
            (Terminal, "auto", "", "", "xterm", True), (io.StringIO, "auto", "", "", "xterm", False),
            (Terminal, "auto", "", "", "dumb", False), (io.StringIO, "auto", "", "1", "dumb", True),
            (io.StringIO, "auto", "", "0", "xterm", False), (io.StringIO, "always", "", "", "dumb", True),
            (Terminal, "always", "1", "1", "xterm", False), (Terminal, "never", "", "1", "xterm", False),
        ]:
            with self.subTest(mode=mode, no=no, force=force, term=term, stream=stream):
                with patch.dict(os.environ, NO_COLOR=no, FORCE_COLOR=force, TERM=term):
                    result = self.output("show", "--color", mode, stream=stream())
                    self.assertEqual("\x1b[" in result, styled)

    def test_payloads_help_and_version_never_load_rich(self):
        script = """
import sys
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
        for argv in (["--help"], ["--version"], ["ledger", "assess", "--help"],
                     ["show", "--json", "--color=always"], ["show", "docs/setup.md", "--color=always"],
                     ["ledger", "matrix", "--home", str(self.home)],
                     ["ledger", "matrix", "--home", str(self.home), "--color=always"]):
            with self.subTest(argv=argv):
                p = subprocess.run([sys.executable, "-B", "-c", script, *argv], env=env, capture_output=True)
                self.assertEqual(p.returncode, 0, p.stderr)
                self.assertNotIn(b"\x1b", p.stdout + p.stderr)
                if "docs/setup.md" in argv:
                    self.assertEqual(p.stdout, assets.read("docs/setup.md"))
                if "matrix" in argv and "--color=always" not in argv:
                    self.assertEqual(p.stdout, (self.home / ".agents/local/matrix.md").read_bytes())

    def test_apply_and_uninstall_modes(self):
        def run(command, *args, code=0):
            return SGR.sub("", self.output(command, "--home", self.home, *args, code=code))

        with patch.object(Path, "home", return_value=self.home):
            dry = run("apply", "--dry-run")
            self.assertIn("gongyu apply --dry-run (no files written)", dry)
            self.assertIn("[create]", dry)
            self.assertIn("~/.agents/local/ledger.db", dry)
            self.assertIn("Plan:", dry)
            self.assertIn("gongyu apply --check", run("apply", "--check", code=1))
            self.assertFalse(any(self.home.iterdir()))
            count = self.call("apply", "--dry-run")["summary"]["planned_writes"]
            self.assertIn(f"Applied {count} changes", run("apply"))
            self.assertIn("No changes needed", run("apply"))
            self.assertNotIn("~/.agents/local/ledger.db", run("apply", "--check"))
            self.assertIn(str(self.home / ".agents/gongyu.json"), run("apply", "--check", "-v"))
            self.put(".claude/agents/tech-lead.md", "owner file")
            count = self.call("uninstall", "--dry-run")["summary"]["planned_removals"]
            dry = run("uninstall", "--dry-run")
            for value in ("Uninstall preview", "[remove]", "[skip]", "Preserved: ~/.agents/local/", "Next:"):
                self.assertIn(value, dry)
            self.assertIn(f"Removed {count} entries", run("uninstall"))
            self.assertTrue((self.home / ".agents/local/ledger.db").is_file())
            self.assertIn("[absent]", run("uninstall", "--dry-run", "--verbose"))

    def test_blockers_precede_actions_and_no_false_success_receipt(self):
        self.put(".codex/tech-lead.config.toml", "owner data")
        for mode in ([], ["--dry-run"], ["--check"]):
            blocked = SGR.sub("", self.output("apply", "--home", self.home, *mode, code=1))
            self.assertLess(blocked.index("[issue]"), blocked.index("[conflict]"))
            self.assertLess(blocked.index("[conflict]"), blocked.index("[create]"))
            self.assertIn("Apply failed", blocked)
            self.assertNotIn("Applied", blocked)
            self.assertNotIn("planned writes", blocked)
        self.put(".agents/gongyu.json", "[]")
        blocked = SGR.sub("", self.output("uninstall", "--home", self.home, code=1))
        self.assertIn("Uninstall failed", blocked)
        self.assertIn("[issue]", blocked)
        self.assertNotIn("Removed", blocked)

    def test_ledger_receipts_matrix_and_open_work(self):
        def ledger(command, *args, **kwargs):
            return SGR.sub("", self.output("ledger", command, "--home", self.home, *args, **kwargs))

        empty = ledger("matrix")
        self.assertIn("0 bindings across 0 roles", empty)
        self.assertIn("Next: gongyu ledger assign --help", empty)
        self.assertNotIn("Harness", empty)
        self.assertIn("0 unassessed assignments, 0 active grants or cooldowns", ledger("open"))
        attempt = "attempt-" + "xyz" * 50
        target = "read:" + "long target " * 20 + "end"
        assigned = ledger("assign", "--task-id", "t1", "--attempt-id", attempt, "--role", "review",
                          "--harness", "codex", "--model", "example", "--worktree", "fixture-tree", "--terminal-id", "t1")
        self.assertIn(attempt, assigned)
        self.assertLessEqual(len(assigned.splitlines()), 3)
        expires = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
        receipt = ledger("decide", "--action", "approve-grant", "--actor", "owner", "--reason", "fixture",
                         "--target", target, "--expires-at", expires)
        self.assertIn("action: approve-grant (matrix.md updated)", receipt)
        for stream in (Terminal, io.StringIO):
            work = ledger("open", stream=stream())
            for value in ("Unassessed Assignments", "Active Grants & Cooldowns", attempt, target, "| elapsed ", "Next:"):
                self.assertIn(value, work)
            self.assertNotIn("fixture-tree", work)
            for value in ("fixture-tree", "Terminal: t1", "Created:"):
                self.assertIn(value, ledger("open", "-v", stream=stream()))
        self.assertIn("state: trial (matrix.md updated)", ledger("assess", "--attempt-id", attempt, "--outcome", "pass"))
        ledger("decide", "--action", "promote-primary", "--actor", "owner", "--attempt-id", attempt, "--reason", "fixture")
        scoreboard = ledger("matrix")
        for value in ("1 binding across 1 role", "qualified", "★ primary", "Next:"):
            self.assertIn(value, scoreboard)
        ascii_matrix = ledger("matrix", stream=AsciiTerminal())
        self.assertIn("primary", ascii_matrix)
        self.assertNotIn("★", ascii_matrix)
        with patch.dict(os.environ, FORCE_COLOR="1"):
            raw = self.output("ledger", "matrix", "--home", self.home, stream=io.StringIO())
            self.assertEqual(raw.encode(), (self.home / ".agents/local/matrix.md").read_bytes())

    def test_selected_probe_results_and_ledger_health(self):
        self.which.side_effect = lambda name: name
        with patch("gongyu.doctor.cli_details", side_effect=lambda path, probe: {
            "installed": True, "path": path, "version_error": "probe timeout on " + path}):
            text = SGR.sub("", self.output("doctor", "--home", self.home, "--harnesses", "codex", "--runtime", "none", "--probe-versions"))
        self.assertIn("probe timeout on codex", text)
        self.assertNotIn("probe timeout on claude", text)
        self.put(".agents/local/ledger.db", "invalid")
        text = SGR.sub("", self.output("doctor", "--home", self.home))
        self.assertIn("invalid", text)
        self.assertIn("matrix.md (0 B) | 0 open", text)

    def test_custom_paths_and_explicit_home_without_profile(self):
        outside = self.root / "home-other"
        with patch.object(Path, "home", return_value=self.home):
            text = self.output("apply", "--dry-run", "--home", self.home, "--codex-home", outside, stream=io.StringIO())
            self.assertIn(str(outside / "tech-lead.config.toml"), text)
            self.assertIn("~/.agents/local/tech-lead.md", text)
        for context in (patch.object(Path, "home", return_value=self.root),
                        patch.object(Path, "home", side_effect=RuntimeError("no ambient home"))):
            with context:
                text = self.output("doctor", "--home", self.home, stream=io.StringIO())
            self.assertIn(str(self.home / ".agents/local/tech-lead.md"), text)

    def test_json_next_and_hint_match_human_guidance(self):
        def compare(command, *options, code=0):
            argv = [command, "--color=never", *map(str, options)] if command != "ledger" else [
                command, options[0], "--color=never", *map(str, options[1:])]
            human = self.output(*argv, stream=io.StringIO(), code=code)
            report = json.loads(self.output(*argv, "--json", stream=io.StringIO(), code=code))
            self.assertEqual(report["schema_version"], 1)
            self.assertIn("Next: " + report["next"] + "\n", human)
            return report

        flags = ("--home", self.home, "--codex-home", self.root / "codex config",
                 "--copilot-home", self.root / "copilot owner's config", "--harnesses", "codex", "--runtime", "none")
        fresh = compare("doctor", *flags)
        compare("apply", "--dry-run", *flags)
        with patch("gongyu.cli.apply.execute"):
            applied = compare("apply", *flags)
        self.call("apply", *flags[2:])
        onboarding = compare("doctor", *flags)
        for report, options in ((fresh, ["--dry-run"]), (applied, []), (onboarding, [])):
            for flag in flags[::2]:
                self.assertIn(flag, report["next"])
            self.assertIn("copilot owner", report["next"])
            self.assertNotIn("same options", report["next"])
            if os.name != "nt":
                command = report["next"].split("then run ", 1)[-1]
                try:
                    argv = shlex.split(command)
                except ValueError as exc:
                    self.fail(f"Invalid POSIX follow-up command: {exc}")
                self.assertEqual(argv, ["gongyu", "apply", *options, *map(str, flags)])
        compare("uninstall", "--dry-run", *flags[:6])
        compare("show")
        for sub, options in (
            ("assign", ("--attempt-id", "example", "--task-id", "work", "--role", "review", "--harness", "codex",
                        "--model", "example")),
            ("open", ()),
            ("assess", ("--attempt-id", "example", "--outcome", "pass")),
            ("decide", ("--attempt-id", "example", "--action", "retire", "--reason", "Example")),
            ("matrix", ("--color", "always")),
        ):
            report = compare("ledger", sub, "--home", self.home, *options)
            self.assertIn("--home", report["next"])

        for cmd in (("show", "unknown"), ("ledger", "assess", "--home", str(self.home)), ("uninstall", "--home", "")):
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                self.assertEqual(main(list(cmd)), 2)
            report = json.loads(self.output(*cmd, "--json", stream=io.StringIO(), code=2))
            self.assertIn("hint: " + report["hint"] + "\n", err.getvalue())
        content = json.loads(self.output("show", "docs/setup.md", "--json", stream=io.StringIO()))
        self.assertNotIn("next", content)

    def test_windows_follow_quotes_commas_and_apostrophes(self):
        args = SimpleNamespace(home=r"C:\Home", codex_home=r"C:\Config\codex,1",
                               copilot_home=r"C:\Config\Owner's setup", harnesses=["claude", "codex"],
                               runtime="none")
        with patch.object(guidance, "os", SimpleNamespace(name="nt")):
            command = guidance.follow(args, "apply --dry-run")
        self.assertEqual(command, r"gongyu apply --dry-run --home C:\Home --codex-home 'C:\Config\codex,1'"
                         r" --copilot-home 'C:\Config\Owner''s setup' --harnesses 'claude,codex' --runtime none")

    @has_rich
    def test_catalog_and_markdown_only_on_tty(self):
        for group in ("Docs", "Roles", "Skills", "Herdr Templates"):
            self.assertIn(group, self.output("show"))
        self.assertIn("Next: gongyu show docs/setup.md", SGR.sub("", self.output("show")))
        raw = assets.read("docs/setup.md").decode()
        rich = self.output("show", "docs/setup.md")
        self.assertIn("\x1b[", rich)
        self.assertFalse(SGR.sub("", rich).startswith("# Setup"))
        self.assertIn("Setup", rich)
        self.assertEqual(self.output("show", "docs/setup.md", "--color=never"), raw)
        self.assertEqual(self.output("show", "herdr/config.toml"), assets.read("herdr/config.toml").decode())

    def test_no_rich_and_ascii_streams(self):
        with patch.dict(sys.modules, {"rich": None}):
            out = self.output("doctor", "--home", self.home, "--color=always")
            self.assertNotIn("\x1b", out)
            self.assertIn("State: fresh", out)
            self.assertEqual(self.output("show", "docs/setup.md"), assets.read("docs/setup.md").decode())
        model = "[/][bold]example-\u03a9\u4e2d\x1b[2J\nrow"
        for stream in (Terminal, AsciiTerminal):
            args = ["--role", "review", "--harness", "codex", "--model", model, "--task-id", "t"]
            receipt = self.output("ledger", "assign", "--home", self.home, *args, stream=stream())
            self.assertIn("[/][bold]example-", receipt)
            self.assertIn("\\x1b[2J\\nrow", receipt)
            self.assertNotIn("\x1b[2J", receipt)
            self.assertIn("\u03a9\u4e2d" if stream is Terminal else "\\u03a9\\u4e2d", receipt)
            table = SGR.sub("", self.output("ledger", "matrix", "--home", self.home, stream=stream()))
            self.assertIn("[/][bold]example-", table)
        data = self.output("ledger", "open", "--home", self.home, "--json", stream=AsciiTerminal())
        self.assertEqual(json.loads(data)["assignments"][0]["agent"]["model"], model)
        raw = self.output("ledger", "matrix", "--home", self.home, stream=io.StringIO())
        self.assertNotIn("\x1b", raw)
        self.assertEqual(raw.encode(), (self.home / ".agents/local/matrix.md").read_bytes())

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
