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
from gongyu.guidance import quote


class LedgerTests(HostCase):
    def setUp(self):
        super().setUp()
        self.key = ("--harness", "codex", "--model", "example", "--role", "code-review")
        self.local = self.home / ".agents/local"
        self.path = self.local / "ledger.db"
        self.matrix = self.local / "matrix.md"
        self.clock = self.enterContext(patch.object(ledger, "now"))
        self.clock.return_value = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def assign(self, task, *args):
        effort = () if any(flag == "--effort" or flag.startswith("--effort=") for flag in args) else ("--effort", "default")
        return self.call("ledger", "assign", *self.key, "--task-id", task, "--trust-level", "trusted",
                         *effort, *args)["assignment"]

    def assess(self, attempt, outcome, *args, code=0):
        scope = () if "--scope-clean" in args else ("--scope-clean", "true")
        return self.call("ledger", "assess", "--attempt-id", attempt, "--outcome", outcome, *scope, *args, code=code)

    def score(self, task, outcome="pass", version="v1"):
        attempt = self.assign(task, "--harness-version", version)
        return self.assess(attempt["attempt_id"], outcome)["state"]

    def decide(self, action, *args, code=0):
        key = () if action == "cooldown" and "--attempt-id" in args else self.key
        actor = () if "--actor" in args else ("--actor", "tech-lead")
        return self.call("ledger", "decide", *key, "--action", action, "--reason", "local review", *actor, *args, code=code)

    def rows(self, *args):
        return self.call("ledger", "matrix", *args)["rows"]

    def test_decision_requires_explicit_actor(self):
        attempt = self.assign("work")["attempt_id"]
        report = self.call("ledger", "decide", "--action", "retire", "--attempt-id", attempt,
                           "--reason", "review", code=2)
        self.assertEqual(report["error"]["code"], "invalid_usage")
        self.assertIn("--actor", report["error"]["message"])
        self.assertEqual(self.call("ledger", "log")["decisions"], [])

    def test_new_assessment_requires_scope_clean(self):
        self.call("ledger", "assess", "--attempt-id", "absent", "--outcome", "pass", code=2)
        self.assertFalse(self.path.exists())
        attempt = self.assign("work")["attempt_id"]
        command = ("ledger", "assess", "--attempt-id", attempt, "--outcome", "pass")
        report = self.call(*command, code=2)
        self.assertEqual(report["error"]["code"], "invalid_usage")
        self.assertIn("--scope-clean", report["error"]["message"])
        self.assertEqual(self.call("ledger", "log")["assessments"], [])
        self.assertFalse(self.matrix.exists())
        original = self.call(*command, "--scope-clean", "false")
        self.call(*command, code=2)
        correction = self.call(*command, "--supersedes", original["assessment_id"], code=2)
        self.assertEqual(correction["error"]["code"], "invalid_usage")
        self.assertIn("--scope-clean", correction["error"]["message"])
        self.assertEqual(len(self.call("ledger", "log")["assessments"]), 1)

    def test_legacy_assessment_with_unknown_scope_replays_without_flag(self):
        attempt = self.assign("work")["attempt_id"]
        command = ("ledger", "assess", "--attempt-id", attempt, "--outcome", "pass")
        record = ledger.record

        def legacy_record(db, kind, binding_id, at, **payload):
            if kind == "assessment":
                payload["scope_clean"] = None
            return record(db, kind, binding_id, at, **payload)

        with patch.object(ledger, "record", side_effect=legacy_record):
            receipt = self.call(*command, "--scope-clean", "true")
        self.assertEqual(self.call(*command), receipt)
        self.call(*command, "--rework", "1", code=2)
        assessment, = self.call("ledger", "log")["assessments"]
        self.assertIsNone(assessment["scope_clean"])

    def test_matrix_current_routes_and_snapshot(self):
        old = self.assign("old", "--model", "old-model")["attempt_id"]
        self.assertEqual(self.rows()[0]["route"], "default")
        self.call("config", "route", "--harness", "codex", "--route", "gateway")
        self.call("config", "capabilities", "--harness", "codex", "--set", "browser")
        current = self.call("ledger", "matrix", "--capability", "browser")
        self.assertEqual((current["routes"], current["rows"]), ("current", []))

        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(["ledger", "matrix", "--home", str(self.home), "--color", "always"]), 0)
        self.assertIn("1 row hidden on other routes. Use --all-routes.", out.getvalue().splitlines())

        self.assign("new", "--model", "new-model")
        self.assign("other", "--role", "implementation", "--harness", "claude")
        self.assertEqual({row["model"] for row in self.rows()}, {"example", "new-model"})
        current = self.call("ledger", "matrix", "--role", "code-review")
        self.assertEqual([row["model"] for row in current["rows"]], ["new-model"])
        self.assertIn("1 row hidden on other routes. Use --all-routes.", current["markdown"].splitlines())
        all_routes = self.call("ledger", "matrix", "--all-routes", "--role", "code-review", "--refresh")
        self.assertEqual(all_routes["routes"], "all")
        self.assertEqual({row["model"] for row in all_routes["rows"]}, {"old-model", "new-model"})
        snapshot = self.matrix.read_bytes()
        self.assertNotIn(b"old-model", snapshot)
        self.assertIn(b"new-model", snapshot)
        self.assertIn(b"implementation", snapshot)
        self.call("ledger", "assess", "--attempt-id", old, "--outcome", "pass", "--scope-clean", "true")
        self.assertEqual(self.matrix.read_bytes(), snapshot)
        self.matrix.unlink()
        self.call("apply")
        self.assertEqual(self.matrix.read_bytes(), snapshot)

    def test_route_change_rebuilds_snapshot(self):
        old = self.assign("old", "--model", "old-model")["attempt_id"]
        self.call("ledger", "assess", "--attempt-id", old, "--outcome", "pass", "--scope-clean", "true")
        self.assertIn(b"old-model", self.matrix.read_bytes())
        self.call("config", "route", "--harness", "codex", "--route", "gateway")
        snapshot = self.matrix.read_bytes()
        self.assertNotIn(b"old-model", snapshot)
        self.assertIn(b"1 row hidden on other routes. Use --all-routes.", snapshot)

    def test_capability_matrix_reports_current_rows_without_hidden_route_notice(self):
        self.assign("old", "--model", "old-model")
        self.call("config", "route", "--harness", "codex", "--route", "gateway")
        self.assign("current", "--model", "current-model")
        self.call("config", "capabilities", "--harness", "codex", "--set", "browser")
        flags = ("ledger", "matrix", "--capability", "browser")
        report = self.call(*flags)
        self.assertEqual([row["model"] for row in report["rows"]], ["current-model"])
        self.assertNotIn("--all-routes", report["markdown"])
        self.assertNotIn("hidden on other routes", report["markdown"])
        for color in ("never", "always"):
            with self.subTest(color=color), redirect_stdout(io.StringIO()) as out:
                self.assertEqual(main([*flags, "--home", str(self.home), "--color", color]), 0)
                self.assertIn("current-model", out.getvalue())
                self.assertNotIn("old-model", out.getvalue())
                self.assertNotIn("--all-routes", out.getvalue())
                self.assertNotIn("hidden on other routes", out.getvalue())
        refreshed = self.call(*flags, "--refresh")
        self.assertEqual(refreshed["markdown"], report["markdown"])
        self.assertIn(b"1 row hidden on other routes. Use --all-routes.", self.matrix.read_bytes())

    def test_all_routes_rejects_capability_before_refresh(self):
        report = self.call("ledger", "matrix", "--all-routes", "--capability", "browser", "--refresh", code=2)
        self.assertEqual(report["error"]["code"], "invalid_usage")
        self.assertIn("--all-routes", report["error"]["message"])
        self.assertIn("--capability", report["error"]["message"])
        self.assertFalse(self.local.exists())

    def test_snapshot_with_only_hidden_rows_blocks_database_creation(self):
        self.assign("old")
        self.call("config", "route", "--harness", "codex", "--route", "gateway")
        self.call("ledger", "matrix", "--refresh")
        self.path.unlink()
        report = self.call("ledger", "matrix", "--refresh", code=1)
        self.assertIn("routing history may be lost", report["error"]["message"])
        self.assertFalse(self.path.exists())

    def test_only_new_identities_require_current_route(self):
        self.call("apply")
        first = self.assign("first", "--attempt-id", "original")
        self.call("config", "route", "--harness", "codex", "--route", "gateway")
        self.version_probe.reset_mock()
        old = ("--route", "default", "--effort", "default")
        assign = ("ledger", "assign", *self.key, *old, "--trust-level", "trusted")
        decide = ("ledger", "decide", *self.key, *old, "--actor", "owner", "--reason", "review")
        for command in ((*assign, "--task-id", "next"),
                        (*assign, "--task-id", "manual", "--harness-version", "1.2.3"),
                        ("config", "lead", "add", *self.key[:4], *old, "--actor", "owner"),
                        (*decide, "--action", "retire", "--role", "implementation"),
                        (*decide, "--action", "promote-primary", "--model", "new")):
            with self.subTest(command=command):
                error = self.call(*command, code=2)["error"]
                self.assertEqual(error["code"], "invalid_usage")
                self.assertIn("gateway", error["message"])
                self.assertIn("gongyu config route", error["message"])
        self.assertEqual(self.assign("first", "--attempt-id", "original", *old), first)
        self.version_probe.assert_not_called()
        self.assertEqual(len(self.rows("--all-routes")), 1)
        self.assertEqual(self.call("config", "show")["leads"], [])
        score = self.assess("original", "pass")
        self.assess("original", "inconclusive", "--supersedes", score["assessment_id"])
        self.assertFalse(self.call(*decide, "--action", "retire")["binding_created"])

    def test_cooldown_and_revoke_on_historical_binding_and_agent(self):
        self.assign("original")
        self.call("config", "route", "--harness", "codex", "--route", "gateway")
        self.assign("current")
        decide = ("ledger", "decide", "--actor", "tech-lead", "--reason", "review", "--action")
        for scope, selector in (("binding", self.key), ("agent", self.key[:4])):
            with self.subTest(scope=scope):
                cooldown = self.call(*decide, "cooldown", "--scope", scope, *selector,
                                     "--route", "default", "--effort", "default", "--expires-in", "1h")
                self.assertEqual(cooldown[scope]["route"], "default")
                self.assertEqual({row["route"]: row["cooldown"] for row in self.rows("--all-routes")},
                                 {"default": True, "gateway": False})
                revoke = self.call(*decide, "revoke", "--decision-id", cooldown["decision_id"])
                self.assertEqual(revoke["revoked_decision_id"], cooldown["decision_id"])
                self.assertFalse(any(row["cooldown"] for row in self.rows("--all-routes")))

    def test_all_identity_writes_reject_malformed_identifiers(self):
        cases = (
            ("ledger", ("assign", *self.key, "--task-id", "task", "--effort", "default",
                        "--trust-level", "trusted"), ("--model=bad;model", "--effort=very high", "--route=bad|route")),
            ("ledger", ("decide", *self.key, "--action", "retire", "--actor", "owner",
                        "--reason", "review", "--route", "default", "--effort", "default"),
             ("--model=bad;model", "--effort=very high", "--route=bad|route")),
            ("config", ("route", "--harness", "codex"), ("--route=bad|route",)),
            ("config", ("lead", "add", "--actor", "owner", "--harness", "codex", "--route", "default",
                        "--model", "example", "--effort", "default"),
             ("--model=bad;model", "--effort=very high", "--route=bad|route")),
            ("config", ("worker", "add", "--harness", "codex", "--model", "example", "--effort", "default"),
             ("--model=bad;model", "--effort=very high")),
            ("ledger", ("note", "set", "--harness", "codex", "--note", "Check the diff"), ("--model=bad;model",)),
            ("ledger", ("acceptance", "record", "--harness", "codex", "--harness-version", "1.2.3",
                        "--launch-mode", "worker", "--result", "fail", "--report", "report.md"), ("--route=bad|route",)),
        )
        for group, command, values in cases:
            for value in values:
                with self.subTest(command=command[:2], value=value):
                    report = self.call(group, *command, value, code=2)
                    self.assertEqual(report["error"]["code"], "invalid_usage")
        self.assertFalse(self.path.exists())

    def test_new_attempt_rejects_whitespace_and_controls_in_ids(self):
        for flag in ("task-id", "attempt-id"):
            for value in (" padded", "padded ", "split\nline", "embedded\x7fcontrol"):
                with self.subTest(flag=flag, value=value):
                    report = self.call("ledger", "assign", *self.key, "--task-id", "task",
                                       "--trust-level", "trusted", "--effort", "default", f"--{flag}={value}", code=2)
                    self.assertEqual(report["error"]["code"], "invalid_usage")
        self.assertFalse(self.path.exists())
        self.version_probe.assert_not_called()

    def test_legacy_ids_are_readable_replayable_and_assessable(self):
        attempt = self.assign("legacy", "--attempt-id", "old-attempt")["attempt_id"]
        with ledger.write_database(self.path) as db:
            binding = ledger.assignment(db, attempt)["binding_id"]
            ledger.record(db, "assignment", binding, "2026-01-01T00:00:00+00:00",
                          attempt_id=" old-id ", task_id="old task\n", mode="primary",
                          trust_level="trusted", harness_version="1.2.3", brief="", terminal_id="",
                          worktree="", reason="")
            db.commit()
        self.assertEqual(self.assign("old task\n", "--attempt-id", " old-id ")["attempt_id"], " old-id ")
        self.assertEqual(self.call("ledger", "log", "--task-id", "old task\n")["assignments"][0]["attempt_id"], " old-id ")
        self.assess(" old-id ", "pass")

    def test_retries_keep_the_exact_legacy_task_id_and_one_qualification_vote(self):
        version = "1.2.3"
        legacy_task = "retry "
        other = self.assign("other", "--harness-version", version)
        with ledger.write_database(self.path) as db:
            binding = ledger.assignment(db, other["attempt_id"])["binding_id"]
            ledger.record(db, "assignment", binding, "2026-01-01T00:00:00+00:00",
                          attempt_id="old-retry", task_id=legacy_task, mode="primary",
                          trust_level="trusted", harness_version=version, brief="", terminal_id="",
                          worktree="", reason="")
            db.commit()
        self.assertEqual(self.assess("old-retry", "pass")["state"], "trial")
        self.assertEqual(self.assess(other["attempt_id"], "pass")["state"], "trial")

        self.version_probe.return_value = version
        for flags in ((), ("--attempt-id", "supplied-retry", "--harness-version", version)):
            retry = self.assign(legacy_task, *flags)
            self.assertEqual(retry["task_id"], legacy_task)
            self.assertNotEqual(retry["attempt_id"], "old-retry")
            self.assertEqual(self.assess(retry["attempt_id"], "pass")["state"], "trial")
        self.version_probe.assert_called_once_with("codex")
        self.assertEqual(self.rows()[0]["state"], "trial")

        for task, attempt in (("new padded ", "new-attempt"), ("retry  ", "near-match"),
                              (legacy_task, " padded-attempt "), (legacy_task, legacy_task)):
            for version_flags in ((), ("--harness-version", version)):
                with self.subTest(task=task, attempt=attempt, version_flags=version_flags):
                    result = self.call("ledger", "assign", *self.key, "--task-id", task, "--attempt-id", attempt,
                                       "--effort", "default", "--trust-level", "trusted", *version_flags, code=2)
                    self.assertEqual(result["error"]["code"], "invalid_usage")
        self.version_probe.assert_called_once_with("codex")

    def test_legacy_default_route_requires_reconfiguration_for_new_rows(self):
        route = "bad|route"
        self.call("config", "route", "--harness", "codex", "--route", "edge")
        with ledger.write_database(self.path) as db:
            db.execute("UPDATE harness_settings SET default_route=? WHERE harness='codex'", (route,))
            agent = ledger.insert(db, "agents", dict(harness="codex", route=route, model="example", effort="default"))
            ledger.insert(db, "bindings", dict(agent_id=agent, role="code-review"))
            db.commit()
        settings = self.call("config", "capabilities", "--harness", "codex", "--set", "browser")["settings"]
        self.assertEqual(settings["default_route"], route)
        self.assertEqual(settings["capabilities"], ["browser"])

        assignment = ("assign", *self.key, "--task-id", "task", "--effort", "default", "--trust-level", "trusted")
        acceptance = ("acceptance", "record", "--harness", "codex", "--harness-version", "1.2.3",
                      "--launch-mode", "worker", "--result", "fail", "--report", "report.md")
        for command in (assignment, acceptance):
            result = self.call("ledger", *command, code=2)
            self.assertEqual(result["error"]["code"], "invalid_usage")
        self.assertEqual(self.call("ledger", "open")["assignments"], [])
        self.assertEqual(self.call("ledger", "acceptance", "list")["acceptances"], [])
        self.call("config", "route", "--harness", "codex", "--route", "edge")
        self.assertEqual(self.call("ledger", *assignment, "--route", "edge")["assignment"]["route"], "edge")
        self.assertEqual(self.call("ledger", *acceptance, "--route", "edge")["acceptance"]["route"], "edge")

    def test_decisions_can_select_legacy_rows_but_cannot_write_malformed_identities(self):
        self.assign("valid")
        identity = dict(harness="codex", route="bad|route", model="legacy;model", effort="very high")
        with ledger.write_database(self.path) as db:
            agent = ledger.insert(db, "agents", identity)
            ledger.insert(db, "bindings", dict(agent_id=agent, role="code-review"))
            db.commit()
        selector = tuple(f"--{key}={value}" for key, value in identity.items())
        decision = ("decide", "--reason", "review")
        retire = (*decision, "--action", "retire", "--actor", "owner", *selector)
        selected = self.call("ledger", *retire, "--role", "code-review")
        self.assertFalse(selected["binding_created"])
        self.assertEqual(selected["binding"], dict(identity, role="code-review"))
        cooldown = self.call("ledger", *decision, "--action", "cooldown", "--scope", "agent", "--expires-in", "1h",
                             "--actor", "tech-lead", *selector)
        self.assertEqual(cooldown["agent"], identity)

        before = self.call("ledger", "log")["decisions"]
        for command in ((*retire, "--role", "implementation"),
                        (*retire, "--role", "code-review", "--model=other;model"),
                        (*decision, "--action", "cooldown", "--scope", "pool", "--expires-in", "1h",
                         "--actor", "tech-lead", "--route", identity["route"])):
            error = self.call("ledger", *command, code=2)["error"]
            self.assertEqual(error["code"], "invalid_usage")
        self.assertEqual(self.call("ledger", "log")["decisions"], before)

    def test_agent_cooldown_on_missing_malformed_tuple_does_not_write(self):
        self.assign("valid")
        error = self.call("ledger", "decide", "--action", "cooldown", "--scope", "agent",
                          "--harness", "codex", "--model", "legacy;model", "--route", "bad|route",
                          "--effort", "very high", "--actor", "tech-lead", "--reason", "review",
                          "--expires-in", "1h", code=1)["error"]
        self.assertEqual(error["code"], "unknown_agent")
        with ledger.read_database(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM agents").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM decisions").fetchone()[0], 0)
        self.assertFalse(self.matrix.exists())

    def test_log_includes_assessment_scope_and_breach(self):
        for expected, flags in (
            ((True, False), ("--scope-clean", "true")),
            ((False, True), ("--scope-clean", "false", "--guardrail-breach")),
        ):
            attempt = self.assign("task")["attempt_id"]
            self.assess(attempt, "pass", *flags)
            assessment, = self.call("ledger", "log", "--attempt-id", attempt)["assessments"]
            self.assertIs(assessment["scope_clean"], expected[0])
            self.assertIs(assessment["guardrail_breach"], expected[1])

    def test_unknown_read_role_is_rejected_in_empty_and_populated_homes(self):
        for existing in (False, True):
            if existing:
                self.assign("task")
            for command in (("matrix",), ("log",), ("matrix", "--refresh")):
                with self.subTest(existing=existing, command=command):
                    error = self.call("ledger", *command, "--role", "code-reveiw", code=2)["error"]
                    self.assertEqual(error["code"], "unknown_role")
                    self.assertIn("Did you mean 'code-review'?", error["hint"])
            self.assertEqual(self.path.exists(), existing)
            self.assertFalse(self.matrix.exists())

    def test_unknown_catalog_hints_preserve_custom_home_on_writes(self):
        self.home = self.root / "custom home"
        self.home.mkdir()
        for command in (
            ("assign", *self.key, "--task-id", "task", "--effort", "default", "--trust-level", "trusted"),
            ("decide", *self.key, "--action", "retire", "--actor", "owner",
             "--reason", "review", "--route", "default", "--effort", "default"),
        ):
            error = self.call("ledger", *command, "--role", "code-reveiw", code=2)["error"]
            self.assertEqual(error["code"], "unknown_role")
            self.assertEqual(error["hint"],
                             f"Did you mean 'code-review'? Run gongyu ledger role list --home {quote(str(self.home))}.")
        error = self.call("config", "capabilities", "--harness", "codex", "--set", "brower", code=2)["error"]
        self.assertEqual(error["code"], "unknown_capability")
        self.assertIn(f"gongyu config capability list --home {quote(str(self.home))}", error["hint"])

    def test_log_order_limit_and_assessment_history(self):
        for i in range(20):
            attempt = self.assign(str(i))["attempt_id"]
        first = self.assess(attempt, "inconclusive")["assessment_id"]
        second = self.assess(attempt, "pass", "--supersedes", first, "--assessor", "owner",
                             "--reason", "token=sample", "--lesson", "check again")["assessment_id"]
        report = self.call("ledger", "log")
        self.assertEqual(report["subcommand"], "log")
        self.assertEqual([a["task_id"] for a in report["assignments"]], list(map(str, range(19, 2, -1))))
        self.assertEqual([s["assessment_id"] for s in report["assessments"]], [second, first])
        latest = report["assessments"][0]
        self.assertEqual((latest["attempt_id"], latest["outcome"], latest["supersedes"]), (attempt, "pass", first))
        self.assertEqual((latest["reason"], latest["lesson"], latest["assessor"]), ("[redacted]", "check again", "owner"))
        self.assertEqual(report["transitions"][0]["to_state"], "trial")
        limited = self.call("ledger", "log", "--limit", "2")
        self.assertEqual(limited["assignments"], [])
        self.assertEqual(limited["assessments"], [latest])
        self.assertEqual(limited["transitions"], report["transitions"])

    def test_log_filters_and_attempt_resolution(self):
        prefix = "review%_"
        self.call("config", "route", "--harness", "codex", "--route", "batch")
        first = self.assign("task", "--attempt-id", prefix + "1", "--route", "batch", "--effort", "high")
        self.assess(first["attempt_id"], "pass")
        self.assign("task", "--role", "doc-authoring")
        self.assign("other")
        self.decide("cooldown", "--expires-in", "1h")
        self.assertIn("Unknown", self.call("ledger", "log", "--attempt-id", prefix[:7], code=1)["error"]["message"])
        for flags in (("--attempt-id", prefix), ("--task-id", "task", "--role", "code-review")):
            report = self.call("ledger", "log", *flags)
            for key in ("assignments", "assessments", "transitions"):
                self.assertEqual([item["attempt_id"] for item in report[key]], [first["attempt_id"]])
            for key in (*ledger.KEY, "created_at", "mode", "trust_level"):
                self.assertEqual(report["assignments"][0][key], first[key])
        self.assertEqual(len(self.call("ledger", "log", "--task-id", "task")["assignments"]), 2)
        self.assertEqual(len(self.call("ledger", "log", "--role", "code-review")["decisions"]), 1)
        self.assertFalse(self.call("ledger", "log", "--attempt-id", prefix, "--task-id", "other")["assessments"])
        self.assign("other", "--attempt-id", prefix + "2")
        self.assertIn("Ambiguous", self.call("ledger", "log", "--attempt-id", prefix, code=1)["error"]["message"])
        self.assign("exact", "--attempt-id", prefix)
        self.assertEqual(self.call("ledger", "log", "--attempt-id", prefix)["assignments"][0]["task_id"], "exact")

    def test_log_decision_status_and_revocation(self):
        attempt = self.assign("work")["attempt_id"]
        original = self.decide("cooldown", "--attempt-id", attempt, "--expires-in", "1m")["decision_id"]
        revoked = self.call("ledger", "decide", "--action", "revoke", "--actor", "tech-lead",
                           "--decision-id", original, "--reason", "done")
        self.decide("cooldown", "--expires-in", "1m")
        self.call("ledger", "decide", "--action", "approve-grant", "--actor", "owner", "--target", "exact",
                  "--expires-in", "1h", "--reason", "approved")
        self.clock.return_value += timedelta(minutes=1)
        grant, expired, revoke, cooldown = self.call("ledger", "log")["decisions"]
        self.assertEqual((grant["target"], grant["actor"], grant["status"]), ("exact", "owner", "active"))
        self.assertEqual((expired["role"], expired["status"]), ("code-review", "expired"))
        self.assertEqual(revoke["revoked_decision_id"], original)
        self.assertEqual((cooldown["status"], cooldown["revoked_by"]), ("revoked", revoked["decision_id"]))
        self.assertEqual(self.call("ledger", "log", "--task-id", "work")["decisions"], [revoke, cooldown])

    def test_log_ignores_orphans_and_schema_blocks_duplicate_revocations(self):
        grant = self.call("ledger", "decide", "--action", "approve-grant", "--actor", "owner", "--target", "exact",
                          "--expires-in", "1h", "--reason", "approved")["decision_id"]
        first = self.call("ledger", "decide", "--action", "revoke", "--actor", "tech-lead",
                          "--decision-id", grant, "--reason", "done")["decision_id"]
        with closing(sqlite3.connect(self.path)) as db, db:
            at = ledger.timestamp(self.clock.return_value)
            with self.assertRaises(sqlite3.IntegrityError):
                ledger.record_decision(db, None, at, "revoke", "owner", "duplicate", revokes=grant)
        report = self.call("ledger", "log")
        self.assertEqual(report["assignments"], [])
        self.assertEqual([row["decision_id"] for row in report["decisions"]], [first, grant])
        self.assertEqual(report["decisions"][-1]["revoked_by"], first)
        self.assertEqual(self.call("ledger", "log", "--limit", 1)["decisions"], report["decisions"][:1])

    def test_log_reads_uncheckpointed_assignment(self):
        self.assign("earlier")
        with closing(sqlite3.connect(self.path)) as reader:
            reader.execute("BEGIN")
            reader.execute("SELECT attempt_id FROM assignments").fetchall()
            pending = self.assign("pending", "--attempt-id", "pending")
            wal = self.path.with_suffix(".db-wal")
            before = wal.read_bytes()
            self.assertTrue(before)
            with patch("gongyu.harnesses.probe_version") as probe:
                self.assertEqual(self.assign("pending", "--attempt-id", "pending"), pending)
                probe.assert_not_called()
            rows = self.call("ledger", "log", "--limit", 1)["assignments"]
            self.assertEqual([row["attempt_id"] for row in rows], [pending["attempt_id"]])
            self.assertEqual(wal.read_bytes(), before)

    def test_log_rejects_invalid_limits(self):
        for value in ("0", "-1", "1.5", "many", str(2**63)):
            with self.subTest(value=value):
                report = self.call("ledger", "log", "--limit", value, code=2)
                self.assertEqual(report["subcommand"], "log")
                self.assertIn("--limit", report["error"]["message"])
        self.assertFalse(self.local.exists())

    def test_log_read_only_home(self):
        for exists in (False, True):
            if exists:
                self.score("task")
            paths = [self.home, *self.home.rglob("*")]
            before = {p: p.read_bytes() for p in paths if p.is_file()}
            modes = {p: stat.S_IMODE(p.stat().st_mode) for p in paths}
            try:
                if os.name != "nt":
                    for p, mode in modes.items():
                        p.chmod(mode & ~0o222)
                with patch.object(ledger.paths, "installation_lock") as lock, \
                        patch.object(ledger, "read_database", wraps=ledger.read_database) as read:
                    report = self.call("ledger", "log")
                    lock.assert_not_called()
                    if exists:
                        read.assert_called_once_with(self.path)
                        self.assertEqual(report["assignments"][0]["task_id"], "task")
                    else:
                        self.assertIn("No ledger", report["next"])
                        for key in ("assignments", "assessments", "decisions"):
                            self.assertEqual(report[key], [])
                self.assertCountEqual(self.home.rglob("*"), paths[1:])
                self.assertEqual({p: p.read_bytes() for p in before}, before)
            finally:
                if os.name != "nt":
                    for p, mode in modes.items():
                        p.chmod(mode)

    def test_material_failure_alias_is_canonical(self):
        attempt = self.assign("work")["attempt_id"]
        result = self.assess(attempt, "material-failure")
        self.assertEqual(result, self.assess(attempt, "material_failure"))
        with ledger.read_database(self.path) as db:
            self.assertEqual(db.execute("SELECT outcome FROM assessments").fetchone()[0], "material_failure")
        self.assertEqual(self.call("ledger", "log")["assessments"][0]["outcome"], "material_failure")

    def test_decide_requires_existing_tuple_and_lists_bindings(self):
        self.assign("task", "--effort", "high")
        for flags in ((), ("--model", "exmaple", "--effort", "high"), ("--route", "other")):
            with self.subTest(flags=flags):
                failure = self.decide("retire", *flags, code=1)
                for value in ("code-review", "codex", "default", "example", "high"):
                    self.assertIn(value, failure["error"]["message"])
        self.decide("cooldown", "--actor", "owner", "--expires-in", "1h", code=1)
        self.assertEqual([r["state"] for r in self.rows()], ["untested"])

    def test_owner_creation_and_normalized_binding_receipts(self):
        for action, effort in (("retire", "none"), ("promote-primary", "default")):
            result = self.decide(action, "--actor", "owner", "--route", "default", "--effort", effort)
            self.assertTrue(result["binding_created"])
            self.assertEqual(result["binding"]["effort"], effort)
            self.assertFalse(self.decide(action, "--actor", "owner", "--route", "default", "--effort", effort)["binding_created"])
        self.call("config", "route", "--harness", "codex", "--route", "fast")
        flags = ("--harness", " CodEX ", "--route", " FAST ", "--effort", " HIGH ")
        row = self.assign("test", *flags)
        expected = dict(harness="codex", route="fast", model="example", effort="high", role="code-review")
        self.assertEqual({key: row[key] for key in ledger.KEY}, expected)
        self.assertEqual(self.decide("retire", *flags)["binding"], expected)
        self.assertEqual(len(self.rows("--all-routes")), 3)

    def test_prefix_resolution_and_exact_assignment(self):
        prefix = "review%_"
        first, second = prefix + "-a", prefix + "-b"
        self.assign("one", "--attempt-id", first)
        self.assign("other", "--attempt-id", "reviewXY-a")
        self.assign("underscore", "--attempt-id", "review%X-a")
        self.assign("percent", "--attempt-id", "reviewX_-a")
        self.assertIn("open -v", self.assess(prefix[:7], "pass", code=1)["error"]["message"])
        receipt = self.assess(prefix, "pass")
        self.assertEqual(receipt["attempt_id"], first)
        self.assertEqual(self.assess(first, "pass"), receipt)
        decision = self.decide("retire", "--attempt-id", prefix)
        self.assertEqual(decision["attempt_id"], first)
        self.assertEqual(decision["binding"]["role"], "code-review")
        self.assign("two", "--attempt-id", second)
        for result in (self.assess(prefix, "pass", code=1), self.decide("retire", "--attempt-id", prefix, code=1)):
            self.assertIn(first, result["error"]["message"])
            self.assertIn(second, result["error"]["message"])
            self.assertNotIn("reviewXY-a", result["error"]["message"])
        self.assertEqual(self.assign("exact", "--attempt-id", prefix)["attempt_id"], prefix)
        self.assertEqual(self.assess(prefix, "pass")["attempt_id"], prefix)
        self.assertEqual(self.decide("retire", "--attempt-id", prefix)["attempt_id"], prefix)

    def test_new_trust_and_exact_replay(self):
        flags = ("ledger", "assign", *self.key, "--task-id", "task")
        for extra in ((), ("--attempt-id", "abcdefgh-more")):
            self.assertIn("--trust-level", self.call(*flags, *extra, code=2)["error"]["message"])
            self.assertFalse(self.local.exists())
        initial = self.call(*flags, "--attempt-id", "abcdefgh-more", "--trust-level", "untrusted-external", "--effort", "default")
        self.assertEqual(self.call(*flags, "--attempt-id", "abcdefgh-more"), initial)
        self.call(*flags, "--attempt-id", "abcdefgh", code=2)
        self.call(*flags, "--attempt-id", "abcdefgh-more", "--trust-level", "trusted", code=1)

    def test_expiry_and_revocation_are_append_only(self):
        self.seed_permission_baseline("codex")
        attempt = self.assign("task")["attempt_id"]
        cooldown = self.decide("cooldown", "--attempt-id", attempt, "--expires-in", "15m")["decision_id"]
        grant = self.call("ledger", "decide", "--action", "approve-grant", "--actor", "owner", "--target", "exact",
                          "--expires-in", "2h", "--reason", "approved")["decision_id"]
        active = self.call("ledger", "open")["decisions"]
        self.assertEqual([d["expires_at"] for d in active],
                         ["2026-01-01T00:15:00.000000Z", "2026-01-01T02:00:00.000000Z"])
        self.assertTrue(self.rows()[0]["cooldown"])
        revoke = ("ledger", "decide", "--action", "revoke", "--reason", "ended", "--decision-id")
        for key, actor, remaining in ((grant, "tech-lead", [cooldown]), (cooldown, "owner", [])):
            decision = (*revoke, key, "--actor", actor)
            result = self.call(*decision)
            self.assertEqual(result["revoked_decision_id"], key)
            self.assertEqual(result["actor"], actor)
            self.assertEqual([d["decision_id"] for d in self.call("ledger", "open")["decisions"]], remaining)
            self.assertEqual(self.call("doctor")["ledger"]["active_decisions"], len(remaining))
            self.assertEqual(self.rows()[0]["cooldown"], bool(remaining))
            self.call(*decision, code=1)
        self.assertNotIn(b"cooldown", self.matrix.read_bytes())
        self.call(*revoke, result["decision_id"], "--actor", "tech-lead", code=1)
        self.call(*revoke, 999, "--actor", "tech-lead", code=1)
        stale = self.decide("cooldown", "--expires-in", "1d")["decision_id"]
        self.clock.return_value += timedelta(days=1)
        self.call(*revoke, stale, "--actor", "tech-lead", code=1)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 3)
            actions = [r[0] for r in db.execute("SELECT action FROM decisions ORDER BY event_id")]
            self.assertEqual(actions, ["cooldown", "approve-grant", "revoke", "revoke", "cooldown"])

    def test_revoking_one_cooldown_keeps_an_overlapping_cooldown(self):
        self.assign("task")
        ids = [self.decide("cooldown", "--expires-in", duration)["decision_id"] for duration in ("1d", "2h")]
        self.call("ledger", "decide", "--action", "revoke", "--actor", "tech-lead",
                  "--decision-id", ids[0], "--reason", "duplicate")
        self.assertEqual([d["decision_id"] for d in self.call("ledger", "open")["decisions"]], ids[1:])
        self.assertTrue(self.rows()[0]["cooldown"])
        self.clock.return_value += timedelta(hours=2)
        self.assertFalse(self.rows()[0]["cooldown"])

    def test_usage_validation_before_database_creation(self):
        decide = ("decide", "--reason", "test", "--action")
        cooldown = (*decide, "cooldown", *self.key)
        assess = ("assess", "--attempt-id", "unknown", "--outcome", "pass", "--scope-clean", "true")
        invalid = [(*decide, "retire"), (*decide, "revoke"), (*decide, "retire", *self.key, "--decision-id", "1"),
                   (*decide, "revoke", "--decision-id", "1", *self.key),
                   (*decide, "approve-grant", "--actor", "owner", "--target", "*", "--expires-in", "5m"),
                   (*decide, "retire", *self.key, "--expires-in", "1h"), (*decide, "retire", *self.key, "--reason", " "),
                   (*cooldown, "--expires-in", "1d", "--expires-at", "2027-01-01"), cooldown,
                   (*cooldown, "--expires-in", "1h", "--evidence-ids", "1,bad"),
                   (*assess, "--true-catches", "-1"), (*assess, "--elapsed-s", "nan"),
                   (*assess, "--evidence", "token=sample"), (*assess, "--rework", "1" * 30)]
        invalid.extend((*cooldown, "--expires-in", v) for v in ("0h", "-1h", "1.5m", "1s", "9" * 25 + "d"))
        grant = (*decide, "approve-grant", "--actor", "owner", "--target", "exact")
        for timed in (cooldown, grant):
            invalid.extend((*timed, "--expires-at", v) for v in ("bad", "2025-01-01", "2026-01-01T01:00:00+01:00"))
        for args in invalid:
            if args[0] == "decide" and "--actor" not in args:
                args = (*args, "--actor", "tech-lead")
            with self.subTest(args=args):
                self.assertTrue(self.call("ledger", *args, code=2)["error"]["message"])
                self.assertFalse(self.local.exists())

    def test_read_only_inspection_and_explicit_refresh(self):
        with patch.object(ledger.paths, "installation_lock") as lock:
            opened = self.call("ledger", "open")
            self.assertEqual((opened["assignments"], opened["decisions"]), ([], []))
            self.assertIn("no ledger", opened["next"].lower())
            self.assertEqual(self.rows(), [])
            lock.assert_not_called()
            self.assertEqual(list(self.home.iterdir()), [])
        self.score("task")
        self.matrix.write_bytes(b"previous snapshot")
        before = self.matrix.stat().st_mtime_ns
        with patch.object(ledger.paths, "installation_lock") as lock, \
                patch.object(ledger, "read_database", wraps=ledger.read_database) as read:
            self.call("ledger", "open")
            read.assert_called_once_with(self.path)
            read.reset_mock()
            self.assertEqual(self.call("ledger", "matrix", "--role", "code-review")["rows"][0]["state"], "trial")
            read.assert_called_once_with(self.path)
            lock.assert_not_called()
        self.assertEqual(self.matrix.read_bytes(), b"previous snapshot")
        self.assertEqual(self.matrix.stat().st_mtime_ns, before)
        self.assertEqual(self.call("ledger", "matrix", "--refresh", "--role", "live-ops")["rows"], [])
        self.assertIn(b"example", self.matrix.read_bytes())

    def test_ledger_report_subcommand(self):
        assess = ("--outcome", "pass", "--scope-clean", "true")
        for command, flags, code in (
            ("assign", (), 2), ("assess", ("--attempt-id", "absent", *assess), 1),
            ("decide", (), 2), ("matrix", (), 0), ("open", (), 0),
            ("assign", (*self.key, "--task-id", "task", "--attempt-id", "one", "--trust-level", "trusted", "--effort", "default"), 0),
            ("assess", ("--attempt-id", "one", *assess), 0),
            ("decide", (*self.key, "--action", "retire", "--actor", "tech-lead", "--reason", "fixture"), 0),
        ):
            with self.subTest(command=command):
                self.assertEqual(self.call("ledger", command, *flags, code=code)["subcommand"], command)

    def test_assignment_idempotency_metadata_open_and_wal(self):
        self.seed_permission_baseline("codex")
        self.call("config", "route", "--harness", "codex", "--route", "batch")
        first = self.assign("work", "--route", "batch", "--effort", "high", "--harness-version", "v1",
                            "--mode", "shadow-trial", "--trust-level", "untrusted-external",
                            "--terminal-id", "t1", "--worktree", "work", "--brief", "brief.md")
        self.assertEqual(uuid.UUID(hex=first["attempt_id"]).version, 4)
        replay = self.call("ledger", "assign", *self.key, "--task-id", "work", "--attempt-id", first["attempt_id"])
        self.assertEqual(replay["assignment"], first)
        opened = self.call("ledger", "open")["assignments"]
        self.assertEqual(len(opened), 1)
        self.assertEqual(opened[0], dict(attempt_id=first["attempt_id"], task_id="work", role="code-review",
            agent=dict(harness="codex", route="batch", effort="high", model="example"), mode="shadow-trial",
            trust_level="untrusted-external", terminal_id="t1", worktree="work", created_at=first["created_at"], notes=[]))
        self.assertEqual(self.call("doctor")["ledger"]["open_attempts"], 1)
        self.assess(first["attempt_id"], "inconclusive")
        self.assertEqual(self.call("ledger", "open")["assignments"], [])
        self.assertEqual(self.rows()[0]["state"], "untested")
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "wal")

    def test_assignment_replay_reports_every_explicit_identity_conflict(self):
        self.call("config", "route", "--harness", "codex", "--route", "batch")
        first = self.assign("work", "--attempt-id", "stable", "--route", "batch", "--effort", "high",
                            "--mode", "co-review", "--trust-level", "untrusted-external")
        same = self.assign("work", "--attempt-id=stable", "--route=batch", "--effort", "high",
                           "--mode", "co-review", "--trust-level", "untrusted-external", "--brief", "new.md")
        self.assertEqual(same, first)
        changed = self.call("ledger", "assign", "--attempt-id", "stable", "--task-id", "other", "--role", "lead",
                            "--harness", "claude", "--model", "other", "--route", "default", "--effort", "default",
                            "--mode", "primary", "--trust-level", "trusted", code=1)
        self.assertIn("identity conflicts", changed["error"]["message"])
        for flag in ("--task-id", "--role", "--harness", "--model", "--route", "--effort", "--mode", "--trust-level"):
            self.assertIn(flag, changed["error"]["message"])
        self.assertEqual(self.call("ledger", "assign", *self.key, "--task-id", "work", "--attempt-id", "stable",
                                   "--trust-level", "untrusted-external")["assignment"], first)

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
        self.assess(retry, "pass", "--supersedes", breach["assessment_id"], code=1)
        self.assertEqual(self.assess(first, "pass", "--guardrail-breach"), breach)
        self.assertEqual(self.rows()[0]["state"], "retired")

    def test_unknown_attempt_errors_include_id_and_recovery_sources(self):
        for report in (self.assess("missing-attempt", "pass", code=1),
                       self.decide("retire", "--attempt-id", "missing-attempt", code=1)):
            self.assertIn("missing-attempt", report["error"]["message"])
            self.assertIn("gongyu ledger open -v", report["error"]["message"])
            self.assertIn("--json", report["error"]["message"])
            self.assertIn("--home", report["error"]["message"])
            self.assertIn("original assign receipt", report["error"]["message"])

    def test_ledger_usage_errors_redact_credentials_before_rendering(self):
        token = "sk-" + "x" * 16
        examples = (("assign", "--harness", token), ("assign", "--harness", "AKIA" + "X" * 16),
                    ("assign", "--harness", "eyJabc.def.ghi"), ("assess", "--true-catches", token),
                    ("decide", "--action", token))
        for command, flag, secret in examples:
            with self.subTest(command=command, flag=flag):
                report = self.call("ledger", command, flag, secret, code=2)
                self.assertIn(flag, report["error"]["message"])
                self.assertNotIn(secret.lower(), str(report).lower())
                with redirect_stderr(io.StringIO()) as err:
                    self.assertEqual(main(["ledger", command, "--home", str(self.home), flag, secret]), 2)
                self.assertNotIn(secret.lower(), err.getvalue().lower())
        self.assertFalse(self.local.exists())

    def test_failed_first_assessment_or_decision_leaves_no_ledger(self):
        for flags in (("assess", "--attempt-id", "unknown", "--outcome", "pass", "--scope-clean", "true"),
                      ("decide", "--action", "retire", "--actor", "tech-lead", *self.key),
                      ("decide", "--action", "revoke", "--actor", "tech-lead", "--decision-id", "1"),
                      ("decide", "--action", "retire", "--attempt-id", "unknown", "--actor", "owner"),
                      ("decide", "--action", "promote-primary", *self.key, "--actor", "owner",
                       "--route", "default", "--effort", "default", "--evidence-ids", "1")):
            with self.subTest(flags=flags):
                reason = ("--reason", "fixture") if flags[0] == "decide" else ()
                self.call("ledger", *flags, *reason, code=1)
                self.assertFalse(self.path.exists())
                self.assertFalse(self.matrix.exists())

    def test_matrix_history_blocks_database_creation_in_every_command(self):
        pending = self.assign("work")["attempt_id"]
        self.assess(pending, "pass")
        original = self.matrix.read_bytes()
        self.path.unlink()
        commands = (
            ("apply",), ("apply", "--dry-run"), ("apply", "--check"),
            ("ledger", "assign", *self.key, "--task-id", "another", "--trust-level", "trusted"),
            ("ledger", "assess", "--attempt-id", pending, "--outcome", "pass", "--scope-clean", "true"),
            ("ledger", "decide", "--attempt-id", pending, "--action", "retire", "--actor", "tech-lead",
             "--reason", "Example"),
            ("ledger", "matrix", "--refresh"),
        )
        for command in commands:
            with self.subTest(command=command):
                report = self.call(*command, code=1)
                reason = report["error"]["message"] if command[0] == "ledger" else " ".join(report["issues"])
                self.assertIn("routing history may be lost", reason)
                self.assertIn("Restore", reason)
                self.assertIn("back up", reason)
                self.assertFalse(self.path.exists())
                self.assertEqual(self.matrix.read_bytes(), original)
        self.assertIn("No ledger", self.call("ledger", "open")["next"])
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.matrix.read_bytes(), original)
        self.assertFalse(self.path.exists())
        self.matrix.write_bytes(ledger.HEADER.encode())
        self.call("ledger", "matrix", "--refresh")
        self.assertTrue(self.path.exists())

    def test_header_only_matrix_with_alignment_allows_ledger_creation(self):
        heading = "".join(ledger.HEADER.splitlines(keepends=True)[:-1])
        snapshot = heading + "| :--- | :---: | ---: | --- | --- | --- | --- |\n"
        self.put(".agents/local/matrix.md", snapshot)
        self.assertEqual(self.call("ledger", "open")["assignments"], [])
        self.assertFalse(self.path.exists())
        self.assign("test")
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
                                             "--task-id", "task", "--attempt-id", attempt, "--trust-level", "trusted", "--effort", "default"])
            return run(args)[1]["assignment"]["attempt_id"]

        attempts = ["one", "two"] * 3
        with (patch("gongyu.harnesses.probe_version", return_value="0.177.4") as probe,
              ThreadPoolExecutor(max_workers=4) as workers):
            self.assertEqual(list(workers.map(replay, attempts)), attempts)
        self.assertEqual(probe.call_count, 2)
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
            transitions = db.execute("SELECT from_state,to_state FROM transitions ORDER BY event_id").fetchall()
        self.assertEqual(transitions, [("untested", "trial"), ("trial", "qualified"),
                                       ("qualified", "trial"), ("trial", "retired",)])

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
        self.assess(retry, "pass", "--supersedes", breach["assessment_id"], code=1)
        self.assertEqual(self.rows()[0]["state"], "retired")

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
            self.assertEqual(db.execute("SELECT version_changed FROM bindings").fetchone(), (0,))

    def test_first_observed_version_does_not_invalidate_unversioned_verification(self):
        with patch("gongyu.harnesses.probe_version", return_value=""):
            # Seed assignments as stored before automatic version observation.
            for task in ("a", "b", "c"):
                self.assess(self.assign(task)["attempt_id"], "pass")
        attempt = self.assign("d", "--harness-version", "v1")["attempt_id"]
        self.assertFalse(self.rows()[0]["reverify"])
        self.assertEqual(self.assess(attempt, "material_failure")["state"], "qualified")

    def test_clean_pass_without_version_keeps_last_verified_version(self):
        for task in ("a", "b", "c"):
            self.score(task)
        with patch("gongyu.harnesses.probe_version", return_value=""):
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
            self.assertEqual(db.execute("SELECT version_changed FROM bindings").fetchone(), (0,))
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
        self.assign("first")
        self.decide("retest")
        self.assertIn("owner", self.decide("promote-primary", code=1)["error"]["message"])
        self.decide("promote-primary", "--actor", "owner")
        self.assertEqual(self.rows()[0]["last_verified_at"], ledger.timestamp(self.clock.return_value))
        self.decide("clear-primary")
        self.assertFalse(self.rows()[0]["is_primary"])
        self.decide("promote-primary")
        self.decide("promote-primary", "--actor", "owner", "--model", "other", "--route", "default", "--effort", "default")
        self.decide("promote-primary", "--actor", "owner", "--role", "implementation", "--route", "default", "--effort", "default")
        primaries = {(r["model"], r["role"]) for r in self.rows() if r["is_primary"]}
        self.assertEqual(primaries, {("other", "code-review"), ("example", "implementation")})
        self.assertEqual(self.score("clean"), "qualified")
        self.decide("retire", "--actor", "owner")
        self.assertIn("owner-excluded", self.decide("retest", code=1)["error"]["message"])
        self.assertTrue(next(r for r in self.rows() if r["owner_excluded"])["state"] == "retired")
        self.decide("retest", "--actor", "owner")
        attempt = self.assign("scope")["attempt_id"]
        self.assertEqual(self.assess(attempt, "pass", "--guardrail-breach")["state"], "retired")
        self.decide("retest", "--actor", "tech-lead")

    def test_active_decisions_resolve_attempt_and_expiry_without_demotion(self):
        self.call("config", "route", "--harness", "codex", "--route", "secondary")
        attempt = self.assign("a", "--route", "secondary")["attempt_id"]
        assessment = self.assess(attempt, "pass")["assessment_id"]
        flags = ("--attempt-id", attempt, "--reason", "reviewed scope")
        self.call("ledger", "decide", "--action", "promote-primary", "--actor", "owner", *flags)
        expiry = "2026-01-02T03:00:00+03:00"
        cooldown = ("ledger", "decide", "--action", "cooldown", "--actor", "tech-lead")
        self.assertIn("--expires-at", self.call(*cooldown, *flags, code=2)["error"]["message"])
        self.call(*cooldown, "--expires-at", expiry, *flags)
        grant = ("ledger", "decide", "--action", "approve-grant", "--reason", "approved")
        result = self.call(*grant, "--target", "read:fixture", "--expires-at", expiry, "--actor", "tech-lead", code=2)
        self.assertIn("requires --actor owner", result["error"]["message"])
        self.assertIn("--expires-at", self.call(*grant, "--actor", "owner", "--target", "read:fixture", code=2)["error"]["message"])
        self.assertIn("--target", self.call(*grant, "--actor", "owner", "--expires-at", expiry, code=2)["error"]["message"])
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
        for model in ("old-first", "old-second"):
            self.assign(model, "--model", model, "--harness", "agy")
        self.call("config", "route", "--harness", "agy", "--route", "gateway")
        self.call("ledger", "matrix", "--refresh")
        with closing(sqlite3.connect(self.path)) as db, db:
            for n in range(250):
                agent = db.execute("INSERT INTO agents(harness,route,model,effort) VALUES ('agy','gateway',?,'default')",
                                   (f"{n}-" + "\u03a9" * 150,)).lastrowid
                db.execute("INSERT INTO bindings(agent_id,role) VALUES (?,'investigation')", (agent,))
        self.decide("promote-primary", "--actor", "owner", "--route", "default", "--effort", "default")
        self.score("first")
        self.score("unrelated")
        self.assign("open", "--model", "active")
        self.assign("trial", "--model", "trial")
        self.decide("retest", "--model", "trial")
        all_rows = self.rows()
        full = self.matrix.read_bytes()
        self.assertLessEqual(len(full), 6000)
        self.assertTrue(full.startswith(b"# Routing Matrix"))
        for marker in (b"example", b"active", b"trial", b"Additional rows:"):
            self.assertIn(marker, full)
        footer = "2 rows hidden on other routes. Use --all-routes.\n"
        self.assertTrue(full.endswith(footer.encode()))
        self.assertEqual(len(all_rows), 253)
        filtered = self.call("ledger", "matrix", "--role", "code-review")
        self.assertEqual(len(filtered["rows"]), 3)
        self.assertNotIn("investigation", filtered["markdown"])
        self.assertEqual(self.matrix.read_bytes(), full)
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(main(["ledger", "matrix", "--home", str(self.home), "--color", "never"]), 0)
        self.assertEqual(out.getvalue(), full.decode())

    def test_failed_matrix_replace_rolls_back_assessment_and_decision(self):
        attempt = self.assign("a")["attempt_id"]
        self.call("ledger", "matrix", "--refresh")
        previous = self.matrix.read_bytes()
        with patch("os.replace", side_effect=PermissionError("busy matrix")):
            self.assess(attempt, "pass", code=1)
            self.assertIn("busy matrix", self.decide("promote-primary", "--actor", "owner", code=1)["error"]["message"])
        self.assertEqual(len(self.call("ledger", "open")["assignments"]), 1)
        self.assertEqual(self.matrix.read_bytes(), previous)
        self.assertEqual(self.rows()[0]["state"], "untested")
        self.assertEqual(self.assess(attempt, "pass")["state"], "trial")

    def test_commit_failure_restores_matrix_with_original_permission_bits(self):
        class FailingCommit(sqlite3.Connection):
            def commit(self):
                raise sqlite3.OperationalError("fixture commit failure")

        attempt = self.assign("a")["attempt_id"]
        self.call("ledger", "matrix", "--refresh")
        previous = self.matrix.read_bytes()
        mode = stat.S_IMODE(self.matrix.stat().st_mode)
        connect = sqlite3.connect
        with patch.object(sqlite3, "connect", side_effect=lambda *a, **kw: connect(*a, factory=FailingCommit, **kw)), \
                patch.object(ledger.paths, "atomic_file", wraps=ledger.paths.atomic_file) as write:
            self.assertIn("fixture commit failure", self.assess(attempt, "pass", code=1)["error"]["message"])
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
        self.seed_permission_baseline("codex")
        self.call("ledger", "matrix", "--refresh")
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
