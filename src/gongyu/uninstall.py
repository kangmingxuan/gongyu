"""Plan ownership-verified removals before changing the installation."""

import os
import stat
from contextlib import contextmanager
from dataclasses import dataclass, field

from . import assets, herdr, paths, roles
from .apply import SKILLS, Action
from .scope import parse_record


@dataclass
class Plan:
    actions: list[Action] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @contextmanager
    def checking(self, group, path):
        action = Action(group, path, "absent")
        self.actions.append(action)
        try:
            yield action
            if action.status == "remove":
                paths.writable_parent(path)
                if stat.S_ISREG(action.info.st_mode) and action.info.st_nlink != 1:
                    raise ValueError("File has multiple hard links")
        except (OSError, ValueError, RuntimeError) as exc:
            action.status = "conflict"
            self.issues.append(f"{path}: {exc}")


def inspect_file(action, owns=None):
    action.info = paths.regular(action.path)
    if action.info is None:
        return
    action.previous = action.path.read_bytes()
    action.status = "remove" if owns is None or owns(action.previous) else "skip"


def owns_core(asset, data):
    if data == assets.read(asset):
        return True
    try:
        text = data.decode("utf-8")
        if asset == "roles/tech-lead.md":
            name, _, _ = roles.parse_tech_lead_source(text)
            return herdr.decode_herdr_scalar(name) == "tech-lead"
        fields, _ = roles.parse_frontmatter(text)
        return herdr.decode_herdr_scalar(fields.get("name", "")) == asset.split("/")[1]
    except ValueError:
        return False


def inspect_link(action, target):
    paths.ancestors(action.path)
    action.info = paths.entry(action.path)
    if action.info is None:
        return
    action.status = "skip"
    if paths.is_directory_link(action.info):
        try:
            matches = paths.points_to(action.path, target)
        except ValueError:
            # A link through a foreign, redirected directory is not our link.
            return
        if matches:
            action.target = target
            action.status = "remove"


def protected_paths(homes, *, herdr_roots=()):
    protected = [*homes.globals(), homes.agents / "local", homes.overlay, *herdr_roots]
    reserved = {paths.identity(p, follow=follow) for p in protected for follow in (False, True)}
    # A global file can reach a user file through a managed skill link. Protect
    # each link needed to read it, even when its final target is outside the plan.
    expanded_links = set()
    pending = list(protected)
    while pending:
        path = pending.pop()
        for part in (path, *path.parents):
            info = paths.entry(part)
            if info is None:
                continue
            if paths.is_directory_link(info):
                link = paths.identity(part, follow=False)
                if link in expanded_links:
                    continue
                expanded_links.add(link)
                pending.append(paths.link_target(part.parent.resolve() / part.name))
    reserved.update(expanded_links)
    for root in (homes.codex, homes.copilot):
        key = paths.identity(root)
        if paths.overlap(key, paths.identity(homes.agents)) or any(key.is_relative_to(p) for p in reserved):
            raise ValueError(f"Harness home overlaps a protected path: {root}")
    return reserved


def plan_herdr(plan, homes, ownership):
    directory = homes.herdr_core / "templates"
    seen = set()
    for name, digest in ownership["templates"].items():
        with plan.checking("herdr-template", directory / name) as action:
            identity = paths.identity(action.path, follow=False)
            if identity in seen:
                raise ValueError("Receipt entries refer to the same Herdr destination")
            seen.add(identity)
            action.info, action.previous = herdr.managed_snapshot(action.path)
            if action.info is not None:
                if herdr.template_digest(action.previous) == digest:
                    action.status = "remove"
                else:
                    action.status = "skip"
                    plan.warnings.append(f"{action.path}: Generated worker template was edited. Preserving it.")
    if keys := ownership["programs"]:
        with plan.checking("herdr-programs", homes.herdr_app / "programs.json") as action:
            action.info, action.previous = herdr.managed_snapshot(action.path)
            if action.info is None:
                return
            data = herdr.read_programs(action.previous.decode("utf-8"))
            programs = data["programs"]
            digests = ownership.get("program_digests", {})
            action.status = "skip"
            for key in keys:
                if key not in programs:
                    continue
                if key not in digests:
                    plan.warnings.append(f"{action.path}: Launcher {key} has no recorded digest. Preserving it.")
                elif herdr.program_digest(programs[key]) != digests[key]:
                    plan.warnings.append(f"{action.path}: Generated launcher {key} was edited. Preserving it.")
                else:
                    del programs[key]
                    action.status = "remove"
            if action.status == "remove":
                paths.require_writable_file(action.path, action.info)
                action.data = herdr.program_bytes(data)


def build(homes):
    plan = Plan()
    try:
        if not paths.directory(homes.home):
            raise ValueError(f"Home directory is missing: {homes.home}")
        if os.name != "nt":
            paths.check_posix_home_access(homes.home, homes.home.stat())
        plan.issues.extend(message for owner, message in homes.errors if owner != "herdr")
        if plan.issues:
            return plan
    except (OSError, ValueError, RuntimeError) as exc:
        plan.issues.append(str(exc))
        return plan

    saved = None
    with plan.checking("scope", homes.record) as record:
        inspect_file(record)
        if record.previous is not None:
            saved = parse_record(record.previous)
    ownership = herdr.ownership(saved)
    manage_herdr = any(ownership.values())
    try:
        herdr_roots = ()
        if manage_herdr:
            plan.issues.extend(message for owner, message in homes.errors if owner == "herdr")
            if plan.issues:
                return plan
            paths.check_herdr_homes(homes)
            herdr_roots = (homes.herdr_core, homes.herdr_app)
        reserved = protected_paths(homes, herdr_roots=herdr_roots)
    except (OSError, ValueError, RuntimeError) as exc:
        plan.issues.append(str(exc))
        return plan
    for key, path in homes.roles().items():
        with plan.checking("role", path) as action:
            inspect_file(action, lambda data: roles.is_generated_file(key, data))

    skill_dir = homes.agents / "skills"
    for rel in (".claude/skills", ".gemini/config/skills"):
        for skill in SKILLS:
            with plan.checking("link", homes.home / rel / skill) as action:
                inspect_link(action, skill_dir / skill)
    for rel, asset in assets.CORE.items():
        with plan.checking("core", homes.agents / rel) as action:
            inspect_file(action, lambda data: owns_core(asset, data))
    ordinary_actions = list(plan.actions)
    if manage_herdr:
        plan_herdr(plan, homes, ownership)

    removals = {a.path for a in plan.actions if a.status == "remove"}
    for directory in [*(skill_dir / skill for skill in SKILLS), skill_dir, homes.agents / "sources"]:
        with plan.checking("directory", directory) as action:
            action.info = paths.directory_info(directory)
            if action.info is not None:
                if all(child in removals for child in directory.iterdir()):
                    action.status = "remove"
                    removals.add(directory)
                else:
                    action.status = "skip"

    # Keep the ownership evidence until every dependent removal succeeds.
    plan.actions.remove(record)
    plan.actions.append(record)
    herdr_actions = {"herdr-template", "herdr-programs"}
    protected = None
    for action in plan.actions:
        if action.status == "conflict" or (action.group == "directory" and action.status != "remove"):
            continue
        try:
            key = paths.identity(action.path, follow=False)
            if action.group in herdr_actions:
                if action.status != "remove":
                    continue
                if protected is None:
                    protected = protected_paths(homes)
                    protected.update(paths.identity(a.path, follow=False) for a in ordinary_actions
                                     if a.status != "conflict")
                destinations = protected
            else:
                destinations = reserved
            if any(paths.overlap(key, other) for other in destinations):
                raise ValueError("Destination overlaps a protected path")
        except (OSError, ValueError, RuntimeError) as exc:
            action.status = "conflict"
            plan.issues.append(f"{action.path}: {exc}")
    return plan


def verify_identity(action, mode):
    path = action.path
    paths.ancestors(path)
    current = paths.entry(path)
    if (current is None or current.st_mode != mode or not os.path.samestat(current, action.info)
            or paths.is_reparse_point(current) != paths.is_reparse_point(action.info)
            or (stat.S_ISREG(mode) and current.st_nlink != 1)):
        raise ValueError(f"Destination changed since preflight: {path}")


def verify(action, *, mode=None):
    expected_mode = action.info.st_mode if mode is None else mode
    verify_identity(action, expected_mode)
    if action.group == "directory":
        return
    if action.group == "link" and not paths.points_to(action.path, action.target):
        raise ValueError(f"Skill link changed since preflight: {action.path}")
    if action.previous is not None and action.path.read_bytes() != action.previous:
        raise ValueError(f"File changed since preflight: {action.path}")
    verify_identity(action, expected_mode)


def remove(action):
    verify(action)
    path = action.path
    if action.group == "herdr-programs":
        paths.atomic_file(path, action.data, stat.S_IMODE(action.info.st_mode), action.info)
    elif action.group == "directory":
        path.rmdir()
    elif action.group == "link":
        paths.remove_directory_link(path, action.target)
    elif (stat.S_ISREG(action.info.st_mode) and paths.is_readonly(action.info.st_mode)
          and (action.group == "role" or os.name == "nt")):
        mode = action.info.st_mode | (0o222 if os.name == "nt" else stat.S_IWUSR)
        path.chmod(stat.S_IMODE(mode))
        try:
            verify(action, mode=mode)
            path.unlink()
        except (OSError, ValueError):
            # Restore the attribute only on the file that we unlocked.
            paths.ancestors(path)
            current = paths.entry(path)
            if current and os.path.samestat(current, action.info) and current.st_mode == mode and current.st_nlink == 1:
                path.chmod(stat.S_IMODE(action.info.st_mode))
            raise
    else:
        path.unlink()


def execute(plan):
    if plan.issues:
        return
    try:
        for action in plan.actions:
            if action.status == "remove":
                remove(action)
    except (OSError, ValueError, RuntimeError) as exc:
        plan.issues.append(f"Uninstall failed at {action.path}: {exc}")
