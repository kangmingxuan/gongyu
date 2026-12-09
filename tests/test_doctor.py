import subprocess
from unittest.mock import patch

from tests import HostCase, OVERLAY
from gongyu import assets, doctor, herdr


class DoctorTests(HostCase):
    def test_state_transitions_and_zero_write_inspections(self):
        self.assertEqual(self.call("doctor", "--strict", code=1)["summary"]["state"], "fresh")
        self.assertEqual(list(self.home.iterdir()), [])
        self.call("apply")
        self.assertEqual(self.call("doctor")["summary"]["state"], "needs-onboarding")
        self.put(".agents/local/tech-lead.md", OVERLAY)
        self.assertEqual(self.call("doctor")["summary"]["state"], "needs-apply")
        self.call("apply")
        self.assertEqual(self.call("doctor", "--strict")["summary"]["state"], "converged")
        self.put(".agents/gongyu.json", "[]")
        self.assertEqual(self.call("doctor")["summary"]["state"], "needs-attention")
        self.assertFalse(list(self.home.rglob("__pycache__")))

    def test_visible_unique_assigned_row_in_selected_harness(self):
        self.call("apply")
        for invalid in (OVERLAY.replace("assigned", "trial"), OVERLAY.replace("codex", "agy"),
                        OVERLAY.replace("## Active Matrix", "## Active Matrix notes"),
                        f"<!--\n{OVERLAY}\n-->", f"```md\n{OVERLAY}\n```", OVERLAY + OVERLAY.splitlines()[-1],
                        OVERLAY + "\nMachine: <primary-model>"):
            self.put(".agents/local/tech-lead.md", invalid)
            report = self.call("doctor", "--strict", code=1)
            self.assertNotEqual(report["overlay"]["status"], "ok")
        self.put(".agents/local/tech-lead.md", "`wrapped\n<!--`\n\n" + OVERLAY)
        self.assertEqual(self.call("doctor")["overlay"]["status"], "ok")

    def test_versions_only_on_explicit_request(self):
        with patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0, stdout=b" \r\n", stderr=b"v1\n")) as run:
            self.call("doctor")
            run.assert_not_called()
            self.assertEqual(self.call("doctor", "--probe-versions")["clis"]["codex"]["version"], "v1")
            run.assert_called_once_with(["codex", "--version"], capture_output=True, stdin=subprocess.DEVNULL, timeout=5)
        self.assertEqual(list(self.home.iterdir()), [])

    def test_placeholder_check_uses_visible_markdown(self):
        notes = "<!-- <primary-model> -->\n```sh\n<effort>\n```\n<https://example.com> <mailto:user> <br> <br /> n < 3 -> trial\n"
        self.put(".agents/local/tech-lead.md", OVERLAY + notes)
        self.call("apply")
        self.call("doctor", "--strict")
        template = assets.read("roles/local-tech-lead.md.template").decode()
        for token in set(herdr.PLACEHOLDER.findall(doctor.strip_markdown_comments_and_fences(template))):
            with self.subTest(token=token):
                self.put(".agents/local/tech-lead.md", OVERLAY + notes + f"Use `{token}` here.\n")
                self.assertEqual(self.call("doctor", "--strict", code=1)["overlay"]["status"], "unresolved-placeholders")

    def test_cli_examples_in_live_overlay_are_converged(self):
        notes = ('Use `--allow-tool="write(<path>)"`, `--add-dir "<run_dir>"`, `"<brief>"`, '
                 '`<parent_id>`, `<abs_result_file>`, `--model <model>` and `hc read <t>`.\n')
        self.put(".agents/local/tech-lead.md", OVERLAY + notes)
        self.call("apply")
        report = self.call("doctor", "--strict")
        self.assertEqual(report["overlay"]["status"], "ok")
        self.assertEqual(report["summary"]["state"], "converged")

    def test_custom_placeholder_in_any_model_or_effort_is_incomplete(self):
        for overlay in (OVERLAY.replace("`example`", "`<custom-model>`", 1),
                        OVERLAY.replace("`example` |", "`<custom-model>` |"),
                        OVERLAY + "| `agy` · `other` (`<custom-effort>`) | Review | untested | 0 | Trial |\n"):
            with self.subTest(overlay=overlay):
                self.put(".agents/local/tech-lead.md", overlay)
                self.assertEqual(self.call("doctor", "--strict", code=1)["overlay"]["status"], "incomplete-bindings")

    def test_custom_status_placeholder_on_worker_row_is_incomplete(self):
        self.put(".agents/local/tech-lead.md", OVERLAY + "| `agy` · `other` | Review | `<todo>` | 0 | Trial |\n")
        self.call("apply")
        result = self.call("doctor", "--strict", code=1)
        self.assertEqual(result["overlay"]["status"], "incomplete-bindings")
