"""Create and verify a local Git worktree at Herdr's destination."""

import os
import re
import stat
import subprocess
from dataclasses import dataclass
from pathlib import Path

from . import harnesses, herdr, paths
from .scope import UsageError

# Git's rev-parse --local-env-vars, plus repository discovery and quarantine overrides.
REPOSITORY_ENV = {
    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_CEILING_DIRECTORIES", "GIT_COMMON_DIR", "GIT_CONFIG",
    "GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS", "GIT_DIR", "GIT_DISCOVERY_ACROSS_FILESYSTEM",
    "GIT_GRAFT_FILE", "GIT_IMPLICIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_NAMESPACE",
    "GIT_NO_REPLACE_OBJECTS", "GIT_OBJECT_DIRECTORY", "GIT_PREFIX", "GIT_QUARANTINE_PATH",
    "GIT_REPLACE_REF_BASE", "GIT_SHALLOW_FILE", "GIT_SUPER_PREFIX", "GIT_WORK_TREE",
}
WINDOWS_DEVICE = re.compile(r"(?:CON|PRN|AUX|NUL|COM[1-9\u00b9\u00b2\u00b3]|LPT[1-9\u00b9\u00b2\u00b3]|CONIN\$|CONOUT\$)",
                            re.IGNORECASE)
FULL_OID = re.compile(rb"(?:[0-9a-f]{40}|[0-9a-f]{64})")
INSPECT_RESIDUE = "Inspect the destination, Git worktree list, and local branch before retrying."


class WorktreeError(ValueError):
    def __init__(self, message, hint=None):
        super().__init__(message)
        self.hint = hint


class Git:
    def __init__(self, repo, *, optional_locks=True):
        self.repo = repo
        self.options = () if optional_locks else ("--no-optional-locks",)
        self.executable = harnesses.resolve_executable("git")
        if not self.executable or not Path(self.executable).is_absolute():
            raise WorktreeError("Git was not found on the absolute PATH.",
                                "Install Git or add its installation directory to PATH.")
        if os.name == "nt" and Path(self.executable).suffix.lower() != ".exe":
            raise WorktreeError("Git must resolve to git.exe on Windows.")
        self.env = {key: value for key, value in os.environ.items() if key not in REPOSITORY_ENV}
        self.env["GIT_TERMINAL_PROMPT"] = "0"

    def run(self, *args, directory=None, timeout=15):
        try:
            return subprocess.run([self.executable, *self.options, "-C", str(directory or self.repo), *args],
                                  stdin=subprocess.DEVNULL, capture_output=True, shell=False,
                                  env=self.env, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise WorktreeError("Git timed out.") from None
        except (subprocess.SubprocessError, OSError):
            raise WorktreeError("Could not run Git.") from None


def line(output):
    # Keep significant whitespace in native paths.
    if os.name == "nt" and output.endswith(b"\r\n"):
        return output[:-2]
    return output.removesuffix(b"\n")


def git_path(result):
    output = line(result.stdout)
    if result.returncode != 0 or not output:
        raise WorktreeError("Git could not identify the checkout.")
    path = Path(os.fsdecode(output))
    if not path.is_absolute():
        raise WorktreeError("Git did not report an absolute checkout path.")
    return path


def selected_home(home_flag):
    try:
        raw_home = home_flag if home_flag is not None else str(Path.home())
        home = paths.absolute(raw_home, tilde=Path.home() if Path(raw_home).parts[:1] == ("~",) else None)
    except (ValueError, RuntimeError) as exc:
        if home_flag is not None:
            raise UsageError(f"--home: {exc}") from exc
        raise WorktreeError(f"Cannot resolve the user home: {exc}") from exc
    return home


def selected_root(home, home_flag, app_flag):
    raw_app = app_flag
    if raw_app is None and home_flag is None:
        raw_app = os.environ.get("HERDR_APP_HOME")
    app_home = home / ".config/herdr-app"
    if raw_app is not None:
        try:
            app_home = paths.absolute(raw_app, tilde=home)
        except ValueError as exc:
            if app_flag is not None:
                raise UsageError(f"--herdr-app-home: {exc}") from exc
            raise WorktreeError(f"Invalid HERDR_APP_HOME: {exc}") from exc
    return herdr.worktree_root(home, app_home)


def branch_slug(branch):
    slug = branch.replace("/", "-")
    if (branch.startswith(("-", "refs/")) or "@{" in branch
            or any(c.isspace() or not c.isprintable() or c in '\\<>:"|?*' for c in branch)):
        raise UsageError("Expected a portable Git branch name for --branch.")
    for part in (*branch.split("/"), slug):
        stem = part.split(".", 1)[0].rstrip(" ")
        if part.endswith((".", " ")) or WINDOWS_DEVICE.fullmatch(stem):
            raise UsageError("Expected a portable Git branch name for --branch.")
    return slug


def common_directory(git):
    repair = "For a moved linked checkout, inspect the Git links and use 'git worktree repair' if needed."
    inside = git.run("rev-parse", "--is-inside-work-tree")
    if inside.returncode or line(inside.stdout) != b"true":
        raise WorktreeError("--repo must be inside a Git working tree.", repair)
    common = git_path(git.run("rev-parse", "--path-format=absolute", "--git-common-dir"))
    main = common.parent
    unsupported = "Use an ordinary non-bare repository with a .git directory in its main checkout."
    if common.name != ".git" or not main.name or not paths.directory_info(common):
        raise WorktreeError("Unsupported Git directory layout.", unsupported)

    main_git = git_path(git.run("rev-parse", "--path-format=absolute", "--git-dir", directory=main))
    top = git_path(git.run("rev-parse", "--show-toplevel", directory=main))
    bare = git.run(f"--git-dir={common}", "rev-parse", "--is-bare-repository", directory=main)
    superproject = git.run("rev-parse", "--show-superproject-working-tree", directory=main)
    if (paths.identity(main_git) != paths.identity(common) or paths.identity(top) != paths.identity(main)
            or bare.returncode or line(bare.stdout) != b"false" or superproject.returncode
            or line(superproject.stdout)):
        raise WorktreeError("Unsupported Git directory layout.", unsupported)
    return common


def branch_refs(git):
    refs = git.run("for-each-ref", "--format=%(refname)", "refs/heads")
    if refs.returncode:
        raise WorktreeError("Git could not list local branches.")
    return [os.fsdecode(line(ref)) for ref in refs.stdout.split(b"\n") if ref]


@dataclass(frozen=True)
class Registration:
    path: Path
    branch: str
    head: bytes
    locked: bool
    prunable: bool


def worktree_list(git):
    listing = git.run("worktree", "list", "--porcelain", "-z")
    if listing.returncode or listing.stderr:
        raise WorktreeError("Git could not list registered worktrees.")
    records = listing.stdout.split(b"\0\0")
    if len(records) < 2 or records.pop():
        raise WorktreeError("Git reported a malformed worktree list.")
    for record in records:
        fields = {}
        for field in record.split(b"\0"):
            key, _, value = field.partition(b" ")
            if key in fields or key not in (b"worktree", b"HEAD", b"branch", b"detached",
                                             b"bare", b"locked", b"prunable"):
                raise WorktreeError("Git reported a malformed worktree registration.")
            fields[key] = value
        path = Path(os.fsdecode(fields.get(b"worktree", b"")))
        if not path.is_absolute():
            raise WorktreeError("Git did not report an absolute registered worktree path.")
        head = fields.get(b"HEAD", b"")
        branch = fields.get(b"branch", b"")
        kind = set(fields) & {b"branch", b"detached", b"bare"}
        if (len(kind) != 1 or (b"branch" in fields and not branch.startswith(b"refs/heads/"))
                or (b"bare" in fields and head)
                or (b"bare" not in fields and not FULL_OID.fullmatch(head))
                or fields.get(b"bare") or fields.get(b"detached")):
            raise WorktreeError("Git reported a malformed worktree registration.")
        yield Registration(path, os.fsdecode(branch), head, b"locked" in fields, b"prunable" in fields)


def check_collisions(git, ref, expected_path):
    folded = ref.casefold()
    for existing in branch_refs(git):
        other = existing.casefold()
        if other == folded or other.startswith(folded + "/") or folded.startswith(other + "/"):
            raise WorktreeError(f"Local branch {existing!r} conflicts with {ref!r}.",
                                "Choose a different branch name.")
    destination = paths.identity(expected_path, follow=False)
    for registration in worktree_list(git):
        if registration.branch.casefold() == folded:
            raise WorktreeError(f"Branch {registration.branch!r} is registered to a worktree.",
                                "Inspect Git's registered worktrees or choose a different branch name.")
        if paths.identity(registration.path, follow=False) == destination:
            raise WorktreeError(f"The destination is already registered to a worktree: {expected_path}.",
                                "Inspect Git's registered worktrees or choose a different branch name.")


def resolve_base(git, base):
    result = git.run("-c", "core.warnAmbiguousRefs=true", "rev-parse", "--verify", "--end-of-options",
                     base + "^{commit}")
    oid = line(result.stdout)
    if result.returncode or result.stderr or not FULL_OID.fullmatch(oid):
        raise WorktreeError("Git could not resolve --base to one commit without diagnostics.",
                            "Use a fully qualified ref or a full commit object ID.")
    return oid.decode("ascii")


def destination_parent(parent, common):
    # Allow owner-managed directory links through the root. Reject dangling links and files.
    for ancestor in reversed(parent.parents):
        if paths.entry(ancestor) is not None and not ancestor.is_dir():
            raise WorktreeError(f"Expected a directory ancestor: {ancestor}.")
    # Resolve the root only. directory_info must inspect the repository entry itself.
    paths.directory_info(parent.parent.resolve() / parent.name)
    if paths.identity(parent).is_relative_to(paths.identity(common)):
        raise WorktreeError(f"The destination parent is inside the Git directory: {parent}.")


def reserved_directory(path, original):
    info = paths.entry(path)
    return (info is not None and stat.S_ISDIR(info.st_mode) and not paths.is_reparse_point(info)
            and os.path.samestat(info, original))


def release_empty(path, original):
    try:
        if reserved_directory(path, original):
            os.rmdir(path)  # Fails for a nonempty directory.
    except OSError:
        pass  # Report the observed residue below.


def same_path(first, second):
    try:
        return os.path.samestat(first.stat(), second.stat())
    except (FileNotFoundError, NotADirectoryError):
        return paths.identity(first) == paths.identity(second)


def verify_checkout(git, path, common, ref, oid):
    top = git_path(git.run("rev-parse", "--show-toplevel", directory=path))
    actual_common = git_path(git.run("rev-parse", "--path-format=absolute", "--git-common-dir", directory=path))
    head = git.run("rev-parse", "--verify", "HEAD", directory=path)
    branch = git.run("symbolic-ref", "--no-recurse", "HEAD", directory=path)
    return (same_path(top, path) and same_path(actual_common, common)
            and head.returncode == 0 and line(head.stdout) == oid.encode("ascii")
            and branch.returncode == 0 and line(branch.stdout) == os.fsencode(ref))


def observe(check):
    try:
        return "yes" if check() else "no"
    except (OSError, RuntimeError, ValueError):
        return "unknown"


def checkout_failure(git, stage, path, ref, oid, hint=INSPECT_RESIDUE):
    path_exists = observe(lambda: paths.entry(path) is not None)
    registered = observe(lambda: any(paths.identity(registration.path, follow=False)
                                     == paths.identity(path, follow=False)
                                     for registration in worktree_list(git)))
    branch_exists = observe(lambda: ref in branch_refs(git))
    return WorktreeError(f"{stage}. Intended path: {path}. Branch: {ref.removeprefix('refs/heads/')}. "
                         f"Pinned commit: {oid}. Residue — path exists: {path_exists}, "
                         f"worktree registered: {registered}, {ref} exists: {branch_exists}.", hint)


def add(args):
    for option in ("repo", "branch", "base"):
        if not getattr(args, option).strip():
            raise UsageError(f"--{option} requires a non-empty value.")
    slug = branch_slug(args.branch)
    root = selected_root(selected_home(args.home), args.home, args.herdr_app_home)
    repo = Path(args.repo).absolute()
    if not repo.is_dir():
        raise WorktreeError(f"--repo is not an existing directory: {repo}.")
    git = Git(repo)
    common = common_directory(git)
    checked = git.run("check-ref-format", "--branch", args.branch)
    if checked.returncode or line(checked.stdout) != os.fsencode(args.branch):
        raise UsageError("Expected a literal Git branch name for --branch.")
    parent = root / common.parent.name
    path = parent / slug
    ref = "refs/heads/" + args.branch
    oid = resolve_base(git, args.base)
    destination_parent(parent, common)
    check_collisions(git, ref, path)

    parent.mkdir(parents=True, exist_ok=True)
    destination_parent(parent, common)
    try:
        if any(entry.name.casefold() == slug.casefold() for entry in parent.iterdir()):
            raise FileExistsError
        os.mkdir(path)
    except FileExistsError:
        raise WorktreeError(f"The destination already exists: {path}.", "Choose a different branch name.") from None
    original = path.lstat()
    if not reserved_directory(path, original) or any(path.iterdir()):
        raise WorktreeError(f"The reserved directory changed before Git ran: {path}.", INSPECT_RESIDUE)

    try:
        result = git.run("worktree", "add", "-b", args.branch, "--", str(path), oid, timeout=120)
    except WorktreeError as exc:
        release_empty(path, original)
        raise checkout_failure(git, f"git worktree add failed to complete: {exc}", path, ref, oid) from exc
    if result.returncode:
        release_empty(path, original)
        hint = INSPECT_RESIDUE
        if os.name == "nt" and re.search(rb"(?:file ?name|path|extension) (?:is )?too long", result.stderr, re.I):
            hint += " Shorten the root or branch, or have the owner enable Git core.longpaths."
        raise checkout_failure(git, f"git worktree add failed (exit {result.returncode})", path, ref, oid, hint)
    try:
        verified = verify_checkout(git, path, common, ref, oid) and reserved_directory(path, original)
    except (OSError, RuntimeError, ValueError):
        verified = False
    if not verified:
        raise checkout_failure(git, "Git worktree readback did not match", path, ref, oid)
    return {"path": str(path), "branch": args.branch, "base": args.base, "commit": oid}
