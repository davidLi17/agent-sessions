import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
import zoneinfo


BACKENDS = Path(__file__).resolve().parents[1] / 'backends'
CHINESE = '跨平台测试'
INSTALL_HINTS = ('brew install zstd', 'winget install Meta.Zstandard')


def load_backend(name):
    spec = importlib.util.spec_from_file_location(f'test_backend_{name}', BACKENDS / name / 'sessions.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TimezoneTests(unittest.TestCase):
    def check_shanghai_time(self):
        utc = '2024-01-02T00:00:00Z'
        local = '2024-01-02T08:00:00'
        dsh = load_backend('dsh')
        agy = load_backend('agy')
        for backend, parse in ((dsh, dsh.timestamp), (agy, agy.timestamp_ms)):
            with self.subTest(backend=backend.__name__):
                self.assertEqual(parse(local), parse(utc))
                self.assertEqual(backend.iso(parse(utc)), local + '+08:00')

    def test_missing_timezone_data(self):
        with patch.object(zoneinfo, 'ZoneInfo', side_effect=zoneinfo.ZoneInfoNotFoundError):
            self.check_shanghai_time()

    def test_missing_zoneinfo_module(self):
        with patch.dict(sys.modules, {'zoneinfo': None}):
            self.check_shanghai_time()


class ZstdTests(unittest.TestCase):
    def test_dsh_reports_both_install_commands(self):
        dsh = load_backend('dsh')
        with tempfile.TemporaryDirectory() as root, patch.object(dsh, 'zstd', None), \
                patch.object(dsh.shutil, 'which', return_value=None):
            args = dsh.parser().parse_args(['--root', root, 'list'])
            with self.assertRaises(ValueError) as error:
                dsh.run(args)
        for command in INSTALL_HINTS:
            self.assertIn(command, str(error.exception))

    def test_codex_reports_both_install_commands(self):
        codex = load_backend('codex')
        with patch.object(codex, 'zstd', None), \
                patch.object(codex.subprocess, 'Popen', side_effect=FileNotFoundError):
            with self.assertRaises(codex.HistoryError) as error:
                with codex.rollout_input(Path('rollout.jsonl.zst')):
                    self.fail('expected missing zstd to stop opening the rollout')
        for command in INSTALL_HINTS:
            self.assertIn(command, str(error.exception))

    def test_dsh_read_and_bulk_with_builtin_zstd_only(self):
        dsh = load_backend('dsh')
        lines = '\n'.join(json.dumps(event, ensure_ascii=False) for event in (
            {'type': 'session', 'id': 'sample', 'version': 4, 'createdAt': '2024-01-02T00:00:00Z'},
            {'type': 'user/message', 'time': '2024-01-02T01:00:00Z', 'data': {'content': CHINESE}},
        ))
        opener = Mock(side_effect=lambda *args, **kwargs: io.StringIO(lines))
        with tempfile.TemporaryDirectory() as root, patch.object(dsh, 'zstd', SimpleNamespace(open=opener)), \
                patch.object(dsh.shutil, 'which', return_value=None), \
                patch.object(dsh.subprocess, 'Popen', side_effect=FileNotFoundError) as popen:
            path = Path(root) / 'workspace' / 'sample' / 'session.v4.jsonl.zstd'
            path.parent.mkdir(parents=True)
            path.touch()
            args = dsh.parser().parse_args(['--root', root, 'read', '--session', 'sample'])
            result, code = dsh.run(args)
            self.assertEqual(code, 0)
            self.assertEqual(result['messages'][0]['text'], CHINESE)
            record, error = dsh.scan_one(path, query=CHINESE, include_derived=False)
            self.assertIsNone(error)
            self.assertEqual(record['_messages'][0]['text'], CHINESE)
            self.assertEqual(opener.call_count, 2)
            opener.assert_called_with(path, 'rt', encoding='utf-8')
            popen.assert_not_called()

    def test_codex_prefers_builtin_zstd_for_rollout_text(self):
        codex = load_backend('codex')
        event = {'type': 'event_msg', 'payload': {'type': 'user_message', 'message': CHINESE}}
        data = (json.dumps(event, ensure_ascii=False) + '\n').encode('utf-8')
        opener = Mock(return_value=io.BytesIO(data))
        path = Path('rollout.jsonl.zst')
        with patch.object(codex, 'zstd', SimpleNamespace(open=opener)), \
                patch.object(codex.subprocess, 'Popen') as popen:
            messages, source = codex.legacy_messages(path, False, 10, 4096, [])
        self.assertTrue(source['source_complete'])
        self.assertEqual(messages[0]['text'], CHINESE)
        opener.assert_called_once_with(path, 'rb')
        popen.assert_not_called()


class AmbiguityTests(unittest.TestCase):
    def check_result(self, details, count):
        self.assertEqual(details['code'], 'SESSION_AMBIGUOUS')
        self.assertEqual(details['total_candidates'], count)
        self.assertEqual(details['candidates_truncated'], count > 10)
        rows = details['candidates']
        self.assertEqual(len(rows), min(count, 10))
        for row in rows:
            self.assertTrue({'session_id', 'title', 'workspace', 'last_activity'} <= row.keys())
        return rows

    def test_catalog_resolution_no_body_reads(self):
        for name in ('codex', 'agy'):
            backend = load_backend(name)
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmp:
                store = backend.Store(tmp)
                (Path(tmp) / 'session_index.jsonl').touch()
                store.messages = Mock(side_effect=AssertionError('unexpected body read'))
                store.rollout = Mock(side_effect=AssertionError('unexpected rollout'))
                for count in (2, 10, 12):
                    records = [dict(id=f'x{i}', updated_at_ms=i * 100000000000, title=f't{i}',
                                    cwd='/here', workspaces=['/here']) for i in reversed(range(count))]
                    store.catalog = Mock(return_value=records)
                    with self.assertRaisesRegex(backend.HistoryError, 'Session not found'):
                        store.resolve('absent')
                    self.assertEqual(store.resolve('x1')['id'], 'x1')
                    with self.assertRaisesRegex(backend.HistoryError, 'Ambiguous session prefix') as exc:
                        store.resolve('x')
                    rows = self.check_result(exc.exception.details, count)
                    self.assertEqual(rows[0]['title'], f't{count-1}')
                    self.assertEqual(rows[0]['workspace'], '/here')
                    if count <= 10:
                        self.assertIsNone(rows[-1]['last_activity'])
                store.messages.assert_not_called()
                store.rollout.assert_not_called()

    def test_codex_unindexed_duplicate_rollouts_do_not_open_bodies(self):
        codex = load_backend('codex')
        sid = '11111111-1111-4111-8111-111111111111'
        with tempfile.TemporaryDirectory() as tmp, patch.object(codex, 'rollout_input') as opener:
            for folder in codex.ROLLOUT_DIRS:
                path = Path(tmp) / folder / f'rollout-{sid}.jsonl'
                path.parent.mkdir()
                path.touch()
            with self.assertRaises(codex.HistoryError) as exc:
                codex.Store(tmp).resolve(sid)
            row, = self.check_result(exc.exception.details, 1)
            self.assertEqual((row['status'], row['source_count']), ('multiple_sources', 2))
            self.assertEqual(len(set(row['source_dirs'])), 2)
            opener.assert_not_called()

    def test_agy_merged_catalog_and_preview(self):
        agy = load_backend('agy')
        with tempfile.TemporaryDirectory() as desktop, tempfile.TemporaryDirectory() as cli:
            multi = agy.MultiStore([desktop, cli])
            shared = dict(id='x1', title='', preview='preview', workspaces=['/project'],
                          updated_at_ms=0, updated_at=None, has_transcript=False)
            multi.stores[0].catalog = Mock(return_value=[shared, dict(shared, id='x2')])
            multi.stores[1].catalog = Mock(return_value=[dict(shared, has_transcript=True, updated_at_ms=1796000000000)])
            self.assertTrue(multi.resolve('x1')['has_transcript'])
            with self.assertRaises(agy.HistoryError) as exc:
                multi.resolve('x')
            first, second = self.check_result(exc.exception.details, 2)
            self.assertEqual((first['title'], first['workspace'], first['last_activity']),
                             ('preview', '/project', 1796000000000))
            self.assertNotIn('status', first)
            self.assertEqual(second['status'], 'missing_body')

    def test_claude_file_budget_exact_duplicate_and_corrupt(self):
        cc = load_backend('claude-code')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = root / 'projects' / 'demo'
            project.mkdir(parents=True)
            with self.assertRaisesRegex(ValueError, 'No matching'):
                cc.select(root, 'x', False)
            for i in range(12):
                path = project / f'x{i}.jsonl'
                event = dict(type='user', cwd='/demo', timestamp=f'2026-11-{20-i:02}T10:00:00Z',
                             message=dict(role='user', content=f'Question {i}'))
                path.write_text(json.dumps(event) if i else 'bad json')
                os.utime(path, (100+i, 100+i))
                if i+1 not in (2, 10, 12):
                    continue
                with patch.object(cc, 'metadata', wraps=cc.metadata) as scan:
                    self.assertEqual(cc.select(root, 'x1', False)[0].stem, 'x1')
                    scan.assert_not_called()
                    with self.assertRaises(cc.AmbiguousSession) as exc:
                        cc.select(root, 'x', False)
                    rows = self.check_result(exc.exception.details, i+1)
                    self.assertEqual(scan.call_count, len(rows))
                    self.assertTrue(all(c.kwargs['want_messages'] is False for c in scan.call_args_list))
                    if i == 1:
                        self.assertEqual(rows[0]['status'], 'metadata_error')
                        self.assertEqual(rows[1]['title'], 'Question 1')
                    if i == 11:
                        self.assertEqual([r['session_id'] for r in rows], [f'x{j}' for j in range(11, 1, -1)])
            other = project.parent / 'other'
            other.mkdir()
            (other / 'x1.jsonl').touch()
            with self.assertRaises(cc.AmbiguousSession) as exc:
                cc.select(root, 'x1', False)
            row, = self.check_result(exc.exception.details, 1)
            self.assertEqual((row['source_count'], row['status']), (2, 'multiple_sources'))
            self.assertEqual(len(set(row['source_dirs'])), 2)

    def test_dsh_file_budget_exact_duplicate_and_header_conflict(self):
        dsh = load_backend('dsh')

        def load(path, *, keep_text=True):
            sid = path.parent.name
            if sid == 'x0':
                raise ValueError('bad log')
            return dict(id='other' if sid == 'x2' else sid, workspace='/demo', title=sid,
                        last_activity=f'2026-11-{20-int(sid[1:]):02}T10:00:00Z', _activity=1,
                        _messages=[], total_messages=1)

        with tempfile.TemporaryDirectory() as tmp, patch.object(dsh, 'zstd', Mock()), \
                patch.object(dsh, 'load_session', side_effect=load) as scan:
            args = dsh.parser().parse_args(['--root', tmp, 'read', '--session', 'x'])
            with self.assertRaisesRegex(ValueError, 'session selector matched 0 logs'):
                dsh.run(args)
            for i in range(12):
                path = Path(tmp) / 'demo' / f'x{i}' / 'session.v4.jsonl.zstd'
                path.parent.mkdir(parents=True)
                path.touch()
                os.utime(path, (100+i, 100+i))
                if i+1 not in (2, 10, 12):
                    continue
                scan.reset_mock()
                details, code = dsh.run(args)
                self.assertEqual(code, 2)
                rows = self.check_result(details, i+1)
                self.assertEqual(scan.call_count, len(rows))
                self.assertTrue(all(c.kwargs['keep_text'] is False for c in scan.call_args_list))
                if i == 1:
                    self.assertEqual(rows[0]['status'], 'metadata_error')
                if i == 11:
                    self.assertEqual([r['session_id'] for r in rows], [f'x{j}' for j in range(11, 1, -1)])
                    self.assertEqual(rows[-1]['status'], 'identity_conflict')
            args.session = 'x2'
            self.assertEqual(dsh.run(args)[0]['code'], 'SESSION_IDENTITY_UNCONFIRMED')
            args.session = 'x1'
            self.assertEqual(dsh.run(args)[0]['id'], 'x1')
            duplicate = Path(tmp) / 'other/x1/session.v4.jsonl.zstd'
            duplicate.parent.mkdir(parents=True)
            duplicate.touch()
            row, = self.check_result(dsh.run(args)[0], 1)
            self.assertEqual((row['source_count'], row['status']), (2, 'multiple_sources'))
            self.assertEqual(len(set(row['source_dirs'])), 2)


class StdioTests(unittest.TestCase):
    def run_cli(self, name, root, *args):
        return subprocess.run(
            [sys.executable, '-B', str(BACKENDS / name / 'sessions.py'), '--root', str(root), *args],
            capture_output=True, timeout=30,
            env={**os.environ, 'PYTHONUTF8': '0', 'PYTHONIOENCODING': 'ascii:strict'},
        )

    def test_all_backends_emit_utf8_json_under_ascii(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / CHINESE
            root.mkdir()
            (root / 'session_index.jsonl').touch()
            cases = (
                ('dsh', root / 'missing', 'list', 2, 'error'),
                ('agy', root, 'doctor', 1, 'root'),
                ('codex', root, 'doctor', 0, 'root'),
                ('claude-code', root, 'doctor', 0, 'root'),
            )
            for name, source, command, code, field in cases:
                with self.subTest(backend=name):
                    result = self.run_cli(name, source, command)
                    self.assertEqual(result.returncode, code, result.stderr)
                    self.assertEqual(result.stderr, b'')
                    self.assertIn(CHINESE, json.loads(result.stdout.decode('utf-8'))[field])

    def test_claude_error_json_preserves_chinese_on_stderr(self):
        with tempfile.TemporaryDirectory() as temp:
            result = self.run_cli('claude-code', Path(temp) / CHINESE, 'read', '--session', 'sample')
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(result.stdout, b'')
        self.assertIn(CHINESE, json.loads(result.stderr.decode('utf-8'))['error'])


if __name__ == '__main__':
    unittest.main()
