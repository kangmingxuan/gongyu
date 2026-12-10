"""Build a complete installation plan in memory before changing the host."""

import hashlib
import json
import os
import re
import sqlite3
import stat
import subprocess
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from . import assets, herdr, ledger, paths, roles
from .scope import HARNESSES, Scope

CORE = {
    "sources/tech-lead.md": "roles/tech-lead.md",
    "skills/dispatch-brief/SKILL.md": "skills/dispatch-brief/SKILL.md",
}
RENDER = {"claude": roles.render_claude, "agy": roles.render_agy, "copilot": roles.render_copilot}
ERRORS = (OSError, ValueError, RuntimeError, subprocess.SubprocessError, sqlite3.Error)
LEGACY_POLICY = {"0.6.0": "5c0f0cff05ae3c3b0087bfcddddc59ef0fe44a4e747a3e108e64fada6fca1b22",
                 "0.6.1": "5c0f0cff05ae3c3b0087bfcddddc59ef0fe44a4e747a3e108e64fada6fca1b22",
                 "0.6.2": "193f6d284dddbcf916eb6a2a31f77edbcafe867d9678027723df6f1aabd9a3f0"}
LEGACY_SKILL = "043595d0bd621c5a108285316dfe325f75fe05127dc7335437c7530543dc5bde"


@dataclass
class Action:
    group: str
    path: Path
    status: str
    data: bytes | None = None
    target: Path | None = None
    previous: bytes | None = None
    info: os.stat_result | None = None

    def report(self):
        return {"group": self.group, "path": str(self.path), "status": self.status}

    @property
    def pending(self):
        return self.status in ("create", "update")


@dataclass
class Plan:
    homes: paths.Homes
    scope: Scope
    actions: list[Action] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)
    overlay: str | None = None
    overlay_checked: bool = False
    shadows: list[str] = field(default_factory=list)
    herdr_issues: list[str] = field(default_factory=list)
    use_junctions: bool = False

    @contextmanager
    def checking(self, group, path):
        try:
            yield
        except ERRORS as exc:
            self.actions.append(Action(group, path, "conflict"))
            self.issues.append(f"{path}: {exc}")

    def file(self, group, path, data, *, preserve=False, role=None, overwrite=True):
        info = paths.regular(path)
        previous = None
        status = "create"
        if info is not None:
            if preserve:
                self.actions.append(Action(group, path, "ok"))
                return
            previous = path.read_bytes()
            if role and not roles.is_generated_file(role, previous):
                raise ValueError(f"Independent role file at {path}")
            status = "ok" if previous == data else "update"
            if role and not paths.is_readonly(info.st_mode):
                status = "update"
            if status == "update" and not overwrite:
                self.issues.append(f"{path} differs from the bundled asset. Review it and use --update-core.")
            if status == "update" and info.st_nlink > 1:
                raise ValueError(f"Refusing to change a file with multiple hard links: {path}")
            if status == "update" and not role and not info.st_mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH):
                raise ValueError(f"Read-only destination: {path}")
        self.actions.append(Action(group, path, status, data=data, previous=previous, info=info))

    def link(self, path, target):
        paths.ancestors(path)
        info = paths.entry(path)
        if info:
            if not paths.is_directory_link(info):
                raise ValueError(f"Expected a skill directory link: {path}")
            if not paths.points_to(path, target):
                raise ValueError(f"Wrong skill link target: {path}")
        self.actions.append(Action("link", path, "ok" if info else "create", target=target, info=info))

    def boundaries(self):
        homes = self.homes
        protected = homes.globals() + homes.shadows(self.scope.harnesses)
        if not any(a.group == "overlay" and a.pending for a in self.actions):
            protected.append(homes.overlay)
        protected.extend(p for key, p in homes.roles().items() if key not in self.scope.harnesses)
        reserved = {paths.identity(p) for p in protected} | {paths.identity(p, follow=False) for p in protected}
        seen = {}
        for action in self.actions:
            if action.status == "conflict":
                continue
            path = action.path
            key = paths.identity(path, follow=action.group != "link")
            for other in reserved:
                if paths.overlap(key, other):
                    raise ValueError(f"{path} overlaps a protected path: {other}")
            for other, destination in seen.items():
                if paths.overlap(key, other):
                    raise ValueError(f"Planned destinations overlap: {path} and {destination}")
            seen[key] = path
            if action.pending:
                paths.writable_parent(path)
        if any(a.group == "link" and a.pending for a in self.actions) and not paths.can_create_symlinks():
            if os.name == "nt":
                self.use_junctions = True
            else:
                raise ValueError("Cannot create a skill directory symlink")


def starter_overlay(harnesses):
    lines = assets.read("roles/local-tech-lead.md.template").decode().splitlines(keepends=True)
    result = []
    in_capabilities = False
    for line in lines:
        if re.match(r"^#{1,2}\s", line):
            in_capabilities = line.strip() == "## Harnesses & Capabilities"
        if in_capabilities and (row := re.match(r"^\s*\|\s*`?([a-z]+)`?\s*\|", line)):
            if row[1] in HARNESSES and row[1] not in harnesses:
                continue
        result.append(line)
    return "".join(result)


def load_overlay(homes):
    path = homes.overlay
    paths.ancestors(path)
    info = paths.entry(path)
    if info is None:
        return None
    # A user may keep the read-only input in a dotfiles tree. The resolved
    # target must be an ordinary file and separate from any managed asset.
    if stat.S_ISLNK(info.st_mode):
        path = path.resolve(strict=True)
    info = paths.regular(path)
    if info is None or info.st_nlink > 1:
        raise ValueError("Expected an independent regular file for the local overlay")
    data = path.read_bytes()
    if any(roles.is_generated_file(key, data) for key in HARNESSES):
        raise ValueError("A generated role cannot serve as the owner overlay")
    managed = [homes.agents / rel for rel in CORE] + list(homes.roles().values())
    if paths.identity(path) in {paths.identity(p) for p in managed}:
        raise ValueError("The local overlay references a managed file")
    text = data.decode("utf-8").replace("\r\n", "\n")
    if text.startswith("\ufeff"):
        raise ValueError("Save the local overlay as UTF-8 without a BOM")
    return text


def manual(plan, tool, update, inspect):
    path = plan.homes.agents / "skills" / tool / "SKILL.md"
    info = paths.regular(path)
    present = info is not None and info.st_size > 0
    if plan.scope.manuals == "existing" or (present and not update):
        plan.actions.append(Action("manual", path, "ok" if present else "optional-missing"))
        return present
    if inspect:
        plan.actions.append(Action("manual", path, "create" if info is None else "update"))
    else:
        plan.file("manual", path, herdr.generate(plan.scope.clis[tool]))
    return True


def build(homes, scope, *, update=False, inspect=False):
    plan = Plan(homes, scope)
    try:
        if not paths.directory(homes.home):
            raise ValueError(f"Home directory is missing: {homes.home}")
        if os.name != "nt":
            paths.check_posix_home_access(homes.home, homes.home.stat())
        if scope.error:
            plan.actions.append(Action("scope", homes.record, "conflict"))
            raise ValueError(scope.error)
        plan.issues.extend(message for owner, message in homes.errors
                           if owner in scope.harnesses or owner == scope.runtime)
        if not scope.harnesses:
            plan.issues.append("No harness selected. Install a supported CLI on PATH.")
        for key, root in (("codex", homes.codex), ("copilot", homes.copilot)):
            if key in scope.harnesses and paths.identity(root).is_relative_to(paths.identity(homes.agents)):
                raise ValueError(f"{key} home must be outside {homes.agents}")
        for shadow in homes.shadows(scope.harnesses):
            with plan.checking("shadow", shadow):
                if paths.entry(shadow) is not None:
                    plan.shadows.append(str(shadow))
                    plan.issues.append(f"Active harness shadow: {shadow}")
        if scope.runtime == "herdr":
            for tool in herdr.TOOLS:
                if not scope.clis[tool]:
                    plan.issues.append(f"Herdr dispatch requires {tool} on PATH")
            plan.herdr_issues = herdr.inspect(homes)
            plan.issues.extend(plan.herdr_issues)

        legacy = scope.saved and inspect and scope.saved["gongyu_version"] in LEGACY_POLICY
        policy = assets.read(CORE["sources/tech-lead.md"])
        for rel, asset in CORE.items():
            data = policy if asset == "roles/tech-lead.md" else assets.read(asset)
            with plan.checking("core", homes.agents / rel):
                if legacy and paths.regular(homes.agents / rel):
                    installed = (homes.agents / rel).read_bytes()
                    digest = LEGACY_POLICY[scope.saved["gongyu_version"]] if asset.startswith("roles/") else LEGACY_SKILL
                    if hashlib.sha256(installed).hexdigest() == digest:
                        data = installed
                        if asset.startswith("roles/"):
                            policy = data
                plan.file("core", homes.agents / rel, data, overwrite=update or inspect)
        runs = homes.agents / "local/runs"
        with plan.checking("directory", runs):
            plan.actions.append(Action("directory", runs, "ok" if paths.directory(runs) else "create"))
        log = homes.agents / "local/dispatch-log.md"
        with plan.checking("scaffold", log):
            plan.file("scaffold", log, b"# Local Dispatch Log\n", preserve=True)
        with plan.checking("overlay", homes.overlay):
            plan.overlay = load_overlay(homes)
            plan.overlay_checked = True
            if plan.overlay is None and not inspect:
                plan.overlay = starter_overlay(scope.harnesses)
                plan.file("overlay", homes.overlay, plan.overlay.encode(), preserve=True)
        if not inspect:
            database = log.with_name("ledger.db")
            matrix = log.with_name("matrix.md")
            with plan.checking("ledger", database):
                ledger.database_info(database)
                plan.file("ledger", database, None, preserve=True)
            with plan.checking("matrix", matrix):
                snapshot = ledger.HEADER
                if paths.regular(matrix) is None and paths.regular(database):
                    with ledger.read_database(database) as db:
                        snapshot = ledger.render(ledger.matrix_rows(db, ledger.timestamp(ledger.now())))
                plan.file("matrix", matrix, snapshot.encode(), preserve=True)
        name, description, body = roles.parse_tech_lead_source(policy.decode("utf-8"))
        body = roles.compose_markdown(body, plan.overlay)
        for key in scope.harnesses:
            output = roles.render_codex(body) if key == "codex" else RENDER[key](name, description, body)
            path = homes.roles()[key]
            with plan.checking("role", path):
                plan.file("role", path, output.encode("utf-8"), role=key)

        skills = ["dispatch-brief"]
        if scope.runtime == "herdr":
            for tool in herdr.TOOLS:
                with plan.checking("manual", homes.agents / "skills" / tool / "SKILL.md"):
                    if manual(plan, tool, update, inspect or bool(plan.issues)):
                        skills.append(tool)
        agy_skills = ".gemini/config/skills" if legacy else ".gemini/antigravity/skills"
        for key, rel in (("claude", ".claude/skills"), ("agy", agy_skills)):
            if key in scope.harnesses:
                for skill in skills:
                    link = homes.home / rel / skill
                    with plan.checking("link", link):
                        plan.link(link, homes.agents / "skills" / skill)
        record = scope.record()
        if legacy:
            record["gongyu_version"] = scope.saved["gongyu_version"]
        if scope.saved == record:
            plan.actions.append(Action("scope", homes.record, "ok"))
        else:
            with plan.checking("scope", homes.record):
                plan.file("scope", homes.record, (json.dumps(record, indent=2) + "\n").encode())
        plan.boundaries()
    except ERRORS as exc:
        plan.issues.append(str(exc))
    return plan


def ensure_parent(path, created):
    paths.ancestors(path)
    missing = []
    parent = path.parent
    while paths.entry(parent) is None:
        missing.append(parent)
        parent = parent.parent
    for parent in reversed(missing):
        parent.mkdir()
        created.append(parent)


def execute(plan):
    if plan.issues:
        return
    created = []
    written = []
    try:
        for action in plan.actions:
            if not action.pending:
                continue
            path = action.path
            ensure_parent(path, created)
            current = paths.entry(path)
            if action.info is None:
                unchanged = current is None
            else:
                unchanged = (current is not None and current.st_mode == action.info.st_mode
                             and os.path.samestat(current, action.info) and current.st_nlink == 1
                             and path.read_bytes() == action.previous)
            if not unchanged:
                raise ValueError(f"Destination changed since preflight: {path}")
            if action.group == "directory":
                path.mkdir()
                created.append(path)
            elif action.group == "link":
                if plan.use_junctions:
                    paths.create_junction(path, action.target)
                else:
                    path.symlink_to(action.target, target_is_directory=True)
                written.append(action)
                if not paths.points_to(path, action.target):
                    raise ValueError(f"Created skill link has the wrong target: {path}")
            else:
                if action.group == "ledger":
                    action.data = ledger.initial_database()
                mode = stat.S_IMODE(current.st_mode) if current else 0o600
                if action.group == "role":
                    mode = 0o400
                paths.atomic_file(path, action.data, mode, current)
                written.append(action)
    except ERRORS as exc:
        plan.issues.append(f"Apply failed: {exc}")
        for action in reversed(written):
            try:
                path = action.path
                paths.ancestors(path)
                if action.group == "link":
                    paths.remove_directory_link(path, action.target)
                else:
                    current = paths.regular(path)
                    if not current or current.st_nlink != 1 or path.read_bytes() != action.data:
                        raise ValueError("file changed")
                    if action.info:
                        paths.atomic_file(path, action.previous, stat.S_IMODE(action.info.st_mode), current)
                    else:
                        if os.name == "nt" and paths.is_readonly(current.st_mode):
                            path.chmod(0o600)
                        path.unlink()
            except ERRORS as rollback:
                plan.issues.append(f"Could not restore {action.path}: {rollback}")
        for path in reversed(created):
            try:
                paths.ancestors(path)
                path.rmdir()
            except ERRORS as rollback:
                plan.issues.append(f"Could not remove created directory {path}: {rollback}")
