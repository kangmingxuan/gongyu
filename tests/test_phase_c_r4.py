"""Regressions for terminal paths, commands, and preview readback."""

import builtins
import importlib.util
import io
import os
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from unittest.mock import patch
from unittest import skipUnless

from gongyu.cli import main
from tests import HostCase, OVERLAY, seed_permissions
from tests.test_ui import SGR, Terminal


class PhaseCFixTests(HostCase):
    def setUp(self):
        super().setUp()
        self.home = self.root / ('home with spaces ' + 'x' * 40)
        self.home.mkdir()
        seed_permissions(self.home / '.codex', 'codex')

    def tty(self, argv, mode, *, code=0):
        out, err = Terminal(), io.StringIO()
        original = builtins.__import__
        def without_rich(name, *args, **kwargs):
            if name == 'rich' or name.startswith('rich.'):
                raise ImportError('simulated missing Rich')
            return original(name, *args, **kwargs)
        with patch.dict(os.environ, COLUMNS='80', TERM='xterm-256color', NO_COLOR='1' if mode == 'plain' else ''), \
                redirect_stdout(out), redirect_stderr(err):
            options = [] if argv[0] == 'show' else ['--home', str(self.home)]
            if mode == 'no-rich':
                with patch('builtins.__import__', side_effect=without_rich):
                    actual = main([*map(str, argv), *options, '--color=always'])
            else:
                actual = main([*map(str, argv), *options, '--color=always'])
        self.assertEqual(actual, code, err.getvalue() + out.getvalue())
        self.assertEqual(err.getvalue(), '')
        return SGR.sub('', out.getvalue())

    def test_doctor_commands_and_open_worktree_are_intact(self):
        self.put('.codex/config.toml', 'approval_policy = "never"\napprovals_reviewer = "user"\n')
        (self.home / '.codex/rules/default.rules').unlink()
        self.put('.agents/local/tech-lead.md', '## Active Matrix\n')
        self.put('.agents/local/dispatch-log.md', 'Historical notes.\n')
        worktree = '/tmp/' + ('directory with spaces/' * 5) + 'file'
        self.call('ledger', 'assign', '--harness', 'codex', '--model', 'example', '--role', 'code-review',
                  '--task-id', 'task', '--attempt-id', 'attempt-long-123', '--effort', 'default',
                  '--trust-level', 'trusted', '--worktree', worktree)
        doctor = self.call('doctor', '--harnesses', 'codex', '--runtime', 'none', code=1)
        self.assertIn('missing_file', {x['code'] for x in doctor['permissions']['issues']})
        command = next(x['command'] for x in doctor['permissions']['issues'] if x['code'] == 'unacknowledged_mode')
        suggestions = [x['command'] for x in doctor['legacy_suggestions']]
        for flags in ([], ['-v']):
            for mode in ('plain', 'color', 'no-rich'):
                with self.subTest(mode=mode, flags=flags):
                    output = self.tty(['doctor', '--harnesses', 'codex', '--runtime', 'none', *flags], mode, code=1)
                    self.assertIn(command, output.splitlines())
                    for suggestion in suggestions:
                        self.assertIn('Suggested command: ' + suggestion, output.splitlines())
                    self.assertTrue(all(len(line) <= 80 for line in output.splitlines()
                                        if command not in line and not any(s in line for s in suggestions)
                                        and str(self.home) not in line and self.home.as_posix() not in line
                                        and not line.startswith('Next: ')), output)
                    if flags:
                        for action in doctor['actions']:
                            self.assertIn(action['path'], output.splitlines())
                    opened = self.tty(['ledger', 'open', '-v'], mode)
                    self.assertIn(worktree, opened.splitlines())

    def test_doctor_verbose_preserves_derived_ledger_path(self):
        self.call('ledger', 'assign', '--harness', 'codex', '--model', 'example', '--role', 'code-review',
                  '--task-id', 'task', '--attempt-id', 'attempt', '--effort', 'default', '--trust-level', 'trusted')
        ledger_path = str(self.home / '.agents/local/ledger.db')
        self.assertTrue((self.home / '.agents/local/ledger.db').is_file())
        report = self.call('doctor', '--harnesses', 'codex', '--runtime', 'none', '-v')
        paths = [str(self.home), ledger_path, report['overlay']['path']]
        paths.extend(action['path'] for action in report['actions'])
        paths.extend(info['path'] for info in report['clis'].values() if info['path'])
        for mode in ('plain', 'color', 'no-rich'):
            with self.subTest(mode=mode):
                output = self.tty(['doctor', '--harnesses', 'codex', '--runtime', 'none', '-v'], mode)
                lines = output.splitlines()
                self.assertEqual(sum(ledger_path in line for line in lines), 1, output)
                for line in lines:
                    if line.startswith(('Next: ', 'Launch: ', 'Suggested command: ')) or any(path in line for path in paths):
                        continue
                    self.assertLessEqual(len(line), 80, line)

    def test_doctor_verbose_preserves_numbered_legacy_reference(self):
        self.home = self.root / ('long home with spaces ' + 'x' * 75)
        self.home.mkdir()
        seed_permissions(self.home / '.codex', 'codex')
        overlay = self.put('.agents/local/tech-lead.md', '## Active Matrix\n')
        report = self.call('doctor', '--harnesses', 'codex', '--runtime', 'none', '-v')
        suggestion = next(item for item in report['legacy_suggestions'] if item['path'] == str(overlay))
        reference = f"{suggestion['path']}:{suggestion['line']}"
        self.assertGreater(len(reference), 80)
        for mode in ('plain', 'color', 'no-rich'):
            with self.subTest(mode=mode):
                output = self.tty(['doctor', '--harnesses', 'codex', '--runtime', 'none', '-v'], mode)
                self.assertEqual(output.splitlines().count(reference), 1, output)

    def test_action_paths_and_catalog_categories(self):
        self.put('.agents/local/tech-lead.md', OVERLAY)
        installed = self.call('apply', '--harnesses', 'codex', '--runtime', 'none')
        self.assertEqual(installed['exit_code'], 0)
        for command in (['apply', '--dry-run', '-v', '--harnesses', 'codex', '--runtime', 'none'],
                        ['uninstall', '--dry-run', '-v']):
            report = self.call(*command)
            paths = [a['path'] for a in report['actions']]
            self.assertTrue(paths)
            for mode in ('plain', 'color', 'no-rich'):
                with self.subTest(command=command[:2], mode=mode):
                    output = self.tty(command, mode)
                    for path in paths:
                        self.assertTrue(any(path in line for line in output.splitlines()), path)
                        if len(path) > 80:
                            self.assertIn(path, output.splitlines())
                    self.assertTrue(all(len(line) <= 80 for line in output.splitlines()
                                        if not any(path in line for path in paths)
                                        and str(self.home) not in line and self.home.as_posix() not in line
                                        and not line.startswith('Next: ')), output)
        for mode in ('plain', 'color', 'no-rich'):
            output = self.tty(['show'], mode)
            self.assertNotRegex(output, r'(?m)^\s*Category:\s*$')
            pairs = [(line.strip(), output.splitlines()[index + 1].strip())
                     for index, line in enumerate(output.splitlines()) if line.strip().startswith('Category:')]
            self.assertTrue(pairs)
            for category, asset in pairs:
                expected = {'Category: Docs': 'Asset: docs/', 'Category: Roles': 'Asset: roles/',
                            'Category: Skills': 'Asset: skills/', 'Category: Herdr Templates': 'Asset: herdr/'}
                self.assertTrue(asset.startswith(expected[category]), (category, asset))

    def test_config_compaction_and_scoped_next(self):
        self.call('ledger', 'note', 'set', '--harness', 'codex', '--note', 'Review the diff')
        self.call('ledger', 'assign', '--harness', 'codex', '--model', 'example', '--role', 'code-review',
                  '--task-id', 'task', '--attempt-id', 'long-attempt-id', '--effort', 'default', '--trust-level', 'trusted')
        from gongyu.guidance import quote
        for mode in ('plain', 'color', 'no-rich'):
            show = self.tty(['config', 'show'], mode)
            for detail in ('worker guards:', 'Worker permission modes:', 'Effort choices'):
                self.assertNotIn(detail, show)
            verbose = self.tty(['config', 'show', '-v'], mode)
            self.assertIn('worker guards:', verbose)
            note = self.tty(['ledger', 'note', 'list'], mode)
            self.assertIn('Next: gongyu ledger open --home ' + quote(str(self.home)), note)
            opened = self.tty(['ledger', 'open'], mode)
            self.assertIn('Use -v to show full assignment details.', opened)
            self.assertIn('Next: gongyu ledger open -v --home ' + quote(str(self.home)), opened)

    def test_open_full_short_id_explains_verbose_details(self):
        self.call('ledger', 'assign', '--harness', 'codex', '--model', 'example', '--role', 'code-review',
                  '--task-id', 'task', '--attempt-id', 'short', '--effort', 'default', '--trust-level', 'trusted')
        output = self.tty(['ledger', 'open'], 'plain')
        self.assertIn('short', output)
        self.assertIn('Use -v to show full assignment details.', output)

    def test_open_keeps_spaced_attempt_id_intact(self):
        attempt = ('worker identifier with spaces ' * 4).strip()
        self.call('ledger', 'assign', '--harness', 'codex', '--model', 'example', '--role', 'code-review',
                  '--task-id', 'task', '--attempt-id', attempt, '--effort', 'default', '--trust-level', 'trusted')
        for mode in ('plain', 'color', 'no-rich'):
            output = self.tty(['ledger', 'open', '-v'], mode)
            self.assertIn(attempt, output.splitlines())

    def test_stacked_grid_continuations_are_indented(self):
        from gongyu.ui import Display
        stream = Terminal()
        with patch.dict(os.environ, COLUMNS='80', NO_COLOR='1'):
            view = Display(stream, 'never')
            block = view.table([], [('Routing history', 'valid ' + 'word ' * 30)], defer=True)
            view.panel('Status', [block], '')
        lines = stream.getvalue().splitlines()
        self.assertTrue(lines[1].startswith('Routing history'))
        self.assertTrue(all(line.startswith('  ') for line in lines[2:]), lines)

    def test_direct_stacked_table_keeps_spaced_path_intact(self):
        from gongyu.ui import Display
        path = '/tmp/' + ('directory with spaces/' * 5) + 'file'
        for mode in ('never', 'always'):
            stream = Terminal()
            with patch.dict(os.environ, COLUMNS='80', TERM='xterm-256color', NO_COLOR=''):
                view = Display(stream, mode)
                view.show(view.table(('Action', 'Kind', 'Path'), [('[create]', 'core', path)]))
            lines = SGR.sub('', stream.getvalue()).splitlines()
            self.assertIn(path, lines)
            self.assertTrue(all(len(line) <= 80 for line in lines if line != path), lines)

    def test_only_paths_that_can_split_are_isolated(self):
        from gongyu.ui import Display
        for path, isolated in (('/tmp/short', False), ('/tmp/has spaces', True),
                               ('/tmp/' + 'x' * 80, True), ('/tmp/' + '\u4e2d' * 38, True)):
            for mode in ('never', 'always'):
                with self.subTest(path=path, mode=mode), patch.dict(
                        os.environ, COLUMNS='80', TERM='xterm-256color', NO_COLOR=''):
                    stream = Terminal()
                    view = Display(stream, mode)
                    view.paths.add(path)
                    view.line('Message ' + 'word ' * 16 + path + ' more text', continuation='  ')
                    lines = SGR.sub('', stream.getvalue()).splitlines()
                    self.assertEqual(path in lines, isolated, lines)
                    self.assertEqual(sum(path in line for line in lines), 1, lines)

    @skipUnless(importlib.util.find_spec('rich'), 'Rich rendering requires rich')
    def test_panel_keeps_spaced_or_overwide_grid_path_intact(self):
        from gongyu.ui import Display
        for path in ('/tmp/has spaces', '/tmp/' + 'x' * 70, '/tmp/' + '\u4e2d' * 28):
            with self.subTest(path=path), patch.dict(
                    os.environ, COLUMNS='80', TERM='xterm-256color', NO_COLOR=''):
                stream = Terminal()
                view = Display(stream, 'always')
                view.paths.add(path)
                view.panel('Status', [view.table([], [('Routing history', 'valid ' + path + ' word ' * 12)])], '')
                lines = SGR.sub('', stream.getvalue()).splitlines()
                self.assertNotIn('╭', lines[0])
                self.assertEqual(sum(path in line for line in lines), 1, lines)

    def test_continuation_indent_keeps_boundary_width_paths_intact(self):
        from gongyu.ui import Display, cell_width
        for size in (79, 80):
            path = '/tmp/' + 'x' * (size - 5)
            for value, continuation in (('Label ' + path, '  '), ('    Label ' + path, None)):
                with self.subTest(size=size, continuation=continuation), patch.dict(os.environ, COLUMNS='80', NO_COLOR='1'):
                    stream = Terminal()
                    view = Display(stream, 'never')
                    view.paths.add(path)
                    view.line(value, continuation=continuation)
                    lines = stream.getvalue().splitlines()
                    self.assertIn(path, lines)
                    self.assertTrue(all(cell_width(line) <= 80 for line in lines), lines)

    def test_quoted_boundary_path_in_continuation(self):
        from gongyu.ui import Display
        path = '/tmp/' + 'x' * 74
        token = "'" + path + "'"
        with patch.dict(os.environ, COLUMNS='80', NO_COLOR='1'):
            stream = Terminal()
            view = Display(stream, 'never')
            view.paths.add(path)
            view.line('Label ' + token, continuation='  ')
        self.assertIn(token, stream.getvalue().splitlines())

    @skipUnless(importlib.util.find_spec('rich'), 'Rich rendering requires rich')
    def test_panel_protects_quoted_boundary_paths(self):
        from gongyu.ui import Display
        for grid in (False, True):
            path = '/tmp/' + 'x' * ((57 if grid else 76) - 5)
            for prefix, suffix in (("'", "'"), ('"', '"'), ('[', ']'), ('(', ')'), ('=', ':')):
                token = prefix + path + suffix
                with self.subTest(grid=grid, token=token), patch.dict(
                        os.environ, COLUMNS='80', TERM='xterm-256color', NO_COLOR=''):
                    stream = Terminal()
                    view = Display(stream, 'always')
                    view.paths.add(path)
                    block = view.table([], [('Routing history  ', 'valid ' + token)]) if grid else view.text('Message ' + token)
                    view.panel('Status', [block], '')
                    lines = SGR.sub('', stream.getvalue()).splitlines()
                    self.assertNotIn('╭', lines[0])
                    self.assertEqual(sum(token in line for line in lines), 1, lines)

    @skipUnless(importlib.util.find_spec('rich'), 'Rich rendering requires rich')
    def test_panel_does_not_protect_prefix_of_unrelated_token(self):
        from gongyu.ui import Display
        path = '/tmp/' + 'x' * 65
        with patch.dict(os.environ, COLUMNS='80', TERM='xterm-256color', NO_COLOR=''):
            stream = Terminal()
            view = Display(stream, 'always')
            view.paths.add(path)
            view.panel('Status', [view.text('Message ' + path + '-unrelated')], '')
        self.assertIn('╭', SGR.sub('', stream.getvalue()).splitlines()[0])

    def test_protected_path_does_not_split_a_longer_token(self):
        from gongyu.ui import Display
        stream = Terminal()
        value = '/tmp/example-suffix'
        with patch.dict(os.environ, COLUMNS='80', NO_COLOR='1'):
            view = Display(stream, 'never')
            view.paths.add('/tmp/example')
            view.line('Message ' + 'word ' * 16 + value)
        self.assertTrue(any(value in line for line in stream.getvalue().splitlines()))

    def test_protected_path_does_not_split_punctuated_suffixes(self):
        from gongyu.ui import Display
        for suffix in ('.txt', ',suffix', ';option', ':8080', '.\u4e2d'):
            with self.subTest(suffix=suffix), patch.dict(os.environ, COLUMNS='80', NO_COLOR='1'):
                stream = Terminal()
                view = Display(stream, 'never')
                view.paths.add('/tmp/example')
                token = '/tmp/example' + suffix
                view.line('Message ' + 'word ' * 16 + token + ' more text here')
                self.assertTrue(any(token in line for line in stream.getvalue().splitlines()), stream.getvalue())
        path = '/tmp/a directory with spaces'
        for punctuation in ('.', ',', ';', ':'):
            for ending in ('', ' more text', '" more text', "' more text", '] more text', ') more text'):
                with self.subTest(punctuation=punctuation, ending=ending), patch.dict(os.environ, COLUMNS='80', NO_COLOR='1'):
                    stream = Terminal()
                    view = Display(stream, 'never')
                    view.paths.add(path)
                    view.line('Message ' + 'word ' * 16 + path + punctuation + ending)
                    self.assertIn(path, stream.getvalue().splitlines())

    def test_open_grant_target_stays_whole_in_tty_modes(self):
        from textwrap import wrap
        from gongyu.ui import cell_width
        target = 'Read /tmp/' + ('directory with spaces/' * 4) + 'report \u4e2d'
        self.assertGreater(cell_width(target), 80)
        self.call('ledger', 'decide', '--action', 'approve-grant', '--actor', 'owner', '--target', target,
                  '--expires-in', '1h', '--reason', 'review')
        for mode in ('plain', 'color', 'no-rich'):
            with self.subTest(mode=mode):
                output = self.tty(['ledger', 'open'], mode)
                self.assertIn(target, output.splitlines())
        out, err = io.StringIO(), io.StringIO()
        with patch.dict(os.environ, COLUMNS='80', NO_COLOR='1'), redirect_stdout(out), redirect_stderr(err):
            code = main(['ledger', 'open', '--home', str(self.home), '--color=never'])
        self.assertEqual((code, err.getvalue()), (0, ''))
        expected = wrap(target, width=80, initial_indent='    Target: ', subsequent_indent=' ' * 12,
                        drop_whitespace=False, break_long_words=False, break_on_hyphens=False)
        lines = out.getvalue().splitlines()
        start = lines.index(expected[0])
        self.assertEqual(lines[start:start + len(expected)], expected)

    def test_preview_includes_evidence_and_only_last_agent_note(self):
        identity = ('--harness', 'codex', '--model', 'example', '--effort', 'default')
        for attempt, route in (('first', 'default'), ('second', 'edge')):
            self.call('config', 'route', '--harness', 'codex', '--route', route)
            self.call('ledger', 'assign', *identity, '--route', route, '--role', 'code-review',
                      '--task-id', attempt, '--attempt-id', attempt, '--trust-level', 'trusted')
            result = self.call('ledger', 'assess', '--attempt-id', attempt, '--outcome', 'pass', '--scope-clean', 'true')
            if attempt == 'first':
                score = result['assessment_id']
        decision = self.call('ledger', 'decide', '--action', 'retire', '--actor', 'tech-lead', '--attempt-id', 'first',
                             '--reason', 'review', '--evidence-ids', str(score))['decision_id']
        self.call('ledger', 'note', 'set', '--harness', 'codex', '--model', 'example', '--note', 'Exact note')
        remove = ('ledger', 'remove-agent', *identity, '--actor', 'owner', '--reason', 'retired')
        preview = self.call(*remove, '--route', 'default', '--dry-run')
        self.assertEqual(preview['worker_notes'], [])
        self.assertEqual([(r['decision_id'], r['assessment_id']) for r in preview['details']['decision_evidence']],
                         [(decision, score)])
        self.call(*remove, '--route', 'edge')
        preview = self.call(*remove, '--route', 'default', '--dry-run')
        self.assertEqual([row['note'] for row in preview['worker_notes']], ['Exact note'])
        self.assertEqual([(r['decision_id'], r['assessment_id']) for r in preview['details']['decision_evidence']],
                         [(decision, score)])

    def test_invalid_ledger_file_shapes_have_recovery_guidance(self):
        local = self.home / '.agents/local'
        local.mkdir(parents=True)
        path = local / 'ledger.db'
        for kind in ('orphan-wal', 'directory', 'symlink'):
            with self.subTest(kind=kind):
                if kind == 'orphan-wal':
                    path.with_name('ledger.db-wal').write_bytes(b'fixture')
                elif kind == 'directory':
                    path.mkdir()
                else:
                    try:
                        path.symlink_to(local / 'missing-target')
                    except (OSError, NotImplementedError):
                        continue  # Symlink creation is not always available on Windows.
                try:
                    report = self.call('ledger', 'open', code=1)
                    self.assertEqual(report['error']['code'], 'operation_failed')
                    for value in (str(path), 'back up', 'Restore', '--home'):
                        self.assertIn(value, report['error']['hint'])
                finally:
                    if kind == 'orphan-wal':
                        path.with_name('ledger.db-wal').unlink()
                    elif kind == 'directory':
                        path.rmdir()
                    else:
                        path.unlink()

    def test_removed_archive_path_stays_intact(self):
        archive_dir = self.home / '.agents/local/archive'
        for mode in ('plain', 'color', 'no-rich'):
            attempt = 'archive-' + mode
            self.call('ledger', 'assign', '--harness', 'codex', '--model', 'example', '--route', 'default',
                      '--role', 'code-review', '--task-id', attempt, '--attempt-id', attempt,
                      '--effort', 'default', '--trust-level', 'trusted')
            self.call('ledger', 'assess', '--attempt-id', attempt, '--outcome', 'pass', '--scope-clean', 'true')
            before = set(archive_dir.glob('*.db')) if archive_dir.exists() else set()
            output = self.tty(['ledger', 'remove-agent', '--harness', 'codex', '--model', 'example',
                               '--route', 'default', '--effort', 'default', '--actor', 'owner',
                               '--reason', 'retired'], mode)
            created, = set(archive_dir.glob('*.db')) - before
            self.assertIn(str(created), output.splitlines())

    def test_wide_assignment_id_uses_labeled_fields(self):
        for index, mode in enumerate(('plain', 'color', 'no-rich')):
            attempt = '\u4e2d' * 35 + str(index)
            output = self.tty(['ledger', 'assign', '--harness', 'codex', '--model', 'example',
                               '--role', 'code-review', '--task-id', 'task', '--attempt-id', attempt,
                               '--effort', 'default', '--trust-level', 'trusted'], mode)
            self.assertIn('Attempt:', output)
            self.assertTrue(any(attempt in line for line in output.splitlines()))

    def test_fitting_wide_line_keeps_spaced_path_intact(self):
        from gongyu.ui import Display, cell_width
        path = '/tmp/a directory with a fairly long spaced name/file'
        value = 'Status: ' + path + ' \u4e2d'
        self.assertGreater(cell_width(value), 40)
        self.assertLessEqual(cell_width(value), 80)
        original = builtins.__import__
        def without_rich(name, *args, **kwargs):
            if name == 'rich' or name.startswith('rich.'):
                raise ImportError('simulated missing Rich')
            return original(name, *args, **kwargs)
        for mode in ('plain', 'color', 'no-rich'):
            with self.subTest(mode=mode), patch.dict(os.environ, COLUMNS='80', TERM='xterm-256color',
                                                     NO_COLOR='1' if mode == 'plain' else ''):
                missing = patch('builtins.__import__', side_effect=without_rich) if mode == 'no-rich' else nullcontext()
                with missing:
                    out = Terminal()
                    view = Display(out, 'always')
                    view.paths.add(path)
                    view.line(value)
                    self.assertEqual(SGR.sub('', out.getvalue()).splitlines(), [value])
                    wrapped = Terminal()
                    Display(wrapped, 'always').line('Message: ' + '\u4e2d ' * 45)
                    lines = SGR.sub('', wrapped.getvalue()).splitlines()
                    self.assertTrue(all(cell_width(line) <= 80 for line in lines), lines)
                    self.assertEqual(sum(line.count('\u4e2d') for line in lines), 45)

    def test_decision_receipt_shows_resolved_attempt_only_on_tty(self):
        attempt = 'attempt-for-decision-1234'
        self.call('ledger', 'assign', '--harness', 'codex', '--model', 'example', '--role', 'code-review',
                  '--task-id', 'task', '--attempt-id', attempt, '--effort', 'default', '--trust-level', 'trusted')
        decision = ['ledger', 'decide', '--action', 'cooldown', '--actor', 'tech-lead', '--attempt-id', 'attempt-for',
                    '--expires-in', '1h', '--reason', 'review']
        for mode in ('plain', 'color', 'no-rich'):
            with self.subTest(mode=mode):
                output = self.tty(decision, mode)
                self.assertIn('  Attempt: ' + attempt, output.splitlines())
        report = self.call(*decision)
        self.assertEqual(report['attempt_id'], attempt)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main([*decision, '--home', str(self.home), '--color=never'])
        self.assertEqual((code, err.getvalue()), (0, ''))
        self.assertNotIn('  Attempt:', out.getvalue())
        grant = self.tty(['ledger', 'decide', '--action', 'approve-grant', '--actor', 'owner',
                          '--target', 'exact operation', '--expires-in', '1h', '--reason', 'review'], 'plain')
        self.assertNotIn('  Attempt:', grant)

    @skipUnless(importlib.util.find_spec('rich'), 'Rich rendering requires rich')
    def test_stacked_records_keep_role_and_state_style(self):
        from gongyu.ui import Display
        stream = Terminal()
        role = 'role-' + 'x' * 90
        with patch.dict(os.environ, COLUMNS='80', TERM='xterm-256color', NO_COLOR=''):
            view = Display(stream, 'always')
            view.records(('Role', 'State'), [(role, view.text('trial', 'bold yellow'))], wrap_column='State')
        raw = stream.getvalue()
        self.assertIn(role, SGR.sub('', raw).splitlines())
        state_line = next(line for line in raw.splitlines() if 'trial' in line)
        self.assertIn('\x1b[', state_line)
