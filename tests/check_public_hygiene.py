#!/usr/bin/env python3
"""Public-repository hygiene, JSON, template, and relative-link checker for gongyu."""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import sys

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent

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
        dirnames[:] = [d for d in dirnames if d not in {".git", "__pycache__", ".pytest_cache"}]
        cur = pathlib.Path(dirpath)
        for name in sorted(filenames):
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
                if "shell(hc send:*)" in content:
                    errors.append(f"{tpl.relative_to(root).as_posix()}: wildcard 'shell(hc send:*)' grant not allowed")

    # Verify active upstream sources contain zero onboarding config placeholders,
    # and verify exact bidirectional UPSTREAM_CORE_FILES parity across audit.py and both installers.
    audit_script = root / "core" / "scripts" / "audit.py"
    if not audit_script.is_file():
        errors.append("core/scripts/audit.py: required manifest source is missing")
    else:
        import importlib.util

        spec = importlib.util.spec_from_file_location("hygiene_audit", audit_script)
        assert spec is not None and spec.loader is not None
        audit_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(audit_mod)
        for src_rel in ("core/sources/global.md", "core/sources/tech-lead.md"):
            src_path = root / src_rel
            if src_path.is_file():
                found = audit_mod.find_placeholders(src_path.read_text(encoding="utf-8"))
                if found:
                    errors.append(f"{src_rel}: active upstream source contains config placeholder(s): {found}")

        expected_core = set(audit_mod.UPSTREAM_CORE_FILES)
        for core_rel in sorted(expected_core):
            if not (root / "core" / core_rel).is_file():
                errors.append(f"core/{core_rel}: listed in audit.py UPSTREAM_CORE_FILES but missing in repo")

        def strip_hash_comments(raw_text: str) -> str:
            cleaned_lines: list[str] = []
            for raw_line in raw_text.splitlines():
                if raw_line.lstrip().startswith("#"):
                    continue
                cleaned_lines.append(re.sub(r"\s+#.*$", "", raw_line))
            return "\n".join(cleaned_lines)

        install_sh = strip_hash_comments((root / "scripts" / "install.sh").read_text(encoding="utf-8"))
        sh_block = re.search(r"CORE_FILES=\((.*?)\)", install_sh, re.DOTALL)
        sh_core: set[str] = set()
        if not sh_block:
            errors.append("scripts/install.sh: missing CORE_FILES=(...) declaration")
        else:
            sh_core.update(re.findall(r'"([^"]+)"', sh_block.group(1)))
            for extra in re.findall(r'CORE_FILES\+=\("([^"]+)"\)', install_sh):
                sh_core.add(extra)
            if sh_core != expected_core:
                errors.append(
                    f"scripts/install.sh: CORE_FILES mismatch vs audit.py "
                    f"(missing={sorted(expected_core - sh_core)}, extra={sorted(sh_core - expected_core)})"
                )

        install_ps1_raw = (root / "scripts" / "install.ps1").read_text(encoding="utf-8")
        # Strip PowerShell <# ... #> block comments before stripping # line comments (R3-M6).
        install_ps1 = strip_hash_comments(re.sub(r"<#.*?#>", "", install_ps1_raw, flags=re.DOTALL))
        ps_block = re.search(r"\$coreFiles\s*=\s*\[System\.Collections\.Generic\.List\[string\]\]@\((.*?)\)", install_ps1, re.DOTALL)
        ps_core: set[str] = set()
        if not ps_block:
            errors.append("scripts/install.ps1: missing $coreFiles list declaration")
        else:
            ps_core.update(item.replace("\\", "/") for item in re.findall(r"'([^']+)'", ps_block.group(1)))
            for extra in re.findall(r"\$coreFiles\.Add\('([^']+)'\)", install_ps1):
                ps_core.add(extra.replace("\\", "/"))
            if ps_core != expected_core:
                errors.append(
                    f"scripts/install.ps1: $coreFiles mismatch vs audit.py "
                    f"(missing={sorted(expected_core - ps_core)}, extra={sorted(ps_core - expected_core)})"
                )

    if errors:
        print(f"HYGIENE CHECK FAILED ({len(errors)} issue(s)):", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print(f"HYGIENE OK ({len(files)} files checked, 0 issues)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
