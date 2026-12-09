#!/usr/bin/env python3
"""Public-repository hygiene, JSON, template, and relative-link checker for gongyu."""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import sys
import unittest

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


def iter_repo_files(root: pathlib.Path) -> list[pathlib.Path]:
    files: list[pathlib.Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in {".git", "__pycache__", ".pytest_cache", ".venv", "build", "dist"}
                      and not d.endswith(".egg-info")]
        cur = pathlib.Path(dirpath)
        for name in sorted(filenames):
            if not name.endswith(".pyc"):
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
        errors.append(f"{rel}: invalid UTF-8 ({exc})")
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
    files = iter_repo_files(root)

    for path in files:
        rel = path.relative_to(root).as_posix()
        text = check_text_file(path, rel, errors)
        if text is None:
            continue

        # Apply generic leak patterns, external denylist, and CJK policy to EVERY file (no self-exemption).
        for label, pat in GENERIC_LEAK_PATTERNS:
            m = pat.search(text)
            if m:
                errors.append(f"{rel}: {label} detected ({m.group(0)!r})")

        # Apply external denylist and CJK policy to EVERY file, including this checker itself.
        if extra_terms:
            low = text.lower()
            for term in extra_terms:
                if term in low:
                    errors.append(f"{rel}: matched external denylist term '{term}'")

        cleaned = text
        if rel == "README.md":
            for phrase in ALLOWED_README_CJK_PHRASES:
                cleaned = cleaned.replace(phrase, "")
        if CJK_RE.search(cleaned):
            errors.append(f"{rel}: unexpected CJK text found outside allowed README proverb")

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
                        errors.append(f"{rel}:{lineno}: broken relative link '{target}'")

    # Validate herdr/programs.json.template JSON structure.
    programs_path = root / "herdr" / "programs.json.template"
    if not programs_path.is_file():
        errors.append("herdr/programs.json.template: file missing")
    else:
        try:
            data = json.loads(programs_path.read_text(encoding="utf-8"))
            programs = data.get("programs")
            if not isinstance(programs, dict) or not programs:
                errors.append("herdr/programs.json.template: missing non-empty 'programs' object")
            else:
                for key, entry in programs.items():
                    run = entry.get("run") if isinstance(entry, dict) else None
                    if not isinstance(run, list) or not run:
                        errors.append(f"herdr/programs.json.template: entry '{key}' missing non-empty 'run' array")
        except Exception as exc:
            errors.append(f"herdr/programs.json.template: invalid JSON ({exc})")

    # Verify zero wildcard hc send grants in herdr templates/config.
    herdr_dir = root / "herdr"
    if herdr_dir.is_dir():
        for tpl in sorted(herdr_dir.rglob("*")):
            if tpl.is_file():
                content = tpl.read_text(encoding="utf-8")
                if herdr.WILDCARD.search(content):
                    errors.append(f"{tpl.relative_to(root).as_posix()}: wildcard 'shell(hc send:*)' grant not allowed")

    actual = {f.relative_to(root).as_posix() for f in files if f.name == "START-HERE.md"
              or f.relative_to(root).parts[0] in {"herdr", "roles", "skills", "docs"}}
    if actual != set(assets.CATALOG):
        errors.append(f"Asset catalog mismatch: {sorted(actual ^ set(assets.CATALOG))}")
    role = root / "roles/tech-lead.md"
    if role.is_file() and herdr.PLACEHOLDER.search(role.read_text(encoding="utf-8")):
        errors.append("roles/tech-lead.md: active policy contains a placeholder")
    for error in errors:
        print(error, file=sys.stderr)
    print(f"HYGIENE {'FAILED' if errors else 'OK'} ({len(files)} files checked, {len(errors)} issues)")
    return int(bool(errors))


class HygieneTests(unittest.TestCase):
    def test_public_tree(self):
        self.assertEqual(main([]), 0)


if __name__ == "__main__":
    raise SystemExit(main())
