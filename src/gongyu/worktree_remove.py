"""Verify local worktree and branch state before removing either."""

import os
import stat
import subprocess
import sys
import unicodedata
from pathlib import Path

from . import ledger, paths, terminal_activity
from .scope import UsageError
from .worktree import (
    FULL_OID, INSPECT_RESIDUE, Git, WorktreeError, branch_slug, common_directory, destination_parent,
    git_path, line, observe, reserved_directory, same_path, selected_home, selected_root, verify_checkout,
    worktree_list,
)


HEADS = "refs/heads/"
REMOTES = "refs/remotes/"
OPERATION_FILES = ("rebase-merge", "rebase-apply", "MERGE_HEAD", "AUTO_MERGE", "CHERRY_PICK_HEAD",
                   "REVERT_HEAD", "sequencer", "BISECT_LOG", "BISECT_START")
RESERVATION_FILES = ("rebase-merge/head-name", "rebase-apply/head-name", "BISECT_START")
LEFTOVER_HINT = "Inspect the unregistered directory and remove it by hand before retrying."
TERMINAL_HINT = "Check the owning Herdr session and verify its full terminal listing."
ASSESS_HINT = "Assess the attempt after you verify its result."


def existing_ancestors(path):
    for ancestor in (path, *path.parents):
        try:
            yield ancestor, ancestor.stat()
        except (FileNotFoundError, NotADirectoryError):
            continue


def resolve_for_comparison(path):
    try:
        return path.resolve()
    except NotADirectoryError:
        # Some Windows path resolvers reject descendants of a regular file.
        for ancestor, _ in existing_ancestors(path):
            return ancestor.resolve() / path.relative_to(ancestor)
        raise


def comparable_parts(parts, fold_case):
    macos = sys.platform == "darwin"
    if macos:
        # Canonical ordering must precede folding, which can turn a mark into a letter.
        parts = tuple(unicodedata.normalize("NFC", part) for part in parts)
    if fold_case:
        parts = tuple(part.casefold() for part in parts)
        if macos:
            parts = tuple(unicodedata.normalize("NFC", part) for part in parts)
    return parts


def inside(candidate, directory, *, exact=False):
    """Compare the directory's nearest existing ancestor and its missing tail."""
    target = resolve_for_comparison(directory)
    base = next(existing_ancestors(target), None)
    if base is None:
        raise WorktreeError(f"Could not verify any existing ancestor of {directory}.")
    ancestor, original = base
    tail = target.relative_to(ancestor).parts
    resolved = resolve_for_comparison(candidate)
    for anchor, info in existing_ancestors(resolved):
        if os.path.samestat(info, original):
            parts = resolved.relative_to(anchor).parts
            if exact and len(parts) != len(tail):
                return False
            fold_case = os.name == "nt" or paths.is_volume_case_insensitive(ancestor)
            return comparable_parts(parts[:len(tail)], fold_case) == comparable_parts(tail, fold_case)
    return False


def checked_output(git, *args, message, directory=None):
    result = git.run(*args, directory=directory)
    if result.returncode or result.stderr:
        raise WorktreeError(message)
    return result.stdout


def ref_rows(git, namespace, *fields):
    # Git for-each-ref uses LF record boundaries. Ref names cannot contain LF or NUL.
    fmt = "%00".join(f"%({field})" for field in ("refname", *fields))
    output = checked_output(git, "for-each-ref", f"--format={fmt}", namespace,
                            message=f"Git could not list {namespace} refs.")
    records = output.split(b"\n")
    if records.pop():
        raise WorktreeError(f"Git reported a malformed {namespace} ref listing.")
    for record in records:
        if os.name == "nt":
            record = record.removesuffix(b"\r")
        row = record.split(b"\0")
        if len(row) != len(fields) + 1 or not row[0].startswith(os.fsencode(namespace)):
            raise WorktreeError(f"Git reported a malformed {namespace} ref listing.")
        yield tuple(os.fsdecode(field) for field in row)


def symbolic_target(git, ref, *, recurse=False):
    options = () if recurse else ("--no-recurse",)
    result = git.run("symbolic-ref", "--quiet", *options, ref)
    if result.returncode == 1 and not result.stdout and not result.stderr:
        return None
    if result.returncode == 0 and result.stdout and not result.stderr:
        return os.fsdecode(line(result.stdout))
    raise WorktreeError(f"Git could not verify whether {ref!r} is symbolic.")


def ref_storage(git):
    result = checked_output(git, "rev-parse", "--show-ref-format",
                            message="Git could not identify the ref storage backend.")
    storage = line(result)
    if storage == b"--show-ref-format":
        # Git before --show-ref-format echoes the unknown option.
        setting = git.run("config", "--local", "--get", "extensions.refStorage")
        if setting.returncode == 1 and not setting.stdout and not setting.stderr:
            return b"files"
    if storage not in (b"files", b"reftable"):
        raise WorktreeError("Git did not identify a supported ref storage backend.")
    return storage


def loose_refs(root):
    """Yield loose ref names without following links in the namespace."""
    if paths.directory_info(root) is None:
        return
    pending = [root]
    while pending:
        directory = pending.pop()
        with os.scandir(directory) as entries:
            for entry in entries:
                info = entry.stat(follow_symlinks=False)
                item = Path(entry.path)
                if stat.S_ISLNK(info.st_mode) or paths.is_reparse_point(info):
                    raise WorktreeError(f"Cannot verify loose refs through a link: {item}.", INSPECT_RESIDUE)
                if stat.S_ISDIR(info.st_mode):
                    pending.append(item)
                else:
                    yield item.relative_to(root).as_posix()


def verify_reftable_refs(git, directory=None):
    # A successful connectivity check rules out unresolved refs that for-each-ref
    # omits. Run in the checkout to include its private ref store when present.
    error = "Git could not verify reftable refs."
    hint = "Inspect the repository for broken or dangling refs with 'git fsck' before retrying."
    try:
        result = git.run("fsck", "--connectivity-only", "--no-reflogs", "--no-dangling", "--no-progress",
                         directory=directory, timeout=120)
    except WorktreeError as exc:
        raise WorktreeError(f"{error} {exc}",
                            "Check that Git can complete the connectivity check before retrying.") from exc
    if result.returncode or result.stderr or result.stdout:
        raise WorktreeError(error, hint)


def check_default_branch(git, common, storage, ref):
    branch = ref.removeprefix(HEADS).casefold()
    main_branch = symbolic_target(git, "HEAD", recurse=True)
    if main_branch is not None and main_branch.casefold() == ref.casefold():
        raise WorktreeError(f"Branch {ref!r} is checked out in the main checkout.")
    listed = {name: target for name, target in ref_rows(git, REMOTES, "symref")
              if name.endswith("/HEAD") and target}
    remotes = checked_output(git, "remote", message="Git could not list configured remotes.")
    candidates = set(listed)
    candidates.update(f"{REMOTES}{os.fsdecode(line(name))}/HEAD"
                      for name in remotes.splitlines(keepends=True) if line(name))
    if storage == b"files":
        candidates.update(REMOTES + name for name in loose_refs(common / REMOTES) if name.endswith("/HEAD"))
    for remote_ref in sorted(candidates):
        prefix = remote_ref.removesuffix("HEAD")
        # for-each-ref resolves symref chains. A direct lookup also sees dangling HEADs.
        direct = symbolic_target(git, remote_ref)
        if direct is None and remote_ref in listed:
            raise WorktreeError(f"Remote HEAD {remote_ref!r} changed during inspection.")
        targets = (direct or "", listed.get(remote_ref, ""))
        if any(name.startswith(prefix) and name.removeprefix(prefix).casefold() == branch for name in targets):
            raise WorktreeError(f"Branch {ref!r} matches remote HEAD {remote_ref!r}.")


def exact_ref_is_absent(git, ref):
    # show-ref --verify is exact. A dangling symref also returns 1, so check it separately.
    result = git.run("show-ref", "--verify", "--quiet", "--", ref)
    if result.returncode not in (0, 1) or result.stdout or result.stderr:
        raise WorktreeError(f"Git could not verify the exact ref {ref!r}.")
    return symbolic_target(git, ref) is None and result.returncode == 1


def check_branch_ref(git, common, storage, ref, oid):
    exists = False
    folded = ref.casefold()
    if storage == b"files":
        for name in loose_refs(common / HEADS):
            full = HEADS + name
            if full != ref and full.casefold() == folded:
                raise WorktreeError(f"Local branch {full!r} differs from {ref!r} only in case.")
    for name, object_id, target in ref_rows(git, HEADS, "objectname", "symref"):
        if not FULL_OID.fullmatch(os.fsencode(object_id)):
            raise WorktreeError("Git reported a malformed local branch object ID.")
        if name.casefold() != folded:
            continue
        if name != ref:
            raise WorktreeError(f"Local branch {name!r} differs from {ref!r} only in case.")
        if target:
            raise WorktreeError(f"Local branch {ref!r} is symbolic.")
        if object_id != oid:
            raise WorktreeError(f"Local branch {ref!r} moved from the pinned commit {oid}.")
        exists = True
    if not exists and not exact_ref_is_absent(git, ref):
        raise WorktreeError(f"Local branch {ref!r} is symbolic or changed during inspection.")
    return exists


def check_registrations(git, path, ref, oid):
    match = None
    for entry in worktree_list(git):
        same_branch = entry.branch.casefold() == ref.casefold()
        same_directory = inside(entry.path, path, exact=True)
        if not same_branch and not same_directory:
            continue
        if same_branch and entry.branch != ref:
            raise WorktreeError(f"Registered branch {entry.branch!r} differs from {ref!r} only in case.")
        if entry.locked or entry.prunable:
            state = "locked" if entry.locked else "prunable"
            raise WorktreeError(f"The worktree at {str(entry.path)!r} is {state}.", INSPECT_RESIDUE)
        if not same_directory:
            raise WorktreeError(f"Branch {ref!r} is checked out elsewhere: {str(entry.path)!r}.")
        if not same_branch:
            raise WorktreeError(f"The destination is registered to another branch or detached: {path}.")
        if entry.head != oid.encode("ascii") or match is not None:
            raise WorktreeError(f"The registration does not uniquely match the pinned commit at {path}.")
        match = entry
    if match is None and paths.entry(path) is not None:
        raise WorktreeError(f"The destination exists but is not registered: {path}.", LEFTOVER_HINT)
    return match


def check_reservations(common, ref):
    branch = ref.removeprefix(HEADS)
    root = common / "worktrees"
    admins = [common]
    if paths.directory_info(root):
        for admin in root.iterdir():
            info = paths.entry(admin)
            if info is None:
                continue
            if stat.S_ISLNK(info.st_mode) or paths.is_reparse_point(info):
                raise WorktreeError(f"Cannot verify worktree reservations through a link: {admin}.", INSPECT_RESIDUE)
            if stat.S_ISDIR(info.st_mode):
                admins.append(admin)
    for admin in admins:
        for marker in RESERVATION_FILES:
            file = admin / marker
            if paths.regular(file) is None:
                continue
            value = os.fsdecode(line(file.read_bytes()))
            if value.casefold() in (ref.casefold(), branch.casefold()):
                raise WorktreeError(f"Branch {ref!r} is reserved by {marker} in {str(admin)!r}.")


def linked_admin(git, path, common, ref, oid):
    if not verify_checkout(git, path, common, ref, oid):
        raise WorktreeError(f"The checkout identity or HEAD does not match the pinned commit at {path}.")
    link = path.resolve(strict=True) / ".git"
    if paths.regular(link) is None:
        raise WorktreeError(f"The linked checkout has no .git file at {path}.")
    admin = git_path(git.run("rev-parse", "--absolute-git-dir", directory=path))
    if not paths.directory_info(admin) or not same_path(admin.parent, common / "worktrees"):
        raise WorktreeError("Git did not identify an ordinary linked worktree admin directory.")
    backlink = admin / "gitdir"
    if paths.regular(backlink) is None:
        raise WorktreeError(f"The linked admin directory has no gitdir backlink at {admin}.")
    target = admin / os.fsdecode(line(backlink.read_bytes()))
    if target.name != link.name or not same_path(target.parent, path) or not same_path(target, link):
        raise WorktreeError(f"The linked admin directory does not point back to {path}.")
    return admin


def nul_records(data, label):
    records = data.split(b"\0")
    if records.pop():
        raise WorktreeError(f"Git reported a malformed {label} listing.")
    return records


def dirty_paths(data):
    records = nul_records(data, "status")
    cursor = 0
    while cursor < len(records):
        record = records[cursor]
        if len(record) < 4 or record[2:3] != b" ":
            raise WorktreeError("Git reported a malformed status record.")
        flags, path = record[:2], record[3:]
        cursor += 1
        display = ascii(os.fsdecode(path))
        if b"R" in flags or b"C" in flags:
            if cursor >= len(records) or not records[cursor]:
                raise WorktreeError("Git omitted the original path in a status record.")
            display = f"{ascii(os.fsdecode(records[cursor]))} -> {display}"
            cursor += 1
        yield display


def check_index(git, path):
    entries = checked_output(git, "ls-files", "-v", "--stage", "-z", directory=path,
                             message="Git could not inspect the worktree index.")
    for record in nul_records(entries, "index"):
        header, sep, name = record.partition(b"\t")
        fields = header.split(b" ")
        if not sep or not name or len(fields) != 4:
            raise WorktreeError("Git reported a malformed index entry.")
        tag, mode, oid, stage = fields
        if not FULL_OID.fullmatch(oid):
            raise WorktreeError("Git reported a malformed index object ID.")
        display = ascii(os.fsdecode(name))
        if stage != b"0":
            raise WorktreeError(f"The index contains an unmerged entry at {display}.")
        if tag != b"H":
            raise WorktreeError(f"The index contains an unsupported flag at {display}.")
        if mode == b"160000" and paths.entry(path / os.fsdecode(name) / ".git") is not None:
            raise WorktreeError(f"The worktree has an initialized submodule at {display}.")


def check_nested_git(path):
    # Never descend into directory links or junctions. scandir failures propagate as refusals.
    pending = [path]
    while pending:
        directory = pending.pop()
        with os.scandir(directory) as entries:
            for entry in entries:
                if entry.name.casefold() == ".git":
                    if directory != path or entry.name != ".git":
                        raise WorktreeError(f"The worktree contains nested Git data at {ascii(entry.path)}.")
                    continue
                info = entry.stat(follow_symlinks=False)
                if stat.S_ISDIR(info.st_mode) and not paths.is_reparse_point(info):
                    pending.append(Path(entry.path))


def check_clean(git, path, admin, storage):
    for marker in OPERATION_FILES:
        if paths.entry(admin / marker) is not None:
            raise WorktreeError(f"The worktree has unfinished Git operation state: {marker}.")
    status = checked_output(git, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignored=matching",
                            directory=path, message="Git could not inspect worktree status.")
    if status:
        count = 0
        examples = []
        for display in dirty_paths(status):
            count += 1
            if count <= 10:
                examples.append(display)
        raise WorktreeError(f"The worktree has {count} dirty status records: {', '.join(examples)}.")
    check_index(git, path)
    check_nested_git(path)
    if (checked_output(git, "for-each-ref", "refs/worktree", directory=path,
                       message="Git could not inspect worktree-private refs.")
            or (storage == b"files" and next(loose_refs(admin / "refs/worktree"), None) is not None)):
        raise WorktreeError("The worktree has private refs under refs/worktree.")
    if storage == b"reftable":
        verify_reftable_refs(git, path)


def check_terminals(hc, path):
    try:
        code, data = terminal_activity.capture_listing([hc, "ls", "--all", "--json"],
                                                       terminal_activity.QUERY_TIMEOUT,
                                                       limit=terminal_activity.FULL_LIST_LIMIT)
        if code:
            raise ValueError(f"hc exited with code {code}")
        rows = terminal_activity.parse_full_listing(data)
        blockers = [f"{ascii(row['address'])[1:-1]} ({row['state']})"
                    for row in rows if inside(Path(row["cwd"]), path)]
    except subprocess.TimeoutExpired:
        raise WorktreeError("Could not verify the Herdr terminal listing: hc timed out.", TERMINAL_HINT) from None
    except terminal_activity.OutputTooLarge:
        raise WorktreeError("Could not verify the Herdr terminal listing: output exceeded 512 KiB.",
                            TERMINAL_HINT) from None
    except (OSError, ValueError, RuntimeError) as exc:
        raise WorktreeError("Could not verify the Herdr terminal listing.", TERMINAL_HINT) from exc
    if blockers:
        raise WorktreeError(f"Herdr terminals use the worktree: {', '.join(blockers)}.",
                            "Verify that each terminal belongs to this task before you use hc kill or hc rm.")


def check_ledger(home, path):
    database = home / ".agents/local/ledger.db"
    if ledger.database_info(database) is None:
        return
    with ledger.read_database(database) as db:
        for row in db.execute(f"SELECT attempt_id, task_id, worktree FROM assignments a WHERE {ledger.PENDING}"):
            raw = row["worktree"]
            if raw == "":
                continue
            attempt = f"Unassessed attempt {row['attempt_id']!r} for task {row['task_id']!r}"
            try:
                selected = Path(raw)
                if selected.parts[:1] == ("~",):
                    selected = home.joinpath(*selected.parts[1:])
                if not selected.is_absolute() or "\0" in raw:
                    raise ValueError
                overlaps = inside(selected, path) or inside(path, selected)
            except (OSError, TypeError, ValueError, RuntimeError):
                raise WorktreeError(f"{attempt} has a worktree path that cannot be verified.", ASSESS_HINT) from None
            if overlaps:
                raise WorktreeError(f"{attempt} overlaps the worktree: {path}.", ASSESS_HINT)


def path_registered(git, path, registered_path):
    return any(entry.path == registered_path or inside(entry.path, path, exact=True) for entry in worktree_list(git))


def removal_failure(git, stage, path, ref, oid, *, worktree_state, registered_path=None):
    path_exists = observe(lambda: paths.entry(path) is not None)
    registered = observe(lambda: path_registered(git, path, registered_path))
    branch_exists = observe(lambda: not exact_ref_is_absent(git, ref))
    hint = LEFTOVER_HINT if (path_exists, registered) == ("yes", "no") else INSPECT_RESIDUE
    return WorktreeError(f"{stage.removesuffix('.')}. Worktree: {worktree_state}. Intended path: {path}. "
                         f"Branch: {ref.removeprefix(HEADS)}. Pinned commit: {oid}. "
                         f"Residue — path exists: {path_exists}, worktree registered: {registered}, "
                         f"{ref} exists: {branch_exists}.", hint)


def remove_checkout(git, path, ref, oid, registered_path):
    try:
        result = git.run("worktree", "remove", "--", str(path), timeout=120)
        if result.returncode:
            raise WorktreeError(f"git worktree remove failed (exit {result.returncode})")
        if paths.entry(path) is not None or path_registered(git, path, registered_path):
            raise WorktreeError("Git worktree removal readback did not match")
    except (OSError, RuntimeError, ValueError) as exc:
        raise removal_failure(git, str(exc), path, ref, oid, worktree_state="unverified",
                              registered_path=registered_path) from exc


def delete_branch(git, common, path, ref, oid, worktree_state, storage):
    try:
        check_default_branch(git, common, storage, ref)
        if not check_branch_ref(git, common, storage, ref, oid):
            raise WorktreeError("The branch disappeared before deletion")
        if check_registrations(git, path, ref, oid) is not None:
            raise WorktreeError("The branch is now checked out")
        check_reservations(common, ref)
        if storage == b"reftable":
            verify_reftable_refs(git)
        result = git.run("update-ref", "--no-deref", "-d", ref, oid)
        if result.returncode:
            raise WorktreeError(f"git update-ref failed (exit {result.returncode})")
        if not exact_ref_is_absent(git, ref):
            raise WorktreeError("Git branch deletion readback did not match")
    except (OSError, RuntimeError, ValueError) as exc:
        raise removal_failure(git, str(exc), path, ref, oid, worktree_state=worktree_state) from exc


def remove(args):
    for option in ("repo", "branch"):
        if not getattr(args, option).strip():
            raise UsageError(f"--{option} requires a non-empty value.")
    slug = branch_slug(args.branch)
    oid = args.commit
    if not FULL_OID.fullmatch(os.fsencode(oid)):
        raise UsageError("--commit requires a full lowercase Git object ID (40 or 64 hex digits).")
    if not os.environ.get("HC_TERMINAL_ID"):
        raise WorktreeError("Could not verify the owning Herdr session.",
                            "Run the command from a terminal inside the owning Herdr GUI session.")
    hc = terminal_activity.resolve_hc()
    if hc is None:
        raise WorktreeError("Could not find an absolute Herdr executable on PATH.")

    home = selected_home(args.home)
    root = selected_root(home, args.home, args.herdr_app_home)
    repo = Path(args.repo).absolute()
    if not repo.is_dir():
        raise WorktreeError(f"--repo is not an existing directory: {repo}.")
    git = Git(repo, optional_locks=False)
    common = common_directory(git)
    git.repo = common.parent
    checked = git.run("check-ref-format", "--branch", args.branch)
    if checked.returncode or line(checked.stdout) != os.fsencode(args.branch):
        raise UsageError("Expected a literal Git branch name for --branch.")
    commit = checked_output(git, "rev-parse", "--verify", "--quiet", "--end-of-options", oid + "^{commit}",
                            message="--commit must name an existing commit.")
    if line(commit) != oid.encode("ascii"):
        raise WorktreeError("--commit must name an existing commit.")

    parent = root / git.repo.name
    path = parent / slug
    destination_parent(parent, common)
    original = paths.entry(path)
    if original is not None and (not stat.S_ISDIR(original.st_mode) or paths.is_reparse_point(original)):
        raise WorktreeError(f"Expected an ordinary worktree directory at {path}.")
    if inside(repo, path):
        raise WorktreeError("--repo must be outside the worktree being removed.")
    if inside(Path.cwd(), path):
        raise WorktreeError("The current working directory must be outside the worktree being removed.")

    ref = HEADS + args.branch
    storage = ref_storage(git)
    check_default_branch(git, common, storage, ref)
    branch_exists = check_branch_ref(git, common, storage, ref, oid)
    registration = check_registrations(git, path, ref, oid)
    check_reservations(common, ref)
    if registration is not None:
        if original is None:
            raise WorktreeError(f"The registered worktree directory is missing: {path}.")
        check_clean(git, path, linked_admin(git, path, common, ref, oid), storage)
    check_terminals(hc, path)

    worktree_state = "absent"
    branch_state = "kept" if branch_exists else "absent"
    with paths.installation_lock(home, timeout=5):
        check_ledger(home, path)
        if registration is not None:
            if check_branch_ref(git, common, storage, ref, oid) != branch_exists:
                raise WorktreeError("The local branch changed during inspection.")
            current = check_registrations(git, path, ref, oid)
            if current is None:
                raise WorktreeError("The worktree registration disappeared during inspection.")
            check_reservations(common, ref)
            check_clean(git, path, linked_admin(git, path, common, ref, oid), storage)
            check_terminals(hc, path)
            if not reserved_directory(path, original):
                raise WorktreeError(f"The worktree directory changed during inspection: {path}.")
            remove_checkout(git, path, ref, oid, current.path)
            worktree_state = "removed"
        if branch_exists and not args.keep_branch:
            delete_branch(git, common, path, ref, oid, worktree_state, storage)
            branch_state = "deleted"
    return {"path": str(path), "branch": args.branch, "commit": oid,
            "worktree": worktree_state, "branch_ref": branch_state}
