"""Verify worktree removal against disposable repositories and a fake Herdr listing."""

import io
import json
import os
import shutil
import subprocess
import sys
import unittest
from contextlib import chdir, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from tests import test_worktree

from gongyu import paths, terminal_activity, worktree, worktree_remove
from gongyu.cli import main


class WorktreeRemoveTests(test_worktree.WorktreeFixture):
    branch = "feat/example"
    ref = "refs/heads/" + branch

    def setUp(self):
        super().setUp()
        (self.repo / ".gitignore").write_text("local-file\nlocal-dir/\n", encoding="utf-8")
        (self.repo / "tracked").mkdir()
        (self.repo / "tracked/file").write_bytes(b"tracked file\n")
        self.git("add", ".gitignore", "tracked/file")
        self.git("commit", "-qm", "fixture layout")
        self.oid = self.git("rev-parse", "HEAD")
        self.make_checkout()
        self.fake = self.root / ("hc.exe" if os.name == "nt" else "hc")
        self.fake.touch()
        resolve = worktree.harnesses.resolve_executable
        self.enterContext(patch.object(worktree.harnesses, "resolve_executable",
                                      side_effect=lambda name: str(self.fake) if name == "hc" else resolve(name)))
        self.enterContext(patch.dict(os.environ, HC_TERMINAL_ID="t100"))
        self.capture = self.enterContext(patch.object(terminal_activity, "capture_listing"))
        self.listing()

    def listing(self, *rows, **fields):
        self.capture.return_value = (0, json.dumps({"terminals": rows, **fields}).encode())

    def terminal_row(self, cwd, state="live"):
        return {"address": "t101", "state": state, "cwd": str(cwd)}

    def make_checkout(self, branch=None):
        branch = branch or self.branch
        argv = ["worktree", "add", "--repo", str(self.repo), "--branch", branch,
                "--base", self.oid, "--home", str(self.home), "--json"]
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()) as err:
            self.assertEqual(main(argv), 0, out.getvalue() + err.getvalue())
        self.path = Path(json.loads(out.getvalue())["path"])
        self.admin = Path(self.git("rev-parse", "--absolute-git-dir", repo=self.path))

    def remove(self, *, code=0, repo=None, branch=None, commit=None, flags=(), tty=None):
        argv = ["worktree", "remove", f"--repo={self.repo if repo is None else repo}",
                f"--branch={self.branch if branch is None else branch}",
                f"--commit={self.oid if commit is None else commit}", "--home", str(self.home), *flags]
        if tty is None:
            argv.append("--json")
        out = test_worktree.Terminal() if tty else io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()) as err:
            self.assertEqual(main(argv), code, out.getvalue() + err.getvalue())
        self.assertEqual(err.getvalue(), "")
        if tty is not None:
            return out.getvalue()
        report = json.loads(out.getvalue())
        self.assertEqual((report["schema_version"], report["command"], report["exit_code"]),
                         (5, "worktree remove", code))
        self.assertNotIn("next", report)
        return report

    def snapshot(self):
        files = {str(file.relative_to(self.path)): file.read_bytes() for file in self.path.rglob("*")
                 if file.is_file()}
        index = self.admin / "index"
        info = paths.entry(index)
        signature = (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size, index.read_bytes()) if info else None
        refs = self.git("for-each-ref", "--format=%(refname) %(objectname) %(symref)")
        # The listing omits dangling symrefs, so also snapshot the loose branch files.
        heads = self.repo / ".git/refs/heads"
        loose = {str(ref.relative_to(heads)): ref.read_bytes() for ref in heads.rglob("*") if ref.is_file()}
        registrations = self.git("worktree", "list", "--porcelain", "-z")
        return files, signature, refs, loose, registrations

    def refused(self, message, *, code=1, **kwargs):
        # A clean file with stale stat data exposes a status call that writes the index.
        file = self.path / "tracked/file"
        if file.exists():
            info = file.stat()
            os.utime(file, ns=(info.st_atime_ns, info.st_mtime_ns + 5_000_000_000))
        before = self.snapshot()
        error = self.remove(code=code, **kwargs)["error"]
        self.assertIn(message, error["message"])
        self.assertEqual(self.snapshot(), before)
        return error

    def test_remove_and_repeat(self):
        self.listing(self.terminal_row(self.path.parent))
        before = set(self.repo.iterdir())
        result = self.remove()
        self.assertEqual(set(result) - {"schema_version", "command", "version", "exit_code"},
                         {"path", "branch", "commit", "worktree", "branch_ref"})
        self.assertEqual((result["path"], result["branch"], result["commit"]),
                         (str(self.path), self.branch, self.oid))
        self.assertEqual((result["worktree"], result["branch_ref"]), ("removed", "deleted"))
        self.assertFalse(self.path.exists())
        self.assertTrue(self.path.parent.is_dir())
        self.assertFalse(self.admin.exists())
        self.assertEqual(set(self.repo.iterdir()), before)
        self.assertNotIn(self.ref, self.git("show-ref"))
        self.assertFalse((self.home / ".agents").exists())
        result = self.remove(flags=("--keep-branch",))
        self.assertEqual((result["worktree"], result["branch_ref"]), ("absent", "absent"))
        self.assertEqual(self.capture.call_count, 3)
        for call in self.capture.call_args_list:
            self.assertEqual(call.args[0], [str(self.fake), "ls", "--all", "--json"])
            self.assertEqual(call.kwargs["limit"], 512 * 1024)

    def test_keep_branch_and_branch_only_cleanup(self):
        result = self.remove(flags=("--keep-branch",))
        self.assertEqual((result["worktree"], result["branch_ref"]), ("removed", "kept"))
        self.assertEqual(self.git("rev-parse", self.ref), self.oid)
        result = self.remove()
        self.assertEqual((result["worktree"], result["branch_ref"]), ("absent", "deleted"))
        self.assertNotIn(self.ref, self.git("show-ref"))

    def test_branch_only_kept(self):
        self.git("worktree", "remove", self.path)
        result = self.remove(flags=("--keep-branch",))
        self.assertEqual((result["worktree"], result["branch_ref"]), ("absent", "kept"))
        self.assertEqual(self.git("rev-parse", self.ref), self.oid)

    def test_branch_only_refuses_moved_or_symbolic_ref(self):
        self.git("worktree", "remove", self.path)
        self.git("commit", "--allow-empty", "-qm", "advanced")
        self.git("update-ref", self.ref, "HEAD")
        self.refused("moved from the pinned commit")
        self.git("symbolic-ref", self.ref, "refs/heads/main")
        self.refused("is symbolic")

    def test_dirty_paths(self):
        fixtures = ("untracked", "local-file", "local-dir/file", "local-dir/nested", "tracked", "file")
        for name in fixtures:
            with self.subTest(name=name):
                file = self.path / name
                if name in ("local-dir/nested", "tracked"):
                    file.mkdir(parents=True, exist_ok=True)
                    self.git("init", "-q", "--template=", file)
                    (file / ".git/sentinel").write_bytes(b"private repository")
                else:
                    file.parent.mkdir(exist_ok=True)
                    file.write_bytes(b"only copy")
                self.refused("nested Git" if name == "tracked" else "dirty")
                if name == "tracked":
                    shutil.rmtree(file / ".git")
                elif file.is_dir():
                    shutil.rmtree(file)
                elif name == "file":
                    self.git("restore", "file", repo=self.path)
                else:
                    file.unlink()
                if name.startswith("local-dir/"):
                    file.parent.rmdir()

    def test_staged_rename_counts_records_and_names_both_paths(self):
        self.git("mv", "file", "renamed", repo=self.path)
        error = self.refused("1 dirty")
        for value in ("'file'", "'renamed'"):
            self.assertIn(value, error["message"])

    def test_hidden_index_edits_survive(self):
        for flag in ("assume-unchanged", "skip-worktree"):
            with self.subTest(flag=flag):
                self.git("update-index", "--" + flag, "file", repo=self.path)
                file = self.path / "file"
                file.write_bytes(b"only copy")
                self.assertEqual(self.git("--no-optional-locks", "status", "--porcelain", repo=self.path), "")
                self.refused("unsupported flag")
                file.write_bytes(b"fixture\n")
                self.git("update-index", "--no-" + flag, "file", repo=self.path)

    def test_unmerged_stage(self):
        oid = self.git("rev-parse", "HEAD:file")
        self.git("update-index", "--force-remove", "file", repo=self.path)
        result = subprocess.run([self.executable, "-C", str(self.path), "update-index", "--index-info"],
                                input=f"100644 {oid} 1\tfile\n".encode(), capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.refused("dirty status records")
        run = worktree.Git.run

        def clean_status(git, *args, **kwargs):
            if args[0] == "status":
                return subprocess.CompletedProcess(args, 0, b"", b"")
            return run(git, *args, **kwargs)

        with patch.object(worktree.Git, "run", clean_status):
            self.refused("an unmerged entry at 'file'")

    def test_initialized_submodule(self):
        self.git("worktree", "remove", self.path)
        self.git("branch", "-D", self.branch)
        submodule = self.root / "submodule"
        self.git("clone", "-q", self.repo, submodule)
        self.git("-c", "protocol.file.allow=always", "submodule", "add", "-q", submodule, "module")
        self.git("commit", "-qam", "add module")
        self.oid = self.git("rev-parse", "HEAD")
        self.make_checkout()
        self.git("-c", "protocol.file.allow=always", "submodule", "update", "--init", repo=self.path)
        self.refused("submodule")

    def test_lock_and_prunable(self):
        for args in ((), ("--reason", "first line\nsecond line")):
            with self.subTest(args=args):
                self.git("worktree", "lock", *args, self.path)
                self.refused("locked")
                self.git("worktree", "unlock", self.path)
        saved = self.path
        self.path = self.path.with_name("moved")
        saved.rename(self.path)
        self.refused("prunable")

    def test_operations_and_private_ref(self):
        states = ("rebase-merge", "rebase-apply", "MERGE_HEAD", "AUTO_MERGE", "CHERRY_PICK_HEAD",
                  "REVERT_HEAD", "sequencer", "BISECT_LOG", "BISECT_START")
        for state in states:
            with self.subTest(state=state):
                entry = self.admin / state
                if state in ("rebase-merge", "rebase-apply", "sequencer"):
                    entry.mkdir()
                elif state == "BISECT_START":
                    entry.write_text(self.branch + "\n", encoding="utf-8")
                else:
                    entry.write_text(self.oid + "\n", encoding="utf-8")
                self.refused(state)
                self.assertTrue(entry.exists())
                entry.rmdir() if entry.is_dir() else entry.unlink()
        self.git("update-ref", "refs/worktree/saved", self.oid, repo=self.path)
        self.refused("private refs")
        self.assertEqual(self.git("rev-parse", "refs/worktree/saved", repo=self.path), self.oid)

    def test_branch_ahead_and_moved(self):
        self.git("commit", "--allow-empty", "-qm", "ahead", repo=self.path)
        self.refused("pinned commit")
        ahead = self.git("rev-parse", self.ref)
        self.git("update-ref", self.ref, self.oid, ahead)
        self.refused("pinned commit", commit=ahead)

    def test_symbolic_and_dangling_branch(self):
        for target in ("refs/heads/main", "refs/heads/missing"):
            with self.subTest(target=target):
                self.git("symbolic-ref", self.ref, target)
                self.refused("symbolic")

    def test_case_variant_and_main_checkout(self):
        self.refused("case", branch=self.branch.upper())
        self.refused("main checkout", branch="main")

    def test_remote_head_in_a_slashed_remote(self):
        remote = "refs/remotes/team/upstream/"
        for name in (self.branch, self.branch.upper()):
            self.git("update-ref", remote + name, self.oid)
            self.git("symbolic-ref", remote + "HEAD", remote + name)
            self.refused("remote HEAD")
            self.git("update-ref", "-d", remote + name)

    def test_remote_head_uses_a_symbolic_ref_chain(self):
        remote = "refs/remotes/team/upstream/"
        self.git("update-ref", remote + "renamed", self.oid)
        self.git("symbolic-ref", remote + self.branch, remote + "renamed")
        self.git("symbolic-ref", remote + "HEAD", remote + self.branch)
        self.refused("remote HEAD")

    def use_reftable_checkout(self):
        self.repo = self.root / "reftable"
        args = [self.executable, "init", "-q", "--template=", "-b", "main",
                "--object-format=sha256", "--ref-format=reftable", str(self.repo)]
        result = subprocess.run(args, capture_output=True, timeout=30)
        if result.returncode and b"unknown option" in result.stderr:
            self.skipTest("Git does not support reftable")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.git("commit", "--allow-empty", "-qm", "reftable fixture")
        self.oid = self.git("rev-parse", "HEAD")
        self.make_checkout()

    def test_dangling_private_ref_files(self):
        ref = "refs/worktree/private/saved"
        self.git("symbolic-ref", ref, "refs/heads/missing", repo=self.path)
        self.refused("private refs under refs/worktree")
        self.assertEqual(self.git("symbolic-ref", ref, repo=self.path), "refs/heads/missing")

    def test_dangling_private_ref_reftable(self):
        self.use_reftable_checkout()
        ref = "refs/worktree/private/saved"
        self.git("symbolic-ref", ref, "refs/heads/missing", repo=self.path)
        self.refused("reftable refs")
        self.assertEqual(self.git("symbolic-ref", ref, repo=self.path), "refs/heads/missing")

    def test_unconfigured_dangling_remote_head_files(self):
        remote = "refs/remotes/team/upstream/"
        self.git("symbolic-ref", remote + "HEAD", remote + self.branch)
        self.refused("matches remote HEAD")
        self.assertEqual(self.git("symbolic-ref", remote + "HEAD"), remote + self.branch)

    def test_configured_dangling_remote_head_reftable(self):
        self.use_reftable_checkout()
        remote = "refs/remotes/team/upstream/"
        self.git("remote", "add", "team/upstream", self.root / "unused")
        self.git("symbolic-ref", remote + "HEAD", remote + self.branch)
        self.refused("matches remote HEAD")
        self.assertEqual(self.git("symbolic-ref", remote + "HEAD"), remote + self.branch)

    def test_unconfigured_dangling_remote_head_reftable(self):
        self.use_reftable_checkout()
        remote = "refs/remotes/team/upstream/"
        self.git("symbolic-ref", remote + "HEAD", remote + self.branch)
        self.refused("reftable refs")
        self.assertEqual(self.git("symbolic-ref", remote + "HEAD"), remote + self.branch)

    def test_dangling_case_alias_files(self):
        alias = "refs/heads/FEAT/example"
        if (self.repo / ".git" / alias).exists():
            # Case-insensitive volumes cannot store both names at once.
            self.git("worktree", "remove", self.path)
            self.git("branch", "-D", self.branch)
        self.git("symbolic-ref", alias, "refs/heads/missing")
        self.refused("only in case")
        self.assertEqual(self.git("symbolic-ref", alias), "refs/heads/missing")

    def test_dangling_case_alias_reftable(self):
        self.use_reftable_checkout()
        alias = "refs/heads/FEAT/example"
        self.git("symbolic-ref", alias, "refs/heads/missing")
        self.refused("reftable refs")
        self.assertEqual(self.git("symbolic-ref", alias), "refs/heads/missing")

    def test_branch_only_refuses_dangling_case_alias_reftable(self):
        self.use_reftable_checkout()
        self.git("worktree", "remove", self.path)
        alias = "refs/heads/FEAT/example"
        self.git("symbolic-ref", alias, "refs/heads/missing")
        self.refused("reftable refs")
        self.assertEqual(self.git("rev-parse", self.ref), self.oid)
        self.assertEqual(self.git("symbolic-ref", alias), "refs/heads/missing")

    def test_reftable_no_write_outcomes_with_unrelated_dangling_ref(self):
        self.use_reftable_checkout()
        self.git("worktree", "remove", self.path)
        dangling = "refs/tags/unrelated"
        self.git("symbolic-ref", dangling, "refs/heads/missing")
        for branch_state in ("kept", "absent"):
            with self.subTest(branch_state=branch_state):
                if branch_state == "absent":
                    self.git("branch", "-D", self.branch)
                before = self.snapshot()
                flags = ("--keep-branch",) if branch_state == "kept" else ()
                result = self.remove(flags=flags)
                self.assertEqual((result["worktree"], result["branch_ref"]), ("absent", branch_state))
                self.assertEqual(self.snapshot(), before)
                self.assertEqual(self.git("symbolic-ref", dangling), "refs/heads/missing")

    def test_reftable_timeout_reports_cause(self):
        self.use_reftable_checkout()
        run = subprocess.run
        timeouts = []

        def time_out(argv, **kwargs):
            if "fsck" in argv:
                timeouts.append(kwargs["timeout"])
                raise subprocess.TimeoutExpired(argv, kwargs["timeout"])
            return run(argv, **kwargs)

        with patch.object(worktree.subprocess, "run", side_effect=time_out):
            self.refused("Git timed out.")
        self.assertEqual(timeouts, [120])

    def test_clean_reftable_remove_and_repeat(self):
        self.use_reftable_checkout()
        result = self.remove()
        self.assertEqual((result["worktree"], result["branch_ref"]), ("removed", "deleted"))
        result = self.remove()
        self.assertEqual((result["worktree"], result["branch_ref"]), ("absent", "absent"))

    def test_detached_rebase_elsewhere_reserves_branch(self):
        elsewhere = self.root / "elsewhere"
        self.git("worktree", "add", "-q", "--detach", elsewhere, self.oid)
        admin = Path(self.git("rev-parse", "--absolute-git-dir", repo=elsewhere))
        for name in ("rebase-merge", "rebase-apply", "BISECT_START"):
            if name.startswith("rebase"):
                (admin / name).mkdir()
                entry = admin / name / "head-name"
                entry.write_text(self.ref + "\n", encoding="utf-8")
            else:
                entry = admin / name
                entry.write_text(self.branch + "\n", encoding="utf-8")
            self.refused(name)
            entry.unlink()

    def test_target_registered_to_another_branch_or_detached(self):
        self.git("switch", "-qc", "other", repo=self.path)
        self.refused("registered to another branch or detached")
        self.git("switch", "-q", "--detach", repo=self.path)
        self.refused("registered to another branch or detached")

    def test_unregistered_directory_and_branch_elsewhere(self):
        original = self.path
        self.path = original.with_name("moved")
        self.git("worktree", "move", original, self.path)
        self.refused("elsewhere")
        self.git("switch", "-qc", "other", repo=self.path)
        original.mkdir()
        file = original / "only-copy"
        file.write_bytes(b"leftover")
        self.refused("not registered")
        self.assertEqual(file.read_bytes(), b"leftover")

    def test_repo_and_cwd_inside_target(self):
        self.refused("--repo", repo=self.path / "tracked")
        with chdir(self.path / "tracked"):
            self.refused("current working directory")

    def test_commit_and_branch_usage(self):
        self.refused("existing commit", commit="0" * len(self.oid))
        self.refused("existing commit", commit=self.git("rev-parse", "HEAD:file"))
        self.refused("--commit", code=2, commit="F" * len(self.oid))
        self.refused("--branch", code=2, branch="bad branch")

    def test_terminal_refusals(self):
        for state in ("live", "finished"):
            with self.subTest(state=state):
                self.listing(self.terminal_row(self.root), self.terminal_row(self.path / "tracked", state))
                error = self.refused(f"t101 ({state})")
                self.assertIn("belongs to this task", error["hint"])
        for row in ({"address": "t101", "state": "live"}, self.terminal_row("relative"),
                    self.terminal_row(str(self.path) + "\0"), dict(self.terminal_row(self.path), address=""),
                    self.terminal_row(self.path, "spawn_pending")):
            self.listing(row)
            self.refused("terminal listing")
        for hidden in (1, False, None):
            self.listing(self.terminal_row(self.root), hidden_finished=hidden)
            self.refused("terminal listing")
        for code, data in ((0, b"{"), (5, b"")):
            self.capture.return_value = (code, data)
            self.refused("terminal listing")
        for exc in (subprocess.TimeoutExpired("hc", 2), terminal_activity.OutputTooLarge()):
            with patch.object(terminal_activity, "capture_listing", side_effect=exc):
                self.refused("terminal listing")
        with patch.dict(os.environ, HC_TERMINAL_ID=""):
            error = self.refused("owning Herdr session")
            self.assertIn("owning Herdr GUI session", error["hint"])
        with patch.object(worktree.harnesses, "resolve_executable", return_value="hc"):
            self.refused("absolute")

    def ledger_command(self, *argv):
        out = io.StringIO()
        with redirect_stdout(out):
            code = main([*argv, "--json", "--home", str(self.home)])
        self.assertEqual(code, 0, out.getvalue())

    def record_attempt(self, worktree_path, attempt="fixture-attempt"):
        self.ledger_command("assign", "--task-id", "fixture-task", "--attempt-id", attempt,
                            "--role", "implementation", "--harness", "codex", "--model", "example", "--effort", "high",
                            "--harness-version", "1.2.3", "--trust-level", "trusted", "--worktree", worktree_path)
        return self.home / ".agents/local/ledger.db"

    def assess_attempt(self, attempt="fixture-attempt"):
        self.ledger_command("assess", "--attempt-id", attempt, "--outcome", "pass", "--scope-clean", "true",
                            "--evidence", "fixture", "--assessor", "tech-lead")

    def test_unassessed_attempts_overlap_and_unknown_path(self):
        candidates = (str(self.path), str(self.path / "tracked"), str(self.path.parent),
                      "~/" + self.path.relative_to(self.home).as_posix(), "relative")
        for index, name in enumerate(candidates):
            with self.subTest(name=name):
                attempt = f"fixture-attempt-{index}"
                self.record_attempt(name, attempt)
                error = self.refused(attempt)
                self.assertIn("fixture-task", error["message"])
                self.assertIn("Assess the attempt after you verify its result", error["hint"])
                self.assess_attempt(attempt)

    def test_assessed_attempt_is_ignored(self):
        database = self.record_attempt(str(self.path))
        self.assess_attempt()
        before = database.read_bytes()
        self.assertEqual(self.remove()["worktree"], "removed")
        self.assertEqual(database.read_bytes(), before)

    def test_damaged_ledger_and_orphan_sidecars(self):
        database = self.home / ".agents/local/ledger.db"
        database.parent.mkdir(parents=True)
        for suffix in ("", "-wal", "-shm", "-journal"):
            with self.subTest(suffix=suffix):
                file = database.with_name(database.name + suffix)
                file.write_bytes(b"sentinel")
                error = self.refused("database" if not suffix else "independent ledger")
                self.assertIn("Restore a verified backup", error["hint"])
                self.assertEqual(file.read_bytes(), b"sentinel")
                file.unlink()

    def test_path_aliases(self):
        alias = self.root / "alias"
        try:
            if os.name == "nt":
                paths.create_junction(alias, self.path.parent)
            else:
                alias.symlink_to(self.path.parent, target_is_directory=True)
        except OSError as exc:
            if os.name == "nt":
                self.skipTest(f"Junction unavailable: {exc}")
            raise
        self.listing(self.terminal_row(alias / self.path.name / "tracked"))
        self.refused("t101")
        alternate = self.path.with_name(self.path.name.upper())
        if alternate.exists():
            self.listing(self.terminal_row(alternate / "tracked"))
            self.refused("t101")

    def test_symlinked_worktree_root(self):
        self.git("worktree", "remove", self.path)
        self.git("branch", "-D", self.branch)
        root = self.root / "owner root"
        self.output.rename(root)
        try:
            if os.name == "nt":
                paths.create_junction(self.output, root)
            else:
                self.output.symlink_to(root, target_is_directory=True)
        except OSError as exc:
            if os.name == "nt":
                self.skipTest(f"Junction unavailable: {exc}")
            raise
        self.make_checkout()
        self.assertEqual(self.remove()["worktree"], "removed")
        self.assertTrue((root / "source").is_dir())

    def test_terminal_appears_during_recheck(self):
        clear = self.capture.return_value
        self.listing(self.terminal_row(self.path))
        occupied = self.capture.return_value
        with patch.object(terminal_activity, "capture_listing", side_effect=(clear, occupied)):
            self.refused("t101")

    def test_checkout_appears_between_writes(self):
        elsewhere = self.root / "elsewhere"
        self.git("worktree", "add", "-q", "--detach", elsewhere, self.oid)
        run = worktree.Git.run

        def checkout_after_removal(git, *args, **kwargs):
            result = run(git, *args, **kwargs)
            if args[:2] == ("worktree", "remove"):
                self.assertEqual(result.returncode, 0)
                self.git("switch", "-q", self.branch, repo=elsewhere)
            return result

        with patch.object(worktree.Git, "run", checkout_after_removal):
            error = self.remove(code=1)["error"]
        self.assert_residue(error, "checked out elsewhere", "removed", path="no", registered="no", ref="yes")
        self.assertEqual(self.git("rev-parse", "HEAD", repo=elsewhere), self.oid)

    def test_removal_failure_reports_an_unregistered_leftover(self):
        run = worktree.Git.run

        def leave_leftover(git, *args, **kwargs):
            result = run(git, *args, **kwargs)
            if args[:2] == ("worktree", "remove"):
                self.assertEqual(result.returncode, 0)
                self.path.mkdir()
                (self.path / "leftover").write_bytes(b"only copy")
                result.returncode = 255
            return result

        with patch.object(worktree.Git, "run", leave_leftover):
            error = self.remove(code=1)["error"]
        self.assert_residue(error, "git worktree remove failed", "unverified", path="yes", registered="no", ref="yes")
        self.assertIn("remove it by hand", error["hint"])
        self.assertEqual((self.path / "leftover").read_bytes(), b"only copy")

    def test_removal_timeout_has_single_sentence_boundary(self):
        run = worktree.Git.run

        def time_out(git, *args, **kwargs):
            if args[:2] == ("worktree", "remove"):
                raise worktree.WorktreeError("Git timed out.")
            return run(git, *args, **kwargs)

        with patch.object(worktree.Git, "run", time_out):
            self.refused("Git timed out. Worktree: unverified")

    def test_ref_write_failure_reports_that_worktree_was_removed(self):
        run = worktree.Git.run

        def fail_ref_write(git, *args, **kwargs):
            if args[0] == "update-ref":
                self.assertEqual(args, ("update-ref", "--no-deref", "-d", self.ref, self.oid))
                return subprocess.CompletedProcess(args, 128, b"", b"fixture diagnostics")
            return run(git, *args, **kwargs)

        with patch.object(worktree.Git, "run", fail_ref_write):
            error = self.remove(code=1)["error"]
        self.assert_residue(error, "git update-ref failed", "removed", path="no", registered="no", ref="yes")
        self.assertNotIn("fixture diagnostics", error["message"])

    def assert_residue(self, error, stage, state, *, path, registered, ref):
        for text in (stage, f"Worktree: {state}", f"path exists: {path}",
                     f"worktree registered: {registered}", f"{self.ref} exists: {ref}"):
            self.assertIn(text, error["message"])

    @unittest.skipUnless(sys.platform == "darwin", "Requires a Unicode-normalizing filesystem")
    def test_mac_unicode_alias(self):
        self.make_checkout("feat/caf\u00e9")
        alias = self.path.with_name("feat-cafe\u0301")
        if not alias.exists():
            self.skipTest("This volume distinguishes composed and decomposed names")
        self.listing(self.terminal_row(alias / "tracked"))
        self.refused("t101", branch="feat/caf\u00e9")

    def test_mac_casefold_preserves_canonical_equivalence(self):
        noncanonical = "feat-\u03b1\u0345\u0301"
        precomposed = "feat-\u1fb4"
        with patch.object(worktree_remove.sys, "platform", "darwin"):
            self.assertEqual(
                worktree_remove.comparable_parts((noncanonical,), fold_case=True),
                worktree_remove.comparable_parts((precomposed,), fold_case=True),
            )

    @unittest.skipUnless(sys.platform == "darwin", "Requires macOS Unicode path comparison")
    def test_mac_terminal_unicode_alias_when_checkout_absent(self):
        branch = "feat/caf\u00e9"
        self.make_checkout(branch)
        alias = self.path.with_name("feat-cafe\u0301")
        self.git("worktree", "remove", self.path)
        self.listing(self.terminal_row(alias / "tracked"))
        self.refused("t101 (live)", branch=branch)

    @unittest.skipUnless(sys.platform == "darwin", "Requires macOS Unicode path comparison")
    def test_mac_ledger_unicode_alias_when_checkout_absent(self):
        branch = "feat/caf\u00e9"
        self.make_checkout(branch)
        alias = self.path.with_name("feat-cafe\u0301")
        self.git("worktree", "remove", self.path)
        database = self.record_attempt(str(alias))
        before = database.read_bytes()
        self.refused("fixture-attempt' for task 'fixture-task' overlaps", branch=branch)
        self.assertEqual(database.read_bytes(), before)

    @unittest.skipUnless(sys.platform == "darwin", "Requires macOS Unicode path comparison")
    def test_mac_existing_unicode_ancestor_when_checkout_absent(self):
        root = self.root / "caf\u00e9"
        root.mkdir()
        alias = self.root / "cafe\u0301"
        if not alias.exists():
            self.skipTest("This volume distinguishes composed and decomposed names")
        self.git("worktree", "remove", self.path)
        self.settings.write_text(json.dumps({"worktrees": {"directory": str(root)}}), encoding="utf-8")
        old_path = alias / self.repo.name / self.path.name
        self.record_attempt(str(old_path))
        self.listing(self.terminal_row(old_path / "tracked"))
        self.refused("t101 (live)")
        self.listing()
        self.refused("fixture-attempt' for task 'fixture-task' overlaps")

    @unittest.skipUnless(sys.platform == "darwin", "Requires macOS Unicode path comparison")
    def test_mac_prunable_unicode_registration_when_checkout_absent(self):
        self.path = self.path.with_name("feat-cafe\u0301")
        self.git("worktree", "add", "-q", "--detach", self.path)
        self.admin = Path(self.git("rev-parse", "--absolute-git-dir", repo=self.path))
        shutil.rmtree(self.path)
        self.git("branch", "feat/caf\u00e9")
        self.refused("prunable", branch="feat/caf\u00e9")

    def test_unrelated_terminal_below_a_file(self):
        parent = self.root / "former terminal directory"
        parent.touch()
        self.listing(self.terminal_row(parent / "child", "finished"))
        self.assertEqual(self.remove()["worktree"], "removed")

    def test_unrelated_prunable_registration_below_a_file(self):
        parent = self.root / "former checkout directory"
        parent.mkdir()
        elsewhere = parent / "child"
        self.git("worktree", "add", "-q", "--detach", elsewhere)
        admin = Path(self.git("rev-parse", "--absolute-git-dir", repo=elsewhere))
        shutil.rmtree(parent)
        parent.touch()
        self.assertEqual(self.remove()["worktree"], "removed")
        self.assertTrue(admin.exists())

    def test_ordinary_file_in_worktree_admin_parent(self):
        metadata = self.admin.parent / ".DS_Store"
        metadata.write_bytes(b"fixture")
        self.assertEqual(self.remove()["worktree"], "removed")
        self.assertEqual(metadata.read_bytes(), b"fixture")

    def test_link_in_worktree_admin_parent_is_refused(self):
        target = self.root / "unrelated"
        target.mkdir()
        link = self.admin.parent / "linked"
        if os.name == "nt":
            paths.create_junction(link, target)
        else:
            link.symlink_to(target, target_is_directory=True)
        self.refused("Cannot verify worktree reservations through a link")

    def test_nested_git_case_variant_is_refused(self):
        (self.path / "tracked/.GIT").mkdir()
        with self.assertRaisesRegex(worktree.WorktreeError, "nested Git data"):
            worktree_remove.check_nested_git(self.path)

    def test_text_and_help(self):
        for tty in (False, True):
            if tty:
                self.make_checkout()
            shown = self.remove(tty=tty, flags=("--no-color",))
            for label, value in (("Path", self.path), ("Branch", self.branch), ("Commit", self.oid),
                                 ("Worktree", "removed"), ("Branch ref", "deleted")):
                self.assertIn(f"{label}: {value}", shown)
        for argv, expected in ((["worktree", "--help"], "{add,remove}"),
                               (["worktree", "remove", "--help"], "--keep-branch")):
            out = io.StringIO()
            with redirect_stdout(out), self.assertRaises(SystemExit) as exc:
                main(argv)
            self.assertEqual(exc.exception.code, 0)
            self.assertIn(expected, out.getvalue())
