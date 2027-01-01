"""Exercise worktree creation via the CLI with disposable Git repositories."""

import io
import json
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import tests  # Add the source tree to sys.path.
from gongyu import harnesses, herdr, paths
from gongyu.cli import main


class Terminal(io.StringIO):
    def isatty(self):
        return True


class WorktreeFixture(unittest.TestCase):
    def setUp(self):
        self.executable = harnesses.resolve_executable("git")
        self.assertIsNotNone(self.executable, "Git is required for worktree tests")
        scratch = tempfile.TemporaryDirectory(prefix="gy-")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        self.output = self.home / ".herdr/worktrees"
        self.settings = self.home / ".config/herdr-app/settings.json"
        self.settings.parent.mkdir(parents=True)
        self.repo = self.root / "source"
        self.enterContext(patch.dict(os.environ, {
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_AUTHOR_NAME": "Fixture", "GIT_AUTHOR_EMAIL": "fixture@localhost",
            "GIT_COMMITTER_NAME": "Fixture", "GIT_COMMITTER_EMAIL": "fixture@localhost",
        }))
        self.git("init", "-q", "--template=", "-b", "main", self.repo, repo=self.root)
        (self.repo / "file").write_text("fixture\n", encoding="utf-8")
        self.git("add", "file")
        self.git("commit", "-qm", "fixture")
        self.oid = self.git("rev-parse", "HEAD")

    def git(self, *args, repo=None):
        process = subprocess.run([self.executable, "-C", str(repo or self.repo), *map(str, args)],
                                 stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
        self.assertEqual(process.returncode, 0, process.stderr.decode("utf-8", "replace"))
        return os.fsdecode(process.stdout).rstrip("\r\n")


class WorktreeTests(WorktreeFixture):
    def setUp(self):
        super().setUp()
        self.enterContext(patch("gongyu.cli.ledger.run", side_effect=AssertionError("Unexpected ledger access")))

    def call(self, *, repo=None, branch="feat/example", base="HEAD", home=True, flags=(), code=0,
             as_json=True, terminal=False):
        args = ["worktree", "add", f"--repo={self.repo if repo is None else repo}",
                f"--branch={branch}", f"--base={base}", *flags]
        if home:
            args.extend(("--home", str(self.home)))
        if as_json:
            args.append("--json")
        out = Terminal() if terminal else io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()) as err:
            self.assertEqual(main(args), code, out.getvalue() + err.getvalue())
        if not as_json:
            self.assertEqual(err.getvalue(), "")
            return out.getvalue()
        self.assertEqual(err.getvalue(), "")
        report = json.loads(out.getvalue())
        self.assertEqual((report["schema_version"], report["command"], report["exit_code"]),
                         (5, "worktree add", code))
        self.assertNotIn("next", report)
        return report

    def error(self, *, code=1, unchanged=True, **kwargs):
        report = self.call(code=code, **kwargs)
        self.assertEqual(report["error"]["code"], "invalid_usage" if code == 2 else "operation_failed")
        if unchanged:
            self.assertFalse(self.output.exists())
        return report["error"]

    def test_default_json_and_readback_from_a_nested_directory(self):
        subdir = self.repo / "subdir"
        subdir.mkdir()
        data = self.call(repo=subdir, branch="feat/caf\u00e9")
        target = self.output / "source/feat-caf\u00e9"
        self.assertEqual(data.keys(), {"schema_version", "command", "version", "exit_code",
                                       "path", "branch", "base", "commit"})
        self.assertEqual(Path(data["path"]), target)
        self.assertEqual(data["branch"], "feat/caf\u00e9")
        self.assertEqual(data["base"], "HEAD")
        self.assertEqual(data["commit"], self.oid)
        self.assertEqual(self.git("symbolic-ref", "HEAD", repo=target), "refs/heads/feat/caf\u00e9")
        self.assertEqual(self.git("rev-parse", "HEAD", repo=target), self.oid)
        self.assertFalse((self.home / ".agents").exists())

    def test_text_on_terminal_and_redirected(self):
        settings = {"worktrees": {"directory": "~/a " + "long " * 10 + "path"}}
        self.settings.write_text(json.dumps(settings), encoding="utf-8")
        for terminal, branch in ((True, "test/terminal"), (False, "test/redirected")):
            with self.subTest(terminal=terminal), patch.dict(os.environ, TERM="xterm-256color", NO_COLOR=""):
                out = self.call(branch=branch, as_json=False, terminal=terminal)
                target = self.home / settings["worktrees"]["directory"][2:] / "source" / branch.replace("/", "-")
                self.assertIn(str(target), out)
                for value in (branch, "HEAD", self.oid):
                    self.assertIn(value, out)

    def test_settings_default_and_custom_app_home(self):
        for i, value in enumerate(("{}", '{"worktrees":{}}', '{"worktrees":{"directory":null}}')):
            self.settings.write_text(value, encoding="utf-8")
            with patch.dict(os.environ, HERDR_APP_HOME="relative/path", CODEX_HOME="relative"):
                data = self.call(branch=f"default-{i}")
            self.assertEqual(Path(data["path"]), self.output / "source" / f"default-{i}")
        app = self.home / "app with spaces"
        app.mkdir()
        (app / "settings.json").write_text('{"worktrees":{"directory":"~/custom root"}}', encoding="utf-8")
        with patch("pathlib.Path.home", return_value=self.home):
            with patch.dict(os.environ, HERDR_APP_HOME=str(app)):
                data = self.call(branch="env", home=False)
            with patch.dict(os.environ, HERDR_APP_HOME="relative/path"):
                explicit = self.call(branch="flag", flags=("--herdr-app-home", "~/app with spaces"))
        self.assertEqual(Path(data["path"]), self.home / "custom root/source/env")
        self.assertEqual(Path(explicit["path"]), self.home / "custom root/source/flag")

    def test_invalid_settings_and_doctor_agree(self):
        homes = paths.Homes(self.home, self.home / "codex", self.home / "copilot",
                            self.home / "core", self.settings.parent)
        values = ("{", "[]", '{"value":NaN}', '{"value":1e99999999999999999999}',
                  '{"worktrees":null}', '{"worktrees":false}',
                  '{"worktrees":{},"worktrees":{}}', '{"worktrees":{"directory":12}}',
                  '{"worktrees":{"directory":""}}', '{"worktrees":{"directory":"relative"}}',
                  '{"worktrees":{"directory":" ~/outside"}}', '{"worktrees":{"directory":"~/outside "}}',
                  '{"worktrees":{"directory":"~/outside\u00a0"}}', '{"worktrees":{"directory":"~/../outside"}}')
        for value in values:
            with self.subTest(value=value):
                self.settings.write_text(value, encoding="utf-8")
                issue, = herdr.inspect(homes)
                self.assertIn("settings.json", issue)
                self.assertIn(issue.split("settings.json: ", 1)[1], self.error()["message"])
        self.assertEqual(self.git("for-each-ref", "--format=%(refname)", "refs/heads"), "refs/heads/main")

    def test_settings_nonregular_and_unreadable(self):
        self.settings.mkdir()
        self.assertIn("expected a regular file", self.error()["message"])
        self.settings.rmdir()
        self.settings.touch()
        with patch.object(Path, "read_text", side_effect=PermissionError("fixture read denied")):
            self.assertIn("fixture read denied", self.error()["message"])

    def test_dangling_settings_link(self):
        self.symlink(self.settings, self.root / "missing")
        self.assertIn("settings.json", self.error()["message"])

    def test_invalid_ambient_and_explicit_homes(self):
        for value in ("", "relative"):
            with self.subTest(value=value), patch.dict(os.environ, HERDR_APP_HOME=value), \
                    patch("pathlib.Path.home", return_value=self.home):
                self.assertIn("HERDR_APP_HOME", self.error(home=False)["message"])
        for option in ("--home", "--herdr-app-home"):
            for value in ("", "relative"):
                self.assertIn(option, self.error(home=option != "--home", flags=(f"{option}={value}",),
                                                 code=2)["message"])

    def test_linked_repo_uses_main_name_and_linked_head(self):
        linked = self.root / "already-linked"
        self.git("worktree", "add", "-qb", "other", linked, self.oid)
        self.git("commit", "--allow-empty", "-qm", "linked", repo=linked)
        data = self.call(repo=linked)
        self.assertEqual(data["commit"], self.git("rev-parse", "HEAD", repo=linked))
        self.assertNotEqual(data["commit"], self.oid)
        self.assertEqual(Path(data["path"]), self.output / "source/feat-example")

    def test_reject_unsupported_layouts(self):
        bare = self.root / "bare"
        bare_linked = self.root / "bare-linked"
        separate = self.root / "separate"
        self.git("clone", "-q", "--bare", self.repo, bare)
        self.git("worktree", "add", "-qb", "bare-topic", bare_linked, "HEAD", repo=bare)
        self.git("init", "-q", "--separate-git-dir", self.root / "separate.git", separate)
        self.git("-c", "protocol.file.allow=always", "submodule", "add", "-q", self.repo, "module")
        broken = self.root / "broken"
        broken.mkdir()
        (broken / ".git").write_text("gitdir: ../missing\n", encoding="utf-8")
        for repo in (bare, bare_linked, separate, self.repo / "module", broken, self.root):
            with self.subTest(repo=repo):
                self.error(repo=repo)
        self.assertIn("git worktree repair", self.error(repo=broken)["hint"])

    def test_ignores_ambient_git_repository_selectors(self):
        foreign = self.root / "foreign"
        self.git("clone", "-q", self.repo, foreign)
        before = self.git("show-ref", repo=foreign)
        with patch.dict(os.environ, GIT_DIR=str(foreign / ".git"), GIT_WORK_TREE=str(foreign),
                        GIT_COMMON_DIR=str(foreign / ".git"), GIT_INDEX_FILE=str(foreign / ".git/index"),
                        GIT_OBJECT_DIRECTORY=str(foreign / ".git/objects"),
                        GIT_CEILING_DIRECTORIES=str(self.repo)):
            self.call()
        self.assertEqual(self.git("show-ref", repo=foreign), before)
        self.assertIn("refs/heads/feat/example", self.git("show-ref"))

    def test_usage_and_portable_branch_validation(self):
        for option, kwargs in (("--repo", {"repo": ""}), ("--base", {"base": " "}), ("--branch", {"branch": ""})):
            self.assertIn(option, self.error(code=2, **kwargs)["message"])
        branches = ("-topic", "refs/heads/x", "@{-1}", "feat\\x", "f<x", "f>x", "f:x", 'f"x',
                    "f|x", "f?x", "f*x", "f x", "f\tx", "f\x7fx", "f\u200bx", "feat/../x", "feat/./x",
                    "feat/CON", "CON/topic", "feat./x", "feat/aux.txt", "feat/COM\u00b9",
                    "feat/lpt\u00b2.txt", "feat/LPT\u00b3", "feat/NUL", "feat/PRN", "feat/LPT9",
                    "feat/COM1", "feat/CONIN$", "feat/CONOUT$.txt", "con.out/topic",
                    "feat/.x", "feat/x.lock", "feat//x")
        for branch in branches:
            with self.subTest(branch=branch):
                self.assertIn("--branch", self.error(code=2, branch=branch)["message"])
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(["worktree", "add", "--json"]), 2)
        self.assertEqual(json.loads(out.getvalue())["command"], "worktree add")

    def test_branch_conflicts_in_packed_refs_and_both_prefix_directions(self):
        self.git("branch", "Feat/Case")
        self.git("pack-refs", "--all")
        for name in ("Feat/Case", "feat/case", "feat", "feat/case/child"):
            with self.subTest(name=name):
                self.assertIn("branch", self.error(branch=name)["message"])

    def test_registered_unborn_branch(self):
        linked = self.root / "unborn"
        self.git("worktree", "add", "-q", "--detach", linked, self.oid)
        self.git("symbolic-ref", "HEAD", "refs/heads/feat/example", repo=linked)
        self.assertIn("registered", self.error()["message"])

    def test_base_resolution(self):
        for base in ("missing", "^HEAD", "--help"):
            with self.subTest(base=base):
                self.assertIn("--base", self.error(base=base)["message"])
        self.git("branch", "same")
        self.git("tag", "same")
        self.assertIn("fully qualified ref", self.error(base="same")["hint"])
        self.git("tag", "-am", "fixture tag", "annotated")
        for branch, base in (("tag", "refs/tags/annotated"), ("oid", self.oid)):
            data = self.call(branch=branch, base=base)
            self.assertEqual((data["base"], data["commit"]), (base, self.oid))

    def symlink(self, link, target):
        try:
            link.symlink_to(target, target_is_directory=target.is_dir())
        except OSError as exc:
            if os.name == "nt" and exc.winerror in (5, 1314):
                self.skipTest("Creating symlinks requires Windows Developer Mode or privilege")
            raise

    def test_existing_directory_and_file_at_destination(self):
        target = self.output / "source/feat-example"
        target.mkdir(parents=True)
        self.assertIn("exists", self.error(unchanged=False)["message"])
        self.assertFalse(list(target.iterdir()))
        target.rmdir()
        target.write_text("sentinel", encoding="utf-8")
        self.assertIn("exists", self.error(unchanged=False)["message"])
        self.assertEqual(target.read_text(encoding="utf-8"), "sentinel")
        self.assertNotIn("refs/heads/feat/example", self.git("show-ref"))

    def test_case_equivalent_leaf_is_a_collision(self):
        existing = self.output / "source/FEAT-EXAMPLE"
        existing.mkdir(parents=True)
        self.assertIn("exists", self.error(unchanged=False)["message"])
        self.assertEqual(list(existing.parent.iterdir()), [existing])
        self.assertNotIn("refs/heads/feat/example", self.git("show-ref"))

    def test_existing_directory_and_dangling_symlinks_at_destination(self):
        target = self.output / "source/feat-example"
        target.parent.mkdir(parents=True)
        sentinel = self.root / "sentinel"
        sentinel.mkdir()
        for name in (sentinel, sentinel / "missing"):
            self.symlink(target, name)
            self.assertIn("exists", self.error(unchanged=False)["message"])
            self.assertTrue(target.is_symlink())
            target.unlink()
        self.assertFalse(list(sentinel.iterdir()))

    def test_root_link_allowed_and_repo_parent_link_rejected(self):
        owner = self.root / "owner worktrees"
        owner.mkdir()
        self.output.parent.mkdir()
        self.symlink(self.output, owner)
        data = self.call()
        self.assertEqual(Path(data["path"]), self.output / "source/feat-example")
        (owner / "other").mkdir()
        foreign = self.root / "foreign"
        self.git("clone", "-q", self.repo, foreign)
        self.symlink(owner / "foreign", owner / "other")
        self.assertIn("ordinary directory", self.error(repo=foreign, unchanged=False)["message"])
        self.assertFalse(list((owner / "other").iterdir()))

    def test_invalid_ancestor_and_root_in_git_directory(self):
        self.output.parent.write_text("sentinel", encoding="utf-8")
        self.assertIn("ancestor", self.error()["message"])
        self.settings.write_text(json.dumps({"worktrees": {"directory": str(self.repo / ".git")}}),
                                 encoding="utf-8")
        self.assertIn("Git directory", self.error()["message"])
        self.assertFalse((self.repo / ".git/source").exists())

    def test_flattened_slug_collision(self):
        first = self.call(branch="feat/a-b")
        self.assertIn("registered", self.error(branch="feat-a/b", unchanged=False)["message"])
        Path(first["path"]).rename(self.root / "moved")
        self.assertIn("registered", self.error(branch="feat-a/b", unchanged=False)["message"])
        self.assertNotIn("refs/heads/feat-a/b", self.git("show-ref"))

    def test_exclusive_mkdir_rejects_a_leaf_created_after_preflight(self):
        target = self.output / "source/feat-example"
        mkdir = os.mkdir

        def create_first(path, *args, **kwargs):
            if Path(path) == target:
                mkdir(path)
            return mkdir(path, *args, **kwargs)

        with patch("gongyu.worktree.os.mkdir", side_effect=create_first):
            self.assertIn("exists", self.error(unchanged=False)["message"])
        self.assertFalse(list(target.iterdir()))
        self.assertNotIn("refs/heads/feat/example", self.git("show-ref"))

    def test_post_checkout_hook_failure_reports_remaining_worktree(self):
        hook = self.repo / ".git/hooks/post-checkout"
        hook.parent.mkdir(exist_ok=True)
        hook.write_bytes(b"#!/bin/sh\necho 'fixture hook output' >&2\nexit 1\n")
        hook.chmod(0o755)
        error = self.error(unchanged=False)
        self.assertNotIn("fixture hook output", error["message"])
        self.assert_residue(error, "git worktree add", path="yes", registered="yes", branch="yes")
        self.assertTrue((self.output / "source/feat-example/file").exists())

    def test_required_smudge_failure_reports_remaining_branch(self):
        (self.repo / ".gitattributes").write_text("file filter=fixture\n", encoding="utf-8")
        self.git("add", ".gitattributes")
        self.git("commit", "-qm", "mark file")
        self.oid = self.git("rev-parse", "HEAD")
        self.git("config", "filter.fixture.required", "true")
        self.git("config", "filter.fixture.smudge", "exit 1")
        error = self.error(unchanged=False)
        self.assert_residue(error, "git worktree add", path="no", registered="no", branch="yes")
        self.assertFalse((self.output / "source/feat-example").exists())
        self.assertIn("refs/heads/feat/example", self.git("show-ref"))

    def test_readback_mismatch_reports_residue_without_removing(self):
        from gongyu import worktree
        with patch.object(worktree, "verify_checkout", return_value=False):
            error = self.error(unchanged=False)
        self.assert_residue(error, "readback", path="yes", registered="yes", branch="yes")
        self.assertTrue((self.output / "source/feat-example/file").exists())

    def test_creation_timeout_releases_the_empty_reservation(self):
        run = subprocess.run

        def time_out(argv, **kwargs):
            if argv[3:5] == ["worktree", "add"]:
                raise subprocess.TimeoutExpired(argv, kwargs["timeout"])
            return run(argv, **kwargs)

        with patch("gongyu.worktree.subprocess.run", side_effect=time_out):
            error = self.error(unchanged=False)
        self.assertIn("timed out", error["message"])
        self.assert_residue(error, "git worktree add", path="no", registered="no", branch="no")

    def assert_residue(self, error, stage, *, path, registered, branch):
        message = error["message"]
        for value in (stage, str(self.output / "source/feat-example"), "feat/example", self.oid,
                      f"path exists: {path}", f"worktree registered: {registered}",
                      f"refs/heads/feat/example exists: {branch}"):
            self.assertIn(value, message)
        self.assertIn("before retrying", error["hint"])
