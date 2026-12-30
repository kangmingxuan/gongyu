"""Build a complete installation plan in memory before changing the host."""

import hashlib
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
SKILL_ROOTS = (("claude", ".claude/skills"), ("agy", ".gemini/config/skills"))
# Receipts through v0.21 do not record skill digests. Match exact released bytes only.
OLD_PROBE_DIGESTS = {
    "09dcf265a4f5aced6bc0d8ebc969385a4e3c09d72c251df9f33f1ce19e97c525",  # v0.15.0 through v0.16.0
    "26409a63a085ed0422547ede6b533f4e0222116375407536058e82251a6f0a77",  # v0.16.1 and v0.17.0
    "e6652953b59a55d8e6d8ab0222170f07cf59e2775c5e2a44a9dcea6b82ebe6f3",  # v0.18.0
    "57878a884fe159b96e047a2dfcec3275edc68417387dd4ed340509d8a485e112",  # v0.19.0 through v0.21.0
}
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

    def preview_report(self, warnings):
        report = self.report()
        if self.group == "herdr-template" and self.pending:
            for side, data in (("before", self.previous), ("after", self.data)):
                try:
                    report[f"{side}_command"] = None if data is None else herdr.template_command(data)
                except ValueError as exc:
                    warnings.append(f"{self.path}: Cannot preview the {side} command ({exc}).")
        return report

    @property
    def pending(self):
        return self.status in ("create", "update", "remove")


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
    migrate_ledger: bool = False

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
        if info is not None and preserve:
            self.actions.append(Action(group, path, "ok"))
            return
        previous = path.read_bytes() if info is not None else None
        self.file_snapshot(group, path, data, info, previous, role=role, overwrite=overwrite)

    def file_snapshot(self, group, path, data, info, previous, *, role=None, overwrite=True):
        status = "create"
        if info is not None:
            if role and not roles.is_generated_file(role, previous):
                raise ValueError(f"Independent role file at {path}")
            status = "ok" if previous == data else "update"
            if role and not paths.is_readonly(info.st_mode):
                status = "update"
            if status == "update" and not overwrite:
                self.issues.append(f"{path} differs from the bundled asset. Review it and use --update-core.")
            if status == "update" and info.st_nlink > 1:
                raise ValueError(f"Refusing to change a file with multiple hard links: {path}")
            if status == "update" and not role:
                paths.require_writable_file(path, info)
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
        if self.scope.runtime == "herdr":
            protected.extend((homes.herdr_core / "config.toml", homes.herdr_app / "settings.json"))
            if not any(a.group == "ledger" for a in self.actions):
                protected.extend((homes.overlay.with_name("ledger.db"), homes.overlay.with_name("matrix.md")))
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
                if (action.group == "directory" and action.status == destination.status == "remove"
                        and destination.group == "core" and other.parent == key):
                    continue
                if paths.overlap(key, other):
                    raise ValueError(f"Planned destinations overlap: {path} and {destination.path}")
            seen[key] = action
            if action.pending:
                paths.writable_parent(path)
        if any(a.group == "link" and a.status == "create" for a in self.actions) and not paths.can_create_symlinks():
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


def plan_herdr(plan, ownership, launch_data, ledger_issues, *, inspect):
    homes, scope = plan.homes, plan.scope
    issues_before = len(plan.issues)
    for tool in herdr.TOOLS:
        if not scope.clis[tool]:
            plan.issues.append(f"Herdr dispatch requires {tool} on PATH")
    leads, workers = launch_data if launch_data is not None else ([], None)
    managed = [lead for lead in leads if lead["harness"] in LEAD_HARNESSES and lead["harness"] in scope.harnesses
               and ledger.launchable_lead(lead["model"], lead["effort"])]
    check_programs = bool(managed or ownership.get("program_digests"))
    if check_programs:
        registered = None if workers is None else {herdr.PROGRAM_KEYS.get(lead["harness"]) for lead in leads}
        plan_programs(plan, managed, registered, ownership)
    managed_templates = set(ownership["templates"])
    if workers is not None and check_worker_scope(plan, workers):
        managed_templates.update(plan_templates(plan, workers, ownership["templates"]))
    findings = herdr.inspect(
        homes, warnings=plan.herdr_warnings if inspect else None, managed_templates=managed_templates,
        managed_programs=check_programs)
    plan.herdr_issues = ledger_issues + plan.issues[issues_before:] + findings
    plan.issues.extend(findings)


def plan_programs(plan, managed, registered, ownership):
    path = plan.homes.herdr_app / "programs.json"
    with plan.checking("herdr-programs", path):
        info, previous = herdr.managed_snapshot(path)
        data = herdr.read_programs(previous.decode("utf-8")) if info else {"programs": {}}
        programs = data["programs"]
        digests = dict(ownership.get("program_digests", {}))
        for key, digest in digests.items():
            if key in programs and herdr.program_digest(programs[key]) != digest:
                raise ValueError(f"Generated launcher {key} was edited. Restore its original entry "
                                 "or remove or rename it, then rerun apply.")
        if registered is None:
            # An unavailable ledger permits validation only. It cannot establish which leads were removed.
            herdr.check_program_entries(data)
            return
        stale = digests.keys() - registered
        changed = False
        for key in stale:
            del digests[key]
            if key in programs:
                del programs[key]
                changed = True
        for lead in managed:
            harness = lead["harness"]
            if paths.launcher_home_differs(plan.homes, harness):
                variable = f"{harness.upper()}_HOME"
                raise ValueError(f"Herdr run cannot set {variable}. Set {variable} to {getattr(plan.homes, harness)} "
                                 "in both the Herdr app and Gongyu environments, or select the ambient harness home.")
            key = herdr.PROGRAM_KEYS[harness]
            desired = herdr.lead_program(harness, lead["model"], lead["effort"])
            digest = herdr.program_digest(desired)
            if digest is None:
                raise ValueError(f"Cannot record a digest for launcher {key}")
            differs = key not in programs or herdr.program_digest(programs[key]) != digest
            if differs and key in programs and key not in digests:
                reason = "has no recorded digest" if key in ownership["programs"] else "is unowned"
                raise ValueError(f"Launcher {key} {reason} and differs from the generated entry. "
                                 "Remove or rename it, then rerun apply.")
            if differs:
                programs[key] = desired
                changed = True
            digests[key] = digest
        herdr.check_program_entries(data)
        if changed or info:
            output = herdr.program_bytes(data) if changed else previous
            plan.file_snapshot("herdr-programs", path, output, info, previous)
        ownership["programs"] = sorted((set(ownership["programs"]) - stale) | digests.keys())
        if digests:
            ownership["program_digests"] = dict(sorted(digests.items()))
        else:
            ownership.pop("program_digests", None)


def check_worker_scope(plan, workers):
    selected = plan.scope.harnesses
    outside = sorted({worker["harness"] for worker in workers} - set(selected))
    if outside:
        expanded = ",".join([*selected, *outside])
        plan.issues.append(f"Registered workers use harnesses outside the selected scope: {', '.join(outside)}. "
                           "Remove those workers with gongyu config worker remove or add the harnesses with "
                           f"gongyu apply --harnesses {expanded}. Use the same runtime and home flags.")
    return not outside


def plan_templates(plan, workers, ownership):
    directory = plan.homes.herdr_core / "templates"
    owned = {paths.identity(directory / name, follow=False): name for name in ownership}
    wanted = {}
    wanted_names = set()
    generated = {}
    for worker in workers:
        harness, model, effort = (worker[field] for field in ("harness", "model", "effort"))
        path = directory / herdr.template_name(harness, model, effort)
        with plan.checking("herdr-template", path):
            identity = paths.identity(path, follow=False)
            name_key = herdr.template_filename_key(path.name)
            if identity in wanted or name_key in wanted_names:
                raise ValueError("Worker identities map to the same Herdr filename. Remove one with gongyu config worker remove.")
            wanted[identity] = path.name
            wanted_names.add(name_key)
            info, previous = herdr.managed_snapshot(path)
            check_template_owner(previous, ownership.get(owned.get(identity)))
            data = herdr.render_template(**worker)
            if (warning := herdr.check_template(data)):
                raise ValueError(warning)
            output = data.encode("utf-8")
            plan.file_snapshot("herdr-template", path, output, info, previous)
            generated[path.name] = herdr.template_digest(output)
    for name in sorted(owned[key] for key in owned.keys() - wanted.keys()):
        path = directory / name
        with plan.checking("herdr-template", path):
            info, previous = herdr.managed_snapshot(path)
            if info is None:
                continue
            check_template_owner(previous, ownership[name])
            if info.st_nlink != 1:
                raise ValueError("Refusing to remove a file with multiple hard links")
            paths.require_writable_file(path, info)
            plan.actions.append(Action("herdr-template", path, "remove", previous=previous, info=info))
    ownership.clear()
    ownership.update(sorted(generated.items()))
    return set(wanted.values())


def check_template_owner(previous, digest):
    if previous is None:
        return
    if digest is None:
        raise ValueError("Unowned worker template. Move it to another filename or remove this worker from the list.")
    if herdr.template_digest(previous) != digest:
        raise ValueError("Generated worker template was edited. Restore the original bytes or move the file aside.")


def plan_ledger(plan, *, ownership, launch_state):
    local = plan.homes.overlay.parent
    database, matrix = local / "ledger.db", local / "matrix.md"
    if launch_state is not None:  # Doctor has already read the ledger for its diagnostics.
        history, leads, workers = launch_state
        with plan.checking("ledger", database):
            if workers is None:
                raise ValueError(history["error"])
            return leads, workers
        return None

    matrix_checked = False
    with plan.checking("matrix", matrix):
        matrix_info = paths.regular(matrix)
        preserve = matrix_info is not None and matrix_info.st_size > 0
        matrix_checked = True
    with plan.checking("ledger", database):
        existing = ledger.check_database_creation(database)
        leads, workers, snapshot = [], [], ledger.HEADER
        if existing is not None:
            with ledger.read_database(database) as db:
                plan.migrate_ledger = ledger.ledger_version(db) == 2
                workers = ledger.workers(db, ownership=ownership)
                if plan.scope.runtime == "herdr":
                    leads = ledger.leads(db)
                if matrix_checked and not preserve:
                    rows = ledger.matrix_rows(db, ledger.timestamp(ledger.now()))
                    snapshot = ledger.render(*ledger.select_current_routes(db, rows))
            plan.existing_ledger = existing
        else:
            ledger.workers(None, ownership=ownership)
            ledger.require_writer_sqlite()
        plan.file("ledger", database, None, preserve=True)
        if matrix_checked:
            with plan.checking("matrix", matrix):
                plan.file("matrix", matrix, snapshot.encode(), preserve=preserve)
        return leads, workers
    return None


def plan_old_probe_removal(plan):
    from . import uninstall

    directory = plan.homes.agents / "skills/capability-probe"
    skill = directory / "SKILL.md"
    try:
        parent = paths.directory_info(directory)
        if parent is None or list(directory.iterdir()) != [skill]:
            return
        info = paths.regular(skill)
        if info is None or info.st_nlink != 1:
            return
        data = skill.read_bytes()
        if hashlib.sha256(data).hexdigest() not in OLD_PROBE_DIGESTS:
            return
    except (OSError, ValueError):
        # An unsafe or unreadable copy cannot establish ownership.
        return
    links = []
    for key, root in SKILL_ROOTS:
        link = Action("link", plan.homes.home / root / directory.name, "absent")
        if key in plan.scope.harnesses:
            with plan.checking("link", link.path):
                uninstall.inspect_link(link, directory)
        else:
            try:
                uninstall.inspect_link(link, directory)
                if link.status == "remove":
                    paths.writable_parent(link.path)
            except (OSError, ValueError):
                # An unselected root may still need the old skill. Keep both links and their target.
                return
        if link.status == "remove":
            links.append(link)
    plan.actions.extend(links)
    plan.actions.append(Action("core", skill, "remove", previous=data, info=info))
    plan.actions.append(Action("directory", directory, "remove", info=parent))


def build(homes, scope, *, update=False, inspect=False, launch_state=None):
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
        ownership = herdr.ownership(scope.saved)
        if scope.runtime == "herdr":
            paths.check_herdr_homes(homes)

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
        launch_data = launch_state[1:] if launch_state is not None else (None, None)
        issues_before = len(plan.issues)
        if not inspect or scope.runtime == "herdr":
            launch_data = plan_ledger(plan, ownership=ownership if scope.runtime == "herdr" else None,
                                      launch_state=launch_state)
        if scope.runtime == "herdr":
            plan_herdr(plan, ownership, launch_data, plan.issues[issues_before:], inspect=inspect)
        elif launch_data is not None and launch_data[1] is not None:
            check_worker_scope(plan, launch_data[1])
        name, description, body = roles.parse_tech_lead_source(policy.decode("utf-8"))
        body = roles.compose_markdown(body, plan.overlay)
        for key in scope.harnesses:
            if key not in LEAD_HARNESSES:
                continue
            output = roles.render_codex(body) if key == "codex" else RENDER[key](name, description, body)
            path = homes.roles()[key]
            with plan.checking("role", path):
                plan.file("role", path, output.encode("utf-8"), role=key)

        for key, rel in SKILL_ROOTS:
            if key in scope.harnesses:
                for skill in SKILLS:
                    link = homes.home / rel / skill
                    with plan.checking("link", link):
                        plan.link(link, homes.agents / "skills" / skill)
        if scope.saved:
            plan_old_probe_removal(plan)
        record = scope.record(ownership)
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
    from . import uninstall

    if plan.issues:
        return
    created = []
    written = []
    try:
        for action in plan.actions:
            if not action.pending:
                continue
            path = action.path
            if action.status == "remove":
                uninstall.remove(action)
                written.append(action)
                continue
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
                if action.status == "remove":
                    mode = stat.S_IMODE(action.info.st_mode)
                    if action.group == "directory":
                        path.mkdir(mode=mode)
                    elif action.group == "link":
                        if paths.is_junction(action.info):
                            paths.create_junction(path, action.target)
                        else:
                            path.symlink_to(action.target, target_is_directory=True)
                    else:
                        paths.atomic_file(path, action.previous, mode, None)
                elif action.group == "link":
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
