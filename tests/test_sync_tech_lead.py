#!/usr/bin/env python3
"""Cross-platform unit and filesystem tests for core/scripts/sync-tech-lead.py."""

from __future__ import annotations

import importlib.util
import io
import os
import stat
import subprocess
import sys
import tempfile
import tomllib
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT_PATH = REPO_ROOT / "core" / "scripts" / "sync-tech-lead.py"
PACKAGED_SOURCE = REPO_ROOT / "core" / "sources" / "tech-lead.md"


def load_module():
    spec = importlib.util.spec_from_file_location("sync_tech_lead", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def make_writable_tree(root: Path) -> None:
    if not root.exists():
        return
    for dirpath, dirnames, filenames in os.walk(root, topdown=False):
        cur = Path(dirpath)
        for name in filenames:
            p = cur / name
            try:
                info = os.lstat(p)
                if not stat.S_ISLNK(info.st_mode):
                    os.chmod(p, stat.S_IREAD | stat.S_IWRITE if os.name == "nt" else 0o600)
            except OSError:
                pass
        for name in dirnames:
            d = cur / name
            try:
                info = os.lstat(d)
                if os.name == "nt" and getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                    os.rmdir(d)
            except OSError:
                pass


class SyncTechLeadTests(unittest.TestCase):
    def setUp(self) -> None:
        self.mod = load_module()
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name).resolve()

    def tearDown(self) -> None:
        make_writable_tree(self.tmp)
        self._tmp.cleanup()

    def run_cli(self, *args: str, env_overrides: dict[str, str | None] | None = None) -> tuple[int, str, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        saved: dict[str, str | None] = {}
        if env_overrides:
            for k, v in env_overrides.items():
                saved[k] = os.environ.get(k)
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        try:
            with redirect_stdout(stdout), redirect_stderr(stderr):
                try:
                    rc = self.mod.main(list(args))
                except SystemExit as exc:
                    rc = exc.code if isinstance(exc.code, int) else 1
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        return rc, stdout.getvalue(), stderr.getvalue()

    def write_source(self, home: Path, content: str | bytes | None = None) -> Path:
        src = home / ".agents" / "sources" / "tech-lead.md"
        src.parent.mkdir(parents=True, exist_ok=True)
        if content is None:
            src.write_bytes(PACKAGED_SOURCE.read_bytes())
        elif isinstance(content, bytes):
            src.write_bytes(content)
        else:
            src.write_text(content, encoding="utf-8", newline="\n")
        return src

    def test_parse_source_valid_scalars_and_crlf(self) -> None:
        cases = [
            ("---\r\nname: tech-lead\r\ndescription: Plain description here.\r\n---\r\n\r\n# Body\r\n",
             ("tech-lead", "Plain description here.", "# Body\n")),
            ('---\nname: "tech-lead"\ndescription: "Quoted: value # ok"\n---\n# Body\n',
             ('"tech-lead"', '"Quoted: value # ok"', "# Body\n")),
            ("---\nname: 'tech-lead'\ndescription: 'Owner''s Tech Lead'\n---\n# Body\n",
             ("'tech-lead'", "'Owner''s Tech Lead'", "# Body\n")),
        ]
        for idx, (raw, expected) in enumerate(cases):
            p = self.tmp / f"valid-{idx}.md"
            p.write_bytes(raw.encode("utf-8"))
            self.assertEqual(self.mod.parse_source(p), expected)

    def test_parse_source_rejects_unsupported_frontmatter(self) -> None:
        bad_cases = [
            b"\xef\xbb\xbf---\nname: tech-lead\ndescription: ok\n---\n# Body\n",
            b"name: tech-lead\n---\n# Body\n",
            b"---\nname: tech-lead\ndescription: ok\n# Body\n",
            b"---\nname: tech-lead\n---\n# Body\n",
            b"---\nname: tech-lead\ndescription: ok\nextra: bad\n---\n# Body\n",
            b"---\nname: tech-lead\nname: tech-lead\ndescription: ok\n---\n# Body\n",
            b"---\nname:tech-lead\ndescription: ok\n---\n# Body\n",
            b"---\nname: true\ndescription: ok\n---\n# Body\n",
            b"---\nname: 2026-12-08\ndescription: ok\n---\n# Body\n",
            b"---\nname: tech-lead\ndescription: 1:30\n---\n# Body\n",
            b"---\nname: tech-lead\ndescription: foo: bar\n---\n# Body\n",
            b"---\nname: tech-lead\ndescription: foo # comment\n---\n# Body\n",
            b'---\nname: tech-lead\ndescription: "\\uD800"\n---\n# Body\n',
            b"---\nname: tech-lead\ndescription: ''\n---\n# Body\n",
            b"---\nname: tech-lead\ndescription: ok\x07\n---\n# Body\n",
        ]
        for idx, raw in enumerate(bad_cases):
            p = self.tmp / f"bad-{idx}.md"
            p.write_bytes(raw)
            with self.assertRaises(ValueError, msg=f"case {idx} should fail"):
                self.mod.parse_source(p)

    def test_renderers_and_codex_toml_roundtrip(self) -> None:
        body = '# Title\nTriple quotes """ and backslash \\ and tab\tand control\x01\r\n'
        claude = self.mod.render_claude("tech-lead", "Desc", body)
        self.assertNotIn("\ntools:", claude)
        self.assertIn(self.mod.GENERATED_MARKER, claude)

        agy = self.mod.render_agy("tech-lead", "Desc", body)
        self.assertIn("mainAgent: true\nsubagent: false\ntools:\n", agy)
        for tool in self.mod.AGY_TOOLS:
            self.assertIn(f"  - {tool}\n", agy)
        for excluded in ("define_subagent", "invoke_subagent", "manage_subagents", "send_message", "run_workflow", "swarm"):
            self.assertNotIn(excluded, agy)

        copilot = self.mod.render_copilot("tech-lead", "Desc", body)
        self.assertIn("disable-model-invocation: true\n", copilot)
        self.assertNotIn("\ntools:", copilot)

        codex = self.mod.render_codex(body)
        parsed = tomllib.loads(codex)
        self.assertEqual(parsed, {"developer_instructions": body})

    def test_is_generated_file_positional_and_no_legacy_marker(self) -> None:
        body = "# Body\n"
        self.assertTrue(self.mod.is_generated_file("claude", self.mod.render_claude("tech-lead", "Desc", body).encode()))
        self.assertTrue(self.mod.is_generated_file("agy", self.mod.render_agy("tech-lead", "Desc", body).encode()))
        self.assertTrue(self.mod.is_generated_file("copilot", self.mod.render_copilot("tech-lead", "Desc", body).encode()))
        self.assertTrue(self.mod.is_generated_file("codex", self.mod.render_codex(body).encode()))

        # Marker in body prose is rejected
        prose = f"---\nname: tech-lead\ndescription: Desc\n---\n# Heading\n<!-- {self.mod.GENERATED_MARKER} — do not edit directly -->\n"
        self.assertFalse(self.mod.is_generated_file("claude", prose.encode()))

        # Former agents/tech-lead.md marker is rejected (zero legacy compatibility)
        old_marker = "---\nname: tech-lead\ndescription: Desc\n---\n<!-- GENERATED from ~/.agents/agents/tech-lead.md by sync-tech-lead.py — do not edit directly -->\n# Body\n"
        self.assertFalse(self.mod.is_generated_file("claude", old_marker.encode()))

        # Extra TOML key is rejected for Codex
        extra_toml = self.mod.render_codex(body) + 'extra_key = "nope"\n'
        self.assertFalse(self.mod.is_generated_file("codex", extra_toml.encode()))

    def test_full_lifecycle_create_idempotent_update_readonly(self) -> None:
        home = self.tmp / "home-lifecycle"
        src = self.write_source(home)

        rc, out, _ = self.run_cli("--home", str(home), "--plan")
        self.assertEqual(rc, 0, out)
        self.assertEqual(out.count("[create]"), 4)

        rc, out, _ = self.run_cli("--home", str(home), "--check")
        self.assertEqual(rc, 1)
        self.assertEqual(out.count("[missing]"), 4)

        rc, out, _ = self.run_cli("--home", str(home))
        self.assertEqual(rc, 0, out)
        self.assertEqual(out.count("[updated]"), 4)

        targets = [
            home / ".claude/agents/tech-lead.md",
            home / ".gemini/config/agents/tech-lead.md",
            home / ".codex/tech-lead.config.toml",
            home / ".copilot/agents/tech-lead.agent.md",
        ]
        for t in targets:
            self.assertTrue(t.is_file())
            self.assertTrue(self.mod.is_readonly(os.lstat(t).st_mode), f"{t} should be read-only")

        # Idempotent rerun
        rc, out, _ = self.run_cli("--home", str(home))
        self.assertEqual(rc, 0)
        self.assertEqual(out.count("[unchanged]"), 4)

        # Edit canonical source and re-apply over read-only targets
        src.write_text(src.read_text(encoding="utf-8") + "\n<!-- updated -->\n", encoding="utf-8", newline="\n")
        rc, out, _ = self.run_cli("--home", str(home), "--plan")
        self.assertEqual(rc, 0)
        self.assertEqual(out.count("[update]"), 4)

        rc, out, _ = self.run_cli("--home", str(home))
        self.assertEqual(rc, 0, out)
        self.assertEqual(out.count("[updated]"), 4)

        rc, out, _ = self.run_cli("--home", str(home), "--check")
        self.assertEqual(rc, 0, out)
        self.assertEqual(out.count("[ok]"), 4)

    def test_agy_workspace_shadow_and_alternate_definitions_rejected(self) -> None:
        home = self.tmp / "home-shadow"
        src = self.write_source(home)

        # Flat $HOME/.agents/agents/tech-lead.md shadow
        flat = home / ".agents/agents/tech-lead.md"
        flat.parent.mkdir(parents=True, exist_ok=True)
        flat.write_text("# shadow\n", encoding="utf-8")
        rc, out, _ = self.run_cli("--home", str(home), "--only", "agy,claude")
        self.assertEqual(rc, 1)
        self.assertIn("shadows agy", out)
        self.assertFalse((home / ".claude").exists())
        flat.unlink()

        # Nested $HOME/.agents/agents/tech-lead/agent.md shadow
        nested = home / ".agents/agents/tech-lead/agent.md"
        nested.parent.mkdir(parents=True, exist_ok=True)
        nested.write_text("# shadow\n", encoding="utf-8")
        rc, out, _ = self.run_cli("--home", str(home), "--only", "agy", "--plan")
        self.assertEqual(rc, 1)
        self.assertIn("shadows agy", out)
        nested.unlink()

        # Alternate global agy definition
        alt_agy = home / ".gemini/config/agents/tech-lead/agent.md"
        alt_agy.parent.mkdir(parents=True, exist_ok=True)
        alt_agy.write_text("# alt\n", encoding="utf-8")
        rc, out, _ = self.run_cli("--home", str(home), "--only", "agy", "--plan")
        self.assertEqual(rc, 1)
        self.assertIn("alternate Antigravity agent definition", out)

        # Alternate Copilot filename agents/tech-lead.md
        alt_cop = home / ".copilot/agents/tech-lead.md"
        alt_cop.parent.mkdir(parents=True, exist_ok=True)
        alt_cop.write_text("# alt copilot\n", encoding="utf-8")
        rc, out, _ = self.run_cli("--home", str(home), "--only", "copilot", "--plan")
        self.assertEqual(rc, 1)
        self.assertIn("alternate Copilot agent definition", out)
        self.assertTrue(src.exists())

    def test_copilot_home_validation_and_target_isolation(self) -> None:
        home = self.tmp / "home-copilot"
        self.write_source(home)

        rc, _, err = self.run_cli("--home", str(home), "--only", "copilot", "--copilot-home", "relative/dir", "--plan")
        self.assertEqual(rc, 2)
        self.assertIn("absolute path without '~'", err)

        rc, _, err = self.run_cli("--home", str(home), "--only", "copilot", "--copilot-home", "~/.copilot", "--plan")
        self.assertEqual(rc, 2)
        self.assertIn("absolute path without '~'", err)

        # Invalid env COPILOT_HOME does not break --only claude
        rc, out, _ = self.run_cli(
            "--source", str(home / ".agents/sources/tech-lead.md"),
            "--only", "claude", "--plan",
            env_overrides={"COPILOT_HOME": "~/.copilot"},
        )
        self.assertIn("claude:", out)
        self.assertNotEqual(rc, 2)

        # Valid external --copilot-home works
        ext = self.tmp / "ext-copilot"
        ext.mkdir()
        rc, out, _ = self.run_cli("--home", str(home), "--only", "copilot", "--copilot-home", str(ext))
        self.assertEqual(rc, 0, out)
        self.assertTrue((ext / "agents/tech-lead.agent.md").is_file())

    def test_destination_symlink_and_ancestor_reparse_rejected(self) -> None:
        home = self.tmp / "home-links"
        src = self.write_source(home)

        # Destination symlink is always rejected (no legacy symlink migration)
        sym = home / ".claude/agents/tech-lead.md"
        sym.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.symlink(src, sym)
        except OSError:
            self.skipTest("symlink creation not permitted in this environment")
        rc, out, _ = self.run_cli("--home", str(home), "--only", "claude", "--plan")
        self.assertEqual(rc, 1)
        self.assertIn("destination is a symlink", out)

        # Ancestor junction/symlink above absent external copilot home is rejected
        outside = self.tmp / "outside-sentinel"
        outside.mkdir()
        link_parent = self.tmp / "linked-parent"
        if os.name == "nt":
            cp = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(link_parent), str(outside)],
                capture_output=True, text=True, check=False,
            )
            if cp.returncode != 0:
                self.skipTest(f"junction creation failed: {cp.stderr}")
        else:
            os.symlink(outside, link_parent)

        rc, out, _ = self.run_cli(
            "--home", str(home), "--only", "copilot",
            "--copilot-home", str(link_parent / "absent-child"), "--plan",
        )
        self.assertEqual(rc, 1)
        self.assertIn("unsafe ancestor", out)
        self.assertEqual(list(outside.iterdir()), [])

    def test_darwin_system_root_symlink_helper(self) -> None:
        with mock.patch.object(sys, "platform", "darwin"), mock.patch("os.readlink", return_value="private/var"):
            self.assertTrue(self.mod.is_darwin_system_root_symlink(Path("/var")))
        with mock.patch.object(sys, "platform", "darwin"), mock.patch("os.readlink", return_value="/elsewhere"):
            self.assertFalse(self.mod.is_darwin_system_root_symlink(Path("/var")))
        with mock.patch.object(sys, "platform", "linux"), mock.patch("os.readlink", return_value="private/var"):
            self.assertFalse(self.mod.is_darwin_system_root_symlink(Path("/var")))

    def test_replace_target_rollback_preserves_bytes_and_readonly(self) -> None:
        target = self.tmp / "rollback" / "tech-lead.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        orig = b"original-bytes\n"
        target.write_bytes(orig)
        self.mod.set_readonly(target)

        with mock.patch("os.replace", side_effect=PermissionError("simulated failure")):
            with self.assertRaises(PermissionError):
                self.mod.replace_target(target, b"replacement\n")

        self.assertEqual(target.read_bytes(), orig)
        self.assertTrue(self.mod.is_readonly(os.lstat(target).st_mode))
        leftovers = [p for p in target.parent.iterdir() if p.name.startswith(".sync-tech-lead-")]
        self.assertEqual(leftovers, [])


if __name__ == "__main__":
    unittest.main()
