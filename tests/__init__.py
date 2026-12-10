"""Run source-tree tests without installing the project."""

import sys
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from gongyu.cli import main

OVERLAY = """## Active Matrix

- **Primary Tech Lead**: `codex` · `example`

| Agent · model | Use | Status | n | Basis |
| --- | --- | --- | --- | --- |
| `codex` · `example` | Lead | `assigned` | 0 | Local inventory |
"""


class HostCase(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        self.which = self.enterContext(patch("shutil.which", side_effect=lambda n: n if n == "codex" else None))

    def call(self, cmd, *args, code=0):
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            prefix = [cmd]
            if cmd == "ledger":
                prefix.append(args[0])
                args = args[1:]
            rc = main([*prefix, "--home", str(self.home), *map(str, args), "--json"])
        self.assertEqual(rc, code, out.getvalue())
        report = json.loads(out.getvalue())
        self.assertEqual(report["exit_code"], rc)
        self.assertEqual(report["command"], cmd)
        return report

    def put(self, rel, data):
        path = self.home / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data.encode() if isinstance(data, str) else data)
        return path
