"""Phase C continuation regressions."""

import io
import json
import sqlite3
from contextlib import closing, redirect_stderr, redirect_stdout
from unittest.mock import patch

from gongyu import ledger
from gongyu.cli import main
from tests import HostCase
from tests.test_ui import Terminal


class PhaseCContinuationTests(HostCase):
    def capture(self, argv, *, tty=False):
        out = Terminal() if tty else io.StringIO()
        err = io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main([*map(str, argv), '--home', str(self.home), '--color=never'])
        return code, out.getvalue(), err.getvalue()

    def test_acceptance_list_next_is_scoped_for_all_outputs(self):
        self.home = self.root / 'home with spaces'
        self.home.mkdir()
        for extra, tty in (([], True), ([], False), (['--json'], False)):
            code, out, err = self.capture(['ledger', 'acceptance', 'list', *extra], tty=tty)
            self.assertEqual((code, err), (0, ''))
            step = json.loads(out)['next'] if extra else out.split('Next: ')[1].strip()
            self.assertIn('ledger open', step)
            self.assertIn('--home', step)
            from gongyu.guidance import quote
            self.assertIn(quote(str(self.home)), step)
            self.assertNotIn('doctor', step)

    def test_ledger_error_categories_include_recovery(self):
        for category in ('unsupported_schema', 'invalid_ledger'):
            with self.subTest(category=category), patch('gongyu.ledger.run', side_effect=ledger.LedgerError(category, 'fixture')):
                report = self.call('ledger', 'open', code=1)
            self.assertEqual(report['error']['code'], category)
            for part in (str(self.home / '.agents/local/ledger.db'), 'back up', 'Restore', '--home'):
                self.assertIn(part, report['error']['hint'])

    def test_unsupported_schema_preserves_upgrade_hint(self):
        self.call('ledger', 'assign', '--harness', 'codex', '--model', 'example', '--role', 'code-review',
                  '--task-id', 'task', '--attempt-id', 'attempt', '--effort', 'default', '--trust-level', 'trusted')
        path = self.home / '.agents/local/ledger.db'
        with closing(sqlite3.connect(path)) as db, db:
            db.execute('PRAGMA user_version=999')
        before = path.read_bytes()
        report = self.call('ledger', 'open', code=1)
        self.assertEqual(report['error']['code'], 'unsupported_schema')
        for part in ('Upgrade from 0.12', str(path), 'back up', 'Restore', '--home'):
            self.assertIn(part, report['error']['hint'])
        self.assertEqual(path.read_bytes(), before)

    def test_invalid_ledger_reports_recovery_after_rollback(self):
        base = ('ledger', 'assign', '--harness', 'codex', '--model', 'example', '--role', 'code-review',
                '--task-id', 'task', '--attempt-id', 'attempt', '--effort', 'default', '--trust-level', 'trusted')
        self.call(*base)
        write_report = ledger.write_report
        def orphan(db, *args):
            result = write_report(db, *args)
            db.execute("INSERT INTO events(kind,created_at) VALUES ('decision','now')")
            return result
        with patch('gongyu.ledger.write_report', side_effect=orphan):
            report = self.call(*base, '--attempt-id', 'new-attempt', code=1)
        self.assertEqual(report['error']['code'], 'invalid_ledger')
        self.assertIn(str(self.home / '.agents/local/ledger.db'), report['error']['hint'])
        self.assertIn('back up', report['error']['hint'])
        self.assertEqual([r['attempt_id'] for r in self.call('ledger', 'open')['assignments']], ['attempt'])

    def test_preview_uses_labeled_human_output(self):
        selector = ('--harness', 'codex', '--route', 'default', '--model', 'example', '--effort', 'default')
        self.call('ledger', 'assign', *selector, '--role', 'code-review', '--task-id', 'task',
                  '--attempt-id', 'attempt', '--trust-level', 'trusted')
        self.call('ledger', 'assess', '--attempt-id', 'attempt', '--outcome', 'pass', '--scope-clean', 'true')
        code, out, err = self.capture(['ledger', 'remove-agent', *selector, '--actor', 'owner',
                                       '--reason', 'retired', '--dry-run'], tty=True)
        self.assertEqual((code, err), (0, ''))
        self.assertIn('attempt', out)
        self.assertNotIn("{'", out)
        self.assertIn('Assignments:', out)

    def test_log_next_is_not_split(self):
        self.call('ledger', 'assign', '--harness', 'codex', '--model', 'example', '--role', 'code-review',
                  '--task-id', 'task', '--attempt-id', 'attempt', '--effort', 'default', '--trust-level', 'trusted')
        code, out, err = self.capture(['ledger', 'log'], tty=True)
        self.assertEqual((code, err), (0, ''))
        line = next(line for line in out.splitlines() if line.startswith('Next: '))
        self.assertIn('--home', line)
        self.assertIn(str(self.home), line)

    def test_preview_blocks_lead_and_surviving_evidence(self):
        selector = ('--harness', 'codex', '--route', 'default', '--model', 'example', '--effort', 'default')
        remove = ('ledger', 'remove-agent', *selector, '--actor', 'owner', '--reason', 'retired', '--dry-run')
        self.call('ledger', 'assign', *selector, '--role', 'code-review', '--task-id', 'task',
                  '--attempt-id', 'attempt', '--trust-level', 'trusted')
        score = self.call('ledger', 'assess', '--attempt-id', 'attempt', '--outcome', 'pass', '--scope-clean', 'true')['assessment_id']
        path = self.home / '.agents/local/ledger.db'
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("INSERT INTO leads SELECT harness,id,'now' FROM agents WHERE model='example'")
        error = self.call(*remove, code=1)['error']
        self.assertEqual(error['code'], 'removal_blocked')
        self.assertIn('Tech Lead', error['message'])
        with closing(sqlite3.connect(path)) as db, db:
            db.execute('DELETE FROM leads')
        grant = self.call('ledger', 'decide', '--action', 'approve-grant', '--actor', 'owner',
                          '--target', 'exact operation', '--expires-in', '2h', '--reason', 'approved',
                          '--evidence-ids', str(score))['decision_id']
        before = {p: p.read_bytes() if p.is_file() else None for p in self.home.rglob('*')}
        error = self.call(*remove, code=1)['error']
        self.assertEqual(error['code'], 'removal_blocked')
        self.assertIn(f'decision #{grant} evidence to event #{score}', error['message'])
        self.assertEqual(before, {p: p.read_bytes() if p.is_file() else None for p in self.home.rglob('*')})

    def test_preview_includes_revoke_and_preserves_pool(self):
        selector = ('--harness', 'codex', '--route', 'default', '--model', 'example', '--effort', 'default')
        self.call('ledger', 'assign', *selector, '--role', 'code-review', '--task-id', 'task',
                  '--attempt-id', 'attempt', '--trust-level', 'trusted')
        self.call('ledger', 'assess', '--attempt-id', 'attempt', '--outcome', 'pass', '--scope-clean', 'true')
        cooldown = self.call('ledger', 'decide', '--action', 'cooldown', '--actor', 'tech-lead', '--attempt-id', 'attempt',
                             '--expires-in', '1h', '--reason', 'review')['decision_id']
        revoke = self.call('ledger', 'decide', '--action', 'revoke', '--actor', 'tech-lead', '--decision-id', str(cooldown),
                           '--reason', 'reviewed')['decision_id']
        pool = self.call('ledger', 'decide', '--action', 'cooldown', '--actor', 'tech-lead', '--scope', 'pool', '--route', 'default',
                         '--harness', 'codex', '--expires-in', '1h', '--reason', 'review')['decision_id']
        preview = self.call('ledger', 'remove-agent', *selector, '--actor', 'owner', '--reason', 'retired', '--dry-run')
        ids = {event['id'] for event in preview['events']}
        self.assertTrue({cooldown, revoke} <= ids)
        self.assertNotIn(pool, ids)

    def test_verbose_help_is_specific(self):
        for name, text in (('matrix', 'Show routes.'), ('open', 'Show full IDs, expiry, evidence'),
                           ('log', 'Show full reasons and details.')):
            out = io.StringIO()
            with redirect_stdout(out), self.assertRaises(SystemExit) as caught:
                main(['ledger', name, '--help'])
            self.assertEqual(caught.exception.code, 0)
            self.assertIn(text, ' '.join(out.getvalue().split()))

    def test_field_keeps_spaced_path_together_at_80_columns(self):
        import os
        from gongyu.ui import Display
        path = '/tmp/' + 'long-segment-' * 3 + 'directory with spaces/file'
        stream = Terminal()
        with patch.dict(os.environ, {'COLUMNS': '80'}):
            Display(stream, 'never').field('Archive directory: ', path)
        self.assertIn(path, stream.getvalue())
        self.assertTrue(all(len(line) <= 80 for line in stream.getvalue().splitlines()))

    def test_overwide_path_is_intact_on_its_own_line(self):
        import os
        from gongyu.ui import Display
        from tests.test_ui import SGR
        path = '/tmp/' + 'x' * 90
        for mode in ('never', 'always'):
            with self.subTest(mode=mode), patch.dict(os.environ, {'COLUMNS': '80', 'NO_COLOR': '', 'TERM': 'xterm-256color'}):
                stream = Terminal()
                view = Display(stream, mode)
                view.records(('Asset', 'Description'), [(path, 'A short description.')], wrap_column='Description')
                lines = SGR.sub('', stream.getvalue()).splitlines()
                self.assertEqual(lines.count(path), 1)
                self.assertTrue(any('Asset:' in line for line in lines))
                self.assertTrue(any('A short description.' in line for line in lines))
                self.assertTrue(all(len(line) <= 80 for line in lines if line != path), lines)

    def test_preview_overwide_paths_stay_on_their_own_lines(self):
        import os
        self.home = self.root / ('custom-' + 'x' * 75)
        self.home.mkdir()
        selector = ('--harness', 'codex', '--route', 'default', '--model', 'example', '--effort', 'default')
        self.call('ledger', 'assign', *selector, '--role', 'code-review', '--task-id', 'task',
                  '--attempt-id', 'attempt', '--trust-level', 'trusted')
        self.call('ledger', 'assess', '--attempt-id', 'attempt', '--outcome', 'pass', '--scope-clean', 'true')
        command = ('ledger', 'remove-agent', *selector, '--actor', 'owner', '--reason', 'retired', '--dry-run')
        report = self.call(*command)
        self.assertGreater(len(report['archive_directory']), 80)
        with patch.dict(os.environ, {'COLUMNS': '80', 'NO_COLOR': '1'}):
            code, output, error = self.capture(command, tty=True)
        self.assertEqual((code, error), (0, ''))
        lines = output.splitlines()
        for name in ('archive_directory', 'matrix'):
            self.assertIn(report[name], lines)
        for line in lines:
            if line.startswith('Next: ') or line in (str(self.home), report['archive_directory'], report['matrix']):
                continue
            self.assertLessEqual(len(line), 80, line)

    def test_wide_text_fits_terminal_cells(self):
        import os
        from unicodedata import east_asian_width
        from gongyu.ui import Display
        stream = Terminal()
        with patch.dict(os.environ, {'COLUMNS': '80'}):
            Display(stream, 'never').line('Note: ' + '\u4e2d ' * 45)
        for line in stream.getvalue().splitlines():
            cells = len(line) + sum(east_asian_width(char) in ('F', 'W') for char in line)
            self.assertLessEqual(cells, 80)


class PhaseCViewModesTests(HostCase):
    permission_harnesses = ("codex",)
    def setUp(self):
        import sys
        import tempfile
        if sys.platform == 'darwin':
            old = tempfile.tempdir
            tempfile.tempdir = '/private/tmp'
            self.addCleanup(setattr, tempfile, 'tempdir', old)
        super().setUp()

    def test_changed_views_at_80_columns(self):
        import builtins
        import os
        from gongyu import ui
        from gongyu.cli import make_parser
        from tests.test_ui import SGR

        selector = ('--harness', 'codex', '--route', 'default', '--model', 'example', '--effort', 'default')
        assigned = self.call('ledger', 'assign', *selector, '--role', 'code-review', '--task-id', 'task',
                             '--attempt-id', 'attempt', '--trust-level', 'trusted')
        assessed = self.call('ledger', 'assess', '--attempt-id', 'attempt', '--outcome', 'pass', '--scope-clean', 'true')
        decided = self.call('ledger', 'decide', '--action', 'approve-grant', '--actor', 'owner',
                            '--target', 'exact operation', '--expires-in', '1h', '--reason', 'approved')
        record = self.call('ledger', 'acceptance', 'record', '--harness', 'codex', '--harness-version', 'v1',
                           '--launch-mode', 'worker', '--result', 'fail', '--report', 'drill.md', '--actor', 'owner')
        preview = self.call('ledger', 'remove-agent', *selector, '--actor', 'owner', '--reason', 'retired', '--dry-run')
        cases = (
            (['show'], self.call('show'), ('docs/usage.md',)),
            (['ledger', 'matrix'], self.call('ledger', 'matrix'), ('example', 'code-review')),
            (['ledger', 'open'], self.call('ledger', 'open'), ('exact operation',)),
            (['ledger', 'log'], self.call('ledger', 'log'), ('attempt', 'Assessment')),
            (['config', 'show'], self.call('config', 'show'), ('Tech Lead', 'codex')),
            (['ledger', 'acceptance', 'list'], self.call('ledger', 'acceptance', 'list'), ('drill.md', 'owner')),
            (['ledger', 'acceptance', 'record', '--harness', 'codex', '--launch-mode', 'worker',
              '--result', 'fail', '--report', 'drill.md'], record, ('drill.md', 'owner')),
            (['ledger', 'assess', '--attempt-id', 'attempt', '--outcome', 'pass', '--scope-clean', 'true'], assessed, ('attempt', 'trial')),
            (['ledger', 'decide', '--action', 'approve-grant', '--actor', 'owner', '--target', 'exact operation',
              '--expires-in', '1h', '--reason', 'approved'], decided, ('exact operation', 'owner')),
            (['ledger', 'remove-agent', *selector, '--actor', 'owner', '--reason', 'retired', '--dry-run'],
             preview, ('Removal preview', 'attempt')),
            (['doctor', '--harnesses', 'codex', '--runtime', 'none'],
             self.call('doctor', '--harnesses', 'codex', '--runtime', 'none'), ('Status',)),
        )
        original_import = builtins.__import__
        def without_rich(name, *args, **kwargs):
            if name == 'rich' or name.startswith('rich.'):
                raise ImportError('simulated missing Rich')
            return original_import(name, *args, **kwargs)
        for command, report, expected in cases:
            for mode in ('plain', 'color', 'no-rich'):
                with self.subTest(command=command[:2], mode=mode):
                    args = list(command)
                    if command[0] != 'show':
                        args += ['--home', str(self.home)]
                    args += ['--color', 'never' if mode == 'plain' else 'always']
                    parsed = make_parser().parse_args(args)
                    out = Terminal()
                    with patch.dict(os.environ, {'COLUMNS': '80', 'NO_COLOR': '', 'TERM': 'xterm-256color'}):
                        if mode == 'no-rich':
                            with patch('builtins.__import__', side_effect=without_rich):
                                ui.render(parsed, report, out)
                        else:
                            ui.render(parsed, report, out)
                    text = SGR.sub('', out.getvalue())
                    for value in expected:
                        self.assertIn(value, text)
                    for line in text.splitlines():
                        if line.startswith('Next: ') or 'gongyu ' in line:
                            continue
                        self.assertLessEqual(len(line), 80, line)
                    self.assertEqual(report['exit_code'], 0)
                    self.assertEqual(report['schema_version'], 4)
            args = list(command)
            if command[0] != 'show':
                args += ['--home', str(self.home)]
            args += ['--color', 'never']
            parsed = make_parser().parse_args(args)
            redirected = io.StringIO()
            with patch.dict(os.environ, {'COLUMNS': '80', 'NO_COLOR': '1'}):
                ui.render(parsed, report, redirected)
            text = redirected.getvalue()
            self.assertNotIn('\x1b', text)
            if command[:2] == ['ledger', 'matrix']:
                self.assertEqual(text, report['markdown'])
            elif command[:2] == ['ledger', 'acceptance']:
                self.assertIn('ID  Harness  Route', text)
                self.assertIn('Next: ', text)
            else:
                self.assertTrue(text.strip(), command)
