"""Regression tests for human output and safe ledger previews."""

import io
import json
from contextlib import redirect_stderr, redirect_stdout

from tests import HostCase
from tests.test_ui import Terminal
from gongyu.cli import main


class PhaseCTests(HostCase):
    def human(self, *args, code=0):
        out, err = Terminal(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            actual = main([*map(str, args), '--home', str(self.home), '--color=never'])
        self.assertEqual(actual, code, err.getvalue())
        return out.getvalue(), err.getvalue()

    def test_corrupt_ledger_recovery_hint(self):
        path = self.put('.agents/local/ledger.db', 'not a database')
        _, err = self.human('ledger', 'open', code=1)
        for value in (str(path), 'backup', 'restore', '--home'):
            self.assertIn(value, err.lower() if value in ('backup', 'restore') else err)
        self.assertEqual(path.read_text(), 'not a database')

    def test_unreadable_ledger_recovery_hint(self):
        from unittest.mock import patch
        path = self.home / '.agents/local/ledger.db'
        with patch('gongyu.ledger.database_info', side_effect=PermissionError(13, 'Permission denied', str(path))):
            report = self.call('ledger', 'open', code=1)
        self.assertEqual(report['error']['code'], 'io_error')
        for value in (str(path), 'back up', 'Restore', '--home'):
            self.assertIn(value, report['error']['hint'])

    def test_acceptance_evidence_in_receipt_and_list(self):
        args = ('ledger', 'acceptance', 'record', '--harness', 'codex', '--harness-version', 'v1',
                '--launch-mode', 'worker', '--result', 'fail', '--report', 'evidence.md', '--actor', 'owner')
        receipt, _ = self.human(*args)
        history, _ = self.human('ledger', 'acceptance', 'list')
        row = self.call('ledger', 'acceptance', 'list')['acceptances'][0]
        for output in (receipt, history):
            for value in ('evidence.md', 'owner', row['created_at']):
                self.assertIn(value, output)

    def test_assessment_and_grant_receipts(self):
        self.call('ledger', 'assign', '--harness', 'codex', '--model', 'example', '--role', 'code-review',
                  '--task-id', 'task', '--attempt-id', 'attempt-123', '--effort', 'default', '--trust-level', 'trusted')
        output, _ = self.human('ledger', 'assess', '--attempt-id', 'attempt-123', '--outcome', 'pass', '--scope-clean', 'true')
        self.assertIn('attempt-123', output)
        output, _ = self.human('ledger', 'decide', '--action', 'approve-grant', '--actor', 'owner',
                               '--target', 'exact operation', '--expires-in', '2h', '--reason', 'approved')
        for value in ('owner', 'exact operation', 'Expires'):
            self.assertIn(value, output)

    def test_guidance_does_not_repeat_or_guess_homes(self):
        output, _ = self.human('config', 'show')
        self.assertNotIn('Next: gongyu config show', output)
        output, _ = self.human('ledger', 'acceptance', 'list')
        self.assertNotIn('gongyu doctor --probe-versions', output)

    def test_remove_preview_does_not_create_database(self):
        report = self.call('ledger', 'remove-agent', '--harness', 'codex', '--route', 'default',
                           '--model', 'example', '--effort', 'default', '--actor', 'owner', '--reason', 'test',
                           '--dry-run', code=1)
        self.assertEqual(report['error']['code'], 'unknown_agent')
        self.assertFalse((self.home / '.agents').exists())

    def test_remove_preview_matches_deleted_history_without_writes(self):
        import sqlite3
        from contextlib import closing
        args = ('--harness', 'codex', '--route', 'default', '--model', 'example', '--effort', 'default')
        self.call('ledger', 'assign', *args, '--role', 'code-review', '--task-id', 'task',
                  '--attempt-id', 'attempt', '--trust-level', 'trusted')
        removal = ('ledger', 'remove-agent', *args, '--actor', 'owner', '--reason', 'retired')
        blocked = self.call(*removal, '--dry-run', code=1)
        self.assertEqual(blocked['error']['code'], 'removal_blocked')
        self.call('ledger', 'assess', '--attempt-id', 'attempt', '--outcome', 'pass', '--scope-clean', 'true')
        before = {str(p.relative_to(self.home)): p.read_bytes() if p.is_file() else None for p in self.home.rglob('*')}
        preview = self.call(*removal, '--dry-run')
        after = {str(p.relative_to(self.home)): p.read_bytes() if p.is_file() else None for p in self.home.rglob('*')}
        self.assertEqual(before, after)
        self.assertTrue(preview['dry_run'])
        self.assertEqual({r['attempt_id'] for r in preview['details']['assignments']}, {'attempt'})
        ids = {row['id'] for row in preview['events']}
        self.call(*removal)
        with closing(sqlite3.connect(self.home / '.agents/local/ledger.db')) as db:
            remaining = {row[0] for row in db.execute('SELECT id FROM events')}
        self.assertFalse(ids & remaining)

    def test_catalog_at_80_columns_in_color_and_plain(self):
        import os
        from unittest.mock import patch
        from tests.test_ui import SGR
        for no_color in ('1', ''):
            with self.subTest(no_color=no_color), patch.dict(os.environ, {'COLUMNS': '80', 'NO_COLOR': no_color, 'TERM': 'xterm-256color'}):
                out = Terminal()
                with redirect_stdout(out):
                    self.assertEqual(main(['show']), 0)
                text = SGR.sub('', out.getvalue())
                self.assertIn('docs/usage.md', text)
                for line in text.splitlines():
                    self.assertLessEqual(len(line), 80, line)
