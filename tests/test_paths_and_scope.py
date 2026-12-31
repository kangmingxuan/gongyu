import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

from tests import HostCase
from gongyu import __version__, paths
from gongyu.cli import make_parser, run
from gongyu.scope import parse_record


class ScopeTests(HostCase):
    def test_record_versions_have_exact_fields_and_values(self):
        current = dict(schema_version=2, gongyu_version="0.11.0", harnesses=["codex"], runtime="herdr")
        legacy = dict(current, schema_version=1, manuals="generate")
        for record in (current, dict(current, runtime="none"), legacy, dict(legacy, manuals="existing"),
                       dict(legacy, runtime="none", manuals="existing")):
            with self.subTest(record=record):
                self.assertEqual(parse_record(json.dumps(record).encode()), record)
        invalid = [dict(current, schema_version=1), dict(current, manuals="existing"),
                   dict(legacy, manuals="other"), dict(legacy, runtime="none"), dict(legacy, schema_version=True)]
        for record in (current, legacy):
            invalid.extend({k: v for k, v in record.items() if k != key} for key in record)
            invalid.extend(dict(record, **change) for change in (
                {"extra": None}, {"schema_version": 3}, {"schema_version": float(record["schema_version"])},
                {"gongyu_version": None}, {"gongyu_version": "1.2"}, {"runtime": "other"},
                {"harnesses": []}, {"harnesses": ["unknown"]}, {"harnesses": ["codex", "codex"]},
                {"harnesses": "codex"}, {"harnesses": [[]]}))
            with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
                parse_record(b'{"runtime":"herdr",' + json.dumps(record).encode()[1:])
        for record in invalid:
            with self.subTest(record=record), self.assertRaises(ValueError):
                parse_record(json.dumps(record).encode())

    def test_record_errors_name_a_cause_specific_recovery(self):
        record = dict(schema_version=2, gongyu_version="1.0.0", harnesses=["codex"], runtime="none")
        with self.assertRaisesRegex(ValueError, "unsupported installation record version 5. .*supports this record"):
            parse_record(json.dumps(dict(record, schema_version=5)).encode())
        for raw in (b"\xff", b"[]", b"{", json.dumps(dict(record, extra=1)).encode()):
            with self.subTest(raw=raw), self.assertRaisesRegex(ValueError, "restore a verified backup") as caught:
                parse_record(raw)
            self.assertNotIn("Gongyu release", str(caught.exception))
        with self.assertRaises(ValueError) as caught:
            parse_record(json.dumps(dict(record, schema_version=3, herdr_assets={"templates": 1})).encode())
        self.assertNotIn("Preserve this file", str(caught.exception))

    def test_absolute_home_without_ambient_user_profile(self):
        self.seed_permission_baseline("codex")
        with patch.object(Path, "home", side_effect=RuntimeError("no ambient home")):
            self.call("apply", "--runtime", "none")
            self.call("apply", "--check")
            self.call("doctor")
        with patch.object(Path, "home", return_value=self.root):
            args = make_parser().parse_args(["doctor", "--home", "~/home"])
            self.assertEqual(paths.Homes.from_args(args).home, self.home)

    if os.name == "nt":
        def test_invalid_appdata_is_scoped_to_herdr(self):
            for harness in ("codex", "claude", "agy", "copilot"):
                self.seed_permission_baseline(harness)
            with patch.object(Path, "home", return_value=self.home), patch.dict(os.environ, {"APPDATA": "relative"}, clear=True):
                self.which.side_effect = lambda n: n
                args = make_parser().parse_args(["apply", "--runtime", "none", "--harnesses", "codex"])
                self.assertEqual(run(args)[0], 0)
                args = make_parser().parse_args(["doctor", "--runtime", "herdr"])
                self.assertIn("Invalid APPDATA", str(run(args)[1]["issues"]))
                args.herdr_core_home = str(self.root / "explicit")
                self.assertFalse(run(args)[1]["issues"])

        def test_developer_mode_policy_and_registry_view(self):
            import winreg

            for values, expected in (([1], 1), ([0], 0), ([FileNotFoundError(), 1], 1),
                                     ([ValueError(), 0], 0), ([TypeError(), FileNotFoundError()], None)):
                def read(*args):
                    value = next(setting)
                    if isinstance(value, Exception):
                        raise value
                    return value, winreg.REG_DWORD

                setting = iter(values)
                with patch.object(winreg, "OpenKey", return_value=MagicMock()) as opened, patch.object(winreg, "QueryValueEx", side_effect=read):
                    self.assertEqual(paths.read_windows_developer_mode(), expected)
                    self.assertIn("Policies", opened.call_args_list[0].args[1])
                    self.assertTrue(all(call.args[-1] == winreg.KEY_READ | winreg.KEY_WOW64_64KEY for call in opened.call_args_list))
                    if len(values) == 2:
                        self.assertIn("AppModelUnlock", opened.call_args_list[1].args[1])

        def test_symlink_gate_considers_an_enabled_token_privilege(self):
            with patch.object(paths, "read_windows_developer_mode", return_value=0):
                for enabled in (False, True):
                    with patch.object(paths, "_token_has_symlink_privilege", return_value=enabled):
                        self.assertEqual(paths.can_create_symlinks(), enabled)
                with patch.object(paths, "_token_has_symlink_privilege", side_effect=OSError("token unavailable")):
                    self.assertFalse(paths.can_create_symlinks())

        def test_token_query_requires_enabled_matching_privilege_and_closes_handle(self):
            import ctypes
            import struct
            from ctypes import wintypes

            kernel, security = MagicMock(), MagicMock()
            kernel.GetCurrentProcess.return_value = -1

            def open_token(process, access, result):
                self.assertEqual((process, access), (-1, 0x0008))
                ctypes.cast(result, wintypes.PHANDLE)[0] = 123
                return True

            def lookup(system, name, luid):
                self.assertEqual((system, name), (None, "SeCreateSymbolicLinkPrivilege"))
                luid[0], luid[1] = 41, 0
                return True

            def information(token, kind, output, capacity, length):
                self.assertEqual((token.value, kind), (123, 3))
                ctypes.cast(length, wintypes.LPDWORD)[0] = len(payload)
                if output is None:
                    ctypes.set_last_error(122)
                    return False
                self.assertEqual(capacity, len(payload))
                ctypes.memmove(output, payload, len(payload))
                return True

            security.OpenProcessToken.side_effect = open_token
            security.LookupPrivilegeValueW.side_effect = lookup
            security.GetTokenInformation.side_effect = information
            with patch.object(ctypes, "WinDLL", side_effect=lambda name, **_: {"kernel32": kernel, "advapi32": security}[name]):
                for flags, expected in ((2, True), (1, False), (0, False)):
                    payload = struct.pack("<7I", 2, 70, 0, 2, 41, 0, flags)
                    self.assertIs(paths._token_has_symlink_privilege(), expected)
                    self.assertEqual(kernel.CloseHandle.call_args.args[0].value, 123)
                self.assertEqual(kernel.CloseHandle.call_count, 3)

        def test_apply_mutex_uses_session_namespace(self):
            import ctypes
            import hashlib
            from ctypes import wintypes

            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
            kernel.OpenMutexW.restype = wintypes.HANDLE
            kernel.CloseHandle.argtypes = [wintypes.HANDLE]
            key = hashlib.sha256(os.fsencode(os.path.normcase(self.home.resolve()))).hexdigest()
            with paths.installation_lock(self.home):
                handle = kernel.OpenMutexW(0x00100000, False, f"Local\\gongyu-{key}")  # SYNCHRONIZE
                self.assertTrue(handle)
                kernel.CloseHandle(handle)
    else:
        def test_posix_lock_requires_ownership_and_write_access(self):
            import fcntl

            for writable, uid in ((True, self.home.stat().st_uid + 1), (False, self.home.stat().st_uid)):
                with patch("os.access", return_value=writable), patch("os.geteuid", return_value=uid), patch.object(fcntl, "flock") as lock:
                    self.call("apply", "--dry-run", code=1)
                    with self.assertRaises(PermissionError), paths.installation_lock(self.home):
                        self.fail("unexpected lock")
                    lock.assert_not_called()

    def test_environment_paths_apply_only_to_the_live_scope(self):
        custom = self.root / "custom"
        env = {"CODEX_HOME": str(custom), "COPILOT_HOME": "relative", "HERDR_APP_HOME": "relative"}
        with patch.object(Path, "home", return_value=self.home), patch.dict(os.environ, env):
            code, data = run(make_parser().parse_args(["apply", "--runtime", "none", "--harnesses", "codex"]))
            self.assertEqual(code, 0, data)
            self.assertTrue((custom / "tech-lead.config.toml").is_file())
            code, data = run(make_parser().parse_args(["doctor", "--harnesses", "copilot"]))
            self.assertEqual(code, 1)
            self.assertEqual(data["summary"]["state"], "needs-attention")
            self.assertIn("COPILOT_HOME", str(data["issues"]))

    def test_saved_scope_has_only_logical_fields_and_paths_remain_live(self):
        self.seed_permission_baseline("codex")
        custom = self.root / "custom"
        with patch.dict(os.environ, {k: str(self.root / "ambient") for k in ("CODEX_HOME", "COPILOT_HOME", "HERDR_APP_HOME")}):
            report = self.call("apply", "--codex-home", custom, "--harnesses", "codex", "--runtime", "none")
            self.assertEqual(report["selection"]["origin"]["harnesses"], "explicit")
            self.assertTrue((custom / "tech-lead.config.toml").is_file())
            saved = json.loads((self.home / ".agents/gongyu.json").read_bytes())
            self.assertEqual(saved, dict(schema_version=2, gongyu_version=__version__, harnesses=["codex"], runtime="none"))
            self.which.side_effect = lambda name: name
            data = self.call("apply", "--dry-run")
            self.assertEqual(data["selection"]["origin"], {"runtime": "persisted", "harnesses": "persisted"})
            self.assertFalse((self.root / "ambient").exists())
            self.assertIn(str(self.home / ".codex/tech-lead.config.toml"), [a["path"] for a in data["actions"]])
            self.assertEqual(self.call("doctor", "--runtime", "herdr")["selection"]["origin"]["runtime"], "explicit")

    def test_malformed_scope_blocks_even_with_explicit_flags(self):
        path = self.put(".agents/gongyu.json", "{}")
        valid = dict(schema_version=1, gongyu_version="0.6.0", harnesses=["codex"], runtime="none", manuals="existing")
        for raw in (b"{", b"\xff", json.dumps({**valid, "home": "unexpected"}).encode(),
                    json.dumps({**valid, "harnesses": ["codex", "codex"]}).encode(),
                    json.dumps({**valid, "schema_version": True}).encode()):
            path.write_bytes(raw)
            blocked = self.call("apply", "--harnesses", "codex", code=1)
            self.assertIn("gongyu.json", str(blocked["issues"]))
            self.assertTrue(blocked["next"].startswith("Resolve the reported issues, then run gongyu apply --dry-run"))
            report = self.call("doctor", code=1)
            self.assertEqual(report["summary"]["state"], "needs-attention")
            self.assertNotIn("next", report)
            self.assertTrue(report["error"]["hint"].startswith("Resolve the reported issues, then run gongyu doctor"))
            self.assertEqual(path.read_bytes(), raw)
            self.assertEqual(list(path.parent.iterdir()), [path])

    def test_reject_invalid_usage(self):
        for args in (("--harnesses", ""), ("--harnesses", "codex,"), ("--harnesses", "unknown"),
                     ("--harnesses", "codex,codex"), ("--manuals", "generate", "--runtime", "herdr"), ("--manuals", "existing"),
                     ("--copilot-home", "~/test"), ("--copilot-home", "relative"), ("--dry-run", "--check"),
                     ("--herdr-app-home", "relative"), ("--home", ""), ("--codex-home", "")):
            self.call("apply", *args, code=2)
        self.call("doctor", "--manuals", "existing", code=2)
        self.assertEqual(list(self.home.iterdir()), [])

    def test_reserved_paths_in_both_directions_and_planned_collisions(self):
        self.which.side_effect = lambda n: n
        custom = self.root / "copilot"
        cases = [
            ("--codex-home", self.home / ".claude/CLAUDE.md"),
            ("--codex-home", self.home / ".agents/local"),
            ("--codex-home", custom / "copilot-instructions.md", "--copilot-home", custom),
            ("--copilot-home", self.home / ".codex/tech-lead.config.toml"),
            ("--harnesses", "codex,copilot", "--copilot-home", self.home / ".codex/tech-lead.config.toml/sub"),
            ("--harnesses", "claude,copilot", "--copilot-home", self.home / ".claude"),
        ]
        for args in cases:
            with self.subTest(args=args):
                self.call("apply", "--harnesses", "codex", "--runtime", "none", *args, code=1)
                self.assertEqual(list(self.home.iterdir()), [])

    def test_unsafe_ancestor_stops_preflight(self):
        outside = self.root / "other"
        outside.mkdir()
        link = self.home / ".agents"
        if os.name == "nt":
            # Junctions do not require Developer Mode on Windows.
            subprocess.run(["cmd", "/d", "/c", "mklink", "/j", str(link), str(outside)], check=True, capture_output=True)
        else:
            link.symlink_to(outside, target_is_directory=True)
        self.call("apply", code=1)
        self.assertEqual(list(outside.iterdir()), [])
        self.assertEqual(list(self.home.iterdir()), [link])

    def test_darwin_root_exception_has_an_exact_target(self):
        with patch.object(sys, "platform", "darwin"), patch("os.readlink", return_value="private/tmp"):
            if os.name != "nt":
                self.assertTrue(paths.is_darwin_system_root_symlink(Path("/tmp")))
            self.assertFalse(paths.is_darwin_system_root_symlink(self.home))
        with patch.object(sys, "platform", "darwin"), patch("os.readlink", return_value="somewhere-else"):
            self.assertFalse(paths.is_darwin_system_root_symlink(Path("/tmp")))
