#!/usr/bin/env python3
"""Cross-platform unit and filesystem tests for core/scripts/sync.py."""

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
SCRIPT_PATH = REPO_ROOT / "core" / "scripts" / "sync.py"
PACKAGED_TECH_LEAD_SOURCE = REPO_ROOT / "core" / "sources" / "tech-lead.md"


def load_module():
    spec = importlib.util.spec_from_file_location("gongyu_sync", SCRIPT_PATH)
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


class SyncTests(unittest.TestCase):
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

    def write_sources(
        self,
        home: Path,
        tech_lead_content: str | bytes | None = None,
    ) -> Path:
        tl_src = home / ".agents" / "sources" / "tech-lead.md"
        tl_src.parent.mkdir(parents=True, exist_ok=True)
        if tech_lead_content is None:
            tl_src.write_bytes(PACKAGED_TECH_LEAD_SOURCE.read_bytes())
        elif isinstance(tech_lead_content, bytes):
            tl_src.write_bytes(tech_lead_content)
        else:
            tl_src.write_text(tech_lead_content, encoding="utf-8", newline="\n")
        return tl_src

    def test_parse_tech_lead_source_valid_scalars_and_crlf(self) -> None:
        cases = [
            ("---\r\nname: tech-lead\r\ndescription: Plain description here.\r\n---\r\n\r\n# Body\r\n",
             ("tech-lead", "Plain description here.", "# Body\n")),
            ('---\nname: "tech-lead"\ndescription: "Quoted: value # ok"\n---\n# Body\n',
             ('"tech-lead"', '"Quoted: value # ok"', "# Body\n")),
            ('---\nname: "tech-lead"\ndescription: "Literal \\\\uD83D escape"\n---\n# Body\n',
             ('"tech-lead"', '"Literal \\\\uD83D escape"', "# Body\n")),
            ("---\nname: 'tech-lead'\ndescription: 'Owner''s Tech Lead'\n---\n# Body\n",
             ("'tech-lead'", "'Owner''s Tech Lead'", "# Body\n")),
        ]
        for idx, (raw, expected) in enumerate(cases):
            p = self.tmp / f"valid-{idx}.md"
            p.write_bytes(raw.encode("utf-8"))
            self.assertEqual(self.mod.parse_tech_lead_source(p), expected)

    def test_parse_tech_lead_source_rejects_unsupported_frontmatter(self) -> None:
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
            b'---\nname: tech-lead\ndescription: "\\uD83D\\uDE00"\n---\n# Body\n',
            b"---\nname: tech-lead\ndescription: ''\n---\n# Body\n",
            b"---\nname: tech-lead\ndescription: ok\x07\n---\n# Body\n",
        ]
        for idx, raw in enumerate(bad_cases):
            p = self.tmp / f"bad-{idx}.md"
            p.write_bytes(raw)
            with self.assertRaises(ValueError, msg=f"case {idx} should fail"):
                self.mod.parse_tech_lead_source(p)

    def test_renderers_and_codex_toml_roundtrip(self) -> None:
        body = '# Title\nTriple quotes """ and backslash \\ and tab\tand control\x01\r\n'
        claude = self.mod.render_claude("tech-lead", "Desc", body)
        self.assertNotIn("\ntools:", claude)
        self.assertIn(self.mod.TECH_LEAD_GENERATED_MARKER, claude)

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

        # Retired v0.3 global generated header recognized by retired helper, not as an active role output
        retired_global = f"<!-- {self.mod.RETIRED_GLOBAL_GENERATED_MARKER} — do not edit directly -->\n\n# Global\n".encode()
        self.assertTrue(self.mod.is_retired_global_generated(retired_global))
        self.assertTrue(self.mod.is_any_generated_or_retired_output(retired_global))
        self.assertFalse(self.mod.is_retired_global_generated(b"# Hand-edited AGENTS.md\n"))
        # Marker in body prose rejected
        prose = f"---\nname: tech-lead\ndescription: Desc\n---\n# Heading\n<!-- {self.mod.TECH_LEAD_GENERATED_MARKER} — do not edit directly -->\n"
        self.assertFalse(self.mod.is_generated_file("claude", prose.encode()))
        # Former v0.2.0 marker rejected (zero legacy overwrite compatibility)
        old_v020 = "---\nname: tech-lead\ndescription: Desc\n---\n<!-- GENERATED from ~/.agents/sources/tech-lead.md by sync-tech-lead.py — do not edit directly -->\n# Body\n"
        self.assertFalse(self.mod.is_generated_file("claude", old_v020.encode()))
        # Extra TOML key rejected for Codex
        extra_toml = self.mod.render_codex(body) + 'extra_key = "nope"\n'
        self.assertFalse(self.mod.is_generated_file("codex", extra_toml.encode()))

    def test_full_lifecycle_composition_and_readonly_update(self) -> None:
        home = self.tmp / "home-lifecycle"
        tl_src = self.write_sources(home)
        # Pre-existing user global AGENTS.md must remain completely untouched by sync.py (Option 2A)
        user_agents = home / ".agents/AGENTS.md"
        user_agents.write_text("# Owner personal global rules\n", encoding="utf-8", newline="\n")

        rc, out, _ = self.run_cli("--home", str(home), "--plan")
        self.assertEqual(rc, 0, out)
        self.assertEqual(out.count("[create]"), 4)

        rc, out, _ = self.run_cli("--home", str(home), "--check")
        self.assertEqual(rc, 1)
        self.assertEqual(out.count("[missing]"), 4)

        rc, out, _ = self.run_cli("--home", str(home))
        self.assertEqual(rc, 0, out)
        self.assertEqual(out.count("[updated]"), 4)
        self.assertEqual(user_agents.read_text(encoding="utf-8"), "# Owner personal global rules\n")

        targets = [
            home / ".claude/agents/tech-lead.md",
            home / ".gemini/config/agents/tech-lead.md",
            home / ".codex/tech-lead.config.toml",
            home / ".copilot/agents/tech-lead.agent.md",
        ]
        for t in targets:
            self.assertTrue(t.is_file())
            mode = os.lstat(t).st_mode
            self.assertTrue(self.mod.is_readonly(mode), f"{t} should be read-only")
            if os.name != "nt":
                self.assertEqual(stat.S_IMODE(mode), 0o400, f"{t} must be owner-read-only 0400 on POSIX")

        # Idempotent rerun
        rc, out, _ = self.run_cli("--home", str(home))
        self.assertEqual(rc, 0)
        self.assertEqual(out.count("[unchanged]"), 4)

        # Add local tech-lead overlay (including 4-space indented code block to verify indentation preservation)
        local_dir = home / ".agents/local"
        local_dir.mkdir(parents=True, exist_ok=True)
        tl_overlay = local_dir / "tech-lead.md"
        tl_overlay.write_text("    indented_code_line()\n\n# Machine-Local Tech Lead Bindings\n\n- Primary lead: claude (n=4).\n", encoding="utf-8", newline="\n")
        if os.name != "nt":
            os.chmod(tl_overlay, 0o600)

        rc, out, _ = self.run_cli("--home", str(home), "--plan")
        self.assertEqual(rc, 0)
        self.assertEqual(out.count("[update]"), 4)

        rc, out, _ = self.run_cli("--home", str(home))
        self.assertEqual(rc, 0, out)
        self.assertEqual(out.count("[updated]"), 4)

        for tl_target in targets:
            text = tl_target.read_text(encoding="utf-8")
            self.assertIn("    indented_code_line()\n", text)
            self.assertIn("Primary lead: claude (n=4).", text)

        # Updating upstream source preserves local overlay automatically
        tl_src.write_text(tl_src.read_text(encoding="utf-8") + "\n<!-- upstream tl v2 -->\n", encoding="utf-8", newline="\n")
        rc, out, _ = self.run_cli("--home", str(home))
        self.assertEqual(rc, 0, out)
        self.assertEqual(out.count("[updated]"), 4)
        self.assertIn("upstream tl v2", (home / ".claude/agents/tech-lead.md").read_text(encoding="utf-8"))
        self.assertIn("Primary lead: claude (n=4).", (home / ".claude/agents/tech-lead.md").read_text(encoding="utf-8"))
        self.assertEqual(user_agents.read_text(encoding="utf-8"), "# Owner personal global rules\n")

        rc, out, _ = self.run_cli("--home", str(home), "--check")
        self.assertEqual(rc, 0, out)
        self.assertEqual(out.count("[ok]"), 4)

    def test_unmanaged_target_and_bom_local_overlay_rejected(self) -> None:
        home = self.tmp / "home-unmanaged"
        self.write_sources(home)
        claude_tl = home / ".claude/agents/tech-lead.md"
        claude_tl.parent.mkdir(parents=True, exist_ok=True)
        claude_tl.write_text("# Hand-edited tech-lead.md\n", encoding="utf-8", newline="\n")

        rc, out, _ = self.run_cli("--home", str(home), "--only", "claude,agy")
        self.assertEqual(rc, 1)
        self.assertIn("independent file", out)
        self.assertEqual(claude_tl.read_text(encoding="utf-8"), "# Hand-edited tech-lead.md\n")
        self.assertFalse((home / ".gemini").exists())
        claude_tl.unlink()

        # Unknown --only global target is cleanly rejected in v0.4.0
        rc, _, err = self.run_cli("--home", str(home), "--only", "global", "--plan")
        self.assertEqual(rc, 2)
        self.assertIn("unknown target", err)

        # BOM in local/tech-lead.md fails preflight cleanly without silently dropping overlay
        loc = home / ".agents/local/tech-lead.md"
        loc.parent.mkdir(parents=True, exist_ok=True)
        loc.write_bytes(b"\xef\xbb\xbf# Machine-Local Tech Lead Bindings\n")
        rc, out, _ = self.run_cli("--home", str(home), "--only", "claude", "--plan")
        self.assertEqual(rc, 1)
        self.assertIn("UTF-8 BOM", out)

    def test_agy_workspace_shadow_and_alternate_definitions_rejected(self) -> None:
        home = self.tmp / "home-shadow"
        self.write_sources(home)

        flat = home / ".agents/agents/tech-lead.md"
        flat.parent.mkdir(parents=True, exist_ok=True)
        flat.write_text("# shadow\n", encoding="utf-8")
        rc, out, _ = self.run_cli("--home", str(home), "--only", "agy,claude")
        self.assertEqual(rc, 1)
        self.assertIn("shadows agy", out)
        self.assertFalse((home / ".claude").exists())
        flat.unlink()

        nested = home / ".agents/agents/tech-lead/agent.md"
        nested.parent.mkdir(parents=True, exist_ok=True)
        nested.write_text("# shadow\n", encoding="utf-8")
        rc, out, _ = self.run_cli("--home", str(home), "--only", "agy", "--plan")
        self.assertEqual(rc, 1)
        self.assertIn("shadows agy", out)
        nested.unlink()

        alt_agy = home / ".gemini/config/agents/tech-lead/agent.md"
        alt_agy.parent.mkdir(parents=True, exist_ok=True)
        alt_agy.write_text("# alt\n", encoding="utf-8")
        rc, out, _ = self.run_cli("--home", str(home), "--only", "agy", "--plan")
        self.assertEqual(rc, 1)
        self.assertIn("alternate Antigravity agent definition", out)

        alt_cop = home / ".copilot/agents/tech-lead.md"
        alt_cop.parent.mkdir(parents=True, exist_ok=True)
        alt_cop.write_text("# alt copilot\n", encoding="utf-8")
        rc, out, _ = self.run_cli("--home", str(home), "--only", "copilot", "--plan")
        self.assertEqual(rc, 1)
        self.assertIn("alternate Copilot agent definition", out)

    def test_copilot_home_validation_and_target_isolation(self) -> None:
        home = self.tmp / "home-copilot"
        self.write_sources(home)

        rc, _, err = self.run_cli("--home", str(home), "--only", "copilot", "--copilot-home", "relative/dir", "--plan")
        self.assertEqual(rc, 2)
        self.assertIn("absolute path without '~'", err)

        rc, _, err = self.run_cli("--home", str(home), "--only", "copilot", "--copilot-home", "~/.copilot", "--plan")
        self.assertEqual(rc, 2)
        self.assertIn("absolute path without '~'", err)

        # Invalid env COPILOT_HOME does not break --only claude
        rc, out, _ = self.run_cli(
            "--tech-lead-source", str(home / ".agents/sources/tech-lead.md"),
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
        tl_src = self.write_sources(home)

        sym = home / ".claude/agents/tech-lead.md"
        sym.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.symlink(tl_src, sym)
        except OSError:
            self.skipTest("symlink creation not permitted in this environment")
        rc, out, _ = self.run_cli("--home", str(home), "--only", "claude", "--plan")
        self.assertEqual(rc, 1)
        self.assertIn("destination is a symlink", out)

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
        leftovers = [p for p in target.parent.iterdir() if p.name.startswith(".sync-")]
        self.assertEqual(leftovers, [])

    def test_cross_family_overlay_overlap_and_home_boundary_rejected(self) -> None:
        home = self.tmp / "home-boundaries"
        self.write_sources(home)

        # Standalone --codex-home inside .agents/local is rejected (H2)
        rc, _, err = self.run_cli(
            "--home", str(home), "--only", "codex",
            "--codex-home", str(home / ".agents/local/codex"), "--plan",
        )
        self.assertEqual(rc, 2)
        self.assertIn("must not be inside", err)

        # Case-alias .Agents/codex is rejected on case-insensitive volumes (R2-H2)
        if self.mod.is_volume_case_insensitive(home):
            rc, _, err = self.run_cli(
                "--home", str(home), "--only", "codex",
                "--codex-home", str(home / ".Agents/codex"), "--plan",
            )
            self.assertEqual(rc, 2)
            self.assertIn("must not be inside", err)

        # Valid --codex-home at $HOME (containing .agents, matching ~ expansion) is allowed (R2-M10)
        rc, out, _ = self.run_cli(
            "--home", str(home), "--only", "codex",
            "--codex-home", str(home), "--plan",
        )
        self.assertEqual(rc, 0, out)
        self.assertIn("[create] codex:", out)

        # --home below symlink/junction ancestor is rejected (H2)
        real_parent = self.tmp / "real-home-parent"
        (real_parent / "leaf").mkdir(parents=True)
        link_parent = self.tmp / "linked-home-parent"
        if os.name == "nt":
            cp = subprocess.run(["cmd", "/c", "mklink", "/J", str(link_parent), str(real_parent)], capture_output=True, text=True, check=False)
            if cp.returncode != 0:
                self.skipTest(f"junction creation failed: {cp.stderr}")
        else:
            os.symlink(real_parent, link_parent)
        self.write_sources(real_parent / "leaf")
        rc, out, _ = self.run_cli("--home", str(link_parent / "leaf"), "--only", "claude", "--plan")
        self.assertEqual(rc, 1)
        self.assertIn("unsafe ancestor", out)

        # Cross-family overlay overlap: local/tech-lead.md symlinked to .claude/agents/tech-lead.md rejected EVEN under --only agy
        claude_tl = home / ".claude/agents/tech-lead.md"
        claude_tl.parent.mkdir(parents=True, exist_ok=True)
        claude_tl.write_text("# temp\n", encoding="utf-8")
        tl_loc = home / ".agents/local/tech-lead.md"
        tl_loc.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.symlink(claude_tl, tl_loc)
        except OSError:
            self.skipTest("symlink creation not permitted in this environment")
        rc, out, _ = self.run_cli("--home", str(home), "--only", "agy", "--plan")
        self.assertEqual(rc, 1)
        self.assertIn("managed core or generated output", out)
        rc, out, _ = self.run_cli("--home", str(home), "--only", "agy,claude", "--plan")
        self.assertEqual(rc, 1)
        self.assertIn("managed core or generated output", out)

        # Generated or retired v0.2/v0.3 outputs in former homes rejected by content
        custom_cop = self.tmp / "former-custom-copilot"
        custom_cop.mkdir()
        tl_loc.unlink()
        claude_tl.unlink()
        rc, out, _ = self.run_cli("--home", str(home), "--only", "copilot", "--copilot-home", str(custom_cop))
        self.assertEqual(rc, 0, out)
        os.symlink(custom_cop / "agents/tech-lead.agent.md", tl_loc)
        rc, out, _ = self.run_cli("--home", str(home), "--only", "claude", "--plan")
        self.assertEqual(rc, 1)
        self.assertIn("must not reference a generated output", out)
        tl_loc.unlink()

        retired_cop = self.tmp / "retired-former-copilot" / "agents" / "tech-lead.agent.md"
        retired_cop.parent.mkdir(parents=True, exist_ok=True)
        retired_cop_bytes = (
            "---\nname: tech-lead\ndescription: Retired\ndisable-model-invocation: true\n---\n"
            "<!-- GENERATED from ~/.agents/sources/tech-lead.md by sync-tech-lead.py — do not edit directly -->\n"
            "# Role-only binding SECRET_ROLE_ONLY\n"
        ).encode("utf-8")
        retired_cop.write_bytes(retired_cop_bytes)
        self.assertFalse(self.mod.is_generated_file("copilot", retired_cop_bytes))
        self.assertTrue(self.mod.is_any_generated_or_retired_output(retired_cop_bytes))
        os.symlink(retired_cop, tl_loc)
        rc, out, _ = self.run_cli("--home", str(home), "--only", "claude", "--plan")
        self.assertEqual(rc, 1)
        self.assertIn("must not reference a generated output", out)
        tl_loc.unlink()

        retired_codex = self.tmp / "retired-former-codex" / "tech-lead.config.toml"
        retired_codex.parent.mkdir(parents=True, exist_ok=True)
        retired_codex_bytes = (
            "# GENERATED from ~/.agents/sources/tech-lead.md by sync-tech-lead.py — do not edit directly\n"
            'developer_instructions = """\n# Role-only\n"""\n'
        ).encode("utf-8")
        retired_codex.write_bytes(retired_codex_bytes)
        self.assertFalse(self.mod.is_generated_file("codex", retired_codex_bytes))
        os.symlink(retired_codex, tl_loc)
        rc, out, _ = self.run_cli("--home", str(home), "--only", "claude", "--plan")
        self.assertEqual(rc, 1)
        self.assertIn("must not reference a generated output", out)
        tl_loc.unlink()

        retired_agents = self.tmp / "retired-v03-agents.md"
        retired_agents.write_text(
            "<!-- GENERATED from ~/.agents/sources/global.md by sync.py — do not edit directly -->\n\n# Old global\n",
            encoding="utf-8",
        )
        os.symlink(retired_agents, tl_loc)
        rc, out, _ = self.run_cli("--home", str(home), "--only", "claude", "--plan")
        self.assertEqual(rc, 1)
        self.assertIn("must not reference a generated output", out)
        tl_loc.unlink()

        # Unresolvable unselected CODEX_HOME does not break --only agy (Path identity + isolated default home)
        real_expand = Path.expanduser
        injected = {"hit": False}

        def flaky_expand(self_p: Path) -> Path:
            if self_p == Path("~baduser/codex"):
                injected["hit"] = True
                raise RuntimeError("cannot expand")
            return real_expand(self_p)

        with (
            mock.patch.object(Path, "home", return_value=home),
            mock.patch.object(Path, "expanduser", autospec=True, side_effect=flaky_expand),
        ):
            rc, out, err = self.run_cli(
                "--tech-lead-source", str(home / ".agents/sources/tech-lead.md"),
                "--tech-lead-local", str(home / ".agents/local/tech-lead.md"),
                "--only", "agy", "--plan",
                env_overrides={"CODEX_HOME": "~baduser/codex", "COPILOT_HOME": None},
            )
            self.assertTrue(injected["hit"], "CODEX_HOME expansion fault was never triggered")
            self.assertEqual(rc, 0, f"agy plan failed despite excluded CODEX_HOME error: {out} {err}")
            self.assertIn("agy:", out)

    def test_persistent_readonly_failure_leaves_target_untouched(self) -> None:
        target = self.tmp / "rollback-ro" / "tech-lead.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        orig = b"original-bytes\n"
        target.write_bytes(orig)
        self.mod.set_readonly(target)

        # Persistent set_readonly denial fails on tmp_path BEFORE target is unlocked or replaced (R2-M9).
        with mock.patch.object(self.mod, "set_readonly", side_effect=PermissionError("persistent denial")):
            with self.assertRaises(PermissionError):
                self.mod.replace_target(target, b"replacement\n")

        self.assertEqual(target.read_bytes(), orig)
        self.assertTrue(self.mod.is_readonly(os.lstat(target).st_mode))
        leftovers = [p for p in target.parent.iterdir() if p.name.startswith(".sync-")]
        self.assertEqual(leftovers, [])

    def test_reserved_global_paths_and_combined_plan_alt_collisions(self) -> None:
        home = self.tmp / "reserved-collisions"
        self.write_sources(home)

        # M1: Custom CODEX_HOME or COPILOT_HOME must never turn a reserved global instruction file into a directory
        for bad_args in (
            ("--only", "codex", "--codex-home", str(home / ".claude/CLAUDE.md")),
            ("--only", "codex", "--codex-home", str(home / ".claude/CLAUDE.md/nested")),
            ("--only", "copilot", "--copilot-home", str(home / ".codex/AGENTS.md")),
            ("--only", "copilot", "--copilot-home", str(home / ".gemini/AGENTS.md")),
        ):
            rc, out, err = self.run_cli("--home", str(home), *bad_args, "--plan")
            self.assertEqual(rc, 2, f"{bad_args} must fail destination validation: {out} {err}")
            self.assertIn("reserved global instruction path", err)

        # Cross-home reserved global checks (both joint selection and scoped single-harness selection with excluded custom home)
        custom_cop = self.tmp / "custom-cop-m1"
        custom_cod = self.tmp / "custom-cod-m1"
        for scoped_args in (
            ("--only", "codex,copilot", "--copilot-home", str(custom_cop), "--codex-home", str(custom_cop / "copilot-instructions.md")),
            ("--only", "codex", "--copilot-home", str(custom_cop), "--codex-home", str(custom_cop / "copilot-instructions.md")),
            ("--only", "copilot", "--codex-home", str(custom_cod), "--copilot-home", str(custom_cod / "AGENTS.md")),
        ):
            rc, out, err = self.run_cli("--home", str(home), *scoped_args, "--plan")
            self.assertEqual(rc, 2, f"cross-home reserved global path must fail ({scoped_args}): {out} {err}")
            self.assertIn("reserved global instruction path", err)

        # Env-driven scoped single-harness checks (excluded harness home provided only via env var)
        with mock.patch.object(Path, "home", return_value=home):
            rc, out, err = self.run_cli(
                "--only", "codex", "--plan",
                env_overrides={
                    "COPILOT_HOME": str(custom_cop),
                    "CODEX_HOME": str(custom_cop / "copilot-instructions.md"),
                },
            )
            self.assertEqual(rc, 2, f"env scoped codex inside excluded COPILOT_HOME/copilot-instructions.md must fail: {out} {err}")
            self.assertIn("reserved global instruction path", err)

            rc, out, err = self.run_cli(
                "--only", "copilot", "--plan",
                env_overrides={
                    "CODEX_HOME": str(custom_cod),
                    "COPILOT_HOME": str(custom_cod / "AGENTS.md"),
                },
            )
            self.assertEqual(rc, 2, f"env scoped copilot inside excluded CODEX_HOME/AGENTS.md must fail: {out} {err}")
            self.assertIn("reserved global instruction path", err)

        # M2: Fresh home with COPILOT_HOME=$HOME/.claude must abort claude,copilot BEFORE creating either role
        rc, out, _ = self.run_cli(
            "--home", str(home), "--only", "claude,copilot",
            "--copilot-home", str(home / ".claude"),
            "--plan",
        )
        self.assertEqual(rc, 1, f"combined claude,copilot with COPILOT_HOME=~/.claude must conflict: {out}")
        self.assertIn("alternate Copilot agent definition", out)
        rc, out, _ = self.run_cli(
            "--home", str(home), "--only", "claude,copilot",
            "--copilot-home", str(home / ".claude"),
        )
        self.assertEqual(rc, 1, out)
        self.assertFalse((home / ".claude/agents/tech-lead.md").exists())
        self.assertFalse((home / ".claude/agents/tech-lead.agent.md").exists())


if __name__ == "__main__":
    unittest.main()
