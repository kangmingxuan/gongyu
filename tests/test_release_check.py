import hashlib
import importlib.util
import io
import json
import re
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch
from pathlib import Path

from tests import ROOT

SCRIPT = ROOT / ".github/scripts/release_check.py"
WORKFLOW = ROOT / ".github/workflows/release.yml"


def load():
    if not SCRIPT.is_file():
        raise unittest.SkipTest("Source distributions do not include the release scripts.")
    spec = importlib.util.spec_from_file_location("release_check", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def job(name):
    text = WORKFLOW.read_text(encoding="utf-8")
    match = re.search(rf"^  {name}:\n(.*?)(?=^  [a-z]+:\n|\Z)", text, re.M | re.S)
    if match is None:
        raise AssertionError(f"Missing release job {name}")
    return match.group(1)


def step(body, name):
    match = re.search(rf"^      - name: {re.escape(name)}\n(.*?)(?=^      - |\Z)", body, re.M | re.S)
    if match is None:
        raise AssertionError(f"Missing step {name}")
    return match.group(1)


class Fixture(unittest.TestCase):
    def setUp(self):
        self.rc = load()
        self.dist = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.version = "1.2.3"
        self.wheel, self.sdist = f"gongyu-{self.version}-py3-none-any.whl", f"gongyu-{self.version}.tar.gz"
        self.local = {}
        for name, data in ((self.wheel, b"wheel"), (self.sdist, b"sdist")):
            (self.dist / name).write_bytes(data)
            self.local[name] = hashlib.sha256(data).hexdigest()
        sums = "".join(f"{d}  {n}\n" for n, d in self.local.items())
        (self.dist / "SHA256SUMS.txt").write_bytes(sums.encode("ascii"))
        self.release_local = {**self.local, "SHA256SUMS.txt": hashlib.sha256(sums.encode()).hexdigest()}

    def pypi(self, files):
        return {"urls": [{"filename": n, "digests": {"sha256": d}} for n, d in files.items()]}

    def release(self, files, draft=False):
        return {"draft": draft, "assets": [{"name": n, "digest": "sha256:" + d} for n, d in files.items()]}

    def staged(self, stage):
        return {p.name: p.read_bytes() for p in stage.iterdir()} if stage.exists() else {}


class ReleaseCheckTests(Fixture):
    def test_pypi_plan_stages_exact_bytes_for_missing_files_only(self):
        stage = self.dist / "full"
        self.assertEqual(self.rc.plan_pypi(self.dist, self.version, stage, None, get=lambda v: None),
                         sorted(self.local))
        self.assertEqual(self.staged(stage), {self.wheel: b"wheel", self.sdist: b"sdist"})
        partial = self.dist / "partial"
        needed = self.rc.plan_pypi(self.dist, self.version, partial, None,
                                   get=lambda v: self.pypi({self.wheel: self.local[self.wheel]}))
        self.assertEqual((needed, self.staged(partial)), ([self.sdist], {self.sdist: b"sdist"}))
        same = self.dist / "same"
        self.assertEqual(self.rc.plan_pypi(self.dist, self.version, same, None,
                                           get=lambda v: self.pypi(self.local)), [])
        self.assertEqual(self.staged(same), {})

    def test_pypi_plan_stops_on_conflicts_at_either_target_before_staging(self):
        cases = (
            ("PyPI", None, {self.wheel: "0" * 64}),
            ("PyPI", None, {**self.local, "gongyu-1.2.3-cp312-none-any.whl": "1" * 64}),
            ("GitHub", self.release({self.wheel: "0" * 64}), {}),
            ("GitHub", self.release({**self.release_local, "notes.txt": "2" * 64}), {}),
            ("draft", self.release({}, draft=True), {}),
            ("digest", {"draft": False, "assets": [{"name": self.wheel, "digest": None}]}, {}),
        )
        for label, release, remote in cases:
            stage = self.dist / f"stage-{label}"
            with self.subTest(label=label), self.assertRaises(self.rc.ReleaseError):
                self.rc.plan_pypi(self.dist, self.version, stage, release, get=lambda v, r=remote: self.pypi(r))
            self.assertEqual(self.staged(stage), {})

    def test_github_plan_creates_resumes_or_skips_without_replacing(self):
        stage = self.dist / "create"
        self.assertEqual(self.rc.plan_github(self.dist, self.version, stage, None),
                         (sorted(self.release_local), True))
        self.assertEqual(sorted(self.staged(stage)), sorted(self.release_local))
        resume = self.dist / "resume"
        existing = {self.wheel: self.local[self.wheel]}
        needed, create = self.rc.plan_github(self.dist, self.version, resume, self.release(existing))
        self.assertEqual((sorted(needed), create), (sorted(set(self.release_local) - {self.wheel}), False))
        self.assertNotIn(self.wheel, self.staged(resume))
        self.assertEqual(self.rc.plan_github(self.dist, self.version, self.dist / "same",
                                             self.release(self.release_local)), ([], False))

    def test_stage_refuses_leftover_files(self):
        stage = self.dist / "dirty"
        stage.mkdir()
        (stage / "old.whl").write_bytes(b"old")
        with self.assertRaisesRegex(self.rc.ReleaseError, "not empty"):
            self.rc.plan_pypi(self.dist, self.version, stage, None, get=lambda v: None)

    def test_checksum_mismatch_stops_before_contacting_a_target(self):
        (self.dist / self.wheel).write_bytes(b"tampered")
        calls = []
        with self.assertRaisesRegex(self.rc.ReleaseError, "checksums"):
            self.rc.plan_pypi(self.dist, self.version, self.dist / "stage", None, get=calls.append)
        self.assertEqual(calls, [])

    def test_readback_requires_exact_files_and_digests(self):
        sleeps = []
        responses = iter([{}, {self.wheel: self.local[self.wheel]}, dict(self.local)])
        self.rc.wait_until_served(self.local, lambda: next(responses), "PyPI", sleep=sleeps.append, delay=7)
        self.assertEqual(sleeps, [7, 7])
        with self.assertRaisesRegex(self.rc.ReleaseError, "does not list"):
            self.rc.wait_until_served(self.local, lambda: {self.wheel: self.local[self.wheel]}, "PyPI",
                                      attempts=2, sleep=sleeps.append)
        for wrong in ({**self.local, self.sdist: "9" * 64}, {**self.local, "extra.whl": "8" * 64}):
            with self.subTest(wrong=wrong), self.assertRaises(self.rc.ReleaseError):
                self.rc.wait_until_served(self.local, lambda w=wrong: w, "PyPI", sleep=sleeps.append)
        with self.assertRaisesRegex(self.rc.ReleaseError, "draft"):
            self.rc.wait_until_served(self.release_local, lambda: self.rc.github_files(self.release({}, True)),
                                      "The GitHub Release", sleep=sleeps.append)

    def test_readback_retries_transient_failures_only(self):
        def flaky(errors):
            items = iter(errors)
            def read():
                item = next(items)
                if isinstance(item, Exception):
                    raise item
                return item
            return read
        server = urllib.error.HTTPError("u", 503, "busy", {}, io.BytesIO())
        self.addCleanup(server.close)
        sleeps = []
        self.rc.wait_until_served(self.local, flaky([server, urllib.error.URLError("down"), dict(self.local)]),
                                  "PyPI", sleep=sleeps.append)
        self.assertEqual(len(sleeps), 2)
        forbidden = urllib.error.HTTPError("u", 403, "no", {}, io.BytesIO())
        self.addCleanup(forbidden.close)
        with self.assertRaises(urllib.error.HTTPError):
            self.rc.wait_until_served(self.local, flaky([forbidden]), "PyPI", sleep=sleeps.append)
        with self.assertRaisesRegex(self.rc.ReleaseError, "last read failed"):
            self.rc.wait_until_served(self.local, flaky([server, server]), "PyPI", attempts=2, sleep=sleeps.append)

    def test_tag_check_uses_the_peeled_commit_of_an_annotated_tag(self):
        sha = "a" * 40
        output = f"{'b' * 40}\trefs/tags/v1.2.3\n{sha}\trefs/tags/v1.2.3^{{}}\n"
        original = self.rc.subprocess.run
        self.rc.subprocess.run = lambda *a, **k: type("R", (), {"stdout": output})()
        try:
            self.rc.check_tag("url", "v1.2.3", sha)
            with self.assertRaises(self.rc.ReleaseError):
                self.rc.check_tag("url", "v1.2.3", "b" * 40)
        finally:
            self.rc.subprocess.run = original


class ReleaseCheckCliTests(Fixture):
    """Run main() with mocked targets, real staging, and a real output file."""

    def run_cli(self, command, *, github, pypi=None):
        calls = []
        def fake_github(repository, tag):
            calls.append("github")
            if isinstance(github, Exception):
                raise github
            return github
        def fake_pypi(version):
            calls.append("pypi")
            return pypi
        self.runs = getattr(self, "runs", 0) + 1
        stage, output = self.dist / f"stage-{self.runs}", self.dist / f"out-{self.runs}"
        output.write_text("", encoding="utf-8")
        originals = self.rc.fetch_github, self.rc.fetch_pypi
        self.rc.fetch_github, self.rc.fetch_pypi = fake_github, fake_pypi
        try:
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                code = self.rc.main([command, "--dist", str(self.dist), "--tag", f"v{self.version}",
                                     "--repository", "o/r", "--stage", str(stage), "--output", str(output)])
        finally:
            self.rc.fetch_github, self.rc.fetch_pypi = originals
        return code, calls, output.read_text(encoding="utf-8"), self.staged(stage)

    def http(self, routes):
        """Serve fake HTTP responses by host so the real fetch functions run."""
        def urlopen(request, timeout=None):
            host = "pypi" if "pypi.org" in request.full_url else "github"
            status, body = routes[host]
            if status != 200:
                error = urllib.error.HTTPError(request.full_url, status, "error", {}, io.BytesIO())
                self.addCleanup(error.close)
                raise error
            return io.BytesIO(json.dumps(body).encode())
        self.enterContext(patch.object(self.rc.urllib.request, "urlopen", urlopen))
        self.enterContext(patch.dict(self.rc.os.environ, GH_TOKEN="t"))

    def run_http(self, *args):
        self.runs = getattr(self, "runs", 0) + 1
        stage, output = self.dist / f"http-stage-{self.runs}", self.dist / f"http-out-{self.runs}"
        output.write_text("", encoding="utf-8")
        extra = ["--stage", str(stage), "--output", str(output)] if args[0].endswith("-plan") else []
        repo = [] if args[0] == "pypi-verify" else ["--repository", "o/r"]
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            code = self.rc.main([*args, "--dist", str(self.dist), "--tag", f"v{self.version}", *repo, *extra])
        return code, output.read_text(encoding="utf-8"), self.staged(stage)

    def test_http_errors_stop_and_only_a_pypi_404_means_absent(self):
        self.http({"github": (404, None), "pypi": (404, None)})
        for command in ("pypi-plan", "github-plan"):
            with self.subTest(command=command):
                self.assertEqual(self.run_http(command), (1, "", {}))
        self.http({"github": (200, []), "pypi": (404, None)})
        self.assertEqual(self.run_http("pypi-plan")[:2], (0, "upload=true\n"))
        for pypi in ((500, None), (200, None)):
            with self.subTest(pypi=pypi):
                self.http({"github": (200, []), "pypi": pypi})
                self.assertEqual(self.run_http("pypi-plan"), (1, "", {}))

    def test_http_readback_rejects_conflicting_targets(self):
        release = {"tag_name": f"v{self.version}", **self.release({**self.release_local, self.wheel: "0" * 64})}
        self.http({"github": (200, [release]), "pypi": (200, self.pypi({self.wheel: "0" * 64}))})
        self.assertEqual(self.run_http("github-verify")[0], 1)
        self.assertEqual(self.run_http("pypi-verify")[0], 1)
        good = {"tag_name": f"v{self.version}", **self.release(self.release_local)}
        self.http({"github": (200, [good]), "pypi": (200, self.pypi(self.local))})
        self.assertEqual((self.run_http("github-verify")[0], self.run_http("pypi-verify")[0]), (0, 0))

    def test_cli_outputs_match_the_staged_files(self):
        full = {self.wheel: b"wheel", self.sdist: b"sdist"}
        self.assertEqual(self.run_cli("pypi-plan", github=None, pypi=None)[1:],
                         (["github", "pypi"], "upload=true\n", full))
        self.assertEqual(self.run_cli("pypi-plan", github=None, pypi=self.pypi(self.local))[2:], ("upload=false\n", {}))
        sums = (self.dist / "SHA256SUMS.txt").read_bytes()
        code, _, output, staged = self.run_cli("github-plan", github=None)
        self.assertEqual((code, output, staged), (0, "create=true\nupload=false\n", {**full, "SHA256SUMS.txt": sums}))
        resume = self.release({self.wheel: self.local[self.wheel]})
        code, _, output, staged = self.run_cli("github-plan", github=resume)
        self.assertEqual((code, output, staged), (0, "create=false\nupload=true\n",
                                                  {self.sdist: b"sdist", "SHA256SUMS.txt": sums}))
        code, _, output, staged = self.run_cli("github-plan", github=self.release(self.release_local))
        self.assertEqual((code, output, staged), (0, "create=false\nupload=false\n", {}))
        code, _, output, staged = self.run_cli("github-plan", github=self.release({self.wheel: "0" * 64}))
        self.assertEqual((code, output, staged), (1, "", {}))

    def test_github_list_must_be_a_successful_list(self):
        original = self.rc.get_json
        self.enterContext(patch.dict(self.rc.os.environ, GH_TOKEN="t"))
        try:
            self.rc.get_json = lambda url, headers=None: None
            with self.assertRaisesRegex(self.rc.ReleaseError, "release list"):
                self.rc.fetch_github("o/r", "v1.2.3")
            self.rc.get_json = lambda url, headers=None: []
            self.assertIsNone(self.rc.fetch_github("o/r", "v1.2.3"))
        finally:
            self.rc.get_json = original


class ReleaseWorkflowTests(unittest.TestCase):
    def setUp(self):
        if not WORKFLOW.is_file():
            self.skipTest("Source distributions do not include the release workflow.")
        self.text = WORKFLOW.read_text(encoding="utf-8")

    def test_every_consumer_uses_the_one_smoke_tested_artifact(self):
        artifact = "artifact-ids: ${{ needs.build.outputs.artifact-id || '0' }}"
        self.assertEqual(self.text.count("actions/download-artifact@"), 3)
        self.assertEqual(self.text.count(artifact), 3)
        for name in ("smoke", "pypi", "publish"):
            self.assertIn(artifact, job(name))
        self.assertIn("SOURCE_DATE_EPOCH", job("build"))

    def test_pypi_runs_after_smoke_and_before_github_with_per_tag_locks(self):
        pypi, publish = job("pypi"), job("publish")
        self.assertRegex(pypi, r"needs: \[prepare, build, smoke\]")
        self.assertRegex(publish, r"needs: \[prepare, build, smoke, pypi\]")
        self.assertIn("group: release-pypi-${{ needs.prepare.outputs.tag }}", pypi)
        self.assertIn("group: release-publish-${{ needs.prepare.outputs.tag }}", publish)
        for body in (pypi, publish):
            self.assertIn("cancel-in-progress: false", body)

    def test_upload_steps_send_only_what_the_plan_staged(self):
        pypi = job("pypi")
        plan = step(pypi, "Verify tag and stage files PyPI still needs")
        self.assertIn("release_check.py tag", plan)
        self.assertIn('pypi-plan --dist "$RUNNER_TEMP/release-dist"', plan)
        self.assertIn('--stage "$GITHUB_WORKSPACE/pypi-dist" --output "$GITHUB_OUTPUT"', plan)
        self.assertIn("id: plan", plan)
        upload = step(pypi, "Publish to PyPI")
        self.assertIn("if: steps.plan.outputs.upload == 'true'", upload)
        self.assertIn("packages-dir: pypi-dist/", upload)
        self.assertIn("pypi-verify", step(pypi, "Read back PyPI file digests"))

        publish = job("publish")
        plan = step(publish, "Verify tag and stage files the GitHub Release still needs")
        self.assertIn("release_check.py tag", plan)
        self.assertIn('--stage "$RUNNER_TEMP/github-dist" --output "$GITHUB_OUTPUT"', plan)
        create = step(publish, "Create GitHub Release")
        self.assertIn("if: steps.plan.outputs.create == 'true'", create)
        self.assertIn('"$RUNNER_TEMP"/github-dist/* --verify-tag', create)
        upload = step(publish, "Upload missing GitHub Release files")
        self.assertIn("if: steps.plan.outputs.upload == 'true'", upload)
        self.assertIn('gh release upload "$TAG" "$RUNNER_TEMP"/github-dist/*', upload)
        self.assertIn("github-verify", step(publish, "Read back GitHub Release file digests"))
        self.assertNotIn("--clobber", self.text)

    def test_publish_jobs_run_the_helper_from_the_workflow_commit(self):
        for name in ("pypi", "publish"):
            self.assertIn("ref: ${{ github.workflow_sha }}", job(name))
        self.assertIn("ref: ${{ needs.prepare.outputs.sha }}", job("build"))

    def test_only_the_pypi_job_can_mint_an_upload_token(self):
        self.assertEqual(len(re.findall(r"id-token\s*:\s*write", self.text)), 1)
        self.assertRegex(job("pypi"), r"id-token: write")
        uses = re.findall(r"uses:\s*(pypa/gh-action-pypi-publish@\S+)", self.text)
        self.assertEqual(len(uses), 1)
        self.assertRegex(uses[0], r"@[0-9a-f]{40}$")


if __name__ == "__main__":
    unittest.main()
