"""Test Herdr status enrichment without running the developer's hc."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import chdir
from pathlib import Path
from time import monotonic
from unittest.mock import call, patch

from tests import HostCase
from gongyu import terminal_activity


LIVE = {"address": "t7", "state": "live", "status": "working", "parent": "t3"}
KILLED = {"address": "t8", "state": "finished", "reason": "killed", "signal": 1}


def listing(*rows):
    return json.dumps({"terminals": rows}).encode()


class TerminalActivityTests(HostCase):
    def setUp(self):
        super().setUp()
        os.environ["HC_TERMINAL_ID"] = "t3"
        self.hc = str(self.root / "hc.exe")
        self.executable.return_value = self.hc
        self.executable.side_effect = None
        self.terminal_listing.side_effect = None
        self.terminal_listing.return_value = (0, listing())
        self.clock = self.enterContext(patch("gongyu.terminal_activity.monotonic", return_value=0))

    def enrich(self, *ids):
        rows = [{"attempt_id": attempt_id} for attempt_id in ids]
        terminal_activity.enrich(rows)
        return [row["terminal"] for row in rows]

    def test_event_order_label_and_match_cardinality(self):
        attempt = "full 'attempt' \"id\" = Ω"
        self.terminal_listing.side_effect = [
            (0, listing({**LIVE, "name": "unused", "argv": ["unused"], "cwd": "/unused", "title": "unused"})),
            (0, listing()),
            (0, listing(LIVE, KILLED)),
            (0, listing(KILLED)),
            (0, listing({"address": "t9", "state": "finished", "reason": "exited", "exit_code": 0})),
            (0, listing({"address": "ta", "state": "live", "reason": "spawn_pending"})),
        ]
        ids = (attempt, "missing", "duplicate", "killed", "exited", "pending")
        live, none, ambiguous, killed, exited, pending = self.enrich(*ids)
        self.executable.assert_called_once_with("hc")
        self.assertEqual(self.terminal_listing.call_args_list, [
            call([self.hc, "ls", "--all", "--json", "--label", "gongyu.attempt=" + attempt_id], 2)
            for attempt_id in ids
        ])
        self.assertEqual(live, {"lookup": "found", **LIVE, "exit_code": None, "reason": None, "error": None})
        for row, name in ((none, "none"), (ambiguous, "ambiguous")):
            self.assertEqual(row, {"lookup": name, "address": None, "parent": None, "state": None,
                                   "status": None, "exit_code": None, "reason": None, "error": None})
        self.assertEqual((killed["reason"], killed["exit_code"]), ("killed", None))
        self.assertEqual((exited["reason"], exited["exit_code"]), ("exited", 0))
        self.assertEqual((pending["reason"], pending["status"]), ("spawn_pending", None))

    def test_finished_terminal_discards_reported_status(self):
        self.terminal_listing.return_value = (0, listing({**KILLED, "status": "working"}))
        terminal, = self.enrich("finished")
        self.assertEqual(terminal["lookup"], "found")
        self.assertEqual(terminal["state"], "finished")
        self.assertIsNone(terminal["status"])

    def test_outside_herdr_or_no_suitable_executable(self):
        for value in (None, ""):
            with self.subTest(value=value), patch.dict(os.environ):
                if value is None:
                    del os.environ["HC_TERMINAL_ID"]
                else:
                    os.environ["HC_TERMINAL_ID"] = value
                self.assertEqual(self.enrich("one")[0]["error"], "outside_herdr")
        self.executable.assert_not_called()
        for executable in (None, "hc", "./hc"):
            with self.subTest(executable=executable):
                self.executable.return_value = executable
                self.assertEqual(self.enrich("one")[0]["error"], "hc_not_found")
        self.executable.return_value = str(self.root / "hc.cmd")
        with patch("gongyu.terminal_activity.os.name", "nt"):
            self.assertEqual(self.enrich("one")[0]["error"], "hc_not_found")
        self.executable.side_effect = OSError("lookup failed")
        self.assertEqual(self.enrich("one")[0]["error"], "exec_failed")
        self.terminal_listing.assert_not_called()

    def test_transport_failures_stop_following_queries(self):
        cases = [
            ((5, listing(LIVE)), "exit_5"),
            (subprocess.TimeoutExpired("hc", 2), "timeout"),
            (OSError("unavailable"), "exec_failed"),
            (ValueError("embedded null byte"), "exec_failed"),
            (subprocess.SubprocessError("failed"), "exec_failed"),
        ]
        for failure, error in cases:
            with self.subTest(error=failure):
                self.terminal_listing.reset_mock()
                self.terminal_listing.side_effect = [failure, (0, listing(LIVE))]
                rows = self.enrich("one", "two", "three")
                self.assertEqual([(row["lookup"], row["error"]) for row in rows], [("unavailable", error)] * 3)
                self.terminal_listing.assert_called_once()

    def test_bad_response_and_overflow_are_local_to_each_query(self):
        malformed = [
            b"\xff", b"truncated", b"[]", b"{}", b'{"terminals":null}', b'{"terminals":{}}',
            b'{"terminals":[],"terminals":[]}', b'{"terminals":[],"other":NaN}',
            b"[" * 2000 + b"]" * 2000,
            listing(None), listing(LIVE, {}), listing({**LIVE, "address": 7}),
            listing({**LIVE, "state": "gone"}), listing({**LIVE, "state": []}),
            listing({**LIVE, "status": {"state": "working"}}), listing({**LIVE, "parent": 3}),
            listing({**KILLED, "reason": []}), listing({**KILLED, "exit_code": True}),
            listing({**KILLED, "exit_code": 0.0}),
        ]
        self.terminal_listing.side_effect = [
            *((0, data) for data in malformed),
            terminal_activity.OutputTooLarge(), (0, listing(LIVE)),
        ]
        rows = self.enrich(*map(str, range(len(malformed) + 2)))
        self.assertEqual([row["error"] for row in rows], ["bad_response"] * len(malformed) + ["output_too_large", None])
        self.assertEqual(rows[-1]["lookup"], "found")

    def test_budget_limits_last_query_and_skips_remaining_rows(self):
        self.clock.side_effect = [10, 10, 12, 14.5, 15]
        rows = self.enrich("one", "two", "three", "four", "five")
        self.assertEqual([args[1] for args, _ in self.terminal_listing.call_args_list], [2, 2, 0.5])
        self.assertEqual([row["error"] for row in rows], [None, None, None, "budget", "budget"])


class ProcessTests(unittest.TestCase):
    def test_discovery_ignores_a_working_directory_decoy(self):
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch).resolve()
            checkout, trusted = root / "checkout", root / "bin"
            name = "hc.exe" if os.name == "nt" else "hc"
            for directory in (checkout, trusted):
                directory.mkdir()
                (directory / name).touch(mode=0o755)
            with chdir(checkout), patch.dict(os.environ, HC_TERMINAL_ID="t3", PATH=".", PATHEXT=".EXE"):
                rows = [{"attempt_id": "probe"}]
                with patch.object(terminal_activity, "capture_listing", return_value=(0, listing())) as capture:
                    terminal_activity.enrich(rows)
                    self.assertEqual(rows[0]["terminal"]["error"], "hc_not_found")
                    capture.assert_not_called()
                    os.environ["PATH"] = os.pathsep.join((".", str(trusted)))
                    terminal_activity.enrich(rows)
                    self.assertEqual(rows[0]["terminal"]["lookup"], "none")
                    self.assertEqual(Path(capture.call_args.args[0][0]), trusted / name)

    def test_subprocess_captures_stdout_with_a_byte_limit(self):
        with tempfile.TemporaryDirectory() as scratch:
            script = Path(scratch) / "fixture.py"
            script.write_text(
                "import sys\n"
                "assert sys.stdin.buffer.read() == b''\n"
                "assert sys.argv[1] == 'two words'\n"
                "sys.stderr.buffer.write(b'e' * 100000)\n"
                "sys.stdout.buffer.write(b'x' * int(sys.argv[2]))\n",
                encoding="utf-8",
            )
            argv = [sys.executable, "-B", str(script), "two words"]
            limit = terminal_activity.OUTPUT_LIMIT
            self.assertEqual(terminal_activity.capture_listing([*argv, str(limit)], 2), (0, b"x" * limit))
            with self.assertRaises(terminal_activity.OutputTooLarge):
                terminal_activity.capture_listing([*argv, str(limit + 1)], 2)

    @unittest.skipIf(os.name == "nt", "The inherited stdout fixture uses POSIX file descriptors")
    def test_subprocess_times_out_even_when_a_grandchild_holds_stdout(self):
        script = ("import subprocess, sys\n"
                  "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(4)'], stdout=1)\n")
        started = monotonic()
        with self.assertRaises(subprocess.TimeoutExpired):
            terminal_activity.capture_listing([sys.executable, "-B", "-c", script], 1)
        self.assertLess(monotonic() - started, 3)
