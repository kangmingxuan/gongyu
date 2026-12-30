import sqlite3
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from gongyu import ledger
from tests import HostCase, OVERLAY


class MultiLeadTests(HostCase):
    permission_harnesses = ("codex", "agy", "claude")
    selector = ("--harness", "codex", "--model", "example")
    owner = ("--actor", "owner")

    def setUp(self):
        super().setUp()
        self.which.side_effect = lambda name: name
        self.path = self.home / ".agents/local/ledger.db"
        self.put(".agents/local/tech-lead.md", OVERLAY)

    def legacy(self, *, lead=True):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(ledger.SCHEMA)
            if lead:
                db.execute("INSERT INTO agents VALUES (7,'codex','default','example','high')")
                db.execute("INSERT INTO primary_lead VALUES (1,7,'original')")

    def snapshot(self):
        return {p: (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None) for p in self.home.rglob("*")}

    def test_legacy_reads_and_active_wal_leave_home_untouched(self):
        self.legacy()
        for live in (False, True):
            with self.subTest(live=live), closing(sqlite3.connect(self.path)) as db:
                if live:
                    db.execute("INSERT INTO agents VALUES (8,'codex','default','example','low')")
                    db.execute("UPDATE primary_lead SET agent_id=8")
                    db.commit()
                before = self.snapshot()
                lead, = self.call("config", "show")["leads"]
                self.assertEqual(lead["effort"], "low" if live else "high")
                self.assertEqual(self.call("doctor", "--runtime", "none", "--harnesses", "codex")["leads"], [lead])
                preview = self.call("apply", "--runtime", "none", "--dry-run")
                self.assertIn("v3", " ".join(preview["notes"]))
                card, = self.call("ledger", "agent", *self.selector, "--effort", lead["effort"])["cards"]
                self.assertTrue(card["is_lead"])
                self.assertEqual(card["bindings"], [])
                self.assertEqual(self.snapshot(), before)

    def test_first_writer_preserves_lead_then_never_resurrects_it(self):
        self.legacy()
        for _ in range(2):
            self.call("config", "route", "--harness", "codex", "--route", "edge")
            with ledger.read_database(self.path) as db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 3)
                self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='primary_lead'").fetchone())
                self.assertEqual(tuple(db.execute("SELECT * FROM leads").fetchone()), ("codex", 7, "original"))
        self.call("config", "lead", "remove", "--harness", "codex", *self.owner)
        self.call("apply", "--runtime", "none")
        self.assertEqual(self.call("config", "show")["leads"], [])

    def test_empty_legacy_apply_and_unsupported_version(self):
        self.legacy(lead=False)
        self.call("apply", "--runtime", "none")
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (3,))
            self.assertEqual(db.execute("SELECT * FROM leads").fetchall(), [])
            db.execute("PRAGMA user_version=4")
        error = self.call("config", "show", code=1)["error"]
        self.assertEqual(error["code"], "unsupported_schema")
        self.assertIn("unsupported schema", error["message"])

    def test_failed_write_rolls_back_migration_and_blocks_exact_lead_removal(self):
        self.legacy()
        remove = ("ledger", "remove-agent", *self.selector, "--route", "default", "--effort", "high",
                  *self.owner, "--reason", "test")
        for flags in (("--dry-run",), ()):
            self.assertEqual(self.call(*remove, *flags, code=1)["error"]["code"], "removal_blocked")
            self.assertFalse((self.path.parent / "archive").exists())
            with ledger.read_database(self.path) as db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 2)
                self.assertEqual(tuple(db.execute("SELECT * FROM primary_lead").fetchone()), (1, 7, "original"))

    def test_first_writer_removal_preserves_readable_v2_archive(self):
        self.legacy()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO agents VALUES (8,'codex','default','example','low')")
        report = self.call("ledger", "remove-agent", *self.selector, "--route", "default", "--effort", "low",
                           *self.owner, "--reason", "test")
        with ledger.read_database(Path(report["archive"])) as db:
            self.assertEqual(ledger.ledger_version(db), 2)
            self.assertEqual(ledger.leads(db)[0]["effort"], "high")
        with ledger.read_database(self.path) as db:
            self.assertEqual(ledger.ledger_version(db), 3)
            self.assertEqual(ledger.leads(db)[0]["effort"], "high")

    def test_legacy_worker_only_lead_can_be_removed(self):
        self.legacy(lead=False)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO agents VALUES (7,'kimi','default','example','high')")
            db.execute("INSERT INTO primary_lead VALUES (1,7,'original')")
        self.call("apply", "--runtime", "none", "--harnesses", "codex,kimi")
        self.set_lead()
        report = self.call("doctor", "--strict", code=1)
        self.assertEqual(report["summary"]["state"], "needs-onboarding")
        self.assertEqual(report["lead_problems"][0]["harness"], "kimi")
        self.assertNotIn("launch_commands", report)
        self.call("config", "lead", "remove", "--harness", "kimi", *self.owner)
        self.call("doctor", "--strict")

    def test_reject_mixed_and_invalid_references(self):
        self.legacy()
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("CREATE TABLE leads (harness, agent_id, updated_at)")
            self.call("config", "show", code=1)
            db.execute("DROP TABLE leads")
            db.execute("UPDATE primary_lead SET agent_id=999")
            db.commit()
        self.call("config", "show", code=1)
        self.call("config", "route", "--harness", "codex", "--route", "edge", code=1)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (2,))

    def test_composite_reference_on_insert_update_and_read(self):
        self.call("apply", "--runtime", "none")
        self.set_lead()
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("PRAGMA foreign_keys=ON")
            for sql in ("INSERT INTO leads SELECT 'agy',id,'now' FROM agents",
                        "UPDATE leads SET harness='agy'", "UPDATE leads SET harness=NULL"):
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute(sql)
                db.rollback()
            db.execute("PRAGMA foreign_keys=OFF")
            db.execute("UPDATE leads SET harness='agy'")
            db.commit()
        self.assertEqual(self.call("config", "show", code=1)["error"]["code"], "invalid_ledger")

    def test_owner_selection_default_route_and_multi_lead_doctor(self):
        self.call("apply", "--runtime", "none", "--harnesses", "codex,agy,claude")
        self.call("config", "route", "--harness", "codex", "--route", "edge")
        add = ("config", "lead", "add", *self.selector, "--effort", "high", *self.owner)
        self.assertEqual(self.call(*add)["leads"][0]["route"], "edge")
        self.set_lead("agy")
        self.set_lead("claude")
        self.set_lead("agy", model="replaced")
        report = self.call("doctor", "--strict")
        self.assertEqual([r["harness"] for r in report["leads"]], ["claude", "agy", "codex"])
        self.assertEqual(report["lead_problems"], [])
        self.assertEqual(set(report["launch_commands"]), {"codex", "agy", "claude"})
        self.assertIn("replaced", report["launch_commands"]["agy"])
        self.call("apply", "--harnesses", "codex")
        report = self.call("doctor")
        self.assertEqual(report["summary"]["state"], "needs-onboarding")
        self.assertIn("config lead remove", report["next"])
        self.assertEqual([p["harness"] for p in report["lead_problems"]], ["claude", "agy"])
        self.assertNotIn("launch_commands", report)
        self.call("doctor", "--strict", code=1)
        remove = ("config", "lead", "remove", "--harness", "agy")
        self.call(*remove, code=2)
        self.call(*remove, "--actor", "tech-lead", code=2)
        self.assertEqual(len(self.call(*remove, *self.owner)["leads"]), 2)
        self.assertEqual(self.call(*remove, *self.owner, code=1)["error"]["code"], "invalid_state")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE harness_settings SET default_route='bad|route'")
        self.call(*add, code=2)

    def test_old_flags_name_both_new_actions(self):
        for flags in (("--clear",), (*self.selector, "--route", "default", "--effort", "high")):
            error = self.call("config", "lead", *flags, *self.owner, code=2)["error"]
            self.assertIn("config lead add", error["hint"])
            self.assertIn("config lead remove", error["hint"])

    def test_card_selectors_missing_ledger_and_worker_only(self):
        before = self.snapshot()
        for flags in ((), self.selector[:2], ("--attempt-id", "missing", "--route", "default"),
                      ("--attempt-id", "missing", *self.selector)):
            self.call("ledger", "agent", *flags, code=2)
        self.assertEqual(self.call("ledger", "agent", *self.selector, code=1)["error"]["code"], "unknown_agent")
        self.assertEqual(self.call("ledger", "agent", "--attempt-id", "missing", code=1)["error"]["code"], "unknown_attempt")
        self.assertEqual(self.snapshot(), before)
        self.call("apply", "--runtime", "none")
        self.call("config", "worker", "add", *self.selector, "--effort", "high")
        error = self.call("ledger", "agent", *self.selector, code=1)["error"]
        self.assertEqual(error["code"], "unknown_agent")
        self.assertIn("config show", error["hint"])

    def test_card_matches_shared_pool_and_worker_but_only_the_exact_lead(self):
        self.call("apply", "--runtime", "none")
        for harness in ("codex", "agy"):
            self.call("config", "route", "--harness", harness, "--route", "edge")
        self.set_lead(route="edge", effort="high")
        self.set_lead("agy", route="edge", effort="high")
        self.call("config", "worker", "add", *self.selector, "--effort", "high")
        self.call("config", "route", "--harness", "codex", "--route", "default")
        self.call("ledger", "assign", *self.selector, "--role", "implementation", "--task-id", "default-route",
                  "--effort", "high", "--trust-level", "trusted")
        decision = self.call("ledger", "decide", "--action", "cooldown", "--actor", "tech-lead", "--reason", "fixture",
                             "--scope", "pool", "--route", "edge", "--expires-in", "1h")
        for harness in ("codex", "agy"):
            card, = self.call("ledger", "agent", "--harness", harness, "--model", "example", "--route", "edge")["cards"]
            self.assertEqual([d["decision_id"] for d in card["decisions"]], [decision["decision_id"]])
            self.assertTrue(card["is_lead"])
            self.assertEqual(card["worker"] is not None, harness == "codex")
        card, = self.call("ledger", "agent", *self.selector)["cards"]
        self.assertFalse(card["is_lead"])
        self.assertTrue(card["worker"]["shared_across_routes"])
        self.assertEqual(card["decisions"], [])
        self.call("ledger", "decide", "--action", "revoke", "--actor", "tech-lead", "--decision-id", decision["decision_id"],
                  "--reason", "resolved")
        card, = self.call("ledger", "agent", *self.selector, "--route", "edge")["cards"]
        self.assertEqual(card["decisions"], [])

    def test_card_sections_and_exact_scope(self):
        self.call("apply", "--runtime", "none")
        self.set_lead(effort="high")
        self.call("config", "worker", "add", *self.selector, "--effort", "high")
        self.call("config", "capabilities", "--harness", "codex", "--set", "browser")
        for flags in (self.selector[:2], self.selector):
            self.call("ledger", "note", "set", *flags, "--note", "Check the output")
        for route in ("edge", "default"):
            self.call("config", "route", "--harness", "codex", "--route", route)
            self.call("ledger", "acceptance", "record", "--harness", "codex", "--route", route,
                      "--launch-mode", "worker", "--result", "pass", "--report", "test.md")
        for i in range(7):
            self.call("ledger", "assign", *self.selector, "--role", "implementation", "--trust-level", "trusted",
                      "--effort", "high", "--task-id", str(i), "--attempt-id", f"attempt-{i}-example")
            if i < 6:
                score = self.call("ledger", "assess", "--attempt-id", f"attempt-{i}", "--outcome", "pass",
                                  "--scope-clean", "true")
        self.call("ledger", "assess", "--attempt-id", "attempt-5", "--outcome", "inconclusive", "--scope-clean", "true",
                  "--supersedes", score["assessment_id"])
        self.call("ledger", "assign", *self.selector, "--role", "code-review", "--trust-level", "trusted",
                  "--effort", "default", "--task-id", "other")
        decision = ("ledger", "decide", "--reason", "fixture", "--expires-in", "1h")
        for flags in (("--attempt-id", "attempt-0"), ()):
            self.call(*decision, "--action", "approve-grant", *flags, *self.owner, "--target", "test")
        for flags in (("--attempt-id", "attempt-0"), ("--scope", "agent", *self.selector, "--effort", "high", "--route", "default"),
                      ("--scope", "pool", "--route", "default", "--harness", "codex"),
                      ("--scope", "pool", "--route", "default", "--harness", "agy")):
            self.call(*decision, "--action", "cooldown", "--actor", "tech-lead", *flags)
        cards = self.call("ledger", "agent", *self.selector)["cards"]
        self.assertEqual([c["identity"]["effort"] for c in cards], ["default", "high"])
        self.assertFalse(cards[0]["is_lead"])
        self.assertEqual(len(cards[0]["decisions"]), 1)
        self.call("config", "route", "--harness", "codex", "--route", "edge")
        before = self.snapshot()
        with patch("subprocess.run", side_effect=AssertionError), patch("gongyu.herdr.inspect", side_effect=AssertionError):
            card, = self.call("ledger", "agent", "--attempt-id", "attempt-0")["cards"]
            self.assertEqual(self.call("ledger", "agent", *self.selector, "--route", "default", "--effort", "high")["cards"], [card])
            self.call("ledger", "agent", *self.selector, code=1)
        self.assertEqual(before, self.snapshot())
        self.assertTrue(card["is_lead"])
        self.assertTrue(card["worker"]["shared_across_routes"])
        self.assertEqual(card["launcher_key"], "codex-tech-lead")
        self.assertEqual(card["worker"]["template_name"], "codex-example-high.md")
        self.assertEqual(card["settings"]["capabilities"], ["browser"])
        self.assertIn("launch_guards", card["settings"])
        self.assertEqual(len(card["notes"]), 2)
        self.assertEqual([a["route"] for a in card["acceptances"]], ["default"])
        self.assertNotIn("verified", card["acceptances"][0])
        self.assertEqual([d.get("scope") for d in card["decisions"]], [None, "binding", "agent", "pool"])
        binding, = card["bindings"]
        self.assertTrue(binding["active"])
        self.assertEqual([s["attempt_id"] for s in binding["assessments"]], [f"attempt-{i}-example" for i in range(5, 0, -1)])
