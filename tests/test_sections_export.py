"""Four real storage formats with fictional bodies; no developer history is read."""
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('sections_cli', ROOT / 'scripts/agent_sessions.py')
CLI = importlib.util.module_from_spec(spec)
spec.loader.exec_module(CLI)
PLATFORMS = ('dsh', 'codex', 'claude-code', 'agy')
LONG = '11111111-1111-4111-8111-111111111111'
SHORT = '22222222-2222-4222-8222-222222222222'
LARGE = '33333333-3333-4333-8333-333333333333'
PRELUDE = '44444444-4444-4444-8444-444444444444'
STAMP = '2026-01-02T03:04:05Z'


def jsonl(path, events):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(''.join(json.dumps(e, ensure_ascii=False) + '\n' for e in events), encoding='utf-8')


def write_session(home, platform, sid, messages):
    if platform == 'dsh':
        path = home / '.dsh/sessions/project' / sid / 'session.v4.jsonl.zstd'
        events = [dict(type='session', id=sid, version=4, createdAt=STAMP)]
        for i, (role, text) in enumerate(messages):
            body = dict(id=f'm{i}', content=[dict(type='text', text=text)])
            events.append(dict(type=role + '/message', time=STAMP,
                               data=body if role == 'user' else dict(message=body)))
            events.append(dict(type='tool/call', data=dict(output='TOOL_NOISE')))
        path.parent.mkdir(parents=True, exist_ok=True)
        data = ''.join(json.dumps(e, ensure_ascii=False) + '\n' for e in events).encode()
        try:
            from compression import zstd
        except ImportError:
            result = subprocess.run(['zstd', '-q', '-c'], input=data, capture_output=True, check=True)
            path.write_bytes(result.stdout)
        else:
            path.write_bytes(zstd.compress(data))
    elif platform == 'codex':
        root = home / '.codex'
        root.mkdir(exist_ok=True)
        with sqlite3.connect(root / 'state_5.sqlite') as db:
            db.execute('CREATE TABLE IF NOT EXISTS threads(id TEXT PRIMARY KEY,title TEXT,updated_at_ms INTEGER)')
            db.execute('INSERT INTO threads VALUES(?,?,?)', (sid, 'Fictional session', 1767323045000))
        with sqlite3.connect(root / 'thread_history_1.sqlite') as db:
            db.execute('CREATE TABLE IF NOT EXISTS thread_items(thread_id TEXT,turn_id TEXT,rollout_ordinal INTEGER,item_type TEXT,item_json TEXT,created_at_ms INTEGER)')
            for i, (role, text) in enumerate(messages):
                kind = 'userMessage' if role == 'user' else 'agentMessage'
                body = dict(content=[dict(type='text', text=text)]) if role == 'user' else dict(text=text, phase='commentary' if i % 3 == 1 else 'final_answer')
                db.execute('INSERT INTO thread_items VALUES(?,?,?,?,?,?)', (sid, f't{i}', 3*i+2, kind, json.dumps(body), 1767323045000))
                db.execute('INSERT INTO thread_items VALUES(?,?,?,?,?,?)', (sid, f't{i}', 3*i+3, 'reasoning', json.dumps(dict(text='THINK_NOISE')), 1767323045000))
                db.execute('INSERT INTO thread_items VALUES(?,?,?,?,?,?)', (sid, f't{i}', 3*i+4, 'commandExecution', json.dumps(dict(text='TOOL_NOISE')), 1767323045000))
    elif platform == 'claude-code':
        events = []
        for i, (role, text) in enumerate(messages):
            events.append(dict(type=role, uuid=f'm{i}', sessionId=sid, timestamp=STAMP,
                               message=dict(role=role, content=[dict(type='text', text=text)])))
            events.append(dict(type='assistant', message=dict(role='assistant', content=[dict(type='thinking', thinking='THINK_NOISE'), dict(type='tool_use', input='TOOL_NOISE')]), timestamp=STAMP))
            events.append(dict(type='user', message=dict(role='user', content=[dict(type='tool_result', content='TOOL_NOISE')]), timestamp=STAMP))
        jsonl(home / '.claude/projects/project' / (sid + '.jsonl'), events)
    else:
        events = []
        for i, (role, text) in enumerate(messages):
            events.append(dict(type='USER_INPUT' if role == 'user' else 'PLANNER_RESPONSE', step_index=i*3+2,
                               content=text, created_at=STAMP, tool_calls=[dict(name='tool')] if role == 'assistant' and i % 3 == 1 else []))
            events.append(dict(type='TOOL_CALL', step_index=i*3+3, content='TOOL_NOISE'))
            events.append(dict(type='REASONING', step_index=i*3+4, content='THINK_NOISE'))
        jsonl(home / '.gemini/antigravity/brain' / sid / '.system_generated/logs/transcript.jsonl', events)


class SectionsExport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.home = Path(cls.temp.name)
        cls.long = []
        for i in range(8):
            cls.long.extend([('user', f'Question {i+1}: marker{i+1} ' + '问' * 70),
                             ('assistant', f'Progress {i+1}'), ('assistant', f'Answer {i+1}')])
        for platform in PLATFORMS:
            write_session(cls.home, platform, LONG, cls.long)
            write_session(cls.home, platform, SHORT, [('user', 'short question'), ('assistant', '答' * 6000)])
            write_session(cls.home, platform, LARGE, [('user', 'large question'), ('assistant', '甲乙丙丁' * 3500)])
            write_session(cls.home, platform, PRELUDE, [('assistant', 'opening'), ('user', 'begin'), ('assistant', 'done')])
        cls.env = dict(DSH_HOME=str(cls.home / '.dsh'), CODEX_HOME=str(cls.home / '.codex'),
                       CLAUDE_CONFIG_DIR=str(cls.home / '.claude'), AGY_HOME=str(cls.home / '.gemini/antigravity'),
                       AGENT_SESSIONS_PLAIN_ERRORS='0')

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def invoke(self, argv, structured=True):
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.dict(os.environ, self.env), redirect_stdout(stdout), redirect_stderr(stderr):
            code = CLI.main([*argv, '--json'] if structured else argv)
        self.assertEqual(stderr.getvalue(), '')
        return code, json.loads(stdout.getvalue()) if structured else stdout.getvalue()

    def run_candidate_cli(self, argv, *, expected=3):
        # Exercise the printed tokens verbatim, including the CLI's pipe/Markdown defaults.
        result = subprocess.run([sys.executable, '-B', CLI.__file__, *argv], env={**os.environ, **self.env},
                                capture_output=True, encoding='utf-8', timeout=30)
        self.assertEqual(result.returncode, expected, result.stderr or result.stdout)
        self.assertEqual(result.stderr, '')
        return result.stdout

    def test_export_ambiguity_preserves_format_path_and_section(self):
        # The same full ID exists in four stores. Only run generated commands in this temporary home.
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "test $HOME ' --json.md"
            args = ['export', SHORT, '--section', '1', '--keep-injected']
            stdout = self.run_candidate_cli([*args, '-o', str(target)])
            self.assertFalse(target.exists())
            rows = json.loads(stdout)['error']['details']['candidates']
            self.assertEqual(len(rows), 4)
            for row in rows:
                preview = shlex.split(row['read'])[1:]
                export = shlex.split(row['export'])[1:]
                self.assertEqual(preview[0], 'read')
                self.assertNotIn('--output=' + str(target), preview)
                self.assertEqual(export, ['export', row['platform'] + ':' + SHORT, '--section', '1',
                                          '--keep-injected', '--output=' + str(target)])
            stdout = self.run_candidate_cli(args)
            fileless = json.loads(stdout)['error']['details']['candidates'][0]
            markdown = self.run_candidate_cli(shlex.split(fileless['export'])[1:], expected=0)
            self.assertIn('short question', markdown)
            self.assertTrue(markdown.startswith('#'))
            self.assertFalse(target.exists())
            self.run_candidate_cli(shlex.split(rows[0]['export'])[1:], expected=0)
            self.assertEqual(target.read_text(encoding='utf-8'), markdown)
            out = json.loads(self.run_candidate_cli([*args, '--output=--json', '--json']))
            row = out['error']['details']['candidates'][0]
            self.assertEqual(shlex.split(row['export'])[-2:], ['--output=--json', '--json'])

    def test_ambiguous_read_replays_explicit_max_chars_only(self):
        for flags, expected in [([], 6000), (['--max-chars=4000'], 4000), (['--max=4000'], 4000)]:
            out = json.loads(self.run_candidate_cli(['read', SHORT, *flags, '--json']))
            row = out['error']['details']['candidates'][0]
            argv = shlex.split(row['read'])[1:]
            self.assertEqual('--max-chars' in argv, bool(flags))
            preview = json.loads(self.run_candidate_cli(argv, expected=0))
            self.assertEqual(len(preview['messages'][1]['text']), expected)

    def test_same_id_sources_do_not_offer_circular_commands(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for project in ('one', 'two'):
                jsonl(root / 'projects' / project / 'dup.jsonl', [])
            with patch.dict(self.env, CLAUDE_CONFIG_DIR=str(root)):
                for command in ('read', 'export'):
                    out = json.loads(self.run_candidate_cli([command, 'cc:dup', '--json']))
                    details = out['error']['details']
                    self.assertEqual(details['total_candidates'], 1)
                    row, = details['candidates']
                    self.assertEqual((row['status'], row['source_count']), ('multiple_sources', 2))
                    self.assertNotIn('read', row)
                    self.assertNotIn('export', row)

    def test_claude_previews_and_keep_injected_preserve_original_sections_and_bodies(self):
        cases = [
            ('<persona-context revision="fictional"><note>内部快照</note></persona-context>\n'
             '<system-reminder>内部提示</system-reminder>\n请把重试次数设为三次。',
             '请把重试次数设为三次。'),
            ('<persona-context><persona-context>嵌套注入</persona-context>内部资料</persona-context>\n'
             '用户自己写的需求' + '原话' * 40, ('用户自己写的需求' + '原话' * 40)[:60]),
            ('<persona-context value="a>b">内部资料</persona-context>请保留这个问题。', '请保留这个问题。'),
            ('<local-command-caveat>本地命令提示</local-command-caveat>'
             '<command-name>/compact</command-name><command-message>compact</command-message>'
             '<command-args></command-args>', '[命令 /compact]'),
            ('/compact', '[命令 /compact]'),
            ('<local-command-stdout>Compacted fictional output</local-command-stdout>', '[系统注入]'),
            ('<system-reminder>只有内部提示</system-reminder>', '[系统注入]'),
            ('This session is being continued from a previous conversation. Fictional summary.', '[压缩续接]'),
            ('<system-reminder>This session is being continued from a previous conversation.</system-reminder>', '[压缩续接]'),
            ('<persona-context kind="supervision">内部状态</persona-context>\n'
             '请核对虚构任务的结果。然后补充说明。', '[督办消息] 请核对虚构任务的结果。'),
            ('<persona-context kind="message-source">{"kind":"supervision"}</persona-context>\n'
             '📋 督办：检查虚构任务的结果\n（这是系统生成的提示。）', '[督办消息] 检查虚构任务的结果'),
            ('📋 督办：核实虚构测试结果。第二句话。', '[督办消息] 核实虚构测试结果。'),
            ('<persona-context kind="supervision">只有内部状态</persona-context>', '[督办消息]'),
        ]
        sid = '55555555-5555-4555-8555-555555555555'
        messages = [item for text, _ in cases for item in [('user', text), ('assistant', '虚构回复')]]
        write_session(self.home, 'claude-code', sid, messages)
        code, out = self.invoke(['read', f'claude-code:{sid}', '--offset', '0', '--limit', '1000', '--keep-injected'])
        self.assertEqual(code, 0)
        self.assertEqual([s['preview'] for s in out['directory']], [expected for _, expected in cases])
        self.assertEqual([s['section'] for s in out['directory']], list(range(1, len(cases)+1)))
        self.assertEqual([s['message_count'] for s in out['directory']], [2] * len(cases))
        self.assertEqual([m['text'] for m in out['messages']], [text for _, text in messages])
        self.assertTrue(out['complete'])
        code, exported = self.invoke(['export', f'claude-code:{sid}', '--keep-injected'], structured=False)
        self.assertEqual(code, 0)
        self.assertTrue(all(text in exported for text, _ in cases))

    def test_long_short_directory_and_all_assistant_replies(self):
        for platform in PLATFORMS:
            with self.subTest(platform=platform):
                code, out = self.invoke(['read', f'{platform}:{LONG}'])
                self.assertEqual((code, out['mode'], out['session']['messages']), (0, 'sample', 24))
                self.assertEqual(out['coverage']['read_positions'], [0,1,2,3,16,17,18,19,20,21,22,23])
                self.assertEqual(len(out['directory']), 8)
                self.assertEqual(out['directory'][0]['assistant_chars'], len('Progress 1Answer 1'))
                self.assertEqual(len(out['directory'][0]['preview']), 60)
                self.assertFalse(out['complete'])
                self.assertEqual(out['coverage']['unread_ranges'], [dict(start=4, end=15)])
                code, short = self.invoke(['read', f'{platform}:{SHORT}'])
                self.assertEqual((code, short['mode'], short['returned'], short['complete']), (0, 'full', 2, True))
                self.assertEqual(len(short['messages'][1]['text']), 6000)
                _, large = self.invoke(['read', f'{platform}:{LARGE}'])
                self.assertFalse(large['short_session'])
                self.assertFalse(large['complete'])

    def test_claude_clean_bodies_forwarded_material_raw_mode_and_character_positions(self):
        sid = '66666666-6666-4666-8666-666666666666'
        snapshot = '<persona-context kind="snapshot">FICTIONAL_SNAPSHOT ' + '内部快照' * 4000 + '</persona-context>'
        forwarded = '<persona-context kind="forward"><article>用户转发原文</article></persona-context>'
        user = snapshot + '\n' + forwarded + '\n<system-reminder>FICTIONAL_REMINDER</system-reminder>\n用户自己写的需求。'
        answer = '<system-reminder>助手侧内部提示</system-reminder>\n' + '答复' * 3000
        command = ('<local-command-caveat>本地提示</local-command-caveat>'
                   '<command-name>/compact</command-name><command-message>compact</command-message>'
                   '<command-args></command-args><local-command-stdout>Compacted</local-command-stdout>')
        supervision = '<persona-context kind="supervision">内部状态</persona-context><persona-supervision level="triage" />'
        original = [('user', user), ('assistant', answer),
                    ('user', '<system-reminder>纯内部提示</system-reminder>'), ('assistant', '知道了'),
                    ('user', command), ('assistant', '继续'),
                    ('user', supervision), ('assistant', '已处理')]
        expected = [forwarded + '\n\n用户自己写的需求。', '答复' * 3000,
                    '[系统注入]', '知道了', '[命令 /compact]', '继续', '[督办消息]', '已处理']
        write_session(self.home, 'claude-code', sid, original)
        code, cleaned = self.invoke(['read', f'claude-code:{sid}'])
        self.assertEqual((code, cleaned['mode'], cleaned['short_session'], cleaned['complete']), (0, 'full', True, True))
        self.assertEqual([m['text'] for m in cleaned['messages']], expected)
        self.assertEqual(cleaned['total_chars'], sum(map(len, expected)))
        self.assertEqual([s['assistant_chars'] for s in cleaned['directory']], [6000, 3, 2, 3])
        self.assertEqual([s['section'] for s in cleaned['directory']], [1, 2, 3, 4])
        _, raw_default = self.invoke(['read', f'claude-code:{sid}', '--keep-injected'])
        self.assertEqual((raw_default['mode'], raw_default['short_session']), ('sample', False))
        self.assertEqual(raw_default['total_chars'], sum(len(text) for _, text in original))
        _, raw = self.invoke(['read', f'claude-code:{sid}', '--offset', '0', '--limit', '100',
                              '--max-chars', '1000000', '--keep-injected'])
        self.assertEqual([m['text'] for m in raw['messages']], [text for _, text in original])
        self.assertEqual([s['message_count'] for s in raw['directory']], [s['message_count'] for s in cleaned['directory']])
        for keep, source in [(False, expected[1]), (True, answer)]:
            args = ['read', f'claude-code:{sid}', '--ordinal', '1', '--max-chars', '1701']
            if keep:
                args.append('--keep-injected')
            _, page = self.invoke(args)
            self.assertEqual(page['messages'][0]['original_chars'], len(source))
            pieces = []
            while True:
                message = page['messages'][0]
                pieces.append(message['text'])
                if message['next_char_offset'] is None:
                    break
                command = shlex.split(message['next_command'])[1:]
                self.assertEqual('--keep-injected' in command, keep)
                _, page = self.invoke([a for a in command if a != '--json'])
            self.assertEqual(''.join(pieces), source)
        _, clean_markdown = self.invoke(['export', f'claude-code:{sid}'], structured=False)
        _, raw_markdown = self.invoke(['export', f'claude-code:{sid}', '--keep-injected'], structured=False)
        self.assertNotIn('FICTIONAL_SNAPSHOT', clean_markdown)
        self.assertNotIn('FICTIONAL_REMINDER', clean_markdown)
        self.assertIn(forwarded, clean_markdown)
        self.assertIn(forwarded, raw_markdown)
        self.assertTrue(all(text in raw_markdown for _, text in original))
        _, search = self.invoke(['search', 'FICTIONAL_SNAPSHOT', '-p', 'claude-code'])
        self.assertIn('FICTIONAL_SNAPSHOT', search['results'][0]['snippets'][0]['text'])
        self.assertEqual(search['results'][0]['snippets'][0]['section'], 1)

    def test_cleaning_preserves_user_code_xml_html_and_forward_blocks_for_all_sources(self):
        sid = '77777777-7777-4777-8777-777777777777'
        material = ('用户自己写的材料：\n'
                    '<article><system-reminder>XML原文</system-reminder></article>\n'
                    '```xml\n<persona-context kind="snapshot">代码样例</persona-context>\n```\n'
                    '行内 `<system-reminder>代码</system-reminder>` 不变。\n'
                    '`<persona-context>` 只是行内代码中的标签名。\n'
                    '    <system-reminder>缩进代码</system-reminder>\n'
                    '示例 <system-reminder>行内XML</system-reminder> 不变。\n'
                    '<div class="example"><p>HTML原文</p></div>\n'
                    '<persona-context kind="forward"><system-reminder>转发材料中的原文</system-reminder></persona-context>')
        for platform in PLATFORMS:
            with self.subTest(platform=platform):
                body = '<persona-context kind="snapshot">真实格式的虚构注入</persona-context>\n' + material
                write_session(self.home, platform, sid, [('user', body), ('assistant', '<system-reminder>内部状态</system-reminder>')])
                _, out = self.invoke(['read', f'{platform}:{sid}'])
                self.assertEqual([m['text'] for m in out['messages']], [material, '[系统注入]'])
                self.assertEqual(out['directory'][0]['assistant_chars'], len('[系统注入]'))
                _, exported = self.invoke(['export', f'{platform}:{sid}'], structured=False)
                self.assertIn(material, exported)
                self.assertNotIn('真实格式的虚构注入', exported)

    def test_html_void_and_unpaired_tags_do_not_rescan_the_remaining_body(self):
        sid = '88888888-8888-4888-8888-888888888888'
        html = '<input name="x">\n' * 4000 + '<br>\n' * 10 + '<custom-widget>\n' * 10
        body = '<system-reminder>Fictional context</system-reminder>\n' + html
        write_session(self.home, 'claude-code', sid, [('user', body), ('assistant', 'Fictional answer')])
        original = CLI.CONVERSATION._TAG

        class CountTagVisits:
            match = original.match
            search = original.search

            def __init__(self):
                self.visits = 0

            def finditer(self, *args, **kwargs):
                for tag in original.finditer(*args, **kwargs):
                    self.visits += 1
                    yield tag

        counter = CountTagVisits()
        with patch.object(CLI.CONVERSATION, '_TAG', counter):
            code, out = self.invoke(['read', f'claude-code:{sid}', '--offset', '0', '--limit', '20', '--max-chars', '1000000'])
            self.assertEqual(code, 0)
            self.assertEqual(out['messages'][0]['text'], html.rstrip('\n'))
            code, exported = self.invoke(['export', f'claude-code:{sid}'], structured=False)
            self.assertEqual(code, 0)
            self.assertIn(html.rstrip('\n'), exported)
        # Count actual tag visits instead of setting a machine-dependent time limit.
        self.assertLess(counter.visits, 20 * 4020)

    def test_sections_single_multiple_ranges_and_prelude(self):
        for platform in PLATFORMS:
            for selection, expected in [('3',[3]), ('3,7',[3,7]), ('3-5',[3,4,5]), ('3,3-4',[3,4])]:
                with self.subTest(platform=platform, selection=selection):
                    code, out = self.invoke(['read', f'{platform}:{LONG}', '--section', selection])
                    self.assertEqual(code, 0)
                    self.assertEqual(sorted({m['section'] for m in out['messages']}), expected)
                    self.assertEqual(out['returned'], 3 * len(expected))
            _, prelude = self.invoke(['read', f'{platform}:{PRELUDE}', '--section', '0'])
            self.assertEqual([m['text'] for m in prelude['messages']], ['opening'])

    def test_explicit_page_continues_forward_and_char_limit_is_honored(self):
        for platform in PLATFORMS:
            _, out = self.invoke(['read', f'{platform}:{LONG}', '--offset', '3', '--limit', '4'])
            self.assertEqual(out['next_offset'], 7)
            self.assertIn('--offset 7', out['next_command'])
            _, short = self.invoke(['read', f'{platform}:{SHORT}', '--max-chars', '100'])
            self.assertEqual(len(short['messages'][1]['text']), 100)
            self.assertTrue(short['messages'][1]['truncated'])

    def test_long_message_continuation_commands_reconstruct_exact_text(self):
        for platform in PLATFORMS:
            with self.subTest(platform=platform):
                _, out = self.invoke(['read', f'{platform}:{LARGE}', '--section', '1', '--max-chars', '701'])
                message = out['messages'][1]
                pieces = [message['text']]
                while message['next_char_offset'] is not None:
                    command = shlex.split(message['next_command'])[1:]
                    code, out = self.invoke([arg for arg in command if arg != '--json'])
                    self.assertEqual(code, 0)
                    message = out['messages'][0]
                    pieces.append(message['text'])
                    self.assertFalse(out['complete'])
                self.assertEqual(''.join(pieces), '甲乙丙丁' * 3500)
                self.assertFalse(message['truncated'])

    def test_search_jump_matches_section_and_sparse_storage_ordinals(self):
        for platform in PLATFORMS:
            with self.subTest(platform=platform):
                code, out = self.invoke(['search', 'marker5', '-p', platform])
                self.assertEqual(code, 0)
                hit = out['results'][0]['snippets'][0]
                self.assertEqual(hit['section'], 5)
                _, read = self.invoke([a for a in shlex.split(hit['read_section'])[1:] if a != '--json'])
                self.assertEqual(read['messages'][0]['section'], 5)
                self.assertIn('marker5', read['messages'][0]['text'])

    def test_exports_stdout_file_and_selected_sections_have_no_tools_or_reasoning(self):
        for platform in PLATFORMS:
            with self.subTest(platform=platform):
                code, text = self.invoke(['export', f'{platform}:{LONG}'], structured=False)
                self.assertEqual(code, 0)
                for _, body in self.long:
                    self.assertIn(body, text)
                self.assertNotIn('TOOL_NOISE', text)
                self.assertNotIn('THINK_NOISE', text)
                self.assertTrue(text.startswith('# 会话记录\n'))
                output = self.home / f'{platform}-selected.md'
                code, receipt = self.invoke(['export', f'{platform}:{LONG}', '--section', '3,7', '-o', str(output)])
                self.assertEqual((code, receipt['sections'], receipt['returned']), (0, [3,7], 6))
                exported = output.read_text(encoding='utf-8')
                self.assertIn('Question 3:', exported)
                self.assertNotIn('Question 4:', exported)
                self.assertNotIn('\ufeff', exported)
                code, failure = self.invoke(['export', f'{platform}:{LONG}', '-o', str(output)])
                self.assertEqual((code, failure['error']['code']), (1, 'EXPORT_WRITE_FAILED'))
                self.assertEqual(output.read_text(encoding='utf-8'), exported)

    def test_failures_and_read_only_no_cache(self):
        before = {str(p.relative_to(self.home)): hashlib.sha256(p.read_bytes()).hexdigest()
                  for p in self.home.rglob('*') if p.is_file()}
        for platform in PLATFORMS:
            for selection, expected in [('99','READ_OUT_OF_RANGE'), ('0','READ_OUT_OF_RANGE'),
                                        ('3-2','CLI_INPUT_ERROR'), ('1,,2','CLI_INPUT_ERROR'), ('1-9999999999','READ_OUT_OF_RANGE')]:
                code, out = self.invoke(['read', f'{platform}:{LONG}', '--section', selection])
                self.assertEqual((code, out['error']['code']), (2, expected))
            code, out = self.invoke(['read', f'{platform}:missing'])
            self.assertEqual((code, out['error']['code']), (3, 'SESSION_NOT_FOUND'))
            code, out = self.invoke(['read', f'{platform}:{LONG}', '--section', '1', '--offset', '0'])
            self.assertEqual((code, out['error']['code']), (2, 'CLI_INPUT_ERROR'))
        after = {str(p.relative_to(self.home)): hashlib.sha256(p.read_bytes()).hexdigest()
                 for p in self.home.rglob('*') if p.is_file()}
        self.assertEqual(before, after)

    def test_incomplete_source_does_not_claim_short_or_write_export(self):
        original = CLI.run_backend
        def incomplete(name, argv):
            result = original(name, argv)
            if result['ok']:
                result['data']['source'] = dict(source_complete=False)
            return result
        with patch.object(CLI, 'run_backend', side_effect=incomplete):
            _, out = self.invoke(['read', f'codex:{SHORT}'])
            self.assertTrue(out['partial'])
            self.assertFalse(out['short_session'])
            output = self.home / 'incomplete.md'
            code, out = self.invoke(['export', f'codex:{SHORT}', '-o', str(output)])
            self.assertEqual((code, out['error']['code']), (1, 'EXPORT_INCOMPLETE'))
            self.assertFalse(output.exists())

    def test_legacy_mirrors_and_full_transcript_recovery(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            codex = home / 'codex'
            jsonl(codex / 'session_index.jsonl', [dict(id=LONG, thread_name='Fictional legacy', updated_at=STAMP)])
            events = [dict(type='session_meta', payload=dict(id=LONG))]
            for role, body in [('user', 'legacy question'), ('assistant', 'legacy progress')]:
                payload = dict(type='message', role=role, content=[dict(type='text', text=body)])
                if role == 'assistant':
                    payload['phase'] = 'commentary'
                events.append(dict(type='response_item', payload=payload))
                event = dict(type='user_message' if role == 'user' else 'agent_message', message=body)
                if role == 'assistant':
                    event['phase'] = 'commentary'
                events.append(dict(type='event_msg', payload=event))
            jsonl(codex / 'sessions' / f'rollout-{LONG}.jsonl', events)
            with patch.dict(os.environ, {'CODEX_HOME':str(codex)}):
                # invoke() sets fixture roots; override only for this independent storage case.
                saved = self.env
                self.env = {**saved, 'CODEX_HOME':str(codex)}
                try:
                    _, out = self.invoke(['read', f'codex:{LONG}'])
                    self.assertEqual([m['text'] for m in out['messages']], ['legacy question','legacy progress'])
                    self.assertTrue(out['complete'])
                finally:
                    self.env = saved
            agy = home / 'agy'
            logs = agy / 'brain' / LONG / '.system_generated/logs'
            short = [dict(type='USER_INPUT', step_index=4, content='question'),
                     dict(type='PLANNER_RESPONSE', step_index=9, content='cut', truncated_fields=['content'])]
            jsonl(logs / 'transcript.jsonl', short)
            jsonl(logs / 'transcript_full.jsonl', [dict(type='PLANNER_RESPONSE',step_index=9,content='restored body')])
            saved = self.env
            self.env = {**saved, 'AGY_HOME':str(agy)}
            try:
                _, out = self.invoke(['read', f'agy:{LONG}'])
                self.assertEqual(out['messages'][1]['text'], 'restored body')
                self.assertTrue(out['complete'])
                (logs / 'transcript_full.jsonl').unlink()
                code, out = self.invoke(['export', f'agy:{LONG}'])
                self.assertEqual((code,out['error']['code']), (1,'EXPORT_INCOMPLETE'))
            finally:
                self.env = saved


if __name__ == '__main__':
    unittest.main()
