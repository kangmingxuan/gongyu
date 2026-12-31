import json
import os
import stat
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from tests import HostCase, OVERLAY, ROOT
from gongyu import __version__, paths, roles, uninstall
from gongyu.cli import make_parser, run
from gongyu.scope import HARNESSES


def snapshot(root):
    entries = {}
    for path in root.rglob("*"):
        info = path.lstat()
        data = None
        if stat.S_ISLNK(info.st_mode):
            data = os.readlink(path)
        elif stat.S_ISREG(info.st_mode):
            data = path.read_bytes()
        entries[path] = (info.st_ino, info.st_mode, info.st_mtime_ns, data)
    return entries


def link_directory(link, target):
    if os.name == "nt":
        paths.create_junction(link, target)
    else:
        link.symlink_to(target, target_is_directory=True)


class UninstallTests(HostCase):
    permission_harnesses = ("codex", "claude", "agy", "copilot")

    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, CODEX_HOME=str(self.home / ".codex")))

    def require_file_symlinks(self):
        if os.name == "nt" and not paths.can_create_symlinks():
            self.skipTest("Host cannot create file symlinks")

    def install_all(self):
        self.which.side_effect = lambda name: name
        self.call("apply", "--harnesses", "all", "--runtime", "herdr")

    def test_round_trip_checks_every_destination_and_preserves_owner_files(self):
        self.put(".agents/local/tech-lead.md", OVERLAY)
        self.put(".agents/local/runs/example/result.md", "dispatch result")
        self.put(".agents/local/backups/owner.md", "backup")
        self.put(".agents/local/dispatch-log.md", "earned samples")
        for path in (".agents/AGENTS.md", ".claude/CLAUDE.md", ".gemini/AGENTS.md", ".codex/AGENTS.md",
                     ".copilot/copilot-instructions.md", ".config/herdr-app/settings.json"):
            self.put(path, "{}")
        core = "AppData/Roaming/herdr-core" if os.name == "nt" else ".config/herdr-core"
        self.put(f"{core}/config.toml", "# keep\n")
        owner_files = {p: entry for p, entry in snapshot(self.home).items() if p.is_file()}
        self.install_all()
        self.set_lead()
        self.call("apply")
        self.call("doctor", "--strict")

        before = snapshot(self.home)
        for name in ("ledger.db", "matrix.md"):
            path = self.home / ".agents/local" / name
            owner_files[path] = before[path]
        with patch("gongyu.cli.installation_lock", side_effect=AssertionError("dry-run took the lock")):
            preview = self.call("uninstall", "--dry-run")
        self.assertEqual(snapshot(self.home), before)
        self.assertEqual(preview["summary"], {"mode": "dry-run", "planned_removals": 17})
        self.assertEqual(preview["actions"][-1]["group"], "scope")
        result = self.call("uninstall")
        self.assertEqual(result["actions"], preview["actions"])
        self.assertEqual(result["issues"], [])
        for row in result["actions"]:
            self.assertEqual(row["status"], "remove", row)
            if row["group"] == "herdr-programs":
                self.assertEqual(json.loads(Path(row["path"]).read_bytes()), {"programs": {}})
            else:
                self.assertFalse(os.path.lexists(row["path"]), row)
        self.assertEqual({p: entry for p, entry in snapshot(self.home).items()
                          if p.is_file() and p.name != "programs.json"}, owner_files)
        self.assertEqual(self.call("uninstall")["summary"], {"mode": "uninstall", "planned_removals": 0})
        self.assertEqual(self.call("doctor")["summary"]["state"], "fresh")

    @contextmanager
    def old_probe(self):
        from hashlib import sha256

        data = b"---\nname: capability-probe\n---\nPublished probe\n"
        old = self.put(".agents/skills/capability-probe/SKILL.md", data)
        links = [self.home / root / old.parent.name for root in (".claude/skills", ".gemini/config/skills")]
        for link in links:
            link.parent.mkdir(parents=True)
            link_directory(link, old.parent)
        with patch("gongyu.apply.OLD_PROBE_DIGESTS", {sha256(data).hexdigest()}):
            yield old, links, data

    def test_apply_preserves_old_probe_without_receipt(self):
        with self.old_probe() as (old, links, data):
            self.assertFalse((self.home / ".agents/gongyu.json").exists())
            self.call("apply", "--update-core")
            self.assertEqual(old.read_bytes(), data)
            self.assertTrue(all(paths.points_to(link, old.parent) for link in links))

    def test_unselected_redirected_skills_preserve_old_probe_and_both_links(self):
        self.put(".agents/gongyu.json", json.dumps({"schema_version": 2, "gongyu_version": "0.21.0",
                                                   "harnesses": ["codex"], "runtime": "none"}))
        self.put(".agents/local/tech-lead.md", OVERLAY)
        self.set_lead()
        with self.old_probe() as (old, links, data):
            redirected = links[1].parent.rename(self.root / "redirected")
            link_directory(links[1].parent, redirected)
            result = self.call("apply", "--update-core")
            self.assertFalse(any(a["status"] == "remove" for a in result["actions"]))
            self.assertEqual(old.read_bytes(), data)
            self.assertTrue(all((link / "SKILL.md").read_bytes() == data for link in links))
            self.assertEqual(self.call("doctor", "--strict")["summary"]["state"], "converged")

    def test_unselected_read_only_skills_do_not_block_upgrade(self):
        self.call("apply", "--harnesses", "codex")
        with self.old_probe() as (old, links, data):
            writable_parent = paths.writable_parent

            def check_parent(path):
                if path == links[0]:
                    raise PermissionError("Read-only skills directory")
                writable_parent(path)

            with patch.object(paths, "writable_parent", side_effect=check_parent):
                self.call("apply", "--update-core")
            self.assertEqual(old.read_bytes(), data)
            self.assertTrue(all(paths.points_to(link, old.parent) for link in links))

    def test_apply_upgrades_only_unmodified_probe_and_exact_links(self):
        self.put(".agents/gongyu.json", json.dumps({"schema_version": 2, "gongyu_version": "0.21.0",
                                                   "harnesses": ["claude", "agy"], "runtime": "none"}))
        with self.old_probe() as (old, links, data):
            old.write_bytes(data + b"Owner notes")
            self.call("apply", "--update-core")
            self.assertEqual(old.read_bytes(), data + b"Owner notes")
            self.assertTrue(all(paths.points_to(link, old.parent) for link in links))
            old.write_bytes(data)
            note = self.put(old.parent / "notes.md", "Owner notes")
            self.call("apply", "--check")
            self.assertEqual(note.read_bytes(), b"Owner notes")
            note.unlink()
            preview = self.call("apply", "--dry-run")
            removed = {a["path"] for a in preview["actions"] if a["status"] == "remove"}
            self.assertTrue(set(map(str, [old, *links])) <= removed)
            self.assertTrue(old.exists())
            remove = uninstall.remove

            def edit_before_removal(action):
                if action.path == old:
                    old.write_bytes(data + b"New notes")
                remove(action)

            with patch.object(uninstall, "remove", side_effect=edit_before_removal):
                self.call("apply", code=1)
            self.assertEqual(old.read_bytes(), data + b"New notes")
            self.assertTrue(all(paths.points_to(link, old.parent) for link in links))
            old.write_bytes(data)
            paths.remove_directory_link(links[1], old.parent)
            foreign = self.root / "independent"
            foreign.mkdir()
            link_directory(links[1], foreign)
            with patch("gongyu.ledger.sync_catalogs", side_effect=ValueError("rollback")):
                self.call("apply", code=1)
            self.assertTrue(paths.points_to(links[0], old.parent))
            self.assertEqual(old.read_bytes(), data)
            self.call("apply")
            self.assertFalse(old.parent.exists())
            self.assertFalse(os.path.lexists(links[0]))
            self.assertTrue(paths.points_to(links[1], foreign))
            self.call("apply", "--check")

    def test_harness_probe_skill_tracks_selected_harnesses(self):
        self.which.side_effect = lambda name: name
        asset = Path("skills/harness-probe/SKILL.md")
        link_roots = {"claude": ".claude/skills", "agy": ".gemini/config/skills"}
        for harness in HARNESSES:
            with self.subTest(harness=harness):
                self.home = self.root / harness
                self.home.mkdir()
                core = self.home / ".agents" / asset
                self.call("apply", "--harnesses", harness, "--runtime", "none")
                self.assertEqual(core.read_bytes(), (ROOT / asset).read_bytes())
                links = {key: self.home / root / "harness-probe" for key, root in link_roots.items()}
                for key, link in links.items():
                    if key == harness:
                        self.assertTrue(paths.points_to(link, core.parent))
                    else:
                        self.assertFalse(os.path.lexists(link))

                self.call("uninstall")
                for path in (core.parent, *links.values()):
                    self.assertFalse(os.path.lexists(path))

    def test_independent_roles_with_quoted_markers_keep_bytes_and_modes(self):
        data = (f"---\nname: independent\n---\nA quotation follows.\n"
                f"<!-- {roles.MARKER} — do not edit directly -->\n")
        files = [self.put(".claude/agents/tech-lead.md", data), self.put(".gemini/config/agents/tech-lead.md", "mine"),
                 self.put(".codex/tech-lead.config.toml", f"# mine\n# {roles.MARKER} — do not edit directly\n"),
                 self.put(".copilot/agents/tech-lead.agent.md", data)]
        for path in files[:3]:
            path.chmod(0o400)
        before = snapshot(self.home)
        with patch.object(Path, "chmod", side_effect=AssertionError("changed independent file attributes")):
            result = self.call("uninstall")
        self.assertEqual(snapshot(self.home), before)
        self.assertEqual({row["path"] for row in result["actions"] if row["status"] == "skip"}, set(map(str, files)))

    def test_sibling_notes_and_foreign_skill_entries_survive(self):
        self.install_all()
        sibling = self.put(".agents/skills/dispatch-brief/my-notes.md", "my notes")
        foreign = self.put(self.root / "foreign/notes", "outside")
        link = self.home / ".claude/skills/dispatch-brief"
        paths.remove_directory_link(link, sibling.parent)
        link_directory(link, foreign.parent)
        directory = self.home / ".gemini/config/skills/dispatch-brief"
        paths.remove_directory_link(directory, self.home / ".agents/skills/dispatch-brief")
        directory.mkdir()
        self.put(directory / "mine", "owner skill")
        result = self.call("uninstall")
        self.assertFalse((sibling.parent / "SKILL.md").exists())
        self.assertEqual(sibling.read_bytes(), b"my notes")
        self.assertTrue(paths.points_to(link, foreign.parent))
        self.assertEqual((link / "notes").read_bytes(), b"outside")
        self.assertEqual((directory / "mine").read_bytes(), b"owner skill")
        skipped = {row["path"] for row in result["actions"] if row["status"] == "skip"}
        self.assertTrue(set(map(str, (sibling.parent, sibling.parent.parent, link, directory))) <= skipped)

    def test_other_agy_skill_directory_is_outside_installation_scope(self):
        note = self.put(".agents/skills/dispatch-brief/notes.md", "owner note")
        owner_link = self.home / ".gemini/antigravity/skills/dispatch-brief"
        owner_link.parent.mkdir(parents=True)
        link_directory(owner_link, note.parent)
        managed = self.home / ".gemini/config/skills/dispatch-brief"
        self.which.side_effect = lambda name: name
        for report in (self.call("apply", "--harnesses", "agy", "--runtime", "none"), self.call("doctor"),
                       self.call("uninstall", "--dry-run"), self.call("uninstall")):
            links = [row["path"] for row in report["actions"] if row["group"] == "link"]
            self.assertIn(str(managed), links)
            self.assertNotIn(str(owner_link), links)
            if report["command"] == "doctor":
                self.assertEqual(report["summary"]["state"], "needs-onboarding")
        self.assertFalse(os.path.lexists(managed))
        self.assertEqual((owner_link / note.name).read_bytes(), b"owner note")

    def test_core_ownership_is_in_frontmatter(self):
        source = self.put(".agents/sources/tech-lead.md", "---\nname: other\ndescription: Other\n---\nname: tech-lead\n")
        skill = self.put(".agents/skills/dispatch-brief/SKILL.md", "---\nname: other\n---\nname: dispatch-brief\n")
        probe = self.put(".agents/skills/harness-probe/SKILL.md", "---\nname: dispatch-brief\n---\nOwner skill\n")
        before = snapshot(self.home)
        result = self.call("uninstall")
        self.assertEqual({row["status"] for row in result["actions"] if row["group"] == "core"}, {"skip"})
        self.assertEqual(snapshot(self.home), before)
        skill.write_bytes(b"---\nname:dispatch-brief\n---\nA scalar, not a YAML mapping.\n")
        result = self.call("uninstall")
        self.assertIn({"group": "core", "path": str(skill), "status": "skip"}, result["actions"])
        source.write_bytes(b"---\nname: tech-lead\ndescription: Older release\n---\nOld policy\n")
        skill.write_bytes(b"---\nname: dispatch-brief\n---\nOld skill\n")
        probe.write_bytes(b"---\nname: harness-probe\n---\nPublished skill\n")
        self.call("uninstall")
        self.assertFalse(source.exists())
        self.assertFalse(skill.exists())
        self.assertFalse(probe.exists())

    def legacy_skills(self):
        files = [self.put(".agents/skills/hc/SKILL.md", b"\xffowner\r\n"),
                 self.put(".agents/skills/herdr-app/SKILL.md", b"")]
        links = {}
        for directory in (".claude/skills", ".gemini/config/skills"):
            for path in files:
                link = self.home / directory / path.parent.name
                link.parent.mkdir(parents=True, exist_ok=True)
                link_directory(link, path.parent)
                links[link] = path.parent
        return files, links

    def test_migration_reports_legacy_paths_without_managing_them(self):
        self.which.side_effect = lambda name: name
        for runtime, mode in (("herdr", "generate"), ("herdr", "existing"), ("none", "existing")):
            with self.subTest(runtime=runtime, mode=mode):
                self.home = self.root / f"{runtime}-{mode}"
                self.seed_permission_baseline("codex")
                self.enterContext(patch.dict(os.environ, CODEX_HOME=str(self.home / ".codex")))
                self.put(".agents/local/tech-lead.md", OVERLAY)
                self.call("apply", "--harnesses", "codex", "--runtime", runtime)
                files, links = self.legacy_skills()
                legacy = {*files, *links}
                before = {p: v for p, v in snapshot(self.home).items() if p in legacy}
                old = dict(schema_version=1, gongyu_version="0.11.0", harnesses=["codex"], runtime=runtime, manuals=mode)
                record = self.put(".agents/gongyu.json", json.dumps(old))
                update = {"group": "scope", "path": str(record), "status": "update"}
                selection = dict(harnesses=["codex"], runtime=runtime,
                                 origin={"harnesses": "persisted", "runtime": "persisted"})

                def check(command, *flags, pending=False, code=0):
                    report = self.call(command, *flags, code=code)
                    self.assertFalse(report["issues"])
                    self.assertFalse(legacy.intersection(Path(row["path"]) for row in report["actions"]))
                    self.assertEqual({p: v for p, v in snapshot(self.home).items() if p in legacy}, before)
                    for link, target in links.items():
                        self.assertTrue(paths.points_to(link, target))
                    if command != "uninstall":
                        self.assertCountEqual(report["legacy_manuals"], map(str, legacy))
                        self.assertEqual(report["selection"], selection)
                        self.assertEqual(update in report["actions"], pending)
                    return report["summary"]

                self.assertEqual(check("doctor", pending=True)["state"], "needs-apply")
                self.assertEqual(check("apply", "--dry-run", pending=True)["planned_writes"], 1)
                check("apply", "--check", pending=True, code=1)
                self.assertEqual(json.loads(record.read_bytes()), old)
                check("apply", pending=True)
                current = dict(schema_version=2, gongyu_version=__version__, harnesses=["codex"], runtime=runtime)
                self.assertEqual(json.loads(record.read_bytes()), current)
                self.set_lead()
                if runtime == "herdr":
                    check("apply", pending=True)
                self.assertEqual(check("doctor", "--strict")["state"], "converged")
                self.assertEqual(check("apply", "--check")["planned_writes"], 0)
                self.assertEqual(check("apply", "--update-core")["planned_writes"], 0)
                check("uninstall")
                self.assertFalse(record.exists())

    def test_uninstall_v1_preserves_legacy_skills_and_links(self):
        self.install_all()
        record = self.home / ".agents/gongyu.json"
        record.write_bytes(json.dumps(dict(json.loads(record.read_bytes()), schema_version=1, manuals="generate")).encode())
        files, links = self.legacy_skills()
        report = self.call("uninstall")
        self.assertFalse(record.exists())
        self.assertEqual([p.read_bytes() for p in files], [b"\xffowner\r\n", b""])
        for link, target in links.items():
            self.assertTrue(paths.points_to(link, target))
        self.assertEqual({row["group"] for row in report["actions"] if row["status"] == "remove"},
                         {"core", "role", "link", "directory", "scope"})
        for row in report["actions"]:
            if row["status"] == "remove":
                self.assertFalse(os.path.lexists(row["path"]))

    def test_foreign_legacy_link_and_directory_are_not_reported(self):
        self.install_all()
        foreign = self.put(self.root / "foreign/SKILL.md", "owner")
        link = self.home / ".claude/skills/hc"
        link_directory(link, foreign.parent)
        sibling = self.put(".gemini/config/skills/hc/SKILL.md", "independent")
        external = self.put(self.root / "external-hc/SKILL.md", "external")
        linked_skill = self.home / ".agents/skills/herdr-app"
        link_directory(linked_skill, external.parent)
        leaf = self.home / ".agents/skills/hc/SKILL.md"
        leaf.parent.mkdir(parents=True)
        if paths.can_create_symlinks():
            with self.subTest(leaf="symlink"):
                leaf.symlink_to(foreign)
                try:
                    for report in (self.call("doctor"), self.call("apply", "--check")):
                        self.assertEqual(report["legacy_manuals"], [])
                finally:
                    leaf.unlink()
        owner_file = self.put(leaf / "owner.txt", "owner directory")
        for report in (self.call("doctor"), self.call("apply", "--check")):
            self.assertEqual(report["legacy_manuals"], [])
        self.call("uninstall")
        self.assertTrue(paths.points_to(link, foreign.parent))
        self.assertTrue(paths.points_to(linked_skill, external.parent))
        self.assertEqual(owner_file.read_bytes(), b"owner directory")
        self.assertEqual(sibling.read_bytes(), b"independent")
        self.assertEqual(external.read_bytes(), b"external")

    def test_linked_agents_root_and_dangling_legacy_links(self):
        self.which.side_effect = lambda name: name
        self.put(".agents/local/tech-lead.md", OVERLAY)
        self.call("apply", "--harnesses", "codex", "--runtime", "herdr")
        files, links = self.legacy_skills()
        hc_file = files[0]
        hc_file.unlink()
        hc_file.parent.rmdir()
        self.set_lead()
        self.call("apply")
        expected = [str(files[1]), *(str(link) for link in links)]
        for command, flags in (("doctor", ("--strict",)), ("apply", ("--check",))):
            report = self.call(command, *flags)
            self.assertFalse(report["issues"])
            self.assertCountEqual(report["legacy_manuals"], expected)

        linked_home = self.root / "linked-agents-home"
        linked_home.mkdir()
        outside = self.put(self.root / "outside-agents/skills/hc/SKILL.md", "external")
        link_directory(linked_home / ".agents", outside.parents[2])
        self.home = linked_home
        for command, flags in (("doctor", ()), ("apply", ("--dry-run",))):
            report = self.call(command, *flags, code=1)
            self.assertEqual(report["legacy_manuals"], [])
            self.assertEqual(outside.read_bytes(), b"external")

    def test_role_link_and_unsafe_ancestor_block_all_removals(self):
        self.call("apply")
        role = self.home / ".copilot/agents/tech-lead.agent.md"
        role.parent.mkdir(parents=True)
        outside = self.put(self.root / "outside/file", "private")
        for target in (role, role.parent):
            with self.subTest(target=target):
                if target == role:
                    self.require_file_symlinks()
                    role.symlink_to(outside)
                else:
                    role.parent.rmdir()
                    link_directory(role.parent, outside.parent)
                before = snapshot(self.home)
                result = self.call("uninstall", code=1)
                self.assertIn({"group": "role", "path": str(role), "status": "conflict"}, result["actions"])
                self.assertEqual(snapshot(self.home), before)
                self.assertEqual(outside.read_bytes(), b"private")
                if target == role:
                    role.unlink()

    def test_invalid_record_aborts_before_removing_any_file(self):
        self.install_all()
        record = self.home / ".agents/gongyu.json"
        original = record.read_bytes()
        for raw in (b"{", b"\xff", b"{}", json.dumps({**json.loads(original), "runtime": "other"}).encode()):
            record.write_bytes(raw)
            before = snapshot(self.home)
            self.assertIn("gongyu.json", str(self.call("uninstall", code=1)["issues"]))
            self.assertEqual(snapshot(self.home), before)

    def test_redirected_record_aborts_before_removing_any_file(self):
        self.require_file_symlinks()
        self.install_all()
        record = self.home / ".agents/gongyu.json"
        original = record.read_bytes()
        record.unlink()
        record.symlink_to(self.put(self.root / "other.json", original))
        before = snapshot(self.home)
        self.call("uninstall", code=1)
        self.assertEqual(snapshot(self.home), before)

    def test_unreadable_scope_blocks_every_removal(self):
        self.call("apply")
        record = self.home / ".agents/gongyu.json"
        before = snapshot(self.home)
        read_bytes = Path.read_bytes

        def read(path):
            if path == record:
                raise PermissionError("scope is unreadable")
            return read_bytes(path)

        with patch.object(Path, "read_bytes", read):
            result = self.call("uninstall", code=1)
        self.assertIn("scope is unreadable", str(result["issues"]))
        self.assertEqual(snapshot(self.home), before)

    def test_custom_homes_global_aliases_hard_links_and_protected_roots(self):
        codex, copilot = self.root / "custom codex", self.root / "custom copilot"
        flags = ("--codex-home", codex, "--copilot-home", copilot)
        self.call("apply", "--harnesses", "codex,copilot", *flags)
        reserved = self.put(copilot / "copilot-instructions.md", "owner")
        role = codex / "tech-lead.config.toml"
        alias = codex / "AGENTS.md"
        for kind in ("hardlink", "symlink"):
            with self.subTest(kind=kind):
                if kind == "symlink":
                    self.require_file_symlinks()
                    alias.symlink_to(role)
                else:
                    os.link(role, alias)
                before = snapshot(self.root)
                self.call("uninstall", *flags, code=1)
                self.assertEqual(snapshot(self.root), before)
                if kind == "hardlink" and os.name == "nt":
                    alias.chmod(0o600)
                alias.unlink()
        for root in (self.home, self.home / ".agents/local", self.home / ".claude/CLAUDE.md/sub", reserved):
            before = snapshot(self.root)
            self.call("uninstall", *flags, "--codex-home", root, code=1)
            self.assertEqual(snapshot(self.root), before)
        self.call("uninstall", *flags)
        self.assertEqual(reserved.read_bytes(), b"owner")
        self.assertFalse(role.exists())
        self.assertFalse((copilot / "agents/tech-lead.agent.md").exists())

    def test_global_instruction_reached_through_a_skill_link_keeps_its_route(self):
        self.require_file_symlinks()
        self.install_all()
        owner = self.put(".agents/skills/dispatch-brief/owner-rules.md", "global rules")
        global_file = self.home / ".agents/AGENTS.md"
        via_skill = self.home / ".claude/skills/dispatch-brief" / owner.name
        redirect = self.root / "dotfiles-rule"
        redirect.symlink_to(via_skill)
        global_file.symlink_to(redirect)
        before = snapshot(self.home)
        self.call("uninstall", code=1)
        self.assertEqual(snapshot(self.home), before)
        self.assertEqual(global_file.read_bytes(), b"global rules")
        global_file.unlink()
        global_file.symlink_to(owner)
        self.call("uninstall")
        self.assertEqual(global_file.read_bytes(), b"global rules")

    def test_relative_global_link_inside_redirected_directory_blocks_uninstall(self):
        self.require_file_symlinks()
        self.install_all()
        owner = self.put(".agents/skills/dispatch-brief/owner-rules.md", "global rules")
        skill_link = self.home / ".claude/skills/dispatch-brief"
        nested = self.home / "dotfiles/sub"
        nested.mkdir(parents=True)
        (nested / "rules").symlink_to(Path("../../.claude/skills/dispatch-brief") / owner.name)
        redirect = self.home / "redirect"
        redirect.symlink_to(nested, target_is_directory=True)
        global_file = self.home / ".agents/AGENTS.md"
        global_file.symlink_to(redirect / "rules")
        self.assertEqual(global_file.read_bytes(), b"global rules")

        before = snapshot(self.home)
        for flags in (("--dry-run",), ()):
            with self.subTest(flags=flags):
                result = self.call("uninstall", *flags, code=1)
                self.assertIn({"group": "link", "path": str(skill_link), "status": "conflict"}, result["actions"])
                self.assertEqual(snapshot(self.home), before)
                self.assertEqual(global_file.read_bytes(), b"global rules")

    def test_identity_content_and_scope_are_rechecked_before_removal(self):
        self.install_all()
        record = self.home / ".agents/gongyu.json"
        source = self.home / ".agents/sources/tech-lead.md"
        role = self.home / ".claude/agents/tech-lead.md"
        execute = uninstall.execute

        def replace_role(plan):
            replacement = self.put("replacement", role.read_bytes())
            role.chmod(0o600)
            os.replace(replacement, role)
            role.chmod(0o400)
            execute(plan)

        with patch.object(uninstall, "execute", side_effect=replace_role):
            self.call("uninstall", code=1)
        self.assertTrue(role.is_file())

        def edit_source(plan):
            source.write_bytes(b"owner edit during uninstall")
            execute(plan)

        with patch.object(uninstall, "execute", side_effect=edit_source):
            self.call("uninstall", code=1)
        self.assertEqual(source.read_bytes(), b"owner edit during uninstall")
        self.assertTrue(record.is_file())

        def change_policy(plan):
            record.write_text(json.dumps({**json.loads(record.read_bytes()), "runtime": "none"}), encoding="utf-8")
            execute(plan)

        with patch.object(uninstall, "execute", side_effect=change_policy):
            self.call("uninstall", code=1)
        self.call("uninstall")
        self.assertFalse(record.exists())

    def test_unlink_error_restores_readonly_role_and_retry_finishes(self):
        self.call("apply")
        role = self.home / ".codex/tech-lead.config.toml"
        with patch.object(Path, "unlink", side_effect=PermissionError("file in use")):
            report = self.call("uninstall", code=1)
        self.assertIn("file in use", str(report["issues"]))
        self.assertTrue(paths.is_readonly(role.lstat().st_mode))
        self.assertTrue((self.home / ".agents/gongyu.json").exists())
        self.call("uninstall")

    def test_new_sibling_during_cleanup_survives_and_scope_is_kept_for_retry(self):
        self.call("apply")
        execute = uninstall.execute
        sibling = self.home / ".agents/skills/dispatch-brief/notes.md"

        def add_sibling(plan):
            self.put(sibling, "keep")
            execute(plan)

        with patch.object(uninstall, "execute", side_effect=add_sibling):
            self.call("uninstall", code=1)
        self.assertTrue((self.home / ".agents/gongyu.json").is_file())
        self.call("uninstall")
        self.assertEqual(sibling.read_bytes(), b"keep")

    def test_busy_lock_missing_home_and_usage_errors_report_json(self):
        self.call("apply")
        before = snapshot(self.home)
        with paths.installation_lock(self.home):
            locked = self.call("uninstall", code=1)
            self.assertEqual(locked.keys(), {"schema_version", "command", "version", "exit_code", "error"})
            self.assertTrue(locked["error"]["message"])
            self.assertGreater(self.call("uninstall", "--dry-run")["summary"]["planned_removals"], 0)
        for flags, code in ((("--home", self.root / "missing"), 1), (("--copilot-home", "relative"), 2),
                            (("--copilot-home", "~/home"), 2), (("--codex-home", ""), 2), (("--unknown",), 2)):
            with self.subTest(flags=flags):
                report = self.call("uninstall", "--dry-run", *flags, code=code)
                self.assertEqual((report["schema_version"], report["version"]), (5, __version__))
                self.assertTrue(report["error"]["message"])
                if code == 2:
                    self.assertEqual(report.keys(), {"schema_version", "command", "version", "exit_code", "error"})
                else:
                    self.assertEqual(report["summary"], {"mode": "dry-run", "planned_removals": 0})
                    self.assertEqual(report["actions"], [])
                    self.assertTrue(report["issues"])
        self.assertEqual(snapshot(self.home), before)

    def test_usage_errors_omit_plan_fields_in_all_modes(self):
        for flags in (("--json", "--", "--dry-run"), ("--json", "--codex-home", "--dry-run"),
                      ("--copilot-home=--dry-run",), ("--json", "--dry-run", "--unknown"),
                      ("--dry-run", "--copilot-home", "relative")):
            with self.subTest(flags=flags):
                result = self.call("uninstall", *flags, code=2)
                self.assertEqual(result.keys(), {"schema_version", "command", "version", "exit_code", "error"})

    def test_invalid_ambient_herdr_paths_do_not_block_uninstall(self):
        self.call("apply")
        record = self.home / ".agents/gongyu.json"
        settings = self.put(".config/herdr-app/settings.json", "{}")
        args = make_parser().parse_args(["uninstall"])
        env = {"HERDR_APP_HOME": "relative", "APPDATA": "relative"}
        with patch.object(Path, "home", return_value=self.home), patch.dict(os.environ, env, clear=True):
            for variable in ("CODEX_HOME", "COPILOT_HOME"):
                with self.subTest(variable=variable), patch.dict(os.environ, {variable: "relative"}):
                    code, result = run(args)
                    self.assertEqual(code, 1)
                    self.assertTrue(any(variable in issue for issue in result["issues"]))
                    self.assertTrue(record.is_file())
            code, result = run(args)
            self.assertEqual(code, 0, result["issues"])
        self.assertFalse(record.exists())
        self.assertEqual(settings.read_bytes(), b"{}")
