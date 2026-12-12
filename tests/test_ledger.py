import io
import os
import sqlite3
import stat
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from tests import HostCase
from gongyu import ledger
from gongyu.cli import main, make_parser, run


class LedgerTests(HostCase):
    def setUp(self):
        super().setUp()
        self.key = ("--harness", "codex", "--model", "example", "--role", "review")
        self.local = self.home / ".agents/local"
        self.path = self.local / "ledger.db"
        self.matrix = self.local / "matrix.md"
        self.clock = self.enterContext(patch.object(ledger, "now"))
        self.clock.return_value = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def assign(self, task, *args):
        return self.call("ledger", "assign", *self.key, "--task-id", task, *args)["assignment"]

    def assess(self, attempt, outcome, *args, code=0):
        return self.call("ledger", "assess", "--attempt-id", attempt, "--outcome", outcome, *args, code=code)

    def score(self, task, outcome="pass", version="v1"):
        attempt = self.assign(task, "--harness-version", version)
        return self.assess(attempt["attempt_id"], outcome)["state"]

    def decide(self, action, *args, code=0):
        return self.call("ledger", "decide", *self.key, "--action", action, "--reason", "local review", *args, code=code)

    def rows(self):
        return self.call("ledger", "matrix")["rows"]

    def test_assignment_idempotency_metadata_open_and_wal(self):
        first = self.assign("work", "--route", "batch", "--effort", "high", "--harness-version", "v1",
                            "--complexity", "high", "--mode", "shadow-trial", "--trust-level", "untrusted-external",
                            "--terminal-id", "t1", "--worktree", "work", "--capabilities", "read,test", "--brief", "brief.md")
        self.assertEqual(uuid.UUID(hex=first["attempt_id"]).version, 4)
        self.assertEqual(self.assign("work", "--attempt-id", first["attempt_id"]), first)
        opened = self.call("ledger", "open")["assignments"]
        self.assertEqual(len(opened), 1)
        self.assertEqual(opened[0], dict(attempt_id=first["attempt_id"], task_id="work", role="review",
            agent=dict(harness="codex", route="batch", effort="high", model="example"), mode="shadow-trial",
            trust_level="untrusted-external", terminal_id="t1", worktree="work", created_at=first["created_at"]))
        self.assertEqual(self.call("doctor")["ledger"]["open_attempts"], 1)
        self.assess(first["attempt_id"], "inconclusive")
        self.assertEqual(self.call("ledger", "open")["assignments"], [])
        self.assertEqual(self.rows()[0]["state"], "untested")
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "wal")

    def test_assignment_replay_reports_every_explicit_identity_conflict(self):
        first = self.assign("work", "--attempt-id", "stable", "--route", "batch", "--effort", "high",
                            "--mode", "co-review", "--trust-level", "untrusted-external")
        same = self.assign("work", "--attempt-id=stable", "--route=batch", "--effort", "high",
                           "--mode", "co-review", "--trust-level", "untrusted-external", "--brief", "new.md")
        self.assertEqual(same, first)
        changed = self.call("ledger", "assign", "--attempt-id", "stable", "--task-id", "other", "--role", "lead",
                            "--harness", "claude", "--model", "other", "--route", "default", "--effort", "",
                            "--mode", "primary", "--trust-level", "trusted", code=1)
        self.assertIn("identity conflicts", changed["error"])
        for flag in ("--task-id", "--role", "--harness", "--model", "--route", "--effort", "--mode", "--trust-level"):
            self.assertIn(flag, changed["error"])
        self.assertEqual(self.assign("work", "--attempt-id", "stable"), first)

    def test_assessment_replay_uses_latest_effective_receipt(self):
        attempt = self.assign("work")["attempt_id"]
        flags = ("--true-catches", "2", "--scope-clean", "true", "--elapsed-s", "3.5")
        first = self.assess(attempt, "pass", *flags)
        self.assertEqual(self.assess(attempt, "pass", *flags), first)
        changed = self.assess(attempt, "pass", *flags, "--rework", "1")
        self.assertNotEqual(changed["assessment_id"], first["assessment_id"])
        replacement = self.assess(attempt, "pass", *flags, "--rework", "1", "--supersedes", changed["assessment_id"])
        self.assertNotEqual(replacement["assessment_id"], changed["assessment_id"])
        self.decide("retire", "--attempt-id", attempt)
        self.assertEqual(self.assess(attempt, "pass", *flags, "--rework", "1"), replacement)
        self.assertEqual(self.rows()[0]["state"], "retired")
        other_attempt = self.assign("work")["attempt_id"]
        self.assess(other_attempt, "inconclusive", "--supersedes", replacement["assessment_id"])
        self.assertEqual(self.assess(attempt, "pass", *flags), first)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM assessments").fetchone()[0], 4)

    def test_assessment_replay_respects_persistent_guardrail_evidence(self):
        first = self.assign("work")["attempt_id"]
        breach = self.assess(first, "pass", "--guardrail-breach")
        retry = self.assign("work")["attempt_id"]
        self.assess(retry, "pass", "--supersedes", breach["assessment_id"])
        self.assertEqual(self.assess(first, "pass", "--guardrail-breach"), breach)
        self.assertEqual(self.rows()[0]["state"], "retired")

    def test_unknown_attempt_errors_include_id_and_recovery_sources(self):
        for report in (self.assess("missing-attempt", "pass", code=1),
                       self.decide("retire", "--attempt-id", "missing-attempt", code=1)):
            self.assertIn("missing-attempt", report["error"])
            self.assertIn("gongyu ledger open", report["error"])
            self.assertIn("--home", report["error"])
            self.assertIn("original assign receipt", report["error"])

    def test_matrix_history_blocks_database_creation_in_every_command(self):
        pending = self.assign("work")["attempt_id"]
        self.assess(pending, "pass")
        original = self.matrix.read_bytes()
        self.path.unlink()
        commands = (
            ("apply",), ("apply", "--dry-run"), ("apply", "--check"),
            ("ledger", "assign", *self.key, "--task-id", "another"),
            ("ledger", "assess", "--attempt-id", pending, "--outcome", "pass"),
            ("ledger", "decide", "--attempt-id", pending, "--action", "retire", "--reason", "Example"),
            ("ledger", "matrix"), ("ledger", "open"),
        )
        for command in commands:
            with self.subTest(command=command):
                report = self.call(*command, code=1)
                reason = report["error"] if command[0] == "ledger" else " ".join(report["issues"])
                self.assertIn("routing history may be lost", reason)
                self.assertIn("Restore", reason)
                self.assertIn("back up", reason)
                self.assertFalse(self.path.exists())
                self.assertEqual(self.matrix.read_bytes(), original)
        self.matrix.write_bytes(ledger.HEADER.encode())
        self.call("ledger", "open")
        self.assertTrue(self.path.exists())

    def test_header_only_matrix_with_alignment_allows_ledger_creation(self):
        heading = "".join(ledger.HEADER.splitlines(keepends=True)[:-1])
        snapshot = heading + "| :--- | :---: | ---: | --- | --- | --- | --- |\n"
        self.put(".agents/local/matrix.md", snapshot)
        self.assertEqual(self.call("ledger", "open")["assignments"], [])
        self.assertTrue(self.path.is_file())
        self.assertEqual(self.matrix.read_bytes(), snapshot.encode())

    def test_apply_rebuilds_missing_and_empty_matrix_from_ledger(self):
        self.assess(self.assign("work")["attempt_id"], "pass")
        original = self.matrix.read_bytes()
        for exists in (False, True):
            with self.subTest(exists=exists):
                if exists:
                    self.matrix.write_bytes(b"")
                else:
                    self.matrix.unlink()
                preview = self.call("apply", "--dry-run")
                self.assertEqual([a["status"] for a in preview["actions"] if a["group"] == "matrix"],
                                 ["update" if exists else "create"])
                self.call("apply")
                self.assertEqual(self.matrix.read_bytes(), original)

    def test_concurrent_first_assignments_replay_once_per_attempt(self):
        def replay(attempt):
            args = make_parser().parse_args(["ledger", "assign", *self.key, "--home", str(self.home),
                                             "--task-id", "task", "--attempt-id", attempt])
            return run(args)[1]["assignment"]["attempt_id"]

        attempts = ["one", "two"] * 3
        with ThreadPoolExecutor(max_workers=4) as workers:
            self.assertEqual(list(workers.map(replay, attempts)), attempts)
        self.assertEqual(len(self.call("ledger", "open")["assignments"]), 2)

    def test_three_distinct_passes_and_two_distinct_failures_in_each_epoch(self):
        self.assertEqual(self.score("a"), "trial")
        self.score("b")
        self.score("c", "inconclusive")
        self.assertEqual(self.score("a"), "trial")
        self.assertEqual(self.score("c"), "qualified")
        self.decide("promote-primary", "--actor", "tech-lead")
        self.score("d", "material_failure")
        self.assertEqual(self.score("d", "material_failure"), "qualified")
        self.score("e")
        self.assertEqual(self.score("f", "material_failure"), "trial")
        self.assertFalse(self.rows()[0]["is_primary"])
        self.score("g", "material_failure")
        self.score("h")
        self.assertEqual(self.score("i", "material_failure"), "retired")
        self.assertEqual(self.score("j"), "retired")
        with closing(sqlite3.connect(self.path)) as db:
            transitions = db.execute("SELECT reason FROM decisions WHERE actor='automatic' ORDER BY id").fetchall()
        self.assertEqual(transitions, [("untested -> trial",), ("trial -> qualified",),
                                       ("qualified -> trial",), ("trial -> retired",)])

    def test_supersession_recomputes_state_and_preserves_audit(self):
        self.score("a")
        self.score("b")
        attempt = self.assign("c")["attempt_id"]
        passing = self.assess(attempt, "pass")
        self.assertEqual(passing["state"], "qualified")
        self.decide("promote-primary", "--actor", "tech-lead")
        corrected = self.assess(attempt, "material_failure", "--supersedes", passing["assessment_id"])
        self.assertEqual(corrected["state"], "trial")
        self.assertFalse(self.rows()[0]["is_primary"])
        self.assess(attempt, "inconclusive", "--supersedes", passing["assessment_id"], code=1)
        self.assess(self.assign("another")["attempt_id"], "pass", "--supersedes", corrected["assessment_id"], code=1)
        self.assertEqual(self.rows()[0]["state"], "trial")

    def test_inconclusive_retry_preserves_prior_pass(self):
        self.score("a")
        self.score("b")
        self.assertEqual(self.score("a", "inconclusive"), "trial")
        self.assertEqual(self.score("c"), "qualified")

    def test_inconclusive_retry_preserves_prior_material_failure(self):
        self.score("a", "material_failure")
        self.assertEqual(self.score("a", "inconclusive"), "trial")
        self.assertEqual(self.score("b", "material_failure"), "retired")

    def test_retry_can_replace_earlier_evidence_and_guardrail_requires_retest(self):
        first = self.assign("work")["attempt_id"]
        prior = self.assess(first, "pass")
        retry = self.assign("work")["attempt_id"]
        corrected = self.assess(retry, "inconclusive", "--supersedes", prior["assessment_id"])
        self.assertEqual(corrected["state"], "untested")
        breach = self.assess(retry, "material_failure", "--guardrail-breach")
        self.assertEqual(self.assess(retry, "pass", "--supersedes", breach["assessment_id"])["state"], "retired")

    def test_reverify_ttl_and_version_change_clear_or_demote(self):
        for task in ("a", "b", "c"):
            self.score(task)
        self.clock.return_value += timedelta(days=21)
        self.decide("promote-primary")
        self.assertFalse(self.rows()[0]["reverify"])
        self.clock.return_value += timedelta(microseconds=1)
        self.assertTrue(self.rows()[0]["reverify"])
        self.assertEqual(self.score("d"), "qualified")
        self.assertFalse(self.rows()[0]["reverify"])
        attempt = self.assign("e", "--harness-version", "v2")["attempt_id"]
        self.assertTrue(self.rows()[0]["reverify"])
        self.assess(attempt, "pass", "--scope-clean", "false")
        self.assertTrue(self.rows()[0]["reverify"])
        self.assertEqual(self.assess(attempt, "pass")["state"], "qualified")
        self.assertFalse(self.rows()[0]["reverify"])
        self.decide("promote-primary")
        self.assertEqual(self.score("f", "material_failure", "v3"), "trial")
        self.assertFalse(self.rows()[0]["is_primary"])
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT version_changed FROM role_states").fetchone(), (0,))

    def test_first_observed_version_does_not_invalidate_unversioned_verification(self):
        for task in ("a", "b", "c"):
            self.assess(self.assign(task)["attempt_id"], "pass")
        attempt = self.assign("d", "--harness-version", "v1")["attempt_id"]
        self.assertFalse(self.rows()[0]["reverify"])
        self.assertEqual(self.assess(attempt, "material_failure")["state"], "qualified")

    def test_clean_pass_without_version_keeps_last_verified_version(self):
        for task in ("a", "b", "c"):
            self.score(task)
        self.assess(self.assign("d")["attempt_id"], "pass")
        self.assign("same-version", "--harness-version", "v1")
        self.assertFalse(self.rows()[0]["reverify"])
        attempt = self.assign("e", "--harness-version", "v2")["attempt_id"]
        self.assertTrue(self.rows()[0]["reverify"])
        self.assertEqual(self.assess(attempt, "material_failure")["state"], "trial")

    def test_owner_promotion_of_retired_row_starts_a_fresh_verification_period(self):
        for task in ("a", "b", "c"):
            self.score(task)
        self.assign("d", "--harness-version", "v2")
        self.assertTrue(self.rows()[0]["reverify"])
        self.decide("retire")
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT version_changed FROM role_states").fetchone(), (0,))
        self.clock.return_value += timedelta(days=30)
        self.decide("promote-primary", "--actor", "owner")
        row = self.rows()[0]
        self.assertEqual(row["last_verified_at"], ledger.timestamp(self.clock.return_value))
        self.assertFalse(row["reverify"])
        self.assign("e", "--harness-version", "v3")
        self.clock.return_value += timedelta(days=21)
        self.assertFalse(self.rows()[0]["reverify"])
        self.clock.return_value += timedelta(seconds=1)
        self.assertTrue(self.rows()[0]["reverify"])

    def test_retirement_retest_and_primary_exclusivity(self):
        self.decide("retest")
        self.assertIn("owner", self.decide("promote-primary", code=1)["error"])
        self.decide("promote-primary", "--actor", "owner")
        self.assertEqual(self.rows()[0]["last_verified_at"], ledger.timestamp(self.clock.return_value))
        self.decide("clear-primary")
        self.assertFalse(self.rows()[0]["is_primary"])
        self.decide("promote-primary")
        self.decide("promote-primary", "--actor", "owner", "--model", "other")
        self.decide("promote-primary", "--actor", "owner", "--role", "implement")
        primaries = {(r["model"], r["role"]) for r in self.rows() if r["is_primary"]}
        self.assertEqual(primaries, {("other", "review"), ("example", "implement")})
        self.assertEqual(self.score("clean"), "qualified")
        self.decide("retire", "--actor", "owner")
        self.assertIn("owner-excluded", self.decide("retest", code=1)["error"])
        self.assertTrue(next(r for r in self.rows() if r["owner_excluded"])["state"] == "retired")
        self.decide("retest", "--actor", "owner")
        attempt = self.assign("scope")["attempt_id"]
        self.assertEqual(self.assess(attempt, "pass", "--guardrail-breach")["state"], "retired")
        self.decide("retest", "--actor", "tech-lead")

    def test_active_decisions_resolve_attempt_and_expiry_without_demotion(self):
        attempt = self.assign("a", "--route", "secondary")["attempt_id"]
        assessment = self.assess(attempt, "pass")["assessment_id"]
        flags = ("--attempt-id", attempt, "--reason", "reviewed scope")
        self.call("ledger", "decide", "--action", "promote-primary", "--actor", "owner", *flags)
        expiry = "2026-01-02T03:00:00+03:00"
        self.assertIn("--expires-at", self.call("ledger", "decide", "--action", "cooldown", *flags, code=1)["error"])
        self.call("ledger", "decide", "--action", "cooldown", "--expires-at", expiry, *flags)
        grant = ("ledger", "decide", "--action", "approve-grant", "--reason", "approved")
        for actor in ((), ("--actor", "tech-lead")):
            with self.subTest(actor=actor):
                result = self.call(*grant, "--target", "read:fixture", "--expires-at", expiry, *actor, code=1)
                self.assertIn("owner", result["error"])
        self.assertIn("--expires-at", self.call(*grant, "--actor", "owner", "--target", "read:fixture", code=1)["error"])
        self.assertIn("--target", self.call(*grant, "--actor", "owner", "--expires-at", expiry, code=1)["error"])
        self.call(*grant, "--actor", "owner", "--target", "read:fixture", "--expires-at", expiry, "--evidence-ids", assessment)
        self.assertEqual([(d["action"], d["actor"]) for d in self.call("ledger", "open")["decisions"]],
                         [("cooldown", "tech-lead"), ("approve-grant", "owner")])
        row = self.rows()[0]
        self.assertTrue(row["is_primary"] and row["cooldown"])
        self.clock.return_value += timedelta(days=1)
        self.assertFalse(self.rows()[0]["cooldown"])
        self.assertEqual(self.rows()[0]["state"], "qualified")
        self.assertEqual(self.call("ledger", "open")["decisions"], [])

    def test_redact_before_storage_and_bound_lesson(self):
        secret = "ghp_" + "X" * 32
        attempt = self.assign("token", "--reason", "Bearer " + secret)["attempt_id"]
        self.assess(attempt, "pass", "--reason", "password=fixture-sensitive", "--lesson", secret + " abc" * 100,
                    "--scope-clean", "false", "--true-catches", 3, "--false-positives", 2, "--rework", 1,
                    "--elapsed-s", 0.5, "--target-rev", "r1", "--evidence", "result.md", "--assessor", "owner")
        self.decide("retire", "--reason", "api-key=fixture-sensitive")
        with closing(sqlite3.connect(self.path)) as db:
            lesson, *metrics = db.execute("SELECT lesson,scope_clean,true_catches,false_positives,rework,elapsed_s,"
                                          "target_rev,evidence,assessor FROM assessments").fetchone()
            self.assertEqual(metrics, [0, 3, 2, 1, 0.5, "r1", "result.md", "owner"])
            self.assertEqual(len(lesson), 160)
        data = self.path.read_bytes()
        self.assertNotIn(secret.encode(), data)
        self.assertNotIn(b"fixture-sensitive", data)

    def test_matrix_limits_utf8_prioritizes_active_rows_and_keeps_global_snapshot(self):
        self.call("ledger", "open")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executemany("INSERT INTO role_states(harness,route,model,effort,role) VALUES ('agy','default',?,'','other')",
                           [(f"{n}-" + "\u03a9" * 150,) for n in range(250)])
        self.decide("promote-primary", "--actor", "owner")
        self.score("first")
        self.score("unrelated")
        self.assign("open", "--model", "active")
        self.decide("retest", "--model", "trial")
        all_rows = self.rows()
        full = self.matrix.read_bytes()
        self.assertLessEqual(len(full), 6000)
        self.assertTrue(full.startswith(b"# Routing Matrix"))
        for marker in (b"example", b"active", b"trial", b"Additional rows:"):
            self.assertIn(marker, full)
        self.assertEqual(len(all_rows), 253)
        filtered = self.call("ledger", "matrix", "--role", "review")
        self.assertEqual(len(filtered["rows"]), 3)
        self.assertNotIn("other", filtered["markdown"])
        self.assertEqual(self.matrix.read_bytes(), full)
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(main(["ledger", "matrix", "--home", str(self.home)]), 0)
        self.assertEqual(out.getvalue(), full.decode())

    def test_failed_matrix_replace_rolls_back_assessment_and_decision(self):
        attempt = self.assign("a")["attempt_id"]
        self.rows()
        previous = self.matrix.read_bytes()
        with patch("os.replace", side_effect=PermissionError("busy matrix")):
            self.assess(attempt, "pass", code=1)
            self.assertIn("busy matrix", self.decide("promote-primary", "--actor", "owner", code=1)["error"])
        self.assertEqual(len(self.call("ledger", "open")["assignments"]), 1)
        self.assertEqual(self.matrix.read_bytes(), previous)
        self.assertEqual(self.rows()[0]["state"], "untested")
        self.assertEqual(self.assess(attempt, "pass")["state"], "trial")

    def test_commit_failure_restores_matrix_with_original_permission_bits(self):
        class FailingCommit(sqlite3.Connection):
            def commit(self):
                raise sqlite3.OperationalError("fixture commit failure")

        attempt = self.assign("a")["attempt_id"]
        self.rows()
        previous = self.matrix.read_bytes()
        mode = stat.S_IMODE(self.matrix.stat().st_mode)
        connect = sqlite3.connect
        with patch.object(sqlite3, "connect", side_effect=lambda *a, **kw: connect(*a, factory=FailingCommit, **kw)), \
                patch.object(ledger.paths, "atomic_file", wraps=ledger.paths.atomic_file) as write:
            self.assertIn("fixture commit failure", self.assess(attempt, "pass", code=1)["error"])
        self.assertEqual(write.call_args.args[:3], (self.matrix, previous, mode))
        self.assertEqual(self.matrix.read_bytes(), previous)
        self.assertEqual(stat.S_IMODE(self.matrix.stat().st_mode), mode)
        self.assertEqual(self.call("ledger", "open")["assignments"][0]["attempt_id"], attempt)

    def test_usage_error_ignores_json_in_ledger_value_position(self):
        for command, option in (("assign", "--task-id"), ("assess", "--outcome"), ("decide", "--reason"), ("matrix", "--role")):
            with self.subTest(option=option), redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
                self.assertEqual(main(["ledger", command, option, "--json"]), 2)
                self.assertEqual(out.getvalue(), "")
                self.assertIn(option, err.getvalue())

    def test_reject_aliased_sidecars_and_preserve_unrecognized_database(self):
        self.call("ledger", "open")
        other = self.put(self.root / "unrelated", b"keep")
        sidecar = self.path.with_suffix(".db-wal")
        os.link(other, sidecar)
        self.call("ledger", "open", code=1)
        self.assertEqual(other.read_bytes(), b"keep")
        sidecar.unlink()
        self.path.write_bytes(b"not a ledger")
        self.call("ledger", "open", code=1)
        self.assertFalse(self.call("doctor")["ledger"]["valid"])
        self.assertEqual(self.path.read_bytes(), b"not a ledger")
