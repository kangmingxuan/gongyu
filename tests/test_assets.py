import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout

from tests import ROOT
from gongyu import assets
from gongyu.cli import main


class AssetTests(unittest.TestCase):
    def test_json_is_an_option_only_in_option_position(self):
        for args in (["show", "--", "--json"], ["apply", "--codex-home", "--json"],
                     ["apply", "--codex-home=--json"], ["show", "bad", "--", "--json"]):
            with self.subTest(args=args):
                stdout, stderr = io.StringIO(), io.StringIO()
                with redirect_stdout(stdout), redirect_stderr(stderr):
                    self.assertEqual(main(args), 2)
                self.assertEqual(stdout.getvalue(), "")
                self.assertTrue(stderr.getvalue())
        for args, command in ((["--json", "doctor"], None), (["unknown", "--json"], None),
                              (["apply", "--json", "--unknown"], "apply"), (["show", "--json", "--", "--json"], "show")):
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                self.assertEqual(main(args), 2)
            self.assertEqual(json.loads(stdout.getvalue())["command"], command)

    def test_human_error_stream_uses_utf8(self):
        sink = io.BytesIO()
        with io.TextIOWrapper(sink, encoding="ascii", errors="strict") as stderr:
            with redirect_stdout(io.StringIO()), redirect_stderr(stderr):
                self.assertEqual(main(["show", "example-\u03a9"]), 2)
            stderr.flush()
            self.assertIn("example-\u03a9", sink.getvalue().decode("utf-8"))

    def test_catalog_matches_source_bytes(self):
        self.assertEqual(len(assets.CATALOG), 15)
        for key in assets.CATALOG:
            self.assertEqual(assets.read(key), (ROOT / key).read_bytes())

    def test_usage_guide_links_to_the_removal_guide_and_step2_trigger(self):
        guide = assets.read("docs/usage.md").decode("utf-8")
        self.assertTrue(any("removal" in line and "(advanced.md)" in line for line in guide.splitlines()))
        self.assertIn("Run Step 2 of the smoke test in gongyu show docs/usage.md.", guide)

    def test_ledger_guidance_matches_cli(self):
        reference = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("--raw", reference)
        self.assertIn("`log`", reference)
        self.assertIn("gongyu ledger log", assets.read("docs/usage.md").decode())
        for key in ("docs/usage.md", "docs/overlays.md", "docs/methodology.md", "docs/advanced.md", "roles/tech-lead.md"):
            with self.subTest(asset=key):
                self.assertIn("matrix --refresh", assets.read(key).decode())
        methodology = assets.read("docs/methodology.md").decode()
        self.assertIn("--action revoke --decision-id", methodology)
        for line in methodology.splitlines():
            if "gongyu ledger decide" in line and "--harness " in line:
                self.assertIn("--effort ", line)
        for key in ("skills/dispatch-brief/SKILL.md", "docs/permissions-and-safety.md"):
            self.assertNotIn("defaults to `trusted`", assets.read(key).decode())

    def test_asset_ids_are_exact(self):
        for key in ("", "../README.md", "/docs/setup.md", "./docs/setup.md", "roles\\tech-lead.md", "README.md"):
            with self.subTest(key=key), self.assertRaises(assets.UnknownAsset):
                assets.read(key)
