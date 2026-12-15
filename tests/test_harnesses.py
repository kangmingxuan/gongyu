import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from gongyu import harnesses
from gongyu.scope import HARNESSES


class HarnessRegistryTests(unittest.TestCase):
    def test_scope_order_matches_registry(self):
        self.assertEqual(HARNESSES, ("claude", "agy", "codex", "copilot"))
        self.assertEqual(tuple(harnesses.REGISTRY), HARNESSES)

    def test_captured_version_banners_and_line_endings(self):
        cases = (
            ("claude", b"2.1.347 (Claude Code)\n", "2.1.347"),
            ("codex", b"codex-cli 0.177.4\n", "0.177.4"),
            ("agy", b"1.5.30\n", "1.5.30"),
            ("copilot", b"GitHub Copilot CLI 1.0.125.\nRun 'copilot update' to check for updates.\n", "1.0.125"),
            ("copilot", b"GitHub Copilot CLI v1.0.125+abc.\n", "1.0.125+abc"),
            ("claude", b"v2.1.347-beta.1+build-2 (Claude Code)\n", "2.1.347-beta.1+build-2"),
            ("codex", b"codex-cli v0.177.4-beta.1\n", "0.177.4-beta.1"),
            ("agy", b"v1.5.30+build.2\n", "1.5.30+build.2"),
        )
        for harness, stdout, version in cases:
            for newline in (b"\n", b"\r\n", b"\r"):
                with self.subTest(harness=harness, stdout=stdout, newline=newline):
                    self.assertEqual(harnesses.parse_version(harness, newline + stdout.replace(b"\n", newline)), version)

    def test_rejects_unrecognized_first_line(self):
        cases = (
            ("claude", b"2.1.347 (Another CLI)\n"),
            ("codex", b"another-cli 0.177.4\n"),
            ("copilot", b"GitHub Desktop CLI 1.0.125.\n"),
            ("agy", b"other-cli 1.5.30\n"),
            ("agy", b"1.5.30 2.0.0\n"),
            ("agy", b"1.5.30+\n"),
            ("codex", b"Warning\ncodex-cli 0.177.4\n"),
            ("codex", b"codex-cli 0.177.4\x0bcodex-cli 0.177.5\n"),
            ("agy", b"\r\n \r\n"),
            ("agy", b""),
        )
        for harness, stdout in cases:
            with self.subTest(harness=harness, stdout=stdout):
                self.assertIsNone(harnesses.parse_version(harness, stdout))

    def test_lookup_uses_absolute_path_directories_without_implicit_current_directory(self):
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch).resolve()
            current, trusted = root / "checkout", root / "bin"
            name = "codex.cmd" if os.name == "nt" else "codex"
            for directory in (current, current / "bin", trusted):
                directory.mkdir()
                candidate = directory / name
                candidate.touch()
                candidate.chmod(0o755)
            previous = os.getcwd()
            try:
                os.chdir(current)
                untrusted = os.pathsep.join(("", ".", "bin"))
                with patch.dict(os.environ, PATH=untrusted, PATHEXT=".EXE;.CMD"):
                    self.assertIsNone(harnesses.resolve_executable("codex"))
                    os.environ["PATH"] = os.pathsep.join((untrusted, str(trusted)))
                    self.assertEqual(os.path.normcase(harnesses.resolve_executable("codex")),
                                     os.path.normcase(trusted / name))
                    os.environ["PATH"] = os.pathsep.join((untrusted, str(current), str(trusted)))
                    self.assertEqual(os.path.normcase(harnesses.resolve_executable("codex")),
                                     os.path.normcase(current / name))
            finally:
                os.chdir(previous)

    def test_capture_bounds_stdout_and_ignores_stderr(self):
        script = ("import sys\n"
                  "assert sys.stdin.buffer.read() == b''\n"
                  "sys.stderr.buffer.write(b'wrong-cli 4.5.6\\n' * 8192)\n"
                  "sys.stdout.buffer.write(b'codex-cli 0.177.4\\n' + b'x' * 1000000)\n")
        status, stdout = harnesses.capture_version([sys.executable, "-B", "-c", script])
        self.assertEqual(status, 0)
        self.assertEqual(stdout, b"codex-cli 0.177.4\n")
        self.assertEqual(harnesses.parse_version("codex", stdout), "0.177.4")

    def test_capture_timeout_reaps_the_child(self):
        argv = [sys.executable, "-B", "-c", "import time; time.sleep(30)"]
        processes = []
        popen = subprocess.Popen

        def start(*args, **kwargs):
            proc = popen(*args, **kwargs)
            processes.append(proc)
            return proc

        with (patch.object(harnesses, "VERSION_TIMEOUT", 0.2),
              patch.object(subprocess, "Popen", side_effect=start),
              self.assertRaises(subprocess.TimeoutExpired)):
            harnesses.capture_version(argv)
        self.assertEqual(len(processes), 1)
        self.assertIsNotNone(processes[0].returncode)

    def test_reader_exceptions_report_probe_failure(self):
        for reader_error in (RuntimeError("reader failed"), TimeoutError("reader failed")):
            proc = MagicMock()
            proc.poll.return_value = None
            proc.stdout.__enter__.return_value.read.side_effect = reader_error
            with (self.subTest(error=type(reader_error).__name__),
                  patch.object(harnesses, "resolve_executable", return_value="fixture"),
                  patch.object(subprocess, "Popen", return_value=proc)):
                with self.assertRaisesRegex(harnesses.VersionProbeError, "could not read probe output") as raised:
                    harnesses.probe_version("codex")
                self.assertIs(raised.exception.__cause__, reader_error)
                proc.kill.assert_called_once()
                proc.wait.assert_called_once_with()
