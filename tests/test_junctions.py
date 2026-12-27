import os
import stat
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tests import HostCase, OVERLAY
from gongyu import paths, uninstall
from gongyu.apply import Action


class JunctionTests(HostCase):
    @unittest.skipUnless(os.name == "nt", "requires an NTFS directory junction")
    def test_native_fallback_readback_wrong_target_and_safe_removal(self):
        self.which.side_effect = lambda name: name
        self.home = self.home / "owner & %TEMP% !notes!"
        self.home.mkdir()
        self.seed_permission_baseline("agy")
        self.seed_permission_baseline("claude")
        self.put(".agents/local/tech-lead.md", OVERLAY.replace("codex", "agy"))
        with patch.object(paths, "can_create_symlinks", return_value=False):
            self.call("apply", "--harnesses", "agy,claude", "--runtime", "none")
        self.set_lead("agy")
        self.call("doctor", "--strict")
        link = self.home / ".gemini/config/skills/dispatch-brief"
        claude = self.home / ".claude/skills/dispatch-brief"
        target = self.home / ".agents/skills/dispatch-brief"
        files = [self.put(target / "owner.txt", "keep"), self.put(target / "nested/owner.bin", b"\x00\xff"), target / "SKILL.md"]
        before = {p: p.read_bytes() for p in files}
        for path in (link, claude):
            self.assertTrue(paths.is_junction(path.lstat()))
            self.assertTrue(paths.points_to(path, target))
        action = Action("link", link, "absent")
        uninstall.inspect_link(action, target)
        self.assertEqual(action.status, "remove")
        with patch.object(os, "rmdir", wraps=os.rmdir) as remove:
            uninstall.remove(action)
            remove.assert_called_once_with(link)
        self.assertFalse(os.path.lexists(link))
        self.assertEqual({p: p.read_bytes() for p in files}, before)
        foreign = self.put(self.root / "foreign/owner.txt", "independent")
        paths.create_junction(link, foreign.parent)
        self.assertIn("Wrong skill link target", str(self.call("doctor", "--strict", code=1)["issues"]))
        self.call("apply", code=1)
        self.assertIn({"group": "link", "path": str(link), "status": "skip"}, self.call("uninstall")["actions"])
        self.assertFalse(os.path.lexists(claude))
        self.assertTrue(paths.is_junction(link.lstat()))
        self.assertEqual(foreign.read_bytes(), b"independent")
        self.assertTrue(all(p.read_bytes() == before[p] for p in files[:2]))

    @unittest.skipUnless(os.name == "nt", "requires an NTFS directory junction")
    def test_failed_apply_rolls_back_junctions_with_rmdir(self):
        write = paths.atomic_file

        def fail_scope(path, *args):
            if path.name == "gongyu.json":
                raise PermissionError("fixture scope failure")
            write(path, *args)

        with patch.object(paths, "can_create_symlinks", return_value=False), patch.object(paths, "atomic_file", fail_scope):
            report = self.call("apply", "--harnesses", "agy,claude", "--runtime", "none", code=1)
        self.assertEqual(len(report["issues"]), 1)
        self.assertEqual(list(self.home.iterdir()), [])

    @unittest.skipUnless(os.name == "nt", "requires the Windows junction fallback")
    def test_missing_command_processor_rolls_back_apply(self):
        with patch.dict(os.environ, {"SystemRoot": str(self.root)}), patch.object(paths, "can_create_symlinks", return_value=False):
            result = self.call("apply", "--harnesses", "agy", "--runtime", "none", code=1)
        self.assertIn("cmd.exe", str(result["issues"]))
        self.assertEqual(list(self.home.iterdir()), [])

    def test_missing_system_root_uses_default_and_quoted_paths_are_rejected(self):
        target, link = self.root / "target", self.home / "link"
        with patch.dict(os.environ), patch.object(Path, "is_file", return_value=True), patch("subprocess.run") as run:
            os.environ.pop("SystemRoot", None)
            paths.create_junction(link, target)
            self.assertEqual(run.call_args.kwargs["executable"], str(Path(r"C:\Windows") / "System32/cmd.exe"))
            for args in ((link.with_name('bad"link'), target), (link, target.with_name('bad"target'))):
                with self.subTest(args=args), self.assertRaises(ValueError):
                    paths.create_junction(*args)
            run.assert_called_once()

    def test_recognize_only_mount_points_and_request_nonrecursive_removal(self):
        target = self.home / "target"
        target.mkdir()
        link = self.home / "link"
        # Use the Windows stat fields even on POSIX. Other reparse tags remain foreign.
        mount = 0xA0000003
        info = SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT,
                               st_reparse_tag=mount)
        with patch.object(stat, "IO_REPARSE_TAG_MOUNT_POINT", mount, create=True), patch.object(
                type(link), "lstat", return_value=info), patch.object(paths, "ancestors"), patch.object(
                paths, "points_to") as matches, patch.object(os, "rmdir") as remove:
            matches.return_value = True
            paths.remove_directory_link(link, target)
            remove.assert_called_once_with(link)
            matches.return_value = False
            with self.assertRaises(ValueError):
                paths.remove_directory_link(link, target)
            info.st_reparse_tag = 0
            self.assertFalse(paths.is_directory_link(info))
            remove.assert_called_once_with(link)
        self.put(self.root / "System32/cmd.exe", b"")
        with patch.dict(os.environ, {"SystemRoot": str(self.root)}), patch("subprocess.run") as run:
            paths.create_junction(link, target)
            self.assertIn('mklink /J "%GONGYU_LINK%" "%GONGYU_TARGET%"', run.call_args.args[0])
            self.assertEqual(run.call_args.kwargs["env"]["GONGYU_TARGET"], str(target))
