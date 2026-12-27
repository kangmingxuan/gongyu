import re
import sqlite3
import unittest
from contextlib import closing

from gongyu import harnesses, ledger, ledger_values
from gongyu.cli import make_parser


class LedgerValuesTests(unittest.TestCase):
    def test_sqlite_and_cli_closed_choices_match(self):
        parser = make_parser()
        ledger_commands = parser.commands["ledger"].commands
        acceptance = ledger_commands["acceptance"].commands["record"]
        with closing(sqlite3.connect(":memory:")) as db:
            db.executescript(ledger.SCHEMA)
            for table, column, command, flag, values, aliases in (
                ("assignments", "mode", ledger_commands["assign"], "--mode", ledger_values.ATTEMPT_MODES, ()),
                ("assignments", "trust_level", ledger_commands["assign"], "--trust-level", ledger_values.TRUST_LEVELS, ()),
                ("assessments", "outcome", ledger_commands["assess"], "--outcome", ledger_values.OUTCOMES,
                 (ledger_values.OUTCOME_ALIAS,)),
                ("decisions", "action", ledger_commands["decide"], "--action", ledger_values.DECISION_ACTIONS, ()),
                ("acceptances", "launch_mode", acceptance, "--launch-mode", ledger_values.ACCEPTANCE_MODES, ()),
                ("acceptances", "result", acceptance, "--result", ledger_values.ACCEPTANCE_RESULTS, ()),
            ):
                with self.subTest(table=table, column=column):
                    sql, = db.execute("SELECT sql FROM sqlite_master WHERE name=?", (table,)).fetchone()
                    constraint = re.search(rf"CHECK\s*\(\s*{column}\s+IN\s*\(([^)]*)\)", sql)
                    self.assertIsNotNone(constraint)
                    self.assertCountEqual(re.findall(r"'([^']+)'", constraint[1]), values)
                    self.assertEqual(command._option_string_actions[flag].choices, (*values, *aliases))

        decide = ledger_commands["decide"]
        self.assertEqual(decide._option_string_actions["--scope"].choices, ledger_values.COOLDOWN_SCOPES)
        self.assertEqual(ledger_commands["assign"]._option_string_actions["--harness"].choices,
                         tuple(harnesses.REGISTRY))
