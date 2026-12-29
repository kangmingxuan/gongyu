"""Exercise acceptance history and advisory version checks through the CLI."""

import sqlite3
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from tests import HostCase, OVERLAY
from gongyu import harnesses


class AcceptanceTests(HostCase):
    def record(self, *args, code=0):
        return self.call("ledger", "acceptance", "record", "--harness", "codex", "--launch-mode", "worker",
                         "--result", "pass", "--report", "drill.md", *args, code=code)

    def listing(self, *args):
        return self.call("ledger", "acceptance", "list", *args)["acceptances"]

    def test_acceptance_rejects_other_routes_before_version_probe(self):
        for result in ("pass", "fail"):
            error = self.record("--route", "other", "--result", result, code=2)["error"]
            self.assertIn("default", error["message"])
            self.assertIn("gongyu config route", error["message"])
        self.version_probe.assert_not_called()
        self.assertEqual(list(self.home.iterdir()), [])

    def test_route_change_invalidates_lead_and_only_advises_on_acceptance(self):
        self.seed_permission_baseline("codex")
        self.put(".agents/local/tech-lead.md", OVERLAY)
        self.call("apply", "--harnesses", "codex", "--runtime", "none")
        self.set_lead()
        self.call("config", "capabilities", "--harness", "codex", "--set", "browser")
        old = self.record()["acceptance"]
        change = ("config", "route", "--harness", "codex", "--route", "edge")
        changed = self.call(*change)
        self.assertEqual(changed["settings"]["capabilities"], ["browser"])
        self.assertIn("harness-probe", changed["warnings"][0])
        self.assertNotIn("warnings", self.call(*change))
        problem = self.call("doctor", "--strict", code=1)
        self.assertEqual(problem["summary"]["state"], "needs-onboarding")
        self.assertIn("config lead add", problem["lead_problems"][0]["message"])
        self.assertNotIn("launch_commands", problem)
        self.set_lead(route="edge")
        doctor = ("doctor", "--strict", "--probe-versions")
        report = self.call(*doctor)
        self.assertTrue(report["summary"]["converged"])
        self.assertEqual(report["clis"]["kimi"]["route_verified"], {"worker": False})
        info = report["clis"]["codex"]
        self.assertEqual(info["current_route"], "edge")
        self.assertEqual(info["route_verified"], {"worker": False, "lead": False})
        self.assertIn("harness-probe", info["route_hint"])
        self.assertEqual(self.listing(), [old])
        self.record()
        info = self.call(*doctor)["clis"]["codex"]
        self.assertEqual(info["route_verified"], {"worker": True, "lead": False})
        self.record("--launch-mode", "lead")
        self.assertNotIn("route_hint", self.call(*doctor)["clis"]["codex"])
        self.record("--result", "fail")
        self.assertFalse(self.call(*doctor)["clis"]["codex"]["route_verified"]["worker"])

    def test_record_probes_once_and_only_appends_acceptance(self):
        with patch.object(harnesses, "probe_version", return_value="1.2.3") as probe:
            first = self.record()["acceptance"]
            probe.assert_called_once_with("codex")
        self.assertEqual((first["route"], first["actor"], first["harness_version"]), ("default", "tech-lead", "1.2.3"))
        self.call("config", "route", "--harness", "codex", "--route", "edge")
        with patch.object(harnesses, "probe_version") as probe:
            second = self.record("--harness-version", "historic", "--result", "fail", "--actor", "owner")["acceptance"]
            probe.assert_not_called()
        self.assertEqual((second["route"], second["actor"], second["harness_version"]), ("edge", "owner", "historic"))
        self.assertEqual(self.listing(), [second, first])
        local = self.home / ".agents/local"
        self.assertFalse((local / "matrix.md").exists())
        with closing(sqlite3.connect(local / "ledger.db")) as db:
            for table in ("events", "decisions", "assignments"):
                self.assertEqual(db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0)

    def test_explicit_pass_compares_banner_to_installed_version(self):
        with patch.object(harnesses, "probe_version", return_value="1.2.3") as probe:
            row = self.record("--harness-version", "codex-cli 1.2.3")["acceptance"]
            self.assertEqual(row["harness_version"], "1.2.3")
            probe.assert_called_once_with("codex")
            self.assertEqual(self.record("--harness-version", "1.2.4", code=1)["error"]["code"], "invalid_state")
        self.assertEqual(self.listing(), [row])

    def test_failed_probe_writes_nothing(self):
        for existing in (False, True):
            if existing:
                self.call("config", "route", "--harness", "codex", "--route", "edge")
            with patch.object(harnesses, "probe_version", side_effect=harnesses.VersionProbeError("not found")):
                for flags in ((), ("--result", "fail"), ("--harness-version", "1.2.3")):
                    error = self.record(*flags, code=1)["error"]
                    self.assertEqual(error["code"], "invalid_state")
                    self.assertIn("--harness-version", error["hint"])
            self.assertEqual(self.listing(), [])
            if not existing:
                self.assertEqual(list(self.home.iterdir()), [])

    def test_worker_only_harness_rejects_lead_acceptance_before_probe(self):
        with patch.object(harnesses, "probe_version", return_value="2.10.0") as probe:
            for result in ("pass", "fail"):
                with self.subTest(result=result):
                    error = self.record("--harness", "kimi", "--launch-mode", "lead",
                                        "--result", result, code=1)["error"]
                    self.assertEqual(error["code"], "invalid_state")
                    self.assertEqual(error["message"], "Kimi is worker-only.")
            probe.assert_not_called()
        self.assertEqual(list(self.home.iterdir()), [])

    def test_invalid_fields_fail_before_write(self):
        for flag, value in (("--harness", "other"), ("--launch-mode", "other"), ("--result", "other"),
                            ("--report", " \t"), ("--actor", "other"), ("--harness-version", " ")):
            with self.subTest(flag=flag):
                error = self.record(flag, value, code=2)["error"]
                self.assertEqual(error["code"], "invalid_usage")
                self.assertIn(flag, error["message"])
        secret = "token=fixture-value"
        error = self.record("--report", secret, code=2)["error"]
        self.assertNotIn(secret, str(error))
        self.assertEqual(list(self.home.iterdir()), [])

    def test_list_missing_and_committed_wal_rows(self):
        self.assertEqual(self.listing(), [])
        self.assertEqual(list(self.home.iterdir()), [])
        first = self.record()["acceptance"]
        local = self.home / ".agents/local"
        with closing(sqlite3.connect(local / "ledger.db")) as reader:
            reader.execute("BEGIN")
            reader.execute("SELECT id FROM acceptances").fetchall()
            second = self.record("--harness", "claude")["acceptance"]
            self.assertGreater((local / "ledger.db-wal").stat().st_size, 0)
            self.assertEqual(self.listing(), [second, first])
            self.assertEqual(self.listing("--harness", "codex"), [first])

    def test_doctor_missing_and_invalid_ledger(self):
        self.seed_permission_baseline("codex")
        initial = set(self.home.rglob("*"))
        scope = ("--harnesses", "codex", "--runtime", "none")
        for info in self.call("doctor", *scope)["clis"].values():
            self.assertNotIn("acceptances", info)
        for invalid in (False, True):
            if invalid:
                self.put(".agents/local/ledger.db", b"invalid")
            with patch.object(harnesses, "probe_version", side_effect=harnesses.VersionProbeError("probe failed")):
                report = self.call("doctor", *scope, "--probe-versions")
            self.assertEqual(report["ledger"]["exists"], invalid)
            self.assertEqual("error" in report["ledger"], invalid)
            for name, info in report["clis"].items():
                if name in harnesses.REGISTRY:
                    self.assertEqual(info["acceptances"], [])
                    self.assertEqual(info["current_route"], None if invalid else "default")
                    self.assertFalse(any(info["route_verified"].values()))
                else:
                    self.assertNotIn("acceptances", info)
            if not invalid:
                self.assertEqual(set(self.home.rglob("*")), initial)

    def test_unreadable_acceptances_preserve_converged_lead(self):
        self.seed_permission_baseline("codex")
        self.put(".agents/local/tech-lead.md", OVERLAY)
        self.call("apply", "--harnesses", "codex", "--runtime", "none")
        self.set_lead()
        with closing(sqlite3.connect(self.home / ".agents/local/ledger.db")) as db:
            db.execute("ALTER TABLE acceptances RENAME COLUMN harness_version TO invalid_column")
        baseline = self.call("doctor", "--strict")
        with patch.object(harnesses, "probe_version", side_effect=harnesses.VersionProbeError("probe failed")):
            probed = self.call("doctor", "--strict", "--probe-versions")
        self.assertEqual(probed["summary"], baseline["summary"])
        self.assertEqual(probed["leads"], baseline["leads"])
        self.assertFalse(probed["ledger"]["valid"])
        self.assertEqual(probed["clis"]["codex"]["acceptances"], [])

    def test_doctor_latest_row_per_route_and_mode_is_advisory(self):
        self.record()
        failed = self.record("--result", "fail")["acceptance"]
        lead = self.record("--launch-mode", "lead")["acceptance"]
        self.call("config", "route", "--harness", "codex", "--route", "edge")
        with patch.object(harnesses, "probe_version", return_value="1.2.3"):
            stale = self.record("--route", "edge")["acceptance"]
        scope = ("--harnesses", "codex", "--runtime", "none", "--strict")
        summary = self.call("doctor", *scope, code=1)["summary"]
        for probe_ok in (True, False):
            error = None if probe_ok else harnesses.VersionProbeError("probe failed")
            with patch.object(harnesses, "probe_version", return_value="0.177.4", side_effect=error) as probe:
                report = self.call("doctor", *scope, "--probe-versions", code=1)
                probe.assert_called_once()
                self.assertEqual(probe.call_args.args, ("codex",))
                scratch = Path(probe.call_args.kwargs["env"]["CODEX_HOME"])
                self.assertFalse(scratch.is_relative_to(self.home / ".codex"))
                self.assertFalse(scratch.exists())
            self.assertEqual(report["summary"], summary)
            self.assertEqual(report["clis"]["codex"]["route_verified"], {"worker": False, "lead": False})
            rows = report["clis"]["codex"]["acceptances"]
            self.assertEqual({r["id"]: r["verified"] for r in rows},
                             {failed["id"]: False, lead["id"]: probe_ok, stale["id"]: False})
            self.assertEqual(len(rows), 3)
            self.assertEqual(set(rows[0]), {"id", "route", "launch_mode", "result", "harness_version",
                                           "created_at", "verified"})
