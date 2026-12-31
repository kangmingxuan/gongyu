import io
import sqlite3
import subprocess
from contextlib import closing, redirect_stderr, redirect_stdout
from hashlib import sha256
from unittest.mock import Mock, patch

from gongyu import harnesses, ledger
from gongyu.cli import main
from gongyu.harnesses import probe_version
from tests import HostCase


class LedgerV2Tests(HostCase):
    def test_kimi_ledger_worker_lifecycle(self):
        selector = ("--harness", "kimi", "--route", "default", "--model", "worker", "--effort", "default")
        rejected = self.call("lead", "set", *selector, "--actor", "owner", code=1)
        self.assertEqual(rejected["error"]["code"], "invalid_state")
        self.assertIn("Kimi is worker-only", rejected["error"]["message"])
        self.assertEqual(list(self.home.iterdir()), [])

        settings = self.call("harness", "set", "--harness", "kimi", "--capability", "browser")["settings"]
        self.assertEqual(settings["capabilities"], ["browser"])
        with patch.object(harnesses, "probe_version", return_value="2.10.0") as probe:
            assigned = self.assign("kimi-attempt", "--harness", "kimi")["assignment"]
            acceptance = self.call("acceptance", "add", "--harness", "kimi",
                                   "--launch-mode", "worker", "--result", "pass", "--report", "drill.md")["acceptance"]
            self.assertEqual([call.args for call in probe.call_args_list], [("kimi",), ("kimi",)])
        self.assertEqual((assigned["harness"], assigned["harness_version"]), ("kimi", "2.10.0"))
        self.assertEqual(self.call("acceptance", "list", "--harness", "kimi")["acceptances"], [acceptance])
        self.assess("kimi-attempt")
        self.decide("cooldown", "--scope", "agent", "--expires-in", "1h", *selector)
        rows = self.call("matrix", "--capability", "browser")["rows"]
        self.assertEqual([row["harness"] for row in rows], ["kimi"])
        self.assertEqual(self.remove("--harness", "kimi", "--actor", "owner")["agent"]["harness"], "kimi")
        self.assertFalse(self.call("matrix")["rows"])

    def test_config_show_reports_worker_launch_guards_and_lead_eligibility(self):
        rows = self.call("harness", "list")["harnesses"]
        expected = {
            "claude": (True, True, True),
            "agy": (True, False, False),
            "codex": (True, False, False),
            "copilot": (True, True, True),
            "kimi": (False, False, False),
        }
        self.assertEqual({row["harness"]: (
            row["can_lead"], row["launch_guards"]["nested_delegation"], row["launch_guards"]["hc_lifecycle"]
        ) for row in rows}, expected)

    def test_config_lead_requires_owner_harness_model_effort_and_receipt(self):
        lead = ("--harness", "codex", "--route", "private-route", "--model", "example", "--effort", "high")
        self.assertEqual(self.call("lead", "list")["leads"], [])
        for flags in (lead, (*lead, "--actor", "worker"), ("--clear",), ("--actor", "owner"),
                      (*lead[:-2], "--actor", "owner"),
                      (*lead, "--actor", "owner", "--clear")):
            with self.subTest(flags=flags):
                report = self.call("lead", "set", *flags, code=2)
                self.assertEqual(report["error"]["code"], "invalid_usage")
        self.assertEqual(self.call("lead", "set", *lead, "--actor", "owner", code=1)["error"]["code"],
                         "invalid_state")
        self.assertEqual(self.call("lead", "remove", "--harness", "codex", "--actor", "owner",
                                   code=1)["error"]["code"], "invalid_state")
        self.assertEqual(list(self.home.iterdir()), [])
        self.call("apply")
        self.call("lead", "set", *lead, "--actor", "owner", "--harness", "agy", code=1)
        self.call("harness", "set", "--harness", "codex", "--route", "private-route")
        expected = dict(harness="codex", route="private-route", model="example", effort="high")
        self.assertEqual(self.call("lead", "set", *lead, "--actor", "owner")["leads"], [expected])
        self.set_lead(route="private-route", effort="high")
        with ledger.read_database(self.db_path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM leads").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM agents").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM bindings").fetchone()[0], 0)
        self.assertEqual(self.call("lead", "list")["leads"], [expected])
        removed = self.remove("--actor", "owner", "--model", "example", "--route", "private-route",
                              "--effort", "high", code=1)
        self.assertEqual(removed["error"]["code"], "removal_blocked")
        self.call("harness", "set", "--harness", "codex", "--route", "default")
        replacement = self.set_lead(model="replacement")["leads"]
        self.assertEqual(self.call("lead", "list")["leads"], replacement)
        self.assertEqual(self.call("lead", "remove", "--harness", "codex", "--actor", "owner")["leads"], [])
        self.assertEqual(self.call("lead", "list")["leads"], [])
        with ledger.read_database(self.db_path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM agents").fetchone()[0], 2)

    def setUp(self):
        super().setUp()
        self.local = self.home / ".agents/local"
        self.db_path = self.local / "ledger.db"

    def assign(self, task, *flags, code=0):
        return self.call("assign", "--task-id", task, "--attempt-id", task,
                         "--role", "implementation", "--harness", "codex", "--model", "worker",
                         "--effort", "default", "--trust-level", "trusted", *flags, code=code)

    def decide(self, action, *flags, code=0):
        actor = () if "--actor" in flags else ("--actor", "tech-lead")
        commands = {
            "approve-grant": ("grant", "add"),
            "cooldown": ("cooldown", "add"),
            "promote-primary": ("binding", "promote"),
            "grant revoke": ("grant", "revoke"),
            "cooldown revoke": ("cooldown", "revoke"),
        }
        return self.call(*commands.get(action, ("binding", action)), "--reason", "test decision", *actor, *flags, code=code)

    def assess(self, task, *flags, code=0):
        return self.call("assess", "--attempt-id", task, "--outcome", "pass",
                         "--scope-clean", "true", *flags, code=code)

    def test_assign_probes_once_before_the_ledger_write(self):
        def capture(argv):
            self.assertEqual(argv, [str(self.root / "bin/codex"), "--version"])
            if self.db_path.exists():
                with closing(sqlite3.connect(self.db_path, timeout=0)) as db:
                    db.execute("BEGIN IMMEDIATE")
                    db.rollback()
            else:
                self.assertEqual(list(self.home.iterdir()), [])
            return 0, b"codex-cli 0.177.4\n"

        with (patch.object(harnesses, "probe_version", wraps=probe_version),
              patch.object(harnesses, "resolve_executable", return_value=str(self.root / "bin/codex")) as resolve,
              patch.object(harnesses, "capture_version", side_effect=capture) as run):
            original = self.assign("fresh")["assignment"]
            self.assertEqual(original["harness_version"], "0.177.4")
            run.assert_called_once()
            resolve.assert_called_once_with("codex")
            run.reset_mock()
            resolve.reset_mock()
            self.assertEqual(self.assign("fresh")["assignment"], original)
            run.assert_not_called()
            resolve.assert_not_called()
            self.assertEqual(self.assign("existing")["assignment"]["harness_version"], "0.177.4")
            run.assert_called_once()
            resolve.assert_called_once_with("codex")

    def test_assign_explicit_version_skips_probe_and_blank_is_invalid(self):
        with patch.object(harnesses, "probe_version") as probe:
            for value in ("", " \t "):
                with self.subTest(value=value):
                    error = self.assign("blank", "--harness-version", value, code=2)["error"]
                    self.assertEqual(error["code"], "invalid_usage")
                    self.assertIn("--harness-version", error["message"])
                    self.assertEqual(list(self.home.iterdir()), [])
            assignment = self.assign("explicit", "--harness-version", " codex release 0.1 ")["assignment"]
            self.assertEqual(assignment["harness_version"], " codex release 0.1 ")
            self.assertEqual(self.assign("explicit")["assignment"], assignment)
            self.assertEqual(self.assign("explicit", "--harness-version", "", code=2)["error"]["code"], "invalid_usage")
            probe.assert_not_called()

    def test_assign_without_attempt_id_does_not_read_for_replay(self):
        self.assign("seed", "--harness-version", "0.177.4")
        with patch.object(ledger, "read_database", wraps=ledger.read_database) as read:
            report = self.call("assign", "--task-id", "new", "--role", "implementation",
                               "--harness", "codex", "--model", "worker", "--effort", "default",
                               "--trust-level", "trusted")
            read.assert_not_called()
        self.assertEqual(report["assignment"]["harness_version"], "0.177.4")

    def test_assign_probe_failures_leave_files_and_events_untouched(self):
        executable = str(self.root / "bin/codex")
        cases = (
            (None, Mock(), "not found"),
            (executable, Mock(return_value=(7, b"codex-cli 0.177.4\n")), "exit status 7"),
            (executable, Mock(side_effect=subprocess.TimeoutExpired([executable, "--version"], 5)), "timed out"),
            (executable, Mock(return_value=(0, b"other-cli 0.177.4\n")), "unrecognized"),
            (executable, Mock(side_effect=OSError("cannot start")), "could not run"),
        )
        for existing_ledger in (False, True):
            if existing_ledger:
                self.assign("seed", "--harness-version", "0.177.4")
            before = {path: path.read_bytes() if path.is_file() else None for path in self.home.rglob("*")}
            for path, capture, cause in cases:
                with (self.subTest(existing_ledger=existing_ledger, cause=cause),
                      patch.object(harnesses, "probe_version", wraps=probe_version),
                      patch.object(harnesses, "resolve_executable", return_value=path),
                      patch.object(harnesses, "capture_version", capture)):
                    error = self.assign("probe-failed", code=1)["error"]
                    self.assertEqual(error["code"], "invalid_state")
                    self.assertIn("codex", error["message"])
                    self.assertIn(cause, error["message"])
                    self.assertIn("--harness-version", error["hint"])
                    self.assertEqual({p: p.read_bytes() if p.is_file() else None for p in self.home.rglob("*")}, before)
                    if existing_ledger:
                        with ledger.read_database(self.db_path) as db:
                            self.assertEqual(db.execute("SELECT COUNT(*) FROM events").fetchone()[0], 1)

    def remove(self, *flags, code=0):
        return self.call("agent", "remove", "--harness", "codex", "--route", "default",
                         "--model", "worker", "--effort", "default", "--reason", "retired",
                         *flags, code=code)

    def test_missing_reads_leave_home_untouched(self):
        before = list(self.home.iterdir())
        self.assertEqual(len(self.call("role", "list")["roles"]), 8)
        capabilities = self.call("capability", "list")["capabilities"]
        self.assertCountEqual([row["name"] for row in capabilities], ledger.BUILTIN_CAPABILITIES)
        self.call("harness", "list")
        self.call("matrix", "--capability", "browser")
        self.call("status")
        self.call("log")
        self.assertEqual(list(self.home.iterdir()), before)

    def test_worker_notes_match_exact_assignment_and_refresh_on_replay(self):
        set_note = ("note", "set", "--harness", "codex")
        self.call(*set_note, "--note", "Read the diff")
        model = ("--model", "worker.preview")
        self.call(*set_note, *model, "--note", "Check the exit status")
        self.call("note", "set", "--harness", "kimi", *model, "--note", "Other harness")
        first = self.assign("first", *model)
        self.call("harness", "set", "--harness", "codex", "--route", "edge")
        second = self.assign("second", *model, "--route", "edge", "--effort", "high", "--role", "code-review")
        different = self.assign("different", "--model", "Worker.preview")
        self.assertEqual([row["note"] for row in first["notes"]], ["Read the diff", "Check the exit status"])
        self.assertIsNone(first["notes"][0]["model"])
        self.assertEqual(first["notes"], second["notes"])
        self.assertEqual(different["notes"], first["notes"][:1])
        with patch.object(ledger, "validate_identity"):
            legacy = self.assign("literal", "--model", " worker.preview ")
        self.assertEqual(legacy["notes"], first["notes"][:1])
        without_notes = self.assign("without-notes", "--harness", "claude", *model)
        self.assertEqual(without_notes["notes"], [])
        self.assertNotIn("notes", self.call("matrix"))
        self.assertFalse((self.local / "matrix.md").exists())

        before = self.call("log")
        changed = self.call(*set_note, *model, "--note", "Check the exit status again")
        self.assertTrue(changed["known_model"])
        replay = self.assign("first", *model)
        self.assertEqual(replay["assignment"], first["assignment"])
        self.assertEqual(replay["notes"], [first["notes"][0], changed["note"]])
        self.assertEqual(self.call("log"), before)
        opened = self.call("status")["assignments"]
        self.assertEqual([row["notes"] for row in opened],
                         [replay["notes"], replay["notes"], different["notes"], different["notes"], []])
        listing = self.call("note", "list", "--harness", "codex")
        self.assertEqual(listing["notes"], replay["notes"])

        clear = ("note", "remove", "--harness", "codex", *model)
        self.assertTrue(self.call(*clear)["removed"])
        self.assertFalse(self.call(*clear)["removed"])
        self.assertEqual(self.assign("first", *model)["notes"], first["notes"][:1])
        with patch.object(ledger, "validate_identity"):
            literal = self.call(*set_note, "--model", " worker.preview ", "--note", "Check exact ID")
        self.assertTrue(literal["known_model"])
        self.call(*set_note, "--model", " worker.preview ", "--note", "Check exact ID", code=2)
        self.assertEqual(self.assign("literal", "--model", " worker.preview ")["notes"],
                         [first["notes"][0], literal["note"]])
        self.assertTrue(self.call("note", "remove", "--harness", "codex",
                                  "--model", " worker.preview ")["removed"])

    def test_worker_notes_existing_v2_reads_are_zero_write_until_upgrade(self):
        self.assertEqual(self.call("note", "list")["notes"], [])
        self.assertFalse(self.call("note", "remove", "--harness", "codex")["removed"])
        self.assertEqual(list(self.home.iterdir()), [])
        with patch.object(ledger, "migrate_leads"):
            self.assign("before-upgrade")
        self.seed_permission_baseline("codex")
        with closing(sqlite3.connect(self.db_path)) as db, db:
            db.execute("DROP TABLE IF EXISTS worker_notes")
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 2)

        def snapshot():
            return {p: (p.stat().st_mtime_ns, sha256(p.read_bytes()).hexdigest() if p.is_file() else None)
                    for p in self.home.rglob("*")}

        before = snapshot()
        self.assertEqual(self.call("status")["assignments"][0]["notes"], [])
        self.assertEqual(self.call("note", "list")["notes"], [])
        self.call("matrix")
        self.call("harness", "list")
        self.assertEqual(snapshot(), before)
        scope = ("--harnesses", "codex", "--runtime", "none")
        self.assertTrue(self.call("doctor", *scope)["ledger"]["valid"])
        self.assertEqual(snapshot(), before)
        self.call("apply", "--dry-run", *scope)
        self.assertEqual(snapshot(), before)

        self.call("harness", "set", "--harness", "codex", "--route", "edge")
        with ledger.read_database(self.db_path) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 3)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_notes").fetchone()[0], 0)
        note = self.call("note", "set", "--harness", "codex", "--note", "Check test output")["note"]
        self.assertEqual(self.call("status")["assignments"][0]["notes"], [note])

    def test_apply_upgrades_worker_notes_on_existing_v2_database(self):
        scope = ("--harnesses", "codex", "--runtime", "none")
        with patch.object(ledger, "migrate_leads"):
            self.call("apply", *scope)
            self.assign("before-upgrade")
        with closing(sqlite3.connect(self.db_path)) as db, db:
            db.execute("DROP TABLE worker_notes")

        self.call("apply", *scope)

        with ledger.read_database(self.db_path) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 3)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_notes").fetchone()[0], 0)
        opened = self.call("status")["assignments"]
        self.assertEqual([(row["attempt_id"], row["notes"]) for row in opened], [("before-upgrade", [])])

    def test_worker_note_input_validation_and_unknown_model_hint(self):
        set_note = ("note", "set", "--harness", "codex")
        for value, extra, message in (
            ("password=fixture-sensitive", (), "Remove the credential from --note"),
            ("x" * 501, (), "500"),
            ("Check\x00tests", (), "--note must be text without NUL characters"),
            (" ", (), "--note must contain text"),
            ("Check tests", ("--model", ""), "--model must contain text"),
            ("Check tests", ("--model", " "), "--model must contain text"),
        ):
            with self.subTest(message=message, extra=extra):
                report = self.call(*set_note, "--note", value, *extra, code=2)
                self.assertIn(message, report["error"]["message"])
                self.assertNotIn("fixture-sensitive", str(report))
        self.call("note", "remove", "--harness", "codex", "--model", "", code=2)
        self.assertEqual(list(self.home.iterdir()), [])

        self.assertTrue(self.call(*set_note, "--note", "x" * 500)["known_model"])
        self.assign("known", "--model", "worker.preview")
        self.assign("other", "--harness", "kimi", "--model", "worker.prevew")
        unknown = self.call(*set_note, "--model", "worker.prevew", "--note", "Check tests")
        self.assertFalse(unknown["known_model"])
        self.assertEqual(unknown["suggestion"], "worker.preview")
        self.assertIn(unknown["note"], self.call("note", "list")["notes"])

    def test_schema_guard_including_apply_with_existing_matrix(self):
        matrix = self.put(".agents/local/matrix.md", "keep the existing matrix\n")
        for application, version in ((0x474F4E47, 1), (42, 2), (0x474F4E47, 4)):
            with self.subTest(application=application, version=version):
                with closing(sqlite3.connect(self.db_path)) as db:
                    db.executescript(f"PRAGMA application_id={application}; PRAGMA user_version={version};")
                before = self.db_path.read_bytes()
                for flags in (("status",), ("harness", "list"), ("matrix", "--refresh"),
                              ("harness", "set", "--harness", "codex", "--route", "edge")):
                    error = self.call(*flags, code=1)["error"]
                    self.assertEqual(error["code"], "unsupported_schema")
                    self.assertIn(str(self.db_path), error["message"])
                    self.assertIn("convert", error["message"].lower())
                    self.assertIn("Upgrade from 0.12", error["hint"])
                for flags in (("--check",), ()):
                    issues = self.call("apply", *flags, code=1)["issues"]
                    self.assertIn("unsupported schema", " ".join(issues))
                self.assertEqual(self.db_path.read_bytes(), before)
                self.assertEqual(matrix.read_bytes(), b"keep the existing matrix\n")
                self.assertFalse((self.home / ".agents/gongyu.json").exists())

    def test_writer_sqlite_floor_keeps_reads_and_refuses_mutations(self):
        with patch.object(sqlite3, "sqlite_version_info", (3, 26, 0)):
            self.call("role", "list")
            error = self.assign("one", code=1)["error"]
            self.assertEqual(error["code"], "unsupported_sqlite")
            self.assertIn("3.27", error["message"])
            self.assertIn("3.27", " ".join(self.call("apply", code=1)["issues"]))
            self.assertEqual(list(self.home.iterdir()), [])
        self.assign("one")
        with patch.object(sqlite3, "sqlite_version_info", (3, 26, 0)):
            self.assertEqual(self.call("status")["assignments"][0]["attempt_id"], "one")
            self.assertEqual(self.assess("one", code=1)["error"]["code"], "unsupported_sqlite")
        self.assertEqual(self.call("status")["assignments"][0]["attempt_id"], "one")

    def test_owner_decision_uses_configured_route_and_requires_effort_to_create(self):
        self.call("harness", "set", "--harness", "codex", "--route", "shared")
        self.assign("high", "--effort", "high")
        key = ("--harness", "codex", "--model", "worker", "--role", "implementation", "--actor", "owner")
        for action in ("retire", "promote-primary"):
            error = self.decide(action, *key, code=2)["error"]
            self.assertEqual(error["code"], "invalid_usage")
            self.assertIn("--effort", error["message"])
        self.assertEqual(len(self.call("matrix")["rows"]), 1)
        receipt = self.decide("retire", *key, "--effort", "high")
        self.assertEqual(receipt["binding"]["route"], "shared")
        self.assertFalse(receipt["binding_created"])
        self.assertTrue(self.call("matrix")["rows"][0]["owner_excluded"])
        self.assign("default")
        default = self.decide("retire", *key)
        self.assertEqual(default["binding"]["effort"], "default")
        self.assertEqual(default["binding"]["route"], "shared")
        self.assertFalse(default["binding_created"])
        created = self.decide("promote-primary", *key, "--model", "new", "--route", "shared", "--effort", "default")
        self.assertEqual(created["binding"]["route"], "shared")
        self.assertTrue(created["binding_created"])

    def test_owner_decision_requires_route_to_create_after_default_changes(self):
        self.call("harness", "set", "--harness", "codex", "--route", "old")
        self.assign("high", "--effort", "high")
        self.call("harness", "set", "--harness", "codex", "--route", "new")
        key = ("--harness", "codex", "--model", "worker", "--role", "implementation",
               "--actor", "owner", "--effort", "high")
        before = self.call("matrix")["rows"]
        error = self.decide("promote-primary", *key, code=2)["error"]
        self.assertEqual(error["code"], "invalid_usage")
        self.assertIn("--route", error["message"])
        self.assertEqual(self.call("matrix")["rows"], before)
        result = self.decide("promote-primary", *key, "--route", "old")
        self.assertFalse(result["binding_created"])
        self.assertEqual(result["binding"]["route"], "old")
        created = self.decide("promote-primary", *key, "--route", "new")
        self.assertTrue(created["binding_created"])
        self.assertEqual(created["binding"]["route"], "new")

    def test_failed_new_identity_leaves_no_files_and_normalizes_route(self):
        flags = ("assign", "--task-id", "task", "--role", "implementation", "--trust-level", "trusted",
                 "--harness", "codex", "--model", "worker")
        for extra in ((), ("--effort", ""), ("--effort", "unspecified"),
                      ("--effort", "default", "--role", "implementatio")):
            self.call(*flags, *extra, code=2)
            self.assertEqual(list(self.home.iterdir()), [])
        self.call("harness", "set", "--harness", "codex", "--route", "shared")
        receipt = self.assign("explicit", "--route", " Shared ")["assignment"]
        self.assertEqual(receipt["route"], "shared")
        self.call("harness", "set", "--harness", "codex", "--route", " Configured ")
        self.assertEqual(self.assign("configured")["assignment"]["route"], "configured")
        self.assertEqual(self.assign("explicit")["assignment"], receipt)

    def test_config_default_exact_replay_and_capability_intersection(self):
        self.call("harness", "set", "--harness", "codex", "--route", "edge")
        first = self.assign("first")["assignment"]
        self.assertEqual(first["route"], "edge")
        self.call("harness", "set", "--harness", "codex", "--route", "other")
        self.assertEqual(self.assign("first")["assignment"], first)
        self.assertEqual(self.assign("second")["assignment"]["route"], "other")
        self.call("harness", "set", "--harness", "codex", "--capability", "browser", "--capability", "image-input")
        self.assertEqual([row["route"] for row in self.call("matrix", "--capability", "browser",
                                                           "--capability", "image-input")["rows"]], ["other"])
        self.call("harness", "set", "--harness", "codex", "--capability", "browser", "--capability", "missing", code=2)
        self.assertEqual(len(self.call("matrix", "--capability", "web-search")["rows"]), 0)
        self.assertEqual(len(self.call("matrix", "--capability", "image-input")["rows"]), 1)
        self.assertEqual(self.assign("bad", "--role", "implementatio", code=2)["error"]["code"], "unknown_role")
        self.assign("bad", "--effort", "unspecified", code=2)
        self.call("assign", "--task-id", "bad", "--role", "implementation",
                  "--harness", "codex", "--model", "worker", "--trust-level", "trusted", code=2)

    def test_pool_and_agent_cooldowns_apply_once_by_scope(self):
        pool = ("--scope", "pool", "--expires-in", "2h")
        self.decide("cooldown", *pool, "--route", "default", code=2)
        self.decide("cooldown", *pool, "--route", "edge", "--harness", "codex", code=2)
        agent_scope = ("--scope", "agent", "--expires-in", "2h")
        agent_key = ("--harness", "agy", "--model", "worker", "--route", "default", "--effort", "default")
        for args in ((*pool, *agent_key), (*pool, "--route", "edge", "--attempt-id", "bad"),
                     (*agent_scope, *agent_key, "--role", "lead"), (*agent_scope, *agent_key[:-2])):
            self.decide("cooldown", *args, code=2)
        default = self.decide("cooldown", *pool, "--route", "default", "--harness", "codex")
        self.decide("cooldown", *pool, "--route", "edge")
        for task, harness, route in (("a", "codex", "default"), ("b", "agy", "default"),
                                     ("c", "codex", "edge"), ("d", "agy", "edge")):
            self.call("harness", "set", "--harness", harness, "--route", route)
            self.assign(task, "--harness", harness, "--route", route)
        agent = self.decide("cooldown", *agent_scope, *agent_key)
        self.assign("new-role", "--harness", "agy", "--role", "lead")
        self.assertTrue(all(row["cooldown"] for row in self.call("matrix", "--all-routes")["rows"]))
        for subcommand in ("status", "log"):
            self.assertCountEqual([row["scope"] for row in self.call(subcommand)["decisions"]],
                                  ["agent", "pool", "pool"])
        for record in (default, agent):
            self.decide("cooldown revoke", "--decision-id", record["decision_id"])
            self.decide("cooldown revoke", "--decision-id", record["decision_id"], code=1)
        self.assertEqual({(r["harness"], r["route"]): r["cooldown"]
                          for r in self.call("matrix", "--all-routes")["rows"]},
                         {(h, r): r == "edge" for h in ("codex", "agy") for r in ("default", "edge")})

    def test_corrections_and_authority(self):
        self.assign("one")
        score = self.assess("one", "--assessor", "Independent reviewer")["assessment_id"]
        self.assign("two")
        self.assess("two", "--supersedes", score, code=1)
        self.call("assign", "--task-id", "one", "--attempt-id", "different",
                  "--harness", "codex", "--model", "other", "--effort", "default",
                  "--role", "implementation", "--trust-level", "trusted")
        self.assess("different", "--supersedes", score, code=1)
        retry = ("assign", "--task-id", "one", "--harness", "codex", "--model", "worker",
                 "--effort", "default", "--trust-level", "trusted")
        self.call(*retry, "--attempt-id", "cross-role", "--role", "lead")
        self.assess("cross-role", "--supersedes", score, code=1)
        self.call(*retry, "--attempt-id", "same-binding", "--role", "implementation")
        replacement = self.assess("same-binding", "--supersedes", score)["assessment_id"]
        breach = self.assess("one", "--guardrail-breach")["assessment_id"]
        self.assess("one", "--supersedes", breach, code=1)
        self.assess("one", "--assessor", " ", code=2)
        self.decide("approve-grant", "--target", "exact", "--expires-in", "1h", code=2)
        self.decide("approve-grant", "--actor", "owner", "--target", "*", "--expires-in", "1h", code=2)
        grant = self.decide("approve-grant", "--actor", "owner", "--target", "exact", "--expires-in", "1h",
                            "--evidence-ids", f"{breach},{replacement},{breach}")
        for subcommand in ("status", "log"):
            self.assertEqual(self.call(subcommand)["decisions"][0]["evidence_ids"],
                             [breach, replacement, breach])
        self.decide("cooldown revoke", "--decision-id", breach, code=1)
        self.decide("grant revoke", "--decision-id", grant["decision_id"])

    def test_remove_refusals_archive_and_monotonic_event_ids(self):
        self.assign("one")
        self.remove(code=2)
        self.remove("--actor", "owner", code=1)
        score = self.assess("one")["assessment_id"]
        with closing(sqlite3.connect(self.db_path)) as db, db:
            db.execute("INSERT INTO leads VALUES ('codex',1,'now')")
        self.remove("--actor", "owner", code=1)
        with closing(sqlite3.connect(self.db_path)) as db, db:
            db.execute("DELETE FROM leads")
        self.decide("promote-primary", "--attempt-id", "one", "--actor", "owner")
        before = max(row["event_id"] for row in self.call("log")["transitions"])
        archived = self.remove("--actor", "owner")
        self.assertEqual(self.call("matrix")["rows"], [])
        with closing(sqlite3.connect(archived["archive"])) as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone(), ("ok",))
            self.assertEqual(db.execute("SELECT count(*) FROM assessments WHERE event_id=?", (score,)).fetchone(), (1,))
        self.assign("new")
        self.assertGreater(self.call("log")["assignments"][0]["event_id"], before)

    def test_remove_agent_on_existing_v2_database_without_worker_notes(self):
        self.assign("one")
        score = self.assess("one")["assessment_id"]
        with closing(sqlite3.connect(self.db_path)) as db, db:
            db.execute("DROP TABLE worker_notes")

        removed = self.remove("--actor", "owner")

        with ledger.read_database(self.db_path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM agents").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_notes").fetchone()[0], 0)
        with closing(sqlite3.connect(removed["archive"])) as archive:
            self.assertFalse(ledger.has_worker_notes(archive))
            self.assertEqual(archive.execute("SELECT COUNT(*) FROM assessments WHERE event_id=?", (score,)).fetchone()[0], 1)

    def test_removal_lists_surviving_evidence(self):
        self.assign("one")
        score = self.assess("one")["assessment_id"]
        grant = self.decide("approve-grant", "--actor", "owner", "--target", "exact", "--expires-in", "1h",
                            "--evidence-ids", str(score))
        error = self.remove("--actor", "owner", code=1)["error"]
        self.assertIn(str(grant["decision_id"]), error["message"])
        self.assertIn(str(score), error["message"])
        self.assertFalse((self.local / "archive").exists())

    def test_remove_agent_keeps_notes_until_last_matching_agent(self):
        self.assign("first")
        self.call("harness", "set", "--harness", "codex", "--route", "edge")
        self.assign("shared", "--effort", "high", "--route", "edge")
        self.assign("other", "--harness", "kimi")
        self.assess("first")
        self.assess("shared")
        set_note = ("note", "set", "--harness")
        common = self.call(*set_note, "codex", "--note", "Harness check")["note"]
        shared = self.call(*set_note, "codex", "--model", "worker", "--note", "Model check")["note"]
        other = self.call(*set_note, "kimi", "--model", "worker", "--note", "Another harness")["note"]
        matrix = self.local / "matrix.md"
        self.assertNotIn(b"Model check", matrix.read_bytes())
        self.remove("--actor", "owner")
        self.assertEqual(self.call("note", "list")["notes"], [common, shared, other])
        removed = self.remove("--actor", "owner", "--route", "edge", "--effort", "high")
        self.assertEqual(self.call("note", "list")["notes"], [common, other])
        with closing(sqlite3.connect(removed["archive"])) as snapshot:
            self.assertEqual(snapshot.execute("SELECT note FROM worker_notes WHERE harness='codex' AND model='worker'")
                             .fetchone(), ("Model check",))

    def test_schema_constraints_and_payload_totality(self):
        self.assign("one")
        with closing(sqlite3.connect(self.db_path)) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertEqual(len(tables - {"sqlite_sequence"}), 16)
            self.assertIn("workers", tables)
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("INSERT INTO bindings(agent_id,role) VALUES (1,'missing')")
            db.execute("INSERT INTO harness_settings(harness,updated_at) VALUES ('codex','now')")
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("INSERT INTO harness_capabilities VALUES ('codex','missing')")
        write = ledger.write_report

        def orphan(db, *args):
            report = write(db, *args)
            db.execute("INSERT INTO events(kind,created_at) VALUES ('decision','now')")
            return report

        with patch.object(ledger, "write_report", side_effect=orphan):
            error = self.assign("two", code=1)["error"]
        self.assertEqual(error["code"], "invalid_ledger")
        self.assertEqual([a["attempt_id"] for a in self.call("status")["assignments"]], ["one"])
        self.assign("two", "--complexity", "high", code=2)
        self.assign("two", "--capabilities", "browser", code=2)

    def test_removal_captures_wal_and_keeps_shared_pool(self):
        self.assign("one")
        self.assess("one")
        with closing(sqlite3.connect(self.db_path)) as reader:
            reader.execute("BEGIN")
            reader.execute("SELECT * FROM events").fetchall()
            binding = self.decide("cooldown", "--attempt-id", "one", "--expires-in", "1h")["decision_id"]
            revoke = self.decide("cooldown revoke", "--decision-id", binding)["decision_id"]
            pool = self.decide("cooldown", "--scope", "pool", "--route", "default", "--harness", "codex",
                               "--expires-in", "1h")["decision_id"]
            report = self.remove("--actor", "owner")
        with closing(sqlite3.connect(report["archive"])) as snapshot:
            self.assertEqual([row[0] for row in snapshot.execute("SELECT event_id FROM decisions ORDER BY event_id")],
                             [binding, revoke, pool])
        self.assertEqual([row["decision_id"] for row in self.call("log")["decisions"]], [pool])
        self.assign("later")
        self.assertTrue(self.call("matrix")["rows"][0]["cooldown"])

    def test_correction_demotes_without_reviving_primary(self):
        for attempt in ("one", "two", "three"):
            self.assign(attempt)
            score = self.assess(attempt)["assessment_id"]
        self.decide("promote-primary", "--attempt-id", "three")
        corrected = self.assess("three", "--outcome", "material_failure", "--supersedes", score)
        self.assertEqual(corrected["state"], "trial")
        controls = self.call("log")["decisions"]
        self.assertEqual((controls[0]["action"], controls[0]["actor"]), ("clear-primary", "automatic"))
        repaired = self.assess("three", "--supersedes", corrected["assessment_id"])
        self.assertEqual(repaired["state"], "qualified")
        self.assertFalse(self.call("matrix")["rows"][0]["is_primary"])

    def test_version_drift_compares_decorated_banners_with_bare_versions(self):
        for banner, version in (("2.1.347 (Claude Code)", "2.1.347"),
                                ("GitHub Copilot CLI 1.0.125.", "1.0.125")):
            with self.subTest(banner=banner):
                self.assertFalse(ledger.version_changed(banner, version))
                self.assertFalse(ledger.version_changed(version, banner))
                self.assertTrue(ledger.version_changed(banner, version + "-beta.1"))

    def test_canonical_harness_versions_and_sticky_drift(self):
        for attempt in ("one", "two", "three"):
            self.assign(attempt, "--harness-version", "codex-cli 0.177.4")
            self.assess(attempt)
        self.assign("same", "--harness-version", "0.177.4")
        self.assertFalse(self.call("matrix")["rows"][0]["reverify"])
        self.assign("drift", "--harness-version", "0.178.0")
        self.assign("reverted", "--harness-version", "0.177.4")
        self.assertTrue(self.call("matrix")["rows"][0]["reverify"])

    def test_archive_verification_failure_refuses_removal(self):
        self.assign("one")
        self.assess("one")
        before = self.db_path.read_bytes()
        with patch.object(ledger, "read_database", side_effect=ValueError("snapshot verification failed")):
            error = self.remove("--actor", "owner", code=1)["error"]
        self.assertIn("snapshot verification failed", error["message"])
        self.assertFalse(list((self.local / "archive").glob("*")))
        self.assertEqual(self.db_path.read_bytes(), before)
        self.assertEqual(len(self.call("matrix")["rows"]), 1)

    def test_failed_removal_publication_reports_verified_archive_and_rolls_back(self):
        self.assign("one")
        self.assess("one")
        matrix = self.local / "matrix.md"
        before = matrix.read_bytes()
        with patch("os.replace", side_effect=PermissionError("busy matrix")):
            error = self.remove("--actor", "owner", code=1)["error"]
        archive, = (self.local / "archive").glob("*.db")
        self.assertEqual(error["code"], "io_error")
        self.assertEqual(error["message"], f"busy matrix\nVerified archive: {archive}")
        self.assertEqual(matrix.read_bytes(), before)
        self.assertEqual(len(self.call("matrix")["rows"]), 1)
        with ledger.read_database(archive) as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(db.execute("SELECT count(*) FROM agents").fetchone()[0], 1)

    def test_failed_removal_publication_displays_archive_on_separate_terminal_line(self):
        self.assign("one")
        self.assess("one")
        with patch("os.replace", side_effect=PermissionError("busy matrix\nuntrusted detail")), \
                redirect_stderr(io.StringIO()) as err:
            code = main(["agent", "remove", "--home", str(self.home), "--harness", "codex",
                         "--route", "default", "--model", "worker", "--effort", "default",
                         "--reason", "retired", "--actor", "owner"])
        self.assertEqual(code, 1)
        archive, = (self.local / "archive").glob("*.db")
        lines = err.getvalue().splitlines()
        self.assertEqual(lines[0], r"error: busy matrix\nuntrusted detail")
        self.assertEqual(lines[1], f"Verified archive: {archive}")
        self.assertTrue(lines[2].startswith("hint: "))

    def test_owner_only_and_active_target_guards(self):
        grant = ("--target", "exact", "--expires-in", "1h")
        for extra in ((), ("--actor", "owner", "--target", "*"), ("--actor", "automatic")):
            self.decide("approve-grant", *grant, *extra, code=2)
            self.assertEqual(list(self.home.iterdir()), [])
        self.assign("one")
        retirement = self.decide("retire", "--attempt-id", "one")["decision_id"]
        self.assertEqual(self.decide("cooldown revoke", "--decision-id", retirement, code=1)["error"]["code"], "inactive_decision")
        self.decide("cooldown", "--scope", "binding", "--attempt-id", "one", "--expires-in", "1h",
                    "--role", "implementation", code=2)
        self.assertFalse(self.call("status")["decisions"])

    def test_local_catalog_config_and_filters(self):
        role_flags = ("--definition", "Local", "--verification", "Review")
        cap_flags = ("--description", "Read evidence")
        for cmd, name, builtin, flags in ((("role", "add"), "research", "lead", role_flags),
                                          (("capability", "add"), "evidence", "browser", cap_flags)):
            self.call(*cmd, name, *flags)
            for duplicate in (name, builtin):
                self.assertEqual(self.call(*cmd, duplicate, *flags, code=1)["error"]["code"], "catalog_collision")
            self.call(*cmd, "invalid name", *flags, code=2)
            self.call(*cmd, "bad", *flags[:-1], " ", code=2)
        self.assign("research", "--role", "research")
        self.assign("other", "--harness", "agy")
        filters = ("matrix", "--capability", "browser", "--capability", "evidence")
        self.assertFalse(self.call(*filters)["rows"])
        settings = ("harness", "set", "--harness", "codex")
        self.call(*settings, "--capability", "browser", "--capability", "evidence")
        self.call(*settings, "--capability", "unknown", code=2)
        self.assertEqual([row["role"] for row in self.call(*filters, "--refresh")["rows"]], ["research"])
        matrix = (self.local / "matrix.md").read_text(encoding="utf-8")
        self.assertIn("agy", matrix)
        self.assertIn("research", matrix)
        self.call(*settings, "--capability", "browser")
        self.assertFalse(self.call(*filters)["rows"])
        self.assertEqual(self.call(*settings, "--clear-capabilities")["settings"]["capabilities"], [])
        self.call("harness", "set", "--harness", "unsupported", "--route", "shared", code=2)

    def test_catalog_collisions_block_new_use_but_keep_open_attempts_closable(self):
        role_flags = ("--definition", "Local", "--verification", "Review")
        cap_flags = ("--description", "Local evidence")
        self.call("role", "add", "local-role", *role_flags)
        self.call("capability", "add", "evidence", *cap_flags)
        assignment = self.assign("one", "--role", "local-role")["assignment"]
        self.call("harness", "set", "--harness", "codex", "--capability", "evidence")
        roles = dict(ledger.BUILTIN_ROLES, **{"local-role": ("New", "Verify"), "added": ("Added", "Verify")})
        caps = dict(ledger.BUILTIN_CAPABILITIES, evidence=("Packaged evidence",), newcap=("New capability",))
        with patch.object(ledger, "BUILTIN_ROLES", roles), patch.object(ledger, "BUILTIN_CAPABILITIES", caps):
            before = {p.name: p.read_bytes() for p in self.local.iterdir()}
            existing = {row["name"]: row for row in self.call("role", "list")["roles"]}
            capabilities = {row["name"]: row for row in self.call("capability", "list")["capabilities"]}
            self.assertEqual({p.name: p.read_bytes() for p in self.local.iterdir()}, before)
            self.assertTrue(existing["local-role"]["collision"])
            self.assertEqual(existing["local-role"]["definition"], "Local")
            self.assertTrue(capabilities["evidence"]["collision"])
            self.assertEqual(capabilities["evidence"]["description"], "Local evidence")
            self.assertNotIn("added", existing)
            self.assertNotIn("newcap", capabilities)
            for command, name in ((("role", "list"), "local-role"),
                                  (("capability", "list"), "evidence")):
                with redirect_stdout(io.StringIO()) as out:
                    self.assertEqual(main([*command, "--home", str(self.home), "--color=never"]), 0)
                self.assertIn(f"{name} (local, packaged name collision)", out.getvalue())
            self.assertEqual(self.assign("one", "--role", "local-role")["assignment"], assignment)
            self.assertEqual(self.assess("one")["state"], "trial")
            self.assertFalse(self.call("status")["assignments"])
            self.assertEqual(len(self.call("matrix", "--refresh", "--capability", "evidence")["rows"]), 1)
            self.decide("promote-primary", "--actor", "owner", "--harness", "codex",
                        "--model", "worker", "--role", "local-role")
            errors = [
                self.assign("new", "--role", "local-role", code=1)["error"],
                self.decide("retire", "--actor", "owner", "--harness", "codex", "--model", "other",
                            "--role", "local-role", "--route", "default", "--effort", "default", code=1)["error"],
                self.call("harness", "set", "--harness", "codex", "--capability", "browser", "--capability", "evidence", code=1)["error"],
                self.call("role", "add", "local-role", *role_flags, code=1)["error"],
                self.call("capability", "add", "evidence", *cap_flags, code=1)["error"],
            ]
            self.assertTrue(all(error["code"] == "catalog_collision" for error in errors))
            self.assertEqual(len(self.call("matrix")["rows"]), 1)
            codex = next(row for row in self.call("harness", "list")["harnesses"] if row["harness"] == "codex")
            self.assertEqual(codex["capabilities"], ["evidence"])
            self.assertIn("added", {row["name"] for row in self.call("role", "list")["roles"]})
            self.assertIn("newcap", {row["name"] for row in self.call("capability", "list")["capabilities"]})

    def test_catalog_sync_adds_image_generation_to_existing_v2_database(self):
        previous = {name: value for name, value in ledger.BUILTIN_CAPABILITIES.items() if name != "image-generation"}
        previous["browser"] = ("Navigate and interact with websites.",)
        with patch.object(ledger, "BUILTIN_CAPABILITIES", previous):
            self.call("harness", "set", "--harness", "codex", "--capability", "browser")
        command = ("capability", "list")
        self.assertNotIn("image-generation", {row["name"] for row in self.call(*command)["capabilities"]})

        self.call("matrix", "--refresh")

        capabilities = {row["name"]: row for row in self.call(*command)["capabilities"]}
        self.assertTrue(capabilities["image-generation"]["builtin"])
        self.assertNotEqual(capabilities["browser"]["description"], previous["browser"][0])
        codex = next(row for row in self.call("harness", "list")["harnesses"] if row["harness"] == "codex")
        self.assertEqual(codex["capabilities"], ["browser"])

    def test_apply_syncs_existing_catalog_and_keeps_local_image_generation(self):
        previous = {name: value for name, value in ledger.BUILTIN_CAPABILITIES.items() if name != "image-generation"}
        previous["browser"] = ("Previous browser description.",)
        capability_list = ("capability", "list")
        set_tags = ("harness", "set", "--harness", "codex")
        local = dict(name="image-generation", builtin=False, description="Local image generator")
        with patch.object(ledger, "BUILTIN_CAPABILITIES", previous):
            self.call("apply")
            self.call("capability", "add", local["name"], "--description", local["description"])
            self.call(*set_tags, "--capability", "browser", "--capability", "image-generation")
            self.assertIn(local, self.call(*capability_list)["capabilities"])

        before = self.db_path.read_bytes()
        matrix = (self.local / "matrix.md").read_bytes()
        for mode in ("--dry-run", "--check"):
            with self.subTest(mode=mode):
                preview = self.call("apply", mode)
                self.assertEqual(preview["notes"], ["Apply will sync the built-in catalogs in ledger.db."])
                self.assertEqual(preview["summary"]["planned_writes"], 0)
        self.assertEqual(self.db_path.read_bytes(), before)

        self.call("apply", "--update-core")

        capabilities = {row["name"]: row for row in self.call(*capability_list)["capabilities"]}
        self.assertEqual(capabilities["browser"]["description"], ledger.BUILTIN_CAPABILITIES["browser"][0])
        self.assertEqual(capabilities["image-generation"], dict(local, collision=True))
        self.assertEqual((self.local / "matrix.md").read_bytes(), matrix)
        self.assertEqual(self.call(*set_tags, "--capability", "image-generation", code=1)["error"]["code"], "catalog_collision")
        codex = next(row for row in self.call("harness", "list")["harnesses"] if row["harness"] == "codex")
        self.assertEqual(codex["capabilities"], ["browser", "image-generation"])

    def test_apply_on_old_sqlite_keeps_file_writes_and_skips_catalog_sync(self):
        self.call("apply")
        before = self.db_path.read_bytes()
        self.put(".agents/local/tech-lead.md", "## Harness Notes\n\nFixture role update.\n")
        role = self.home / ".codex/tech-lead.config.toml"
        self.assertNotIn(b"Fixture role update.", role.read_bytes())

        with patch.object(sqlite3, "sqlite_version_info", (3, 26, 0)):
            preview = self.call("apply", "--dry-run")
            report = self.call("apply")

        self.assertEqual(preview["notes"], ["Apply will skip the built-in catalog sync because ledger writes require SQLite 3.27 or newer."])
        self.assertEqual(report["notes"], ["Skipped the built-in catalog sync because ledger writes require SQLite 3.27 or newer."])
        self.assertIn(b"Fixture role update.", role.read_bytes())
        self.assertEqual(self.db_path.read_bytes(), before)

    def test_apply_rolls_back_file_updates_if_catalog_sync_fails(self):
        self.call("apply")
        previous = b"Previous core policy\n"
        policy = self.put(".agents/sources/tech-lead.md", previous)
        database = self.db_path.read_bytes()

        def fail_sync(db):
            self.assertNotEqual(policy.read_bytes(), previous)
            db.execute("UPDATE capabilities SET description=? WHERE name=?", ("Failed update", "browser"))
            raise sqlite3.OperationalError("fixture catalog sync failed")

        with patch.object(ledger, "sync_catalogs", side_effect=fail_sync):
            report = self.call("apply", "--update-core", code=1)

        self.assertIn("fixture catalog sync failed", " ".join(report["issues"]))
        self.assertEqual(policy.read_bytes(), previous)
        self.assertEqual(self.db_path.read_bytes(), database)

    def test_catalog_sync_adds_updates_demotes_and_deletes(self):
        self.assign("one")
        self.call("harness", "set", "--harness", "codex", "--capability", "browser")
        with patch.object(ledger, "BUILTIN_ROLES", {"added": ("Added", "Verify"), "lead": ("Updated", "Review")}), \
                patch.object(ledger, "BUILTIN_CAPABILITIES", {"added": ("Added",)}):
            self.call("matrix", "--refresh")
        roles = {row["name"]: row for row in self.call("role", "list")["roles"]}
        self.assertTrue(roles["added"]["builtin"])
        self.assertEqual(roles["lead"]["definition"], "Updated")
        self.assertFalse(roles["implementation"]["builtin"])
        self.assertNotIn("live-ops", roles)
        capabilities = {row["name"]: row for row in self.call("capability", "list")["capabilities"]}
        self.assertFalse(capabilities["browser"]["builtin"])
        self.assertNotIn("web-search", capabilities)

    def test_typed_revoke_checks_kind_before_writing(self):
        self.assign("one")
        grant = self.decide("approve-grant", "--actor", "owner", "--target", "exact", "--expires-in", "1h")
        cooldown = self.decide("cooldown", "--attempt-id", "one", "--expires-in", "1h")
        before = self.call("log")
        for wrong, kind, decision in (("cooldown", "grant", grant), ("grant", "cooldown", cooldown)):
            flags = ("--decision-id", decision["decision_id"], "--actor", "tech-lead", "--reason", "Done")
            error = self.call(wrong, "revoke", *flags, code=1)["error"]
            self.assertEqual(error["code"], "decision_kind_mismatch")
            self.assertIn(f"gongyu {kind} revoke", error["hint"])
        self.assertEqual(self.call("log"), before)
        for kind, decision in (("grant", grant), ("cooldown", cooldown)):
            flags = ("--decision-id", decision["decision_id"], "--actor", "tech-lead", "--reason", "Done")
            self.call(kind, "revoke", *flags)
            self.assertEqual(self.call(kind, "revoke", *flags, code=1)["error"]["code"], "inactive_decision")

    def test_harness_set_validates_and_updates_both_settings_together(self):
        cmd = ("harness", "set", "--harness", "codex")
        for flags in ((), ("--capability", ""), ("--capability", " "),
                      ("--capability", "browser,image-input"), ("--capability", "browser", "--capability", "browser"),
                      ("--capability", "browser", "--clear-capabilities")):
            with self.subTest(flags=flags):
                self.assertEqual(self.call(*cmd, *flags, code=2)["error"]["code"], "invalid_usage")
                self.assertFalse(self.db_path.exists())
        self.call(*cmd, "--route", "initial")
        self.assertFalse((self.local / "matrix.md").exists())
        self.assign("one")
        self.call("matrix", "--refresh")
        snapshot = self.local / "matrix.md"
        before = snapshot.read_bytes()
        self.assertEqual(self.call(*cmd, "--route", "edge", "--capability", "unknown", code=2)["error"]["code"],
                         "unknown_capability")
        self.assertEqual(snapshot.read_bytes(), before)
        self.assertEqual(self.call("matrix")["rows"][0]["route"], "initial")
        report = self.call(*cmd, "--route", "edge", "--capability", "browser", "--capability", "image-input")
        self.assertEqual(report["settings"]["capabilities"], ["browser", "image-input"])
        self.assertEqual(report["settings"]["default_route"], "edge")
        self.assertIn("Route changed", report["warnings"][0])
        self.assertNotEqual(snapshot.read_bytes(), before)
        self.assertEqual(self.call("matrix")["rows"], [])
        cleared = self.call(*cmd, "--clear-capabilities")["settings"]
        self.assertEqual((cleared["default_route"], cleared["capabilities"]), ("edge", []))

    def test_matrix_joins_only_selected_roles_and_harness_tags(self):
        self.call("role", "add", "research", "--definition", "Find sources", "--verification", "Read sources")
        self.assign("other", "--harness", "agy")
        self.assign("research", "--role", "research")
        self.call("harness", "set", "--harness", "codex", "--capability", "browser")
        self.call("harness", "set", "--harness", "claude", "--capability", "image-input")
        report = self.call("matrix")
        self.assertEqual([row["name"] for row in report["roles"]], ["implementation", "research"])
        research = {"name": "research", "definition": "Find sources", "verification": "Read sources"}
        self.assertEqual(report["roles"][1], research)
        self.assertEqual(report["capabilities"], {"agy": [], "codex": ["browser"]})
        filtered = self.call("matrix", "--role", "research", "--capability", "browser")
        self.assertEqual(filtered["roles"], [research])
        self.assertEqual(filtered["capabilities"], {"codex": ["browser"]})
        empty = self.call("matrix", "--role", "research", "--capability", "image-input")
        self.assertEqual((empty["rows"], empty["roles"], empty["capabilities"]), ([], [research], {}))
