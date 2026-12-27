"""Build a complete installation plan in memory before changing the host."""

import json
import os
import sqlite3
import stat
import subprocess
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from . import assets, herdr, ledger, paths, roles
from .harnesses import LEAD_HARNESSES
from .scope import Scope

SKILLS = tuple(asset.split("/")[1] for asset in assets.CORE if asset.startswith("skills/"))
RENDER = {"claude": roles.render_claude, "agy": roles.render_agy, "copilot": roles.render_copilot}
ERRORS = (OSError, ValueError, RuntimeError, subprocess.SubprocessError, sqlite3.Error)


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
    herdr_warnings: list[str] = field(default_factory=list)
    legacy_manuals: list[str] = field(default_factory=list)
    use_junctions: bool = False
    existing_ledger: os.stat_result | None = None

    @property
    def will_sync_catalogs(self):
        return self.existing_ledger is not None and ledger.writer_sqlite_supported()

    @contextmanager
    def checking(self, group, path):
        try:
            yield
        except ERRORS as exc:
            self.actions.append(Action(group, path, "conflict"))
            detail = f"{exc} {exc.hint}" if isinstance(exc, ledger.LedgerError) and exc.hint else str(exc)
            self.issues.append(f"{path}: {detail}")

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
        protected.append(homes.agents / "local/dispatch-log.md")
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
    if any(roles.is_generated_file(key, data) for key in LEAD_HARNESSES):
        raise ValueError("A generated role cannot serve as the owner overlay")
    managed = [homes.agents / rel for rel in assets.CORE] + list(homes.roles().values())
    if paths.identity(path) in {paths.identity(p) for p in managed}:
        raise ValueError("The local overlay references a managed file")
    text = data.decode("utf-8")
    if text.startswith("\ufeff"):
        raise ValueError("Save the local overlay as UTF-8 without a BOM")
    return text


def legacy_manual_paths(homes):
    """Report former skill locations without claiming ownership or blocking the plan."""
    found = []
    for tool in herdr.TOOLS:
        target = homes.agents / "skills" / tool
        path = target / "SKILL.md"
        try:
            if paths.regular(path) is not None:
                found.append(str(path))
        except (OSError, ValueError):
            pass
        for rel in (".claude/skills", ".gemini/config/skills"):
            link = homes.home / rel / tool
            try:
                paths.ancestors(link)
                info = paths.entry(link)
                if info is not None and paths.is_directory_link(info) and paths.points_to(link, target):
                    found.append(str(link))
            except (OSError, ValueError):
                continue
    return found


def build(homes, scope, *, update=False, inspect=False):
    plan = Plan(homes, scope)
    try:
        if not paths.directory(homes.home):
            raise ValueError(f"Home directory is missing: {homes.home}")
        if os.name != "nt":
            paths.check_posix_home_access(homes.home, homes.home.stat())
        plan.legacy_manuals = legacy_manual_paths(homes)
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
            plan.herdr_issues = herdr.inspect(homes, warnings=plan.herdr_warnings if inspect else None)
            plan.issues.extend(plan.herdr_issues)

        policy = assets.read(assets.CORE["sources/tech-lead.md"])
        for rel, asset in assets.CORE.items():
            data = policy if asset == "roles/tech-lead.md" else assets.read(asset)
            with plan.checking("core", homes.agents / rel):
                plan.file("core", homes.agents / rel, data, overwrite=update or inspect)
        local = homes.overlay.parent
        runs = local / "runs"
        with plan.checking("directory", runs):
            plan.actions.append(Action("directory", runs, "ok" if paths.directory(runs) else "create"))
        with plan.checking("overlay", homes.overlay):
            plan.overlay = load_overlay(homes)
            plan.overlay_checked = True
            if plan.overlay is None and not inspect:
                plan.overlay = assets.read("roles/local-tech-lead.md.template").decode("utf-8")
                plan.file("overlay", homes.overlay, plan.overlay.encode(), preserve=True)
        if not inspect:
            database = local / "ledger.db"
            matrix = local / "matrix.md"
            with plan.checking("ledger", database):
                existing = ledger.check_database_creation(database)
                if existing is not None:
                    with ledger.read_database(database):
                        pass
                    plan.existing_ledger = existing
                else:
                    ledger.require_writer_sqlite()
                plan.file("ledger", database, None, preserve=True)
            with plan.checking("matrix", matrix):
                snapshot = ledger.HEADER
                info = paths.regular(matrix)
                preserve = info is not None and info.st_size > 0
                if not preserve and paths.regular(database):
                    with ledger.read_database(database) as db:
                        snapshot = ledger.render(ledger.matrix_rows(db, ledger.timestamp(ledger.now())))
                plan.file("matrix", matrix, snapshot.encode(), preserve=preserve)
        name, description, body = roles.parse_tech_lead_source(policy.decode("utf-8"))
        body = roles.compose_markdown(body, plan.overlay)
        for key in scope.harnesses:
            if key not in LEAD_HARNESSES:
                continue
            output = roles.render_codex(body) if key == "codex" else RENDER[key](name, description, body)
            path = homes.roles()[key]
            with plan.checking("role", path):
                plan.file("role", path, output.encode("utf-8"), role=key)

        for key, rel in (("claude", ".claude/skills"), ("agy", ".gemini/config/skills")):
            if key in scope.harnesses:
                for skill in SKILLS:
                    link = homes.home / rel / skill
                    with plan.checking("link", link):
                        plan.link(link, homes.agents / "skills" / skill)
        record = scope.record()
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
        if plan.will_sync_catalogs:
            # Commit the catalog last so a catalog failure can roll back the file writes.
            path = plan.homes.overlay.parent / "ledger.db"
            current = ledger.database_info(path)
            if current is None or not os.path.samestat(current, plan.existing_ledger):
                raise ValueError(f"Ledger changed since preflight: {path}")
            with ledger.write_database(path) as db:
                ledger.sync_catalogs(db)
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
