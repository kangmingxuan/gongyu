#!/usr/bin/env python3
"""Public-repository hygiene, JSON, template, and relative-link checker for gongyu."""

from __future__ import annotations

import argparse
import io
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))

from gongyu import assets, herdr

# Generic patterns that should never appear in public documentation or configs.
GENERIC_LEAK_PATTERNS = [
    ("Windows user profile path", re.compile(r"[A-Za-z]:\\Users\\[^\s\"'<>`]+")),
    ("macOS user home path", re.compile(r"/Users/[A-Za-z0-9._-]+/")),
    ("UNC share path", re.compile(r"\\\\[A-Za-z0-9._-]+\\[A-Za-z0-9._$-]+")),
    ("Credential-bearing URL", re.compile(r"https?://[^/\s:@]+:[^/\s@]+@")),
    ("Email address", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    ("GitHub personal access token", re.compile(r"\b(?:ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b")),
    ("AWS access key ID", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
]

CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af\u3100-\u312f]")
ALLOWED_README_CJK_PHRASES = (
    "\u4ed6\u5c71\u4e4b\u77f3\uff0c\u53ef\u4ee5\u653b\u7389",
    "\u653b\u7389",
)

MD_LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
GIT_REPOSITORY_ENV = {
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_COMMON_DIR",
    "GIT_DIR",
    "GIT_GRAFT_FILE",
    "GIT_IMPLICIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_NAMESPACE",
    "GIT_NO_REPLACE_OBJECTS",
    "GIT_OBJECT_DIRECTORY",
    "GIT_PREFIX",
    "GIT_REPLACE_REF_BASE",
    "GIT_SHALLOW_FILE",
    "GIT_SUPER_PREFIX",
    "GIT_WORK_TREE",
}


def iter_repo_files(root: pathlib.Path) -> list[pathlib.Path]:
    if (root / ".git").exists():
        try:
            # Pin the Git directory and work tree so Git cannot discover a parent checkout.
            result = subprocess.run(
                ["git", "-C", root, "--git-dir=.git", "--work-tree=.",
                 "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                env={key: value for key, value in os.environ.items() if key not in GIT_REPOSITORY_ENV},
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=True,
            )
        except FileNotFoundError:
            pass
        else:
            paths = {pathlib.Path(name) for name in os.fsdecode(result.stdout).split("\0") if name}
            # Check directories from the root down before following the file itself.
            return sorted(
                root / path for path in paths
                if path.name != ".git" and not path.name.endswith(".pyc")
                and not any((root / parent).is_symlink() for parent in reversed(path.parents[:-1]))
                and (root / path).is_file()
            )

    files: list[pathlib.Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in {".git", "__pycache__", ".pytest_cache", ".venv", "build", "dist"}
                      and not d.endswith(".egg-info")]
        cur = pathlib.Path(dirpath)
        for name in sorted(filenames):
            if name != ".git" and not name.endswith(".pyc"):
                files.append(cur / name)
    return sorted(files)


def check_text_file(path: pathlib.Path, rel: str, errors: list[str]) -> str | None:
    raw = path.read_bytes()
    if b"\x00" in raw:
        errors.append(f"{rel}: NUL byte detected")
        return None
    if raw.startswith(b"\xef\xbb\xbf"):
        errors.append(f"{rel}: UTF-8 BOM not allowed")
    if b"\r" in raw:
        errors.append(f"{rel}: CR/CRLF line ending detected (expected LF)")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        lineno = raw.count(b"\n", 0, exc.start) + 1
        errors.append(f"{rel}:{lineno}: invalid UTF-8")
        return None
    if text and not text.endswith("\n"):
        errors.append(f"{rel}: missing trailing newline")
    return text


def load_denylist(path: pathlib.Path | None) -> list[str]:
    if path is None:
        return []
    terms: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            terms.append(stripped.lower())
    return terms


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check public repository hygiene for gongyu.")
    parser.add_argument("--root", type=pathlib.Path, default=REPO_ROOT, help="Repository root to inspect.")
    parser.add_argument(
        "--denylist",
        type=pathlib.Path,
        default=None,
        help="Optional external newline-delimited case-insensitive denylist file kept outside the public repo.",
    )
    args = parser.parse_args(argv)

    root = args.root.resolve()
    extra_terms = load_denylist(args.denylist)
    errors: list[str] = []
    try:
        files = iter_repo_files(root)
    except subprocess.CalledProcessError as exc:
        print(f"git ls-files failed (exit {exc.returncode})", file=sys.stderr)
        return 1

    for path in files:
        rel = path.relative_to(root).as_posix()
        text = check_text_file(path, rel, errors)
        if text is None:
            continue

        # Apply generic leak patterns, external denylist, and CJK policy to EVERY file (no self-exemption).
        for label, pat in GENERIC_LEAK_PATTERNS:
            match = pat.search(text)
            if match:
                lineno = text.count("\n", 0, match.start()) + 1
                errors.append(f"{rel}:{lineno}: {label} detected")

        if extra_terms:
            low = text.lower()
            for term in extra_terms:
                start = low.find(term)
                if start != -1:
                    lineno = low.count("\n", 0, start) + 1
                    errors.append(f"{rel}:{lineno}: external denylist term detected")

        cleaned = text
        if rel == "README.md":
            for phrase in ALLOWED_README_CJK_PHRASES:
                cleaned = cleaned.replace(phrase, "")
        match = CJK_RE.search(cleaned)
        if match:
            lineno = cleaned.count("\n", 0, match.start()) + 1
            errors.append(f"{rel}:{lineno}: unexpected CJK text found outside allowed README proverb")

        match = herdr.WILDCARD.search(text) if rel.startswith("herdr/") else None
        if match:
            lineno = text.count("\n", 0, match.start()) + 1
            errors.append(f"{rel}:{lineno}: wildcard hc send grant not allowed")
        match = herdr.PLACEHOLDER.search(text) if rel == "roles/tech-lead.md" else None
        if match:
            lineno = text.count("\n", 0, match.start()) + 1
            errors.append(f"{rel}:{lineno}: active policy contains a placeholder")

        # Validate Markdown relative file links.
        if path.suffix == ".md":
            in_fence = False
            for lineno, line in enumerate(text.splitlines(), 1):
                stripped = line.lstrip()
                if stripped.startswith("```"):
                    in_fence = not in_fence
                    continue
                if in_fence:
                    continue
                for m in MD_LINK_RE.finditer(line):
                    target = m.group(1).strip()
                    if not target or target.startswith(("#", "http://", "https://", "mailto:")):
                        continue
                    target_path = target.split("#", 1)[0]
                    if not target_path:
                        continue
                    resolved = (path.parent / target_path).resolve()
                    if not resolved.exists():
                        errors.append(f"{rel}:{lineno}: broken relative link")

    # Validate herdr/programs.json.template JSON structure.
    programs_rel = "herdr/programs.json.template"
    programs_path = root / programs_rel
    if programs_path not in files:
        errors.append(f"{programs_rel}: file missing")
    else:
        try:
            data = json.loads(programs_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            errors.append(f"{programs_rel}:{exc.lineno}: invalid JSON")
        except UnicodeDecodeError:
            pass  # The text check already reported the invalid UTF-8.
        else:
            programs = data.get("programs") if isinstance(data, dict) else None
            if not isinstance(programs, dict) or not programs:
                errors.append(f"{programs_rel}: missing non-empty 'programs' object")
            else:
                for index, entry in enumerate(programs.values(), 1):
                    run = entry.get("run") if isinstance(entry, dict) else None
                    if not isinstance(run, list) or not run:
                        errors.append(f"{programs_rel}: entry {index} missing non-empty 'run' array")

    actual = {f.relative_to(root).as_posix() for f in files
              if f.relative_to(root).parts[0] in {"herdr", "roles", "skills", "docs"}}
    if actual != set(assets.CATALOG):
        errors.append(f"Asset catalog mismatch: {sorted(actual ^ set(assets.CATALOG))}")
    for error in errors:
        print(error, file=sys.stderr)
    print(f"HYGIENE {'FAILED' if errors else 'OK'} ({len(files)} files checked, {len(errors)} issues)")
    return int(bool(errors))


class HygieneTests(unittest.TestCase):
    def setUp(self):
        self.git_env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        self.enterContext(patch.dict(os.environ, self.git_env, clear=True))

    def temp_root(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        return pathlib.Path(directory).resolve()

    def git(self, root, *args):
        # The fixtures initialize repositories without templates or hooks.
        result = subprocess.run(
            ["git", "-C", root, "-c", "core.hooksPath=.git/hooks", *args],
            env=self.git_env,
            capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def git_root(self):
        if shutil.which("git") is None:
            self.skipTest("Git is unavailable")
        root = self.temp_root()
        self.git(root, "init", "--quiet", "--template=")
        self.git(root, "config", "core.excludesFile", "")
        return root

    def put(self, root, name, data):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def test_public_tree(self):
        self.assertEqual(main([]), 0)

    def test_git_ignores_local_files_but_checks_untracked_leaks(self):
        root = self.git_root()
        template = self.put(root, "herdr/programs.json.template", b'{"programs":{"example":{"run":["echo"]}}}\n')
        ignore = self.put(root, ".gitignore", b"local.txt\nherdr/local.template\n")
        leak = b"/Users/" + b"example/project\n"
        self.put(root, "local.txt", leak)
        self.put(root, ".git/info/exclude", b"cache/\n")
        self.put(root, "cache/binary", b"\x00")
        self.put(root, "cache/crlf.txt", b"first line\r\n")
        self.put(root, "herdr/local.template", b"shell(hc send:*)\n")
        self.assertEqual(iter_repo_files(root), [ignore, template])

        errors = io.StringIO()
        with patch.object(assets, "CATALOG", {template.relative_to(root).as_posix(): "Example"}), \
                redirect_stdout(io.StringIO()), redirect_stderr(errors):
            self.assertEqual(main(["--root", str(root)]), 0, errors.getvalue())
            self.assertEqual(errors.getvalue(), "")
            self.put(root, "untracked.txt", leak)
            self.assertEqual(main(["--root", str(root)]), 1, errors.getvalue())
            self.assertEqual(errors.getvalue().splitlines(), [
                "untracked.txt:1: macOS user home path detected",
            ])

    def test_external_denylist_redacts_terms(self):
        root = self.temp_root()
        term = "Private" + "Fixture"
        denylist = self.put(self.temp_root(), "denylist.txt", term.lower().encode("utf-8") + b"\n")
        self.put(root, "notes.md", f"First line\n[Link]({term})\n".encode("utf-8"))
        template = "herdr/programs.json.template"
        self.put(root, template, (json.dumps({"programs": {term: {}}}) + "\n").encode("utf-8"))

        errors = io.StringIO()
        with patch.object(assets, "CATALOG", {template: "Programs"}), \
                redirect_stdout(io.StringIO()), redirect_stderr(errors):
            self.assertEqual(main(["--root", str(root), "--denylist", str(denylist)]), 1)
        self.assertEqual(errors.getvalue().splitlines(), [
            f"{template}:1: external denylist term detected",
            "notes.md:2: external denylist term detected",
            "notes.md:2: broken relative link",
            f"{template}: entry 1 missing non-empty 'run' array",
        ])

    def test_git_checks_tracked_files_even_if_ignored_and_skips_deleted_files(self):
        root = self.git_root()
        tracked = self.put(root, "caf\u00e9 notes.txt", b"tracked\n")
        deleted = self.put(root, "deleted.txt", b"deleted\n")
        self.git(root, "update-index", "--add", "--info-only", "--", tracked.name, deleted.name)
        ignore = self.put(root, ".gitignore", b"*.txt\n")
        deleted.unlink()

        self.assertEqual(iter_repo_files(root), [ignore, tracked])

    def test_git_ignores_repository_overrides(self):
        root = self.git_root()
        tracked = self.put(root, "tracked.txt", b"tracked\n")
        untracked = self.put(root, "untracked.txt", b"untracked\n")
        ignore = self.put(root, ".gitignore", b"tracked.txt\n")
        self.git(root, "update-index", "--add", "--info-only", "--", tracked.name)

        sentinel = self.git_root()
        self.git(sentinel, "config", "core.excludesFile", "sentinel-excludes")
        foreign = self.put(sentinel, "foreign.txt", b"foreign\n")
        self.git(sentinel, "update-index", "--add", "--info-only", "--", foreign.name)
        self.put(sentinel, ".git/info/exclude", b"untracked.txt\n")
        sentinel_git = sentinel / ".git"
        before = {path: path.read_bytes() for path in sentinel_git.rglob("*") if path.is_file()}
        with patch.dict(os.environ, {
            "GIT_DIR": str(sentinel_git),
            "GIT_INDEX_FILE": str(sentinel_git / "index"),
            "GIT_COMMON_DIR": str(sentinel_git),
            "GIT_CONFIG": str(sentinel_git / "config"),
        }):
            self.assertEqual(iter_repo_files(root), [ignore, tracked, untracked])
            self.assertTrue((self.git_root() / ".git").is_dir())
        after = {path: path.read_bytes() for path in sentinel_git.rglob("*") if path.is_file()}
        self.assertEqual(after, before)

    def test_git_skips_cached_descendants_of_symlink_directories(self):
        root = self.git_root()
        tracked = self.put(root, "tree/nested/file.txt", b"tracked\n")
        self.git(root, "update-index", "--add", "--info-only", "--", tracked.relative_to(root))
        shutil.rmtree(root / "tree")
        external = self.temp_root()
        external_file = self.put(external, "nested/file.txt", b"external\n")
        direct = root / "direct.txt"
        try:
            (root / "tree").symlink_to(external, target_is_directory=True)
            direct.symlink_to(external_file)
        except OSError as exc:
            if isinstance(exc, PermissionError) or getattr(exc, "winerror", None) == 1314:
                self.skipTest(f"Symlink creation is unavailable: {exc}")
            raise

        self.assertEqual(iter_repo_files(root), [direct])

    def test_linked_worktree_uses_git_ignores(self):
        root = self.git_root()
        linked = root / "linked checkout"
        self.git(root, "-c", "user.name=Test", "-c", "user.email=test@localhost",
                 "commit", "--quiet", "--allow-empty", "--no-gpg-sign", "-m", "Fixture")
        self.git(root, "worktree", "add", "--quiet", "--detach", linked)
        self.assertTrue((linked / ".git").is_file())
        self.put(root, ".git/info/exclude", b"local.txt\n")
        self.put(linked, "local.txt", b"\x00")
        untracked = self.put(linked, "untracked file.txt", b"untracked\n")

        self.assertEqual(iter_repo_files(linked), [untracked])

    def test_non_git_root_inside_checkout_uses_walk(self):
        repo = self.git_root()
        self.put(repo, ".gitignore", b"/unpacked/\n")
        root = repo / "unpacked"
        regular = self.put(root, "regular.txt", b"regular\n")
        self.put(root, ".venv/local.txt", b"\x00")
        self.put(root, "__pycache__/local.txt", b"\x00")
        self.assertEqual(iter_repo_files(root), [regular])

    def test_git_unavailable_uses_walk(self):
        root = self.temp_root()
        self.put(root, ".git/HEAD", b"ref: refs/heads/main\n")
        regular = self.put(root, "regular.txt", b"regular\n")
        self.put(root, "__pycache__/local.txt", b"\x00")
        with patch.object(subprocess, "run", side_effect=FileNotFoundError) as run:
            self.assertEqual(iter_repo_files(root), [regular])
        run.assert_called_once()

    def test_git_failure_does_not_walk(self):
        if shutil.which("git") is None:
            self.skipTest("Git is unavailable")
        root = self.temp_root()
        self.put(root, ".git", b"invalid gitfile\n")
        self.put(root, "regular.txt", b"regular\n")
        errors = io.StringIO()
        with patch.object(os, "walk") as walk, redirect_stderr(errors):
            with self.assertRaises(subprocess.CalledProcessError) as failure:
                iter_repo_files(root)
            self.assertTrue(failure.exception.stderr)
            self.assertEqual(main(["--root", str(root)]), 1)
        walk.assert_not_called()
        self.assertEqual(errors.getvalue().splitlines(), [
            f"git ls-files failed (exit {failure.exception.returncode})",
        ])

    def test_selected_assets_fail_policy_checks(self):
        root = self.git_root()
        self.put(root, "herdr/programs.json.template", b'{"programs":{"example":{"run":["echo"]}}}\n')
        self.put(root, "herdr/example.template", b"shell(hc send:*)\n")
        self.put(root, "roles/tech-lead.md", b"<EXAMPLE>\n")
        catalog = {
            "herdr/programs.json.template": "Programs",
            "herdr/example.template": "Example",
            "roles/tech-lead.md": "Tech lead",
        }
        errors = io.StringIO()
        with patch.object(assets, "CATALOG", catalog), redirect_stdout(io.StringIO()), redirect_stderr(errors):
            self.assertEqual(main(["--root", str(root)]), 1)
        self.assertEqual(errors.getvalue().splitlines(), [
            "herdr/example.template:1: wildcard hc send grant not allowed",
            "roles/tech-lead.md:1: active policy contains a placeholder",
        ])


if __name__ == "__main__":
    raise SystemExit(main())
