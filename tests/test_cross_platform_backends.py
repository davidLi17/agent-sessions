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
