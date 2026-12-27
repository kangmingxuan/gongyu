"""Filesystem boundaries for every host read and planned destination."""

import os
import re
import stat
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from pathlib import Path


def read_windows_developer_mode() -> int | None:
    if os.name != "nt":
        return None
    import winreg

    # A configured group policy takes precedence over the machine setting.
    for subkey in (r"SOFTWARE\Policies\Microsoft\Windows\Appx",
                   r"SOFTWARE\Microsoft\Windows\CurrentVersion\AppModelUnlock"):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, subkey, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
                value, _ = winreg.QueryValueEx(key, "AllowDevelopmentWithoutDevLicense")
                mode = int(value)
                if mode in (0, 1):
                    return mode
        except (OSError, ValueError, TypeError):
            continue
    return None


def _token_has_symlink_privilege() -> bool:
    """Query the primary token without enabling privileges or creating a link."""
    import ctypes
    import struct
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    security = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel.GetCurrentProcess.argtypes = []
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    security.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.PHANDLE]
    security.LookupPrivilegeValueW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPVOID]
    security.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD, wintypes.LPDWORD]

    token = wintypes.HANDLE()
    if not security.OpenProcessToken(kernel.GetCurrentProcess(), 0x0008, ctypes.byref(token)):  # TOKEN_QUERY
        return False
    try:
        luid = (wintypes.DWORD * 2)()
        if not security.LookupPrivilegeValueW(None, "SeCreateSymbolicLinkPrivilege", luid):
            return False
        size = wintypes.DWORD()
        token_privileges = 3
        security.GetTokenInformation(token, token_privileges, None, 0, ctypes.byref(size))
        if ctypes.get_last_error() != 122 or size.value < 4:  # ERROR_INSUFFICIENT_BUFFER
            return False
        buffer = ctypes.create_string_buffer(size.value)
        if not security.GetTokenInformation(token, token_privileges, buffer, len(buffer), ctypes.byref(size)):
            return False
        # TOKEN_PRIVILEGES has a DWORD count followed by LUID_AND_ATTRIBUTES entries.
        count, = struct.unpack_from("<I", buffer)
        entry_format = struct.Struct("<III")
        if size.value != 4 + count * entry_format.size:
            return False
        return any(low == luid[0] and high == luid[1] and flags & 2  # SE_PRIVILEGE_ENABLED
                   for low, high, flags in entry_format.iter_unpack(buffer.raw[4:size.value]))
    finally:
        kernel.CloseHandle(token)


def can_create_symlinks() -> bool:
    if os.name != "nt" or read_windows_developer_mode() == 1:
        return True
    try:
        return _token_has_symlink_privilege()
    except (OSError, AttributeError, ValueError, TypeError):
        return False


def is_readonly(mode: int) -> bool:
    if os.name == "nt":
        return not bool(mode & stat.S_IWRITE)
    return stat.S_IMODE(mode) == 0o400


def require_writable_file(path, info):
    if not info.st_mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH):
        raise ValueError(f"Read-only destination: {path}")


def is_reparse_point(info: os.stat_result) -> bool:
    return bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def is_junction(info: os.stat_result) -> bool:
    # lstat exposes the mount-point tag on Windows, including Python 3.11.
    return is_reparse_point(info) and getattr(info, "st_reparse_tag", None) == stat.IO_REPARSE_TAG_MOUNT_POINT


def is_directory_link(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or is_junction(info)


def create_junction(link: Path, target: Path) -> None:
    # Expand each path once, inside quotes. User path characters never become cmd syntax.
    if '"' in str(link) or '"' in str(target):
        raise ValueError("Junction paths cannot contain double quotes")
    root = os.environ.get("SystemRoot") or r"C:\Windows"
    shell = Path(root) / "System32/cmd.exe"
    if not shell.is_file():
        raise FileNotFoundError(f"Windows command processor not found: {shell}")
    env = dict(os.environ, GONGYU_LINK=str(link), GONGYU_TARGET=str(target))
    subprocess.run(f'"{shell}" /d /v:off /c mklink /J "%GONGYU_LINK%" "%GONGYU_TARGET%"',
                   executable=str(shell), env=env, check=True, capture_output=True)


def remove_directory_link(link: Path, target: Path) -> None:
    ancestors(link)
    info = link.lstat()
    if not is_directory_link(info) or not points_to(link, target):
        raise ValueError(f"Skill link changed: {link}")
    if is_junction(info):
        os.rmdir(link)
    else:
        link.unlink()


def is_darwin_system_root_symlink(path: Path) -> bool:
    if sys.platform != "darwin" or path not in (Path("/var"), Path("/tmp"), Path("/etc")):
        return False
    try:
        return os.readlink(path) == f"private/{path.name}"
    except OSError:
        return False


def is_volume_case_insensitive(path: Path) -> bool:
    """Detect whether the volume holding path (or its nearest existing parent) is case-insensitive."""
    if os.name == "nt":
        return True
    cur = Path(os.path.abspath(str(path)))
    while True:
        if cur.exists() and cur.name and any(ch.isalpha() for ch in cur.name):
            alt = cur.parent / cur.name.swapcase()
            try:
                return alt.exists() and os.path.samefile(cur, alt)
            except OSError:
                return False
        if cur.parent == cur:
            return False
        cur = cur.parent


def entry(path: Path) -> os.stat_result | None:
    try:
        return path.lstat()
    except FileNotFoundError:
        return None


def ancestors(path: Path) -> None:
    for parent in reversed(path.parents):
        info = entry(parent)
        if info is None:
            break
        if is_darwin_system_root_symlink(parent):
            continue
        if not stat.S_ISDIR(info.st_mode) or is_reparse_point(info):
            raise ValueError(f"Unsafe ancestor: {parent}")


def directory_info(path: Path) -> os.stat_result | None:
    ancestors(path)
    info = entry(path)
    if info is not None and (not stat.S_ISDIR(info.st_mode) or is_reparse_point(info)):
        raise ValueError(f"Expected an ordinary directory: {path}")
    return info


def directory(path: Path) -> bool:
    return directory_info(path) is not None


def regular(path: Path) -> os.stat_result | None:
    ancestors(path)
    info = entry(path)
    if info and (not stat.S_ISREG(info.st_mode) or is_reparse_point(info)):
        raise ValueError(f"Expected an ordinary file: {path}")
    return info


def writable_parent(path: Path) -> None:
    parent = path.parent
    while entry(parent) is None:
        parent = parent.parent
    if not os.access(parent, os.W_OK | os.X_OK):
        raise PermissionError(f"Cannot write in {parent}")


def absolute(raw: str, *, tilde: Path | None = None) -> Path:
    path = Path(raw)
    if tilde and path.parts[:1] == ("~",):
        path = tilde.joinpath(*path.parts[1:])
    if (not path.is_absolute() or path == Path(path.anchor) or ".." in path.parts
            or any(ord(c) < 32 for c in raw)):
        raise ValueError("Expected an absolute directory path without traversal or control characters")
    if os.name == "nt" and (path.drive.startswith(("\\\\?", "\\\\.")) or any(
        p.endswith((".", " ")) or re.search(r'[<>:"|?*]', p)
        or re.fullmatch(r"(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?", p, re.I)
        for p in path.parts[1:]
    )):
        raise ValueError("Expected an ordinary Windows directory path")
    return path


@dataclass(frozen=True)
class Homes:
    home: Path
    codex: Path
    copilot: Path
    herdr_core: Path
    herdr_app: Path
    errors: list[tuple[str, str]] = field(default_factory=list)

    @classmethod
    def from_args(cls, args):
        for key in ("home", "codex_home", "copilot_home", "herdr_core_home", "herdr_app_home"):
            if getattr(args, key, None) == "":
                raise ValueError(f"--{key.replace('_', '-')} requires a directory path")
        env = {} if args.home is not None else os.environ
        raw_home = args.home if args.home is not None else str(Path.home())
        try:
            home = absolute(raw_home, tilde=Path.home() if Path(raw_home).parts[:1] == ("~",) else None)
        except ValueError as exc:
            label = "--home" if args.home is not None else "HOME"
            raise ValueError(f"{label}: {exc}") from exc
        errors = []

        def custom(owner, option, variable, default, env_child=None):
            flag = getattr(args, option, None)
            raw = flag
            if raw is None and variable is not None:
                raw = env.get(variable)
            if not raw:
                return default
            try:
                if owner == "copilot" and "~" in raw:
                    raise ValueError("Copilot home must be absolute without '~'")
                selected = absolute(raw, tilde=home if owner != "copilot" else None)
                return selected / env_child if flag is None and env_child else selected
            except ValueError as exc:
                if flag is not None:
                    raise ValueError(f"--{option.replace('_', '-')}: {exc}") from exc
                errors.append((owner, f"Invalid {variable}: {exc}"))
                return default

        codex = custom("codex", "codex_home", "CODEX_HOME", home / ".codex")
        copilot = custom("copilot", "copilot_home", "COPILOT_HOME", home / ".copilot")
        app = custom("herdr", "herdr_app_home", "HERDR_APP_HOME", home / ".config/herdr-app")
        config = home / ("AppData/Roaming" if os.name == "nt" else ".config")
        core = custom("herdr", "herdr_core_home", "APPDATA" if os.name == "nt" else None,
                      config / "herdr-core", env_child="herdr-core")
        return cls(home, codex, copilot, core, app, errors)

    @property
    def agents(self):
        return self.home / ".agents"

    @property
    def record(self):
        return self.agents / "gongyu.json"

    @property
    def overlay(self):
        return self.agents / "local/tech-lead.md"

    def globals(self):
        return [self.agents / "AGENTS.md", self.home / ".claude/CLAUDE.md",
                self.home / ".gemini/AGENTS.md", self.home / ".codex/AGENTS.md",
                self.home / ".copilot/copilot-instructions.md", self.codex / "AGENTS.md",
                self.copilot / "copilot-instructions.md"]

    def roles(self):
        return {"claude": self.home / ".claude/agents/tech-lead.md",
                "agy": self.home / ".gemini/config/agents/tech-lead.md",
                "codex": self.codex / "tech-lead.config.toml",
                "copilot": self.copilot / "agents/tech-lead.agent.md"}

    def shadows(self, harnesses):
        paths = []
        if "copilot" in harnesses:
            paths.append(self.copilot / "agents/tech-lead.md")
        if "agy" in harnesses:
            paths.extend([self.home / ".gemini/config/agents/tech-lead/agent.md",
                          self.agents / "agents/tech-lead.md", self.agents / "agents/tech-lead/agent.md"])
        return paths


def launcher_home_differs(homes, harness, environ=None):
    if harness not in ("codex", "copilot"):
        return False
    if environ is None:
        environ = os.environ
    ambient = environ.get(f"{harness.upper()}_HOME")
    try:
        shell_home = Path(ambient) if ambient else Path.home() / f".{harness}"
        if harness == "codex" and shell_home.parts[:1] == ("~",):
            shell_home = absolute(ambient, tilde=Path.home())
        return not shell_home.is_absolute() or identity(getattr(homes, harness)) != identity(shell_home)
    except (OSError, RuntimeError, ValueError):
        return True


def check_herdr_homes(homes, harnesses):
    home, agents = identity(homes.home), identity(homes.agents)
    roots = {"claude": homes.home / ".claude", "agy": homes.home / ".gemini",
             "codex": homes.codex, "copilot": homes.copilot, "kimi": homes.home / ".kimi-code"}
    selected = {identity(roots[key]) for key in harnesses}
    for root in (homes.herdr_core, homes.herdr_app):
        key = identity(root)
        if key.is_relative_to(agents) or home.is_relative_to(key) or any(overlap(key, other) for other in selected):
            raise ValueError(f"Herdr home overlaps the installation home, agent state, or a selected harness home: {root}")


def identity(path: Path, *, follow: bool = True) -> Path:
    # Resolve volume aliases and short Windows names. Keep the final skill link
    # distinct from the directory it intentionally references.
    actual = path.resolve() if follow else path.parent.resolve() / path.name
    if os.name != "nt" and is_volume_case_insensitive(actual):
        actual = Path(str(actual).casefold())
    return actual


def overlap(a: Path, b: Path) -> bool:
    return a.is_relative_to(b) or b.is_relative_to(a)


def link_target(link: Path) -> Path:
    raw = os.readlink(link)
    if os.name == "nt":
        # Windows returns a substitution path, even for an ordinary DOS path.
        raw = "\\\\" + raw[8:] if raw.startswith("\\\\?\\UNC\\") else raw.removeprefix("\\\\?\\")
    return link.parent / raw


def points_to(link: Path, target: Path) -> bool:
    actual = link_target(link)
    ancestors(actual)
    directory_info(target)
    return identity(actual, follow=False) == identity(target, follow=False)


def check_posix_home_access(home: Path, info: os.stat_result) -> None:
    user = os.geteuid()
    if not os.access(home, os.W_OK) or (user != 0 and info.st_uid != user):
        raise PermissionError(f"Gongyu requires a writable home owned by the current user: {home}")


@contextmanager
def installation_lock(home: Path, *, timeout=0):
    """Serialize local writes for this home. Leave no lock file."""
    deadline = time.monotonic() + timeout
    with ExitStack() as stack:
        while True:
            try:
                stack.enter_context(_lock_home(home))
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)
        yield


@contextmanager
def _lock_home(home):
    if not directory(home):
        raise ValueError(f"Home directory is missing: {home}")
    busy = "Another gongyu apply, uninstall, or ledger command is using this home. Retry after it finishes."
    if os.name == "nt":
        import ctypes
        import hashlib
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        kernel.CreateMutexW.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        key = hashlib.sha256(os.fsencode(os.path.normcase(home.resolve()))).hexdigest()
        # Object existence acts as the lock. The kernel drops it on process exit.
        ctypes.set_last_error(0)
        handle = kernel.CreateMutexW(None, False, f"Local\\gongyu-{key}")
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
                raise BlockingIOError(busy)
            yield
        finally:
            kernel.CloseHandle(handle)
    else:
        import fcntl

        fd = os.open(home, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            check_posix_home_access(home, os.fstat(fd))
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise BlockingIOError(busy) from None
            yield
        finally:
            os.close(fd)


def atomic_file(path: Path, data: bytes, mode: int, previous: os.stat_result | None) -> None:
    """Lock the candidate first. Restore Windows attributes if replacement fails."""
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".gongyu-")
    candidate = Path(name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
        candidate.chmod(mode)
        if previous is None:
            if os.name == "nt":
                candidate.rename(path)  # Windows rename refuses an occupied name.
            else:
                os.link(candidate, path)
            return
        unlock = os.name == "nt" and is_readonly(previous.st_mode)
        if unlock:
            path.chmod(stat.S_IREAD | stat.S_IWRITE)
        try:
            os.replace(candidate, path)
        except OSError:
            if unlock:
                path.chmod(previous.st_mode)
            raise
    finally:
        if candidate.exists():
            if os.name == "nt":
                candidate.chmod(stat.S_IREAD | stat.S_IWRITE)
            candidate.unlink()
