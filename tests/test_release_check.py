import hashlib
import importlib.util
import re
import tempfile
import unittest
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


class ReleaseCheckTests(unittest.TestCase):
    def setUp(self):
        self.rc = load()
        self.dist = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.version = "1.2.3"
        self.local = {}
        for name, data in ((f"gongyu-{self.version}-py3-none-any.whl", b"wheel"),
                           (f"gongyu-{self.version}.tar.gz", b"sdist")):
            (self.dist / name).write_bytes(data)
            self.local[name] = hashlib.sha256(data).hexdigest()
        (self.dist / "SHA256SUMS.txt").write_text("".join(f"{d}  {n}\n" for n, d in self.local.items()),
                                                 encoding="ascii")

    def payload(self, files):
        return {"urls": [{"filename": n, "digests": {"sha256": d}} for n, d in files.items()]}

    def test_absent_version_uploads_both_files(self):
        stage = self.dist / "stage"
        self.assertEqual(self.rc.plan(self.dist, self.version, stage, get=lambda v: None), sorted(self.local))
        self.assertEqual(sorted(p.name for p in stage.iterdir()), sorted(self.local))

    def test_identical_files_skip_and_partial_upload_resumes(self):
        stage = self.dist / "stage"
        self.assertEqual(self.rc.plan(self.dist, self.version, stage, get=lambda v: self.payload(self.local)), [])
        self.assertEqual(list(stage.iterdir()), [])
        wheel, sdist = sorted(self.local, key=lambda n: not n.endswith(".whl"))
        resumed = self.rc.plan(self.dist, self.version, self.dist / "resume",
                               get=lambda v: self.payload({wheel: self.local[wheel]}))
        self.assertEqual(resumed, [sdist])

    def test_different_or_unexpected_remote_files_stop(self):
        name = next(iter(self.local))
        for remote in ({name: "0" * 64}, {**self.local, "gongyu-1.2.3-cp312-none-any.whl": "1" * 64}):
            with self.subTest(remote=remote), self.assertRaises(self.rc.ReleaseError):
                self.rc.plan(self.dist, self.version, self.dist / "stage", get=lambda v, r=remote: self.payload(r))

    def test_checksum_mismatch_stops_before_contacting_pypi(self):
        (self.dist / next(iter(self.local))).write_bytes(b"tampered")
        calls = []
        with self.assertRaisesRegex(self.rc.ReleaseError, "checksums"):
            self.rc.plan(self.dist, self.version, self.dist / "stage", get=calls.append)
        self.assertEqual(calls, [])

    def test_verify_waits_for_readback_and_then_fails(self):
        responses = iter([None, self.payload(self.local)])
        sleeps = []
        self.rc.verify(self.dist, self.version, get=lambda v: next(responses), sleep=sleeps.append, delay=7)
        self.assertEqual(sleeps, [7])
        with self.assertRaisesRegex(self.rc.ReleaseError, "does not serve"):
            self.rc.verify(self.dist, self.version, get=lambda v: None, attempts=3, sleep=sleeps.append)

    def test_tag_check_accepts_peeled_annotated_tags_only_at_the_release_commit(self):
        sha = "a" * 40
        lines = {"refs/tags/v1.2.3": "b" * 40, "refs/tags/v1.2.3^{}": sha}
        output = "".join(f"{s}\t{r}\n" for r, s in lines.items())
        original = self.rc.subprocess.run
        self.rc.subprocess.run = lambda *a, **k: type("R", (), {"stdout": output})()
        try:
            self.rc.check_tag("url", "v1.2.3", sha)
            with self.assertRaises(self.rc.ReleaseError):
                self.rc.check_tag("url", "v1.2.3", "c" * 40)
        finally:
            self.rc.subprocess.run = original


class ReleaseWorkflowTests(unittest.TestCase):
    def setUp(self):
        if not WORKFLOW.is_file():
            self.skipTest("Source distributions do not include the release workflow.")

    def test_pypi_publishes_the_smoke_tested_build_before_github(self):
        pypi, publish = job("pypi"), job("publish")
        self.assertRegex(pypi, r"needs: \[prepare, build, smoke\]")
        self.assertRegex(publish, r"needs: \[prepare, build, smoke, pypi\]")
        for body in (pypi, publish):
            self.assertIn("artifact-ids: ${{ needs.build.outputs.artifact-id || '0' }}", body)
            self.assertIn("release_check.py\" tag" if body is publish else "release_check.py tag", body)
        self.assertIn("pypi-plan", pypi)
        self.assertIn("pypi-verify", pypi)
        self.assertIn("SOURCE_DATE_EPOCH", job("build"))

    def test_only_the_pypi_job_can_mint_an_upload_token(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        self.assertEqual(text.count("id-token: write"), 1)
        self.assertIn("id-token: write", job("pypi"))
        uses = re.findall(r"uses: (pypa/gh-action-pypi-publish@\S+)", text)
        self.assertEqual(len(uses), 1)
        self.assertRegex(uses[0], r"@[0-9a-f]{40}$")


if __name__ == "__main__":
    unittest.main()
