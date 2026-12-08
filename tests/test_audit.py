#!/usr/bin/env python3
"""Cross-platform read-only unit and filesystem tests for core/scripts/audit.py."""

from __future__ import annotations

import importlib.util
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
AUDIT_PATH = REPO_ROOT / "core" / "scripts" / "audit.py"
SYNC_PATH = REPO_ROOT / "core" / "scripts" / "sync.py"

VALID_TECH_LEAD_LOCAL = """# Machine-Local Tech Lead Bindings

## Active Matrix

- **Primary Tech Lead**: `claude` · `real-model-1`

| Agent · model | Use | Status | n | Basis |
| --- | --- | --- | --- | --- |
| `claude` · `real-model-1` (`high`) | Tech Lead carrier | `assigned` | 0 | Verified locally |
"""


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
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


class AuditTests(unittest.TestCase):
    def setUp(self) -> None:
        self.audit = load_module("gongyu_audit", AUDIT_PATH)
        self.sync = load_module("gongyu_sync_for_audit", SYNC_PATH)
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name).resolve()

    def tearDown(self) -> None:
        make_writable_tree(self.tmp)
        self._tmp.cleanup()

    def run_audit_cli(self, *args: str, env_overrides: dict[str, str | None] | None = None) -> tuple[int, dict | str, str]:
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
                    rc = self.audit.main(list(args))
                except SystemExit as exc:
                    rc = exc.code if isinstance(exc.code, int) else 1
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        out = stdout.getvalue()
        if "--json" in args and out.strip():
            return rc, json.loads(out), stderr.getvalue()
        return rc, out, stderr.getvalue()

    def create_symlink_or_skip(self, src: Path, dst: Path, target_is_directory: bool = False) -> None:
        try:
            os.symlink(src, dst, target_is_directory=target_is_directory)
        except OSError as exc:
            if isinstance(exc, PermissionError) or getattr(exc, "winerror", None) == 1314:
                self.skipTest("symlink creation not permitted in this environment")
            raise

    def populate_converged_home(self, home: Path) -> None:
        agents = home / ".agents"
        for rel in self.audit.UPSTREAM_CORE_FILES:
            src = REPO_ROOT / "core" / rel
            dst = agents / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(src.read_bytes())
            if rel in self.audit.EXECUTABLE_CORE_FILES and os.name != "nt":
                os.chmod(dst, 0o755)
        (agents / "local/runs").mkdir(parents=True, exist_ok=True)
        (agents / "local/dispatch-log.md").write_text("# Dispatch Log\n", encoding="utf-8", newline="\n")
        (agents / "local/tech-lead.md").write_text(
            VALID_TECH_LEAD_LOCAL + "\n<!-- SECRET_MARKER_NEVER_LEAK -->\n",
            encoding="utf-8",
            newline="\n",
        )
        # User-owned global files and third-party skills (e.g. from personal dotfiles) must coexist cleanly (Option 2A)
        (agents / "AGENTS.md").write_text("# Personal global instructions\n", encoding="utf-8", newline="\n")
        (agents / "skills/maintain-local-ai-tools").mkdir(parents=True, exist_ok=True)
        (agents / "skills/maintain-local-ai-tools/SKILL.md").write_text("# Third-party skill\n", encoding="utf-8", newline="\n")

        rc = self.sync.main(["--home", str(home), "--only", "claude,codex"])
        self.assertEqual(rc, 0)

        (home / ".claude").mkdir(parents=True, exist_ok=True)
        (home / ".claude/CLAUDE.md").write_text("# Personal Claude instructions\n", encoding="utf-8", newline="\n")
        (home / ".claude/skills").mkdir(parents=True, exist_ok=True)
        for skill in self.audit.CORE_SKILLS:
            self.create_symlink_or_skip(agents / "skills" / skill, home / ".claude/skills" / skill, target_is_directory=True)
        (home / ".codex").mkdir(parents=True, exist_ok=True)
        (home / ".codex/AGENTS.md").write_text("# Personal Codex instructions\n", encoding="utf-8", newline="\n")

    def test_fresh_host_and_documented_cli_writes_zero_bytecode(self) -> None:
        home = self.tmp / "fresh"
        home.mkdir()
        # Copy scripts into an isolated temp checkout-like folder to test zero __pycache__ writes without -B (M7).
        iso_scripts = self.tmp / "iso-scripts"
        iso_scripts.mkdir()
        shutil.copy2(SYNC_PATH, iso_scripts / "sync.py")
        shutil.copy2(AUDIT_PATH, iso_scripts / "audit.py")
        proc = subprocess.run(
            [
                sys.executable,
                str(iso_scripts / "audit.py"),
                "--repo", str(REPO_ROOT),
                "--home", str(home),
                "--harnesses", "claude,codex",
                "--skip-herdr",
                "--json",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["summary"]["state"], "fresh")
        self.assertFalse(data["summary"]["converged"])
        self.assertNotIn("mise", data["clis"])
        self.assertNotIn("chezmoi", data["clis"])
        self.assertEqual(list(home.iterdir()), [])
        self.assertFalse((iso_scripts / "__pycache__").exists(), "audit.py must not write __pycache__")

        # Auto-detect with 0 installed harnesses must succeed (non-strict) without calling sync.py on empty target list
        with mock.patch("shutil.which", return_value=None):
            rc_zero, data_zero, _ = self.run_audit_cli(
                "--repo", str(REPO_ROOT), "--home", str(home), "--skip-herdr", "--json",
            )
            self.assertEqual(rc_zero, 0)
            assert isinstance(data_zero, dict)
            self.assertEqual(data_zero["selection"]["harnesses"], [])
            self.assertEqual(data_zero["generated"], [])
            self.assertEqual(data_zero["summary"]["state"], "fresh")

        rc_strict, _, _ = self.run_audit_cli(
            "--repo", str(REPO_ROOT), "--home", str(home),
            "--harnesses", "claude,codex", "--skip-herdr", "--strict", "--json",
        )
        self.assertEqual(rc_strict, 1)

    def test_converged_unverified_onboarding_update_and_privacy(self) -> None:
        home = self.tmp / "converged"
        self.populate_converged_home(home)

        rc, data, _ = self.run_audit_cli(
            "--repo", str(REPO_ROOT), "--home", str(home),
            "--harnesses", "claude,codex", "--skip-herdr", "--strict", "--json",
        )
        self.assertEqual(rc, 0, data)
        assert isinstance(data, dict)
        self.assertEqual(data["summary"]["state"], "converged")
        self.assertTrue(data["summary"]["converged"])
        dumped = json.dumps(data)
        self.assertNotIn("SECRET_MARKER_NEVER_LEAK", dumped)
        self.assertNotIn("real-model-1", dumped)

        # Running without --repo from an installed location returns unverified and fails --strict (M8).
        installed_audit = home / ".agents/scripts/audit.py"
        proc_unv = subprocess.run(
            [
                sys.executable, str(installed_audit),
                "--home", str(home), "--harnesses", "claude,codex",
                "--skip-herdr", "--strict", "--json",
            ],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(proc_unv.returncode, 1)
        unv_data = json.loads(proc_unv.stdout)
        self.assertEqual(unv_data["summary"]["state"], "unverified")

        # Minimal unusable Tech Lead overlay (# TODO) fails onboarding (M14).
        tl_local = home / ".agents/local/tech-lead.md"
        tl_local.write_text("# TODO\n", encoding="utf-8", newline="\n")
        self.assertEqual(self.sync.main(["--home", str(home), "--only", "claude,codex"]), 0)
        rc, data, _ = self.run_audit_cli(
            "--repo", str(REPO_ROOT), "--home", str(home),
            "--harnesses", "claude,codex", "--skip-herdr", "--strict", "--json",
        )
        self.assertEqual(rc, 1)
        assert isinstance(data, dict)
        self.assertEqual(data["summary"]["state"], "needs-onboarding")
        self.assertEqual(data["local_overlays"]["tech_lead"]["status"], "incomplete-bindings")

        # Unresolved placeholder -> needs-onboarding.
        tl_local.write_text(VALID_TECH_LEAD_LOCAL.replace("real-model-1", "<claude-lead-model>"), encoding="utf-8", newline="\n")
        self.assertEqual(self.sync.main(["--home", str(home), "--only", "claude,codex"]), 0)
        rc, data, _ = self.run_audit_cli(
            "--repo", str(REPO_ROOT), "--home", str(home),
            "--harnesses", "claude,codex", "--skip-herdr", "--strict", "--json",
        )
        self.assertEqual(rc, 1)
        assert isinstance(data, dict)
        self.assertEqual(data["summary"]["state"], "needs-onboarding")
        self.assertIn("<claude-lead-model>", data["local_overlays"]["tech_lead"]["placeholders"])

        # Restore valid overlay; outdated upstream file -> needs-update.
        tl_local.write_text(VALID_TECH_LEAD_LOCAL, encoding="utf-8", newline="\n")
        self.assertEqual(self.sync.main(["--home", str(home), "--only", "claude,codex"]), 0)
        skill = home / ".agents/skills/dispatch-brief/SKILL.md"
        skill.write_text("# outdated skill\n", encoding="utf-8", newline="\n")
        rc, data, _ = self.run_audit_cli(
            "--repo", str(REPO_ROOT), "--home", str(home),
            "--harnesses", "claude,codex", "--skip-herdr", "--json",
        )
        assert isinstance(data, dict)
        self.assertEqual(data["summary"]["state"], "needs-update")

    def test_state_classification_edge_cases_and_scoping(self) -> None:
        # Core-less host with an independent claude role must be needs-migration, NOT fresh (M9).
        home_ind = self.tmp / "coreless-ind"
        (home_ind / ".claude/agents").mkdir(parents=True)
        (home_ind / ".claude/agents/tech-lead.md").write_text("# hand-written\n", encoding="utf-8")
        rc, data, _ = self.run_audit_cli(
            "--repo", str(REPO_ROOT), "--home", str(home_ind),
            "--harnesses", "claude", "--skip-herdr", "--json",
        )
        self.assertEqual(rc, 0)
        assert isinstance(data, dict)
        self.assertEqual(data["summary"]["state"], "needs-migration")

        # Missing global source must NOT mask a malformed tech-lead source (M9), and invalid scalar must NOT leak (H4).
        home_bad_tl = self.tmp / "missing-g-bad-tl"
        (home_bad_tl / ".agents/sources").mkdir(parents=True)
        (home_bad_tl / ".agents/sources/tech-lead.md").write_text(
            "---\nname: tech-lead\ndescription: SECRET_SCALAR_42: bad\n---\n# Body\n",
            encoding="utf-8",
        )
        rc, data, _ = self.run_audit_cli(
            "--repo", str(REPO_ROOT), "--home", str(home_bad_tl),
            "--harnesses", "claude", "--skip-herdr", "--json",
        )
        assert isinstance(data, dict)
        self.assertEqual(data["summary"]["state"], "conflict")
        self.assertNotIn("SECRET_SCALAR_42", json.dumps(data))

        # Excluded harness env (relative COPILOT_HOME) must NOT break claude-only audit; --skip-herdr omits Herdr CLIs (M11).
        rc, data, _ = self.run_audit_cli(
            "--repo", str(REPO_ROOT), "--home", str(home_ind),
            "--harnesses", "claude", "--skip-herdr", "--json",
            env_overrides={"COPILOT_HOME": "relative/bad"},
        )
        self.assertEqual(rc, 0)
        assert isinstance(data, dict)
        self.assertNotIn("hc", data["clis"])
        self.assertNotIn("herdr-app", data["clis"])
        self.assertNotIn("sh.exe", data["clis"])
        self.assertIsNone(data["host"]["effective_copilot_home"])

        # Wrong-target skill symlink classifies as conflict, NOT needs-update (M9).
        home_wt = self.tmp / "wrong-target"
        self.populate_converged_home(home_wt)
        other_dir = home_wt / "other-skill"
        other_dir.mkdir()
        (home_wt / ".claude/skills/dispatch-brief").unlink()
        self.create_symlink_or_skip(other_dir, home_wt / ".claude/skills/dispatch-brief", target_is_directory=True)
        rc, data, _ = self.run_audit_cli(
            "--repo", str(REPO_ROOT), "--home", str(home_wt),
            "--harnesses", "claude,codex", "--skip-herdr", "--json",
        )
        assert isinstance(data, dict)
        self.assertEqual(data["links"][0]["status"], "wrong-target")
        self.assertEqual(data["summary"]["state"], "conflict")

    def test_v010_and_v020_migration_detection_and_linked_scripts_dir_conflict(self) -> None:
        home = self.tmp / "migrate"
        (home / ".agents/agents").mkdir(parents=True)
        (home / ".agents/agents/tech-lead.md").write_text("# old v0.1.0\n", encoding="utf-8")
        (home / ".agents/scripts").mkdir(parents=True)
        (home / ".agents/scripts/sync-tech-lead.py").write_text("# old v0.2.0\n", encoding="utf-8")
        (home / ".agents/sources").mkdir(parents=True)
        (home / ".agents/sources/global.md").write_text("# old v0.3.0 global source\n", encoding="utf-8")
        (home / ".agents/AGENTS.md").write_text(
            "<!-- GENERATED from ~/.agents/sources/global.md by sync.py — do not edit directly -->\n\n# old v0.3.0\n",
            encoding="utf-8",
        )

        rc, data, _ = self.run_audit_cli(
            "--repo", str(REPO_ROOT), "--home", str(home),
            "--harnesses", "claude,agy", "--skip-herdr", "--json",
        )
        self.assertEqual(rc, 0)
        assert isinstance(data, dict)
        self.assertEqual(data["summary"]["state"], "needs-migration")
        kinds = {item["kind"] for item in data["deprecated_and_shadows"]}
        self.assertIn("v0.1.0-source-shadow", kinds)
        self.assertIn("v0.2.0-script", kinds)
        advisory_kinds = {item["kind"] for item in data["handoff_advisories"]}
        self.assertIn("v0.3.0-global-source", advisory_kinds)
        self.assertIn("v0.3.0-generated-agents-md", advisory_kinds)

        # User-owned ~/.agents/AGENTS.md (without retired v0.3.0 marker) must NOT emit a handoff advisory
        (home / ".agents/AGENTS.md").write_text("# My personal AGENTS.md\n", encoding="utf-8")
        rc, data, _ = self.run_audit_cli(
            "--repo", str(REPO_ROOT), "--home", str(home),
            "--harnesses", "claude,agy", "--skip-herdr", "--json",
        )
        assert isinstance(data, dict)
        advisory_kinds2 = {item["kind"] for item in data["handoff_advisories"]}
        self.assertNotIn("v0.3.0-generated-agents-md", advisory_kinds2)

        # Linked scripts/ ancestor under ~/.agents/ must fail upstream core audit as conflict (H2).
        home_sym = self.tmp / "linked-scripts"
        ext_scripts = self.tmp / "ext-scripts"
        ext_scripts.mkdir()
        shutil.copy2(SYNC_PATH, ext_scripts / "sync.py")
        shutil.copy2(AUDIT_PATH, ext_scripts / "audit.py")
        (home_sym / ".agents").mkdir(parents=True)
        self.create_symlink_or_skip(ext_scripts, home_sym / ".agents/scripts", target_is_directory=True)
        rc, data, _ = self.run_audit_cli(
            "--repo", str(REPO_ROOT), "--home", str(home_sym),
            "--harnesses", "claude", "--skip-herdr", "--json",
        )
        assert isinstance(data, dict)
        self.assertEqual(data["summary"]["state"], "conflict")

    def test_herdr_safety_starters_programs_json_and_privacy(self) -> None:
        home = self.tmp / "herdr-unsafe"
        if os.name == "nt":
            tdir = home / "AppData/Roaming/herdr-core/templates"
        else:
            tdir = home / ".config/herdr-core/templates"
        tdir.mkdir(parents=True)
        # Flagged template with synthetic private model ID in filename -> must NOT appear in JSON (H4).
        (tdir / "copilot-secret-model-99-high.md").write_text(
            '---\nname: copilot-secret-model-99-high\ndescription: test\ncommand: copilot --allow-tool="shell(hc send:*)"\n---\n',
            encoding="utf-8",
        )
        # Copy all 4 shipped starter templates unchanged -> all 4 must trigger unresolved-placeholders (M13).
        for starter in sorted((REPO_ROOT / "herdr/templates").glob("*.md.template")):
            shutil.copy2(starter, tdir / starter.name.replace(".template", ""))
        # programs.json with wildcard hc send:* -> must trigger wildcard-hc-send (H3).
        pjson = home / ".config/herdr-app/programs.json"
        pjson.parent.mkdir(parents=True)
        pjson.write_text(
            json.dumps({"programs": {"bad": {"run": ["copilot", "--allow-tool=shell(hc send:*)"]}}}),
            encoding="utf-8",
        )
        herdr_gui_which = lambda cmd: f"/fake/{cmd}" if cmd in ("hc", "herdr-app") else None
        with mock.patch("shutil.which", side_effect=herdr_gui_which):
            rc, data, _ = self.run_audit_cli(
                "--repo", str(REPO_ROOT), "--home", str(home),
                "--harnesses", "copilot", "--json",
            )
            assert isinstance(data, dict)
            self.assertEqual(data["summary"]["state"], "conflict")
            dumped = json.dumps(data)
            self.assertNotIn("secret-model-99", dumped)
            issues = data["herdr"]["issues"]
            kinds = [i["kind"] for i in issues]
            self.assertGreaterEqual(kinds.count("wildcard-hc-send"), 2)
            self.assertGreaterEqual(kinds.count("unresolved-placeholders"), 4)

            # Unreadable/broken symlink template on otherwise converged home must block converged (H3).
            home_conv = self.tmp / "herdr-unreadable"
            self.populate_converged_home(home_conv)
            if os.name == "nt":
                tdir2 = home_conv / "AppData/Roaming/herdr-core/templates"
            else:
                tdir2 = home_conv / ".config/herdr-core/templates"
            tdir2.mkdir(parents=True)
            self.create_symlink_or_skip(home_conv / "does-not-exist.md", tdir2 / "broken-model-high.md")
            rc, data, _ = self.run_audit_cli(
                "--repo", str(REPO_ROOT), "--home", str(home_conv),
                "--harnesses", "claude,codex", "--strict", "--json",
            )
            self.assertEqual(rc, 1)
            assert isinstance(data, dict)
            self.assertEqual(data["summary"]["state"], "conflict")
            self.assertNotIn("broken-model-high", json.dumps(data))

    def test_r2_privacy_active_herdr_scandir_worker_matrix_recovery_and_migrations(self) -> None:
        herdr_gui_which = lambda cmd: f"/fake/{cmd}" if cmd in ("hc", "herdr-app") else None
        with mock.patch("shutil.which", side_effect=herdr_gui_which):
            self._run_r2_privacy_and_migrations()

    def _run_r2_privacy_and_migrations(self) -> None:
        # 1. Privacy: custom <secret-private-token> in Herdr frontmatter & dangling overlay referent basename must not leak (R2-H4).
        home_priv = self.tmp / "priv-check"
        self.populate_converged_home(home_priv)
        if os.name == "nt":
            tdir = home_priv / "AppData/Roaming/herdr-core/templates"
        else:
            tdir = home_priv / ".config/herdr-core/templates"
        tdir.mkdir(parents=True)
        (tdir / "custom-tpl.md").write_text(
            "---\nname: <secret-private-token>\ndescription: ok\ncommand: claude\n---\n# Body\n",
            encoding="utf-8",
        )
        (home_priv / ".agents/local/tech-lead.md").unlink()
        self.create_symlink_or_skip(home_priv / "SECRET_REFERENT_BASENAME.md", home_priv / ".agents/local/tech-lead.md")
        rc, data, _ = self.run_audit_cli(
            "--repo", str(REPO_ROOT), "--home", str(home_priv),
            "--harnesses", "claude,codex", "--json",
        )
        assert isinstance(data, dict)
        dumped = json.dumps(data)
        self.assertNotIn("secret-private-token", dumped)
        self.assertNotIn("SECRET_REFERENT_BASENAME", dumped)

        # 2. Active Herdr fields vs body prose + unterminated frontmatter + scandir PermissionError (R2-M5, R2-M12).
        home_prose = self.tmp / "herdr-prose"
        self.populate_converged_home(home_prose)
        tdir_p = home_prose / ("AppData/Roaming/herdr-core/templates" if os.name == "nt" else ".config/herdr-core/templates")
        tdir_p.mkdir(parents=True)
        (tdir_p / "claude-real-high.md").write_text(
            "---\nname: claude-real-high\ndescription: Real worker\ncommand: claude --model real --effort high\n---\nNever use shell(hc send:*) or <effort> in frontmatter.\n",
            encoding="utf-8",
        )
        rc, data, _ = self.run_audit_cli(
            "--repo", str(REPO_ROOT), "--home", str(home_prose),
            "--harnesses", "claude,codex", "--strict", "--json",
        )
        self.assertEqual(rc, 0, data)

        (tdir_p / "unterminated.md").write_text("---\nname: <bad-name>\ncommand: claude\n", encoding="utf-8")
        rc, data, _ = self.run_audit_cli(
            "--repo", str(REPO_ROOT), "--home", str(home_prose),
            "--harnesses", "claude,codex", "--json",
        )
        assert isinstance(data, dict)
        self.assertEqual(data["summary"]["state"], "conflict")
        self.assertIn("malformed-template", [i["kind"] for i in data["herdr"]["issues"]])
        (tdir_p / "unterminated.md").unlink()

        with mock.patch("os.scandir", side_effect=PermissionError("denied")):
            rc, data, _ = self.run_audit_cli(
                "--repo", str(REPO_ROOT), "--home", str(home_prose),
                "--harnesses", "claude,codex", "--strict", "--json",
            )
            self.assertEqual(rc, 1)
            assert isinstance(data, dict)
            self.assertEqual(data["summary"]["state"], "conflict")

        # R4-H1: Retired v0.2.0 generated role in a former custom home symlinked into local/tech-lead.md must conflict
        retired_former = self.tmp / "former-retired-copilot" / "agents" / "tech-lead.agent.md"
        retired_former.parent.mkdir(parents=True, exist_ok=True)
        retired_former.write_text(
            "---\nname: tech-lead\ndescription: Old\ndisable-model-invocation: true\n---\n"
            "<!-- GENERATED from ~/.agents/sources/tech-lead.md by sync-tech-lead.py — do not edit directly -->\n"
            "# Private role binding\n",
            encoding="utf-8",
        )
        tl_loc_p = home_prose / ".agents/local/tech-lead.md"
        orig_tl_loc = tl_loc_p.read_text(encoding="utf-8")
        tl_loc_p.unlink()
        self.create_symlink_or_skip(retired_former, tl_loc_p)
        rc, data, _ = self.run_audit_cli(
            "--repo", str(REPO_ROOT), "--home", str(home_prose),
            "--harnesses", "claude,codex", "--skip-herdr", "--strict", "--json",
        )
        self.assertEqual(rc, 1)
        assert isinstance(data, dict)
        self.assertEqual(data["local_overlays"]["tech_lead"]["status"], "conflict")
        self.assertEqual(data["summary"]["state"], "conflict")
        tl_loc_p.unlink()
        tl_loc_p.write_text(orig_tl_loc, encoding="utf-8")

        # 3. Worker-only assigned matrix and two-model Codex (assigned reviewer, untested lead) fail onboarding (R3-M3 + R4-M2).
        tl_loc = home_prose / ".agents/local/tech-lead.md"
        two_model_cases = [
            # Missing declaration completely
            "# Bindings\n\n## Active Matrix\n\n| Agent · model | Use | Status | n | Basis |\n| --- | --- | --- | --- | --- |\n| `codex` · `m1` (`high`) | Independent reviewer for the Tech Lead | `assigned` | 3 | OK |\n",
            # Harness-only declaration without model
            "# Bindings\n\n## Active Matrix\n\n- **Primary Tech Lead**: `codex`\n\n| Agent · model | Use | Status | n | Basis |\n| --- | --- | --- | --- | --- |\n| `codex` · `codex-lead` (`high`) | Tech Lead carrier | `untested` | 0 | OK |\n| `codex` · `codex-reviewer` (`high`) | Reviewer | `assigned` | 2 | OK |\n",
            # Exact lead declared, but only reviewer is assigned while lead is untested
            "# Bindings\n\n## Active Matrix\n\n- **Primary Tech Lead**: `codex` · `codex-lead`\n\n| Agent · model | Use | Status | n | Basis |\n| --- | --- | --- | --- | --- |\n| `codex` · `codex-lead` (`high`) | Tech Lead carrier | `untested` | 0 | OK |\n| `codex` · `codex-reviewer` (`high`) | Reviewer | `assigned` | 2 | OK |\n",
            # Invalid harness prefix codex-other
            "# Bindings\n\n## Active Matrix\n\n- **Primary Tech Lead**: `codex-other` · `codex-reviewer`\n\n| Agent · model | Use | Status | n | Basis |\n| --- | --- | --- | --- | --- |\n| `codex` · `codex-reviewer` (`high`) | Reviewer | `assigned` | 2 | OK |\n",
            # Declaration placed outside Active Matrix in a retired section
            "# Bindings\n\n## Retired\n\n- **Primary Tech Lead**: `codex` · `codex-reviewer`\n\n## Active Matrix\n\n| Agent · model | Use | Status | n | Basis |\n| --- | --- | --- | --- | --- |\n| `codex` · `codex-reviewer` (`high`) | Reviewer | `assigned` | 2 | OK |\n",
            # R5-M1: Same model at two efforts (high lead untested, low reviewer assigned) with effort omitted
            "# Bindings\n\n## Active Matrix\n\n- **Primary Tech Lead**: `codex` · `same-model`\n\n| Agent · model | Use | Status | n | Basis |\n| --- | --- | --- | --- | --- |\n| `codex` · `same-model` (`high`) | Tech Lead carrier | `untested` | 0 | OK |\n| `codex` · `same-model` (`low`) | Reviewer | `assigned` | 2 | OK |\n",
            # R5-M1: Same model with explicit high effort declared while high is untested
            "# Bindings\n\n## Active Matrix\n\n- **Primary Tech Lead**: `codex` · `same-model` (`high`)\n\n| Agent · model | Use | Status | n | Basis |\n| --- | --- | --- | --- | --- |\n| `codex` · `same-model` (`high`) | Tech Lead carrier | `untested` | 0 | OK |\n| `codex` · `same-model` (`low`) | Reviewer | `assigned` | 2 | OK |\n",
            # R5-M2: Visible lead untested, former assigned row archived inside multiline HTML comment
            "# Bindings\n\n## Active Matrix\n\n- **Primary Tech Lead**: `codex` · `codex-lead`\n\n<!--\n| `codex` · `codex-lead` (`high`) | Tech Lead carrier | `assigned` | 4 | Archived |\n-->\n\n| Agent · model | Use | Status | n | Basis |\n| --- | --- | --- | --- | --- |\n| `codex` · `codex-lead` (`high`) | Tech Lead carrier | `untested` | 0 | OK |\n",
            # R5-M2: Fenced example Active Matrix row must not count as active
            "# Bindings\n\n## Active Matrix\n\n- **Primary Tech Lead**: `codex` · `codex-lead`\n\n```markdown\n| `codex` · `codex-lead` (`high`) | Tech Lead carrier | `assigned` | 4 | Example |\n```\n\n| Agent · model | Use | Status | n | Basis |\n| --- | --- | --- | --- | --- |\n| `codex` · `codex-lead` (`high`) | Tech Lead carrier | `untested` | 0 | OK |\n",
            # R6-M1: Indented 4-space backtick line inside a fenced example must NOT close the fence early (only row is inside example)
            "# Bindings\n\n## Active Matrix\n\n- **Primary Tech Lead**: `codex` · `codex-lead`\n\n```markdown\n    ```\n| `codex` · `codex-lead` (`high`) | Tech Lead carrier | `assigned` | 4 | Example |\n```\n\n| Agent · model | Use | Status | n | Basis |\n| --- | --- | --- | --- | --- |\n| `codex` · `other-model` (`high`) | Worker | `assigned` | 1 | OK |\n",
        ]
        for idx_case, body_case in enumerate(two_model_cases):
            tl_loc.write_text(body_case, encoding="utf-8")
            self.assertEqual(self.sync.main(["--home", str(home_prose), "--only", "claude,codex"]), 0)
            rc, data, _ = self.run_audit_cli(
                "--repo", str(REPO_ROOT), "--home", str(home_prose),
                "--harnesses", "claude,codex", "--skip-herdr", "--strict", "--json",
            )
            self.assertEqual(rc, 1, f"case {idx_case} should fail strict audit")
            assert isinstance(data, dict)
            self.assertEqual(data["summary"]["state"], "needs-onboarding", f"case {idx_case} wrong state: {data['summary']}")

        # Positive checks: assigning the declared primary lead row converges with single-line and soft-wrapped inline `<!--`
        # plus an archived duplicate row inside an HTML comment (R5-M1 + R6-M2 + R7-M1)
        for prose_lead in (
            "Use `<!-- retired row` to comment out retired rows.",
            "Use `<!-- retired\nrow` to comment out retired rows.",
        ):
            tl_loc.write_text(
                f"# Bindings\n\n{prose_lead}\n\n## Active Matrix\n\n"
                "- **Primary Tech Lead**: `codex` · `codex-lead` (`high`)\n\n"
                "<!--\n| `codex` · `codex-lead` (`high`) | Tech Lead carrier | `assigned` | 9 | Archived |\n-->\n\n"
                "| Agent · model | Use | Status | n | Basis |\n| --- | --- | --- | --- | --- |\n"
                "| `codex` · `codex-lead` (`high`) | Tech Lead carrier | `assigned` | 1 | OK |\n"
                "| `codex` · `codex-lead` (`low`) | Reviewer | `assigned` | 2 | OK |\n",
                encoding="utf-8",
            )
            self.assertEqual(self.sync.main(["--home", str(home_prose), "--only", "claude,codex"]), 0)
            rc, data, _ = self.run_audit_cli(
                "--repo", str(REPO_ROOT), "--home", str(home_prose),
                "--harnesses", "claude,codex", "--skip-herdr", "--strict", "--json",
            )
            self.assertEqual(rc, 0, f"assigned exact primary row must converge ({prose_lead!r}): {data}")

        # R5-M3: Independent Herdr YAML comment & malformed description checks
        (tdir_p / "comment-only.md").write_text("---\nname: commentonly\ncommand: # reminder only\n---\n# body\n", encoding="utf-8")
        rc, data, _ = self.run_audit_cli(
            "--repo", str(REPO_ROOT), "--home", str(home_prose),
            "--harnesses", "claude,codex", "--strict", "--json",
        )
        self.assertEqual(rc, 1)
        assert isinstance(data, dict)
        self.assertEqual(
            [(i["kind"], i["detail"]) for i in data["herdr"]["issues"]],
            [("malformed-template", "missing-name-or-command")],
        )
        (tdir_p / "comment-only.md").unlink()

        (tdir_p / "quoted-with-comment.md").write_text('---\nname: quotedok\ncommand: "python --version" # ok comment\n---\n# body\n', encoding="utf-8")
        rc, data, _ = self.run_audit_cli(
            "--repo", str(REPO_ROOT), "--home", str(home_prose),
            "--harnesses", "claude,codex", "--strict", "--json",
        )
        self.assertEqual(rc, 0, f"quoted command with trailing YAML comment must converge: {data}")
        assert isinstance(data, dict)
        self.assertEqual(data["herdr"]["issues"], [])
        (tdir_p / "quoted-with-comment.md").unlink()

        (tdir_p / "bad-desc.md").write_text('---\nname: baddesc\ndescription: "unterminated\ncommand: "python --version"\n---\n# body\n', encoding="utf-8")
        rc, data, _ = self.run_audit_cli(
            "--repo", str(REPO_ROOT), "--home", str(home_prose),
            "--harnesses", "claude,codex", "--strict", "--json",
        )
        self.assertEqual(rc, 1)
        assert isinstance(data, dict)
        self.assertEqual(
            [(i["kind"], i["detail"]) for i in data["herdr"]["issues"]],
            [("malformed-template", "unsupported-or-malformed-scalar")],
        )
        (tdir_p / "bad-desc.md").unlink()

        # R3-M5 + R4-M4: Commandless, empty-quoted, and malformed Herdr templates fail; empty arg in programs.json passes
        (tdir_p / "commandless.md").write_text("---\nname: commandless\n---\n# body\n", encoding="utf-8")
        (tdir_p / "empty-quoted.md").write_text('---\nname: emptyq\ncommand: ""\n---\n# body\n', encoding="utf-8")
        (tdir_p / "bad-quote.md").write_text('---\nname: badq\ncommand: "unclosed\n---\n# body\n', encoding="utf-8")
        pjson_p = home_prose / ".config/herdr-app/programs.json"
        pjson_p.parent.mkdir(parents=True, exist_ok=True)
        pjson_p.write_text(json.dumps({"programs": {"empty": {"name": "Empty", "run": []}}}), encoding="utf-8")
        rc, data, _ = self.run_audit_cli(
            "--repo", str(REPO_ROOT), "--home", str(home_prose),
            "--harnesses", "claude,codex", "--json",
        )
        assert isinstance(data, dict)
        self.assertEqual(data["summary"]["state"], "conflict")
        herdr_issues = data["herdr"]["issues"]
        malformed_details = sorted(i["detail"] for i in herdr_issues if i["kind"] == "malformed-template")
        self.assertEqual(
            malformed_details,
            ["missing-name-or-command", "missing-name-or-command", "unsupported-or-malformed-scalar"],
        )
        self.assertIn("malformed-programs-entry", {i["kind"] for i in herdr_issues})
        (tdir_p / "commandless.md").unlink()
        (tdir_p / "bad-quote.md").unlink()
        pjson_p.unlink()
        # Verify command: "" fails even on its own
        rc, data, _ = self.run_audit_cli(
            "--repo", str(REPO_ROOT), "--home", str(home_prose),
            "--harnesses", "claude,codex", "--strict", "--json",
        )
        self.assertEqual(rc, 1)
        assert isinstance(data, dict)
        self.assertEqual(
            [(i["kind"], i["detail"]) for i in data["herdr"]["issues"]],
            [("malformed-template", "missing-name-or-command")],
        )
        (tdir_p / "empty-quoted.md").unlink()
        # Intentional empty string argument after executable (e.g. ["python", "-c", ""]) must pass
        pjson_p.write_text(json.dumps({"programs": {"py": {"name": "Py", "run": ["python", "-c", ""]}}}), encoding="utf-8")
        rc, data, _ = self.run_audit_cli(
            "--repo", str(REPO_ROOT), "--home", str(home_prose),
            "--harnesses", "claude,codex", "--strict", "--json",
        )
        self.assertEqual(rc, 0, f"valid empty string arg in programs.json must pass strict audit: {data}")
        assert isinstance(data, dict)
        self.assertEqual(data["herdr"]["issues"], [])
        pjson_p.unlink()

        # R3-M7: Symlink pointing to a hard-link alias of a file must fail check_symlink as wrong-target (not ok)
        canon_file = home_prose / "canon-file.md"
        canon_file.write_text("# canon\n", encoding="utf-8")
        hard_alias = home_prose / "hard-file-alias.md"
        os.link(canon_file, hard_alias)
        alias_link = home_prose / "alias-link.md"
        self.create_symlink_or_skip(hard_alias, alias_link)
        self.assertEqual(self.audit.check_symlink(canon_file, alias_link, "file")["status"], "wrong-target")

        # R3-M4: PermissionError inside is_same_or_under returns structured JSON conflict (does not crash)
        with mock.patch.object(self.audit.sync_mod, "is_same_or_under", side_effect=PermissionError("agents denied")):
            rc, data, _ = self.run_audit_cli(
                "--repo", str(REPO_ROOT), "--home", str(home_prose),
                "--harnesses", "codex", "--skip-herdr", "--json",
            )
            self.assertEqual(rc, 0)
            assert isinstance(data, dict)
            self.assertEqual(data["summary"]["state"], "conflict")

        # 4. Missing core + surviving valid local bindings/log must be needs-update, NOT fresh (R2-M6).
        home_rec = self.tmp / "recovery"
        (home_rec / ".agents/local/runs").mkdir(parents=True)
        (home_rec / ".agents/local/dispatch-log.md").write_text("# Log\n", encoding="utf-8")
        (home_rec / ".agents/local/tech-lead.md").write_text(VALID_TECH_LEAD_LOCAL.replace("| 0 |", "| 5 |"), encoding="utf-8")
        rc, data, _ = self.run_audit_cli(
            "--repo", str(REPO_ROOT), "--home", str(home_rec),
            "--harnesses", "claude", "--skip-herdr", "--json",
        )
        assert isinstance(data, dict)
        self.assertEqual(data["summary"]["state"], "needs-update")

        # 5. PermissionError during ancestor check returns structured JSON conflict instead of crashing (R2-M11).
        with mock.patch.object(self.audit.sync_mod, "check_full_ancestors", side_effect=PermissionError("parent denied")):
            rc, data, _ = self.run_audit_cli(
                "--repo", str(REPO_ROOT), "--home", str(home_rec),
                "--harnesses", "claude", "--skip-herdr", "--json",
            )
            self.assertEqual(rc, 0)
            assert isinstance(data, dict)
            self.assertEqual(data["summary"]["state"], "conflict")

        # 6. Separate v0.1.0 (nested agy agent.md) and v0.2.0 end-to-end migration fixtures starting from historical matrix (R2-M7 + R4-M3).
        historical_matrix = (
            "## Active Matrix\n\n"
            "| Agent · model | Use | Status | n | Basis |\n"
            "| --- | --- | --- | --- | --- |\n"
            "| `agy` · `legacy-agy-lead` (`high`) | Tech Lead carrier | `assigned` | 7 | Historical evidence |\n"
        )
        for ver in ("v0.1.0", "v0.2.0"):
            hm = self.tmp / f"mig-{ver}"
            (hm / ".agents").mkdir(parents=True)
            # Keep a personal user-owned AGENTS.md to verify Option 2A preserves it untouched through migration
            (hm / ".agents/AGENTS.md").write_text("# Personal global rules\n", encoding="utf-8")
            (hm / ".gemini").mkdir(parents=True)
            if ver == "v0.1.0":
                (hm / ".agents/agents").mkdir(parents=True)
                old_tl = hm / ".agents/agents/tech-lead.md"
                old_tl.write_text(f"---\nname: tech-lead\ndescription: v0.1\n---\n# v0.1 role\n\n{historical_matrix}", encoding="utf-8")
                (hm / ".gemini/config/agents/tech-lead").mkdir(parents=True)
                self.create_symlink_or_skip(old_tl, hm / ".gemini/config/agents/tech-lead/agent.md")
            else:
                (hm / ".agents/sources").mkdir(parents=True)
                old_tl = hm / ".agents/sources/tech-lead.md"
                old_tl.write_text(f"---\nname: tech-lead\ndescription: v0.2\n---\n# v0.2 role\n\n{historical_matrix}", encoding="utf-8")
                (hm / ".agents/scripts").mkdir(parents=True)
                (hm / ".agents/scripts/sync-tech-lead.py").write_text("# v0.2 sync\n", encoding="utf-8")
                (hm / ".gemini/config/agents").mkdir(parents=True)
                (hm / ".gemini/config/agents/tech-lead.md").write_text(
                    "---\nname: tech-lead\ndescription: x\n---\n<!-- GENERATED from ~/.agents/sources/tech-lead.md by sync-tech-lead.py — do not edit directly -->\n# old\n",
                    encoding="utf-8",
                )
            rc, data, _ = self.run_audit_cli(
                "--repo", str(REPO_ROOT), "--home", str(hm),
                "--harnesses", "agy", "--skip-herdr", "--json",
            )
            assert isinstance(data, dict)
            self.assertEqual(data["summary"]["state"], "needs-migration", f"{ver} should detect needs-migration")
            # Backup historical matrix before retiring old paths
            extracted_historical = old_tl.read_text(encoding="utf-8").split("## Active Matrix", 1)[1]
            if ver == "v0.1.0":
                (hm / ".gemini/config/agents/tech-lead/agent.md").unlink()
                (hm / ".gemini/config/agents/tech-lead").rmdir()
                old_tl.unlink()
                (hm / ".agents/agents").rmdir()
            else:
                (hm / ".agents/scripts/sync-tech-lead.py").unlink()
                (hm / ".gemini/config/agents/tech-lead.md").unlink()
            for rel in self.audit.UPSTREAM_CORE_FILES:
                dst = hm / ".agents" / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes((REPO_ROOT / "core" / rel).read_bytes())
                if rel in self.audit.EXECUTABLE_CORE_FILES and os.name != "nt":
                    os.chmod(dst, 0o755)
            (hm / ".agents/local/runs").mkdir(parents=True, exist_ok=True)
            (hm / ".agents/local/dispatch-log.md").write_text("# Log\n", encoding="utf-8")
            # First prove raw historical extraction without the new Primary Tech Lead declaration fails strict
            (hm / ".agents/local/tech-lead.md").write_text(
                f"# Machine-Local Tech Lead Bindings\n\n## Active Matrix{extracted_historical}",
                encoding="utf-8",
            )
            self.assertEqual(self.sync.main(["--home", str(hm), "--only", "agy"]), 0)
            (hm / ".gemini/config/skills").mkdir(parents=True, exist_ok=True)
            for sk in self.audit.CORE_SKILLS:
                self.create_symlink_or_skip(hm / ".agents/skills" / sk, hm / ".gemini/config/skills" / sk, target_is_directory=True)
            rc, data, _ = self.run_audit_cli(
                "--repo", str(REPO_ROOT), "--home", str(hm),
                "--harnesses", "agy", "--skip-herdr", "--strict", "--json",
            )
            self.assertEqual(rc, 1)
            assert isinstance(data, dict)
            self.assertEqual(data["summary"]["state"], "needs-onboarding")
            # Carry forward established primary row as '- **Primary Tech Lead**: ...' per docs/migration.md
            (hm / ".agents/local/tech-lead.md").write_text(
                "# Machine-Local Tech Lead Bindings\n\n## Active Matrix\n\n"
                "- **Primary Tech Lead**: `agy` · `legacy-agy-lead`\n"
                f"{extracted_historical}",
                encoding="utf-8",
            )
            self.assertEqual(self.sync.main(["--home", str(hm), "--only", "agy"]), 0)
            self.assertIn("| `assigned` | 7 |", (hm / ".gemini/config/agents/tech-lead.md").read_text(encoding="utf-8"))
            self.assertEqual((hm / ".agents/AGENTS.md").read_text(encoding="utf-8"), "# Personal global rules\n")
            rc, data, _ = self.run_audit_cli(
                "--repo", str(REPO_ROOT), "--home", str(hm),
                "--harnesses", "agy", "--skip-herdr", "--strict", "--json",
            )
            self.assertEqual(rc, 0, f"{ver} post-migration strict audit failed: {data}")

    def test_v040_review_regressions(self) -> None:
        # 1. M3: hc-only machine (herdr-app absent) with a stale wildcard template defaults to direct CLI (no Herdr conflict)
        home_hc_only = self.tmp / "hc-only"
        self.populate_converged_home(home_hc_only)
        tdir = home_hc_only / ("AppData/Roaming/herdr-core/templates" if os.name == "nt" else ".config/herdr-core/templates")
        tdir.mkdir(parents=True)
        (tdir / "stale-copilot.md").write_text(
            '---\nname: stale-copilot\ndescription: old\ncommand: copilot --allow-tool="shell(hc send:*)"\n---\n',
            encoding="utf-8",
        )
        hc_only_which = lambda cmd: "/fake/hc" if cmd == "hc" else None
        with mock.patch("shutil.which", side_effect=hc_only_which):
            rc, data, _ = self.run_audit_cli(
                "--repo", str(REPO_ROOT), "--home", str(home_hc_only),
                "--harnesses", "claude,codex", "--strict", "--json",
            )
        self.assertEqual(rc, 0, f"hc-only machine must take direct-CLI route without scanning stale Herdr templates: {data}")
        assert isinstance(data, dict)
        self.assertFalse(data["selection"]["herdr_enabled"])
        self.assertEqual(data["selection"]["herdr_mode"], "direct-cli-auto")
        self.assertEqual(data["selection"]["herdr_route"], "direct-cli")
        self.assertIsNone(data["herdr"])
        self.assertEqual(data["summary"]["state"], "converged")

        # 1b. R2-L1 + R3-M2: Explicit --herdr-app-home on hc-only inspects offline config (config-only) without requiring GUI skill links; --skip-herdr overrides both; malformed offline config still conflicts
        clean_app_dir = self.tmp / "clean-herdr-app-l1"
        clean_app_dir.mkdir(parents=True)
        (clean_app_dir / "programs.json").write_text(json.dumps({"programs": {"ok": {"run": ["claude"]}}}), encoding="utf-8")
        # Retain an unlinked ~/.agents/skills/hc/SKILL.md on this direct-CLI host: config-only scan must NOT demand a GUI link
        (home_hc_only / ".agents/skills/hc").mkdir(parents=True, exist_ok=True)
        (home_hc_only / ".agents/skills/hc/SKILL.md").write_text("# retained hc manual\n", encoding="utf-8")
        with mock.patch("shutil.which", side_effect=hc_only_which):
            rc, data, _ = self.run_audit_cli(
                "--repo", str(REPO_ROOT), "--home", str(home_hc_only),
                "--harnesses", "claude,codex",
                "--herdr-core-home", str(self.tmp / "empty-herdr-core-l1"),
                "--herdr-app-home", str(clean_app_dir),
                "--strict", "--json",
            )
            self.assertEqual(rc, 0, f"offline config-only Herdr inspection must not require GUI skill links: {data}")
            assert isinstance(data, dict)
            self.assertTrue(data["selection"]["herdr_enabled"])
            self.assertEqual(data["selection"]["herdr_mode"], "config-only")
            self.assertEqual(data["selection"]["herdr_route"], "direct-cli")
            self.assertFalse(data["clis"]["herdr-app"]["installed"])
            human_l1 = self.audit.format_human_report(data)
            self.assertIn("Herdr: direct-cli (config-only)", human_l1)

            # Malformed offline config must still report its own diagnostic under config-only
            bad_app_dir = self.tmp / "bad-herdr-app-l1"
            bad_app_dir.mkdir(parents=True)
            (bad_app_dir / "programs.json").write_text(json.dumps({"programs": {"bad": {"run": ["copilot", "--allow-tool=shell(hc send:*)"]}}}), encoding="utf-8")
            rc_bad, data_bad, _ = self.run_audit_cli(
                "--repo", str(REPO_ROOT), "--home", str(home_hc_only),
                "--harnesses", "claude,codex",
                "--herdr-core-home", str(self.tmp / "empty-herdr-core-l1"),
                "--herdr-app-home", str(bad_app_dir),
                "--strict", "--json",
            )
            self.assertEqual(rc_bad, 1)
            assert isinstance(data_bad, dict)
            self.assertEqual(data_bad["summary"]["state"], "conflict")
            self.assertIn("wildcard-hc-send", [i["kind"] for i in data_bad["herdr"]["issues"]])

            rc, data, _ = self.run_audit_cli(
                "--repo", str(REPO_ROOT), "--home", str(home_hc_only),
                "--harnesses", "claude,codex",
                "--herdr-app-home", str(clean_app_dir),
                "--skip-herdr", "--strict", "--json",
            )
            self.assertEqual(rc, 0, data)
            assert isinstance(data, dict)
            self.assertFalse(data["selection"]["herdr_enabled"])
            self.assertEqual(data["selection"]["herdr_mode"], "skipped")
            self.assertEqual(data["selection"]["herdr_route"], "direct-cli")
            self.assertIsNone(data["herdr"])

        # 2. M5: Retained v0.3 overlay with valid matrix + legacy <claude-or-agy-checker-model> fails strict audit
        home_m5 = self.tmp / "legacy-checker-placeholder"
        self.populate_converged_home(home_m5)
        (home_m5 / ".agents/local/tech-lead.md").write_text(
            VALID_TECH_LEAD_LOCAL
            + "\n## Writing and Review Bindings\n\n"
            + "- **Cross-family checker**: `<claude-or-agy-checker-model>`\n",
            encoding="utf-8",
        )
        self.assertEqual(self.sync.main(["--home", str(home_m5), "--only", "claude,codex"]), 0)
        rc, data, _ = self.run_audit_cli(
            "--repo", str(REPO_ROOT), "--home", str(home_m5),
            "--harnesses", "claude,codex", "--skip-herdr", "--strict", "--json",
        )
        self.assertEqual(rc, 1)
        assert isinstance(data, dict)
        self.assertEqual(data["local_overlays"]["tech_lead"]["status"], "unresolved-placeholders")
        self.assertEqual(data["summary"]["state"], "needs-onboarding")

        # 3. H3 + R2-M2: Global handoff advisories are non-blocking for ALL owner-retained layouts
        home_h3 = self.tmp / "global-handoff-h3"
        self.populate_converged_home(home_h3)
        # Layout A: Owner-generated regular AGENTS.md sharing the historical v0.3 header -> strict audit still converges!
        (home_h3 / ".agents/AGENTS.md").write_text(
            "<!-- GENERATED from ~/.agents/sources/global.md by sync.py — do not edit directly -->\n\n# Owner generator output\n",
            encoding="utf-8",
        )
        rc, data, _ = self.run_audit_cli(
            "--repo", str(REPO_ROOT), "--home", str(home_h3),
            "--harnesses", "claude,codex", "--skip-herdr", "--strict", "--json",
        )
        self.assertEqual(rc, 0, f"owner-generated regular AGENTS.md sharing historical header must still converge: {data}")
        assert isinstance(data, dict)
        self.assertEqual(data["summary"]["state"], "converged")
        self.assertEqual(data["deprecated_and_shadows"], [])
        self.assertIn("v0.3.0-generated-agents-md", {a["kind"] for a in data["handoff_advisories"]})

        # Layout B: Owner AGENTS.md symlinked directly to retained ~/.agents/sources/global.md -> strict audit still converges!
        retained_global_src = home_h3 / ".agents/sources/global.md"
        retained_global_src.write_text("# Owner-consumed global source\n", encoding="utf-8")
        (home_h3 / ".agents/AGENTS.md").unlink()
        self.create_symlink_or_skip(retained_global_src, home_h3 / ".agents/AGENTS.md")
        rc, data, _ = self.run_audit_cli(
            "--repo", str(REPO_ROOT), "--home", str(home_h3),
            "--harnesses", "claude,codex", "--skip-herdr", "--strict", "--json",
        )
        self.assertEqual(rc, 0, f"owner AGENTS.md symlinked to sources/global.md must still converge: {data}")
        assert isinstance(data, dict)
        self.assertEqual(data["summary"]["state"], "converged")
        self.assertEqual(data["deprecated_and_shadows"], [])
        self.assertEqual({a["kind"] for a in data["handoff_advisories"]}, {"v0.3.0-global-source"})

        # 4. M1 & R2-M1 & M2: Reserved global instruction paths (including excluded custom homes) rejected, and fresh COPILOT_HOME=~/.claude conflicts
        home_m12 = self.tmp / "reserved-m12"
        home_m12.mkdir(parents=True)
        custom_cop_r2 = self.tmp / "audit-custom-cop-r2"
        custom_cod_r2 = self.tmp / "audit-custom-cod-r2"
        for bad_audit_args in (
            ("--harnesses", "codex", "--codex-home", str(home_m12 / ".claude/CLAUDE.md")),
            ("--harnesses", "codex", "--copilot-home", str(custom_cop_r2), "--codex-home", str(custom_cop_r2 / "copilot-instructions.md")),
            ("--harnesses", "copilot", "--codex-home", str(custom_cod_r2), "--copilot-home", str(custom_cod_r2 / "AGENTS.md")),
            # R3-M1 inverse direction: planned selected output at excluded harness's configured home
            ("--harnesses", "codex", "--codex-home", str(home_m12 / ".codex"), "--copilot-home", str(home_m12 / ".codex/tech-lead.config.toml")),
            ("--harnesses", "copilot", "--copilot-home", str(home_m12 / ".copilot"), "--codex-home", str(home_m12 / ".copilot/agents/tech-lead.agent.md")),
        ):
            rc, _, err = self.run_audit_cli(
                "--repo", str(REPO_ROOT), "--home", str(home_m12),
                *bad_audit_args,
                "--skip-herdr", "--json",
            )
            self.assertEqual(rc, 2, f"expected exit 2 for {bad_audit_args}: {err}")
            self.assertIn("reserved global instruction path", err)

        rc, data, _ = self.run_audit_cli(
            "--repo", str(REPO_ROOT), "--home", str(home_m12),
            "--harnesses", "claude,copilot", "--copilot-home", str(home_m12 / ".claude"),
            "--skip-herdr", "--json",
        )
        self.assertEqual(rc, 0)
        assert isinstance(data, dict)
        self.assertEqual(data["summary"]["state"], "conflict")
        self.assertTrue(
            any("alternate Copilot agent definition" in g["status"] for g in data["generated"]),
            f"expected alternate Copilot collision in generated: {data['generated']}",
        )


if __name__ == "__main__":
    unittest.main()
