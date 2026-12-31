"""Release checks that must hold before and after each publish step.

Invariant: PyPI and the GitHub Release serve exactly the files that passed the smoke test.
PyPI never accepts new bytes for a published filename, so both targets are compared
before the first upload, each upload sends only missing files, and both are read back.
"""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

PROJECT = "gongyu"
SUMS = "SHA256SUMS.txt"


class ReleaseError(Exception):
    pass


def dist_files(dist, version):
    """Return {filename: sha256} for the wheel and sdist, checked against SHA256SUMS.txt."""
    names = (f"{PROJECT}-{version}-py3-none-any.whl", f"{PROJECT}-{version}.tar.gz")
    digests = {name: digest(dist / name) for name in names}
    expected = "".join(f"{digests[name]}  {name}\n" for name in names)
    if (dist / SUMS).read_text(encoding="ascii") != expected:
        raise ReleaseError(f"Release checksums do not match {SUMS}.")
    return digests


def release_files(dist, version):
    """Return the GitHub Release files: the distributions plus SHA256SUMS.txt."""
    return {**dist_files(dist, version), SUMS: digest(dist / SUMS)}


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def missing_uploads(local, remote, target):
    """Return the local files a target still needs. Stop on any file it holds with other bytes."""
    unexpected = sorted(set(remote) - set(local))
    if unexpected:
        raise ReleaseError(f"{target} holds unexpected files for this version: {', '.join(unexpected)}.")
    changed = sorted(name for name in remote if remote[name] != local[name])
    if changed:
        raise ReleaseError(f"{target} holds different bytes for {', '.join(changed)}. "
                           "Stop and compare the builds before any retry.")
    return sorted(set(local) - set(remote))


def pypi_files(payload):
    """Return {filename: sha256} from a PyPI version JSON payload, or {} when the version is absent."""
    if payload is None:
        return {}
    return {entry["filename"]: entry["digests"]["sha256"] for entry in payload["urls"]}


def github_files(release):
    """Return {filename: sha256} for a GitHub release, or {} when none exists. Stop on a draft."""
    if release is None:
        return {}
    if release.get("draft"):
        raise ReleaseError("A draft GitHub Release exists for this tag. Ask the owner to review it before any retry.")
    files = {}
    for asset in release["assets"]:
        value = asset.get("digest") or ""
        if not value.startswith("sha256:"):
            raise ReleaseError(f"GitHub reports no SHA-256 digest for {asset['name']}.")
        files[asset["name"]] = value.removeprefix("sha256:")
    return files


def get_json(url, headers=None):
    """Return the JSON body of a successful response. Raise on any HTTP error."""
    request = urllib.request.Request(url, headers={"Accept": "application/json", "Cache-Control": "no-cache",
                                                   **(headers or {})})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def fetch_pypi(version):
    """Return the PyPI version payload, or None when PyPI reports that the version does not exist."""
    try:
        payload = get_json(f"https://pypi.org/pypi/{PROJECT}/{version}/json")
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise
    if not isinstance(payload, dict):
        raise ReleaseError("PyPI did not return a version object. Stop before any upload.")
    return payload


def fetch_github(repository, tag):
    """Return the release for a tag, including a draft that the token can see, or None."""
    headers = {"Accept": "application/vnd.github+json", "Authorization": f"Bearer {os.environ['GH_TOKEN']}"}
    api = os.environ.get("GITHUB_API_URL", "https://api.github.com")
    page = 1
    while True:
        # Only a successful list proves absence. Any error stops the release.
        releases = get_json(f"{api}/repos/{repository}/releases?per_page=100&page={page}", headers)
        if not isinstance(releases, list):
            raise ReleaseError("GitHub did not return a release list. Stop before any upload.")
        matches = [release for release in releases if release["tag_name"] == tag]
        if matches:
            if len(matches) > 1:
                raise ReleaseError(f"More than one GitHub Release uses tag {tag}.")
            return matches[0]
        if len(releases) < 100:
            return None
        page += 1


def tag_commit(repository_url, tag):
    ref = f"refs/tags/{tag}"
    output = subprocess.run(["git", "ls-remote", "--exit-code", repository_url, ref, ref + "^{}"],
                            check=True, capture_output=True, text=True).stdout
    refs = dict(reversed(line.split("\t")) for line in output.splitlines() if line)
    return refs.get(ref + "^{}") or refs.get(ref)


def check_tag(repository_url, tag, sha):
    if tag_commit(repository_url, tag) != sha:
        raise ReleaseError(f"Tag {tag} no longer points to {sha}.")


def stage(dist, names, target_dir):
    """Copy exactly the named files into an empty directory, so an upload step sends nothing else."""
    if target_dir.exists() and any(target_dir.iterdir()):
        raise ReleaseError(f"Stage directory {target_dir} is not empty.")
    target_dir.mkdir(parents=True, exist_ok=True)
    for name in names:
        (target_dir / name).write_bytes((dist / name).read_bytes())


def plan_pypi(dist, version, stage_dir, release, *, get=None):
    """Stage what PyPI still needs. First confirm the GitHub Release holds no conflicting files."""
    missing_uploads(release_files(dist, version), github_files(release), "The GitHub Release")
    needed = missing_uploads(dist_files(dist, version), pypi_files((get or fetch_pypi)(version)), "PyPI")
    stage(dist, needed, stage_dir)
    return needed


def plan_github(dist, version, stage_dir, release):
    """Stage what the GitHub Release still needs and say whether the release must be created."""
    needed = missing_uploads(release_files(dist, version), github_files(release), "The GitHub Release")
    stage(dist, needed, stage_dir)
    return needed, release is None


def transient(exc):
    """Return True for read failures that a later poll can resolve."""
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code == 429 or exc.code >= 500
    return isinstance(exc, (urllib.error.URLError, TimeoutError, json.JSONDecodeError))


def wait_until_served(local, read, target, *, attempts=30, delay=10, sleep=time.sleep):
    """Wait until a target lists exactly the local files with matching published SHA-256 digests.

    Retry transient read failures. Fail at once on conflicting files or a non-transient error.
    """
    last = "files still missing"
    for attempt in range(attempts):
        try:
            remote = read()
        except Exception as exc:
            if not transient(exc):
                raise
            last = f"last read failed: {exc}"
        else:
            if not missing_uploads(local, remote, target):
                return
            last = "files still missing"
        if attempt + 1 < attempts:
            sleep(delay)
    raise ReleaseError(f"{target} does not list every release file yet ({last}). Check it before any retry.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    tag = sub.add_parser("tag", help="Confirm the tag still points to the release commit.")
    tag.add_argument("--repository-url", required=True)
    tag.add_argument("--tag", required=True)
    tag.add_argument("--sha", required=True)
    for name in ("pypi-plan", "pypi-verify", "github-plan", "github-verify"):
        command = sub.add_parser(name)
        command.add_argument("--dist", type=Path, required=True)
        command.add_argument("--tag", required=True)
        if name != "pypi-verify":
            command.add_argument("--repository", required=True, help="OWNER/REPO")
        if name.endswith("-plan"):
            command.add_argument("--stage", type=Path, required=True)
            command.add_argument("--output", type=Path, required=True, help="Append step outputs here.")
    args = parser.parse_args(argv)
    try:
        if args.command == "tag":
            check_tag(args.repository_url, args.tag, args.sha)
            print(f"Verified tag {args.tag} points to {args.sha}")
            return 0
        version = args.tag.removeprefix("v")
        if args.command == "pypi-plan":
            needed = plan_pypi(args.dist, version, args.stage, fetch_github(args.repository, args.tag))
            outputs = {"upload": bool(needed)}
        elif args.command == "github-plan":
            needed, create = plan_github(args.dist, version, args.stage, fetch_github(args.repository, args.tag))
            outputs = {"create": create, "upload": bool(needed) and not create}
        elif args.command == "pypi-verify":
            wait_until_served(dist_files(args.dist, version), lambda: pypi_files(fetch_pypi(version)), "PyPI")
            print(f"Verified PyPI lists the release files for {version}")
            return 0
        else:
            wait_until_served(release_files(args.dist, version),
                              lambda: github_files(fetch_github(args.repository, args.tag)), "The GitHub Release")
            print(f"Verified the public GitHub Release lists the release files for {args.tag}")
            return 0
        with args.output.open("a", encoding="utf-8") as stream:
            stream.writelines(f"{key}={'true' if value else 'false'}\n" for key, value in outputs.items())
        print(f"{args.command}: needs " + (", ".join(needed) if needed else "nothing; identical files already exist"))
    except (ReleaseError, urllib.error.URLError) as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
