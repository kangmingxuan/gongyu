"""Run the synthetic routing commands and compare their documented output."""

import os
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests import ROOT
from gongyu.guidance import quote


class WalkthroughTests(unittest.TestCase):
    def test_synthetic_routing_transcripts(self):
        usage = (ROOT / "docs" / "usage.md").read_text(encoding="utf-8")
        _, heading, section = usage.partition("### Synthetic Routing Walkthrough\n")
        self.assertTrue(heading, "Synthetic routing walkthrough is missing")
        section = section.split("\n### ", 1)[0]
        transcripts = re.findall(r"^```text\n(.*?)^```$", section, re.MULTILINE | re.DOTALL)
        steps = [
            entry.split("\n", 1)
            for transcript in transcripts
            for entry in re.split(r"^\$ ", transcript, flags=re.MULTILINE)[1:]
        ]
        self.assertEqual(len(steps), 4)

        with tempfile.TemporaryDirectory() as scratch:
            home = str(Path(scratch).resolve())
            env = dict(os.environ, HOME=home, USERPROFILE=home, PYTHONPATH=str(ROOT / "src"), PYTHONUTF8="1")
            for command, expected in steps:
                with self.subTest(command=command):
                    program, action, home_flag, home_var, *args = shlex.split(command)
                    self.assertEqual((program, home_flag, home_var), ("gongyu", "--home", "$walkthrough_home"))
                    result = subprocess.run(
                        [sys.executable, "-B", "-m", "gongyu", action, home_flag, home, *args],
                        cwd=home, env=env, capture_output=True, encoding="utf-8", timeout=30,
                    )
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertEqual(result.stdout.replace(quote(home), "<temp-home>"), expected)
