"""Exercise the new adapters through the public CLI, with synthetic sessions only."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


CLI = Path(__file__).resolve().parents[1] / 'scripts' / 'agent_sessions.py'
PLATFORMS = 'pi,omp,freehand'


class LocalJsonBackends(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.env = dict(os.environ, HOME=temp.name, USERPROFILE=temp.name)
        for key in ('PI_CODING_AGENT_DIR', 'OMP_CODING_AGENT_DIR', 'FREEHAND_HOME',
                    'AGENT_SESSIONS_BACKENDS', 'AGENT_SESSIONS_PLAIN_ERRORS'):
            self.env.pop(key, None)
        self.session_paths = {}
        for platform in ('pi', 'omp', 'freehand'):
            self.write_session(platform, f'{platform}-1234')

    def write_session(self, platform, sid):
        user = dict(role='user', content='问题：缓存策略')
        assistant = dict(role='assistant', content=[dict(type='output_text' if platform == 'freehand' else 'text',
                                                         text='前' * 120 + '命中词')])
        hidden = dict(role='toolResult', content='隐藏工具结果')
        if platform == 'freehand':
            folder = Path(self.env.get('FREEHAND_HOME') or self.home / '.freehand') / 'sessions' / sid
            folder.mkdir(parents=True)
            (folder / 'session.json').write_text(json.dumps(dict(id=sid, cwd='/workspace/cache', title='缓存标题')))
            path = folder / 'transcript.json'
            # Both wrapped OpenAI Responses and bare Chat Completions snapshots occur.
            data = dict(items=[dict(type='message', **m) for m in (user, hidden, assistant)]) if sid.endswith('4') else [user, hidden, assistant]
            path.write_text(json.dumps(data), encoding='utf-8')
        else:
            agent = Path(self.env.get(f'{platform.upper()}_CODING_AGENT_DIR') or self.home / f'.{platform}' / 'agent')
            folder = agent / 'sessions' / '--workspace-cache--'
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / f'2026-12-16T00-00-00_{sid}.jsonl'
            header = dict(type='session', id=sid, cwd='/workspace/cache')
            rows = [dict(type='title', title='初始标题'), header] if platform == 'omp' else [header]
            rows += [dict(type='title_change', title='缓存标题')] if platform == 'omp' else [dict(type='session_info', name='缓存标题')]
            rows += [dict(type='message', message=m) for m in (user, hidden, assistant)]
            path.write_text('\n'.join(map(json.dumps, rows)) + '\n', encoding='utf-8')
        self.session_paths[sid] = path

    def cli(self, *argv, code=0):
        p = subprocess.run([sys.executable, '-B', str(CLI), *argv, '--json'], env=self.env,
                           capture_output=True, encoding='utf-8', timeout=15)
        self.assertEqual(p.returncode, code, p.stderr + p.stdout)
        return json.loads(p.stdout)

    def test_list_search_read_and_export(self):
        listing = self.cli('list', '-p', PLATFORMS, '--title', '缓存标题', '--workspace', '/workspace', '--since', '2000-01-01')
        self.assertEqual({r['platform'] for r in listing['sessions']}, set(PLATFORMS.split(',')))
        self.assertTrue(all(r['messages'] == 2 for r in listing['sessions']))
        hits = self.cli('search', '命中词', '-p', PLATFORMS, '--max-chars', '20')['results']
        self.assertEqual(len(hits), 3)
        for hit in hits:
            with self.subTest(platform=hit['platform']):
                self.assertEqual(hit['hits'], 1)
                self.assertEqual(hit['snippets'][0]['section'], 1)
                self.assertIn('命中词', hit['snippets'][0]['text'])
                sid = hit['session_id'][:-1]
                read = self.cli('read', sid, '-p', PLATFORMS, '--section', '1')
                self.assertTrue(read['complete'])
                self.assertEqual([m['role'] for m in read['messages']], ['user', 'assistant'])
                ref = ('oh-my-pi' if hit['platform'] == 'omp' else hit['platform']) + ':' + hit['session_id']
                export = self.cli('export', ref)['markdown']
                self.assertIn('命中词', export)
                self.assertNotIn('隐藏工具结果', export)
        self.assertEqual(self.cli('search', '隐藏工具结果', '-p', PLATFORMS)['results'], [])

    def test_custom_roots_ambiguity_and_bare_transcript(self):
        for platform, env in (('pi', 'PI_CODING_AGENT_DIR'), ('omp', 'OMP_CODING_AGENT_DIR'),
                              ('freehand', 'FREEHAND_HOME')):
            with self.subTest(platform=platform):
                self.env[env] = str(self.home / f'custom-{platform}')
                self.write_session(platform, f'{platform}-1234')
                self.write_session(platform, f'{platform}-1235')
                doctor = self.cli('doctor', '-p', platform)['platforms'][0]
                self.assertEqual(Path(doctor['root']), Path(self.env[env]) / 'sessions')
                error = self.cli('read', f'{platform}:{platform}-123', code=3)
                self.assertEqual(error['error']['code'], 'SESSION_AMBIGUOUS')
                self.assertEqual(self.cli('read', f'{platform}:{platform}-1235')['returned'], 2)

    def test_corrupt_jsonl_is_partial_and_cannot_be_exported(self):
        with self.session_paths['pi-1234'].open('a', encoding='utf-8') as f:
            f.write('{"type":"message",')
        read = self.cli('read', 'pi:pi-1234')
        self.assertTrue(read['partial'])
        self.assertEqual(read['returned'], 2)
        dest = self.home / 'export.md'
        error = self.cli('export', 'pi:pi-1234', '-o', str(dest), code=1)
        self.assertEqual(error['error']['code'], 'EXPORT_INCOMPLETE')
        self.assertFalse(dest.exists())
