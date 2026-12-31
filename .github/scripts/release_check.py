"""Release checks that must hold before and after each irreversible publish step."""

import argparse
import hashlib
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

PROJECT = "gongyu"
PYPI_JSON = "https://pypi.org/pypi/{project}/{version}/json"


class ReleaseError(Exception):
    pass


def dist_files(dist, version):
    """Return {filename: sha256} for the wheel and sdist, checked against SHA256SUMS.txt."""
    names = (f"{PROJECT}-{version}-py3-none-any.whl", f"{PROJECT}-{version}.tar.gz")
    digests = {}
    for name in names:
        with (dist / name).open("rb") as stream:
            digests[name] = hashlib.file_digest(stream, "sha256").hexdigest()
    expected = "".join(f"{digests[name]}  {name}\n" for name in names)
    if (dist / "SHA256SUMS.txt").read_text(encoding="ascii") != expected:
        raise ReleaseError("Release checksums do not match SHA256SUMS.txt.")
    return digests


def remote_files(payload):
    """Return {filename: sha256} from a PyPI version JSON payload, or {} when the version is absent."""
    if payload is None:
        return {}
    return {entry["filename"]: entry["digests"]["sha256"] for entry in payload["urls"]}


def missing_uploads(local, remote):
    """Return the local files PyPI still needs. Stop on any file PyPI holds with other bytes."""
    unexpected = sorted(set(remote) - set(local))
    if unexpected:
        raise ReleaseError(f"PyPI holds unexpected files for this version: {', '.join(unexpected)}.")
    changed = sorted(name for name in remote if remote[name] != local[name])
    if changed:
        raise ReleaseError(f"PyPI holds different bytes for {', '.join(changed)}. "
                           "Stop and compare the builds before any retry.")
    return sorted(set(local) - set(remote))


def fetch(version):
    url = PYPI_JSON.format(project=PROJECT, version=version)
    request = urllib.request.Request(url, headers={"Accept": "application/json", "Cache-Control": "no-cache"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise


def tag_commit(repository_url, tag):
    ref = f"refs/tags/{tag}"
    output = subprocess.run(["git", "ls-remote", "--exit-code", repository_url, ref, ref + "^{}"],
                            check=True, capture_output=True, text=True).stdout
    refs = dict(reversed(line.split("\t")) for line in output.splitlines() if line)
    return refs.get(ref + "^{}") or refs.get(ref)


def check_tag(repository_url, tag, sha):
    actual = tag_commit(repository_url, tag)
    if actual != sha:
        raise ReleaseError(f"Tag {tag} no longer points to {sha}.")


def plan(dist, version, stage, *, get=fetch):
    """Stage the files PyPI still needs and return their names."""
    local = dist_files(dist, version)
    needed = missing_uploads(local, remote_files(get(version)))
    stage.mkdir(parents=True, exist_ok=True)
    for name in needed:
        (stage / name).write_bytes((dist / name).read_bytes())
    return needed


def verify(dist, version, *, get=fetch, attempts=30, delay=10, sleep=time.sleep):
    """Wait until PyPI serves exactly the local files with the same SHA-256 digests."""
    local = dist_files(dist, version)
    for attempt in range(attempts):
        remote = remote_files(get(version))
        if not missing_uploads(local, remote):
            return
        if attempt + 1 < attempts:
            sleep(delay)
    raise ReleaseError("PyPI does not serve every release file yet. Check the project page before any retry.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    tag = sub.add_parser("tag", help="Confirm the tag still points to the release commit.")
    tag.add_argument("--repository-url", required=True)
    tag.add_argument("--tag", required=True)
    tag.add_argument("--sha", required=True)
    for name in ("pypi-plan", "pypi-verify"):
        command = sub.add_parser(name)
        command.add_argument("--dist", type=Path, required=True)
        command.add_argument("--version", required=True)
        if name == "pypi-plan":
            command.add_argument("--stage", type=Path, required=True)
            command.add_argument("--output", type=Path, required=True, help="Append upload=true|false here.")
    args = parser.parse_args(argv)
    try:
        if args.command == "tag":
            check_tag(args.repository_url, args.tag, args.sha)
            print(f"Verified tag {args.tag} points to {args.sha}")
        elif args.command == "pypi-plan":
            needed = plan(args.dist, args.version, args.stage)
            with args.output.open("a", encoding="utf-8") as stream:
                stream.write(f"upload={'true' if needed else 'false'}\n")
            print("PyPI needs: " + (", ".join(needed) if needed else "nothing; identical files already exist"))
        else:
            verify(args.dist, args.version)
            print(f"Verified PyPI serves the release files for {args.version}")
    except ReleaseError as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
