"""End-to-end check of fixtures/demo-home with the real backends: the fictional HOME still matches
demo_spec.py, FACTS.md is up to date, and nothing in it points at a real user's home directory."""
import importlib.util
import os
import shlex
import sys
import re
import shutil
import sqlite3
import subprocess
import unittest
from pathlib import Path

try:
    from compression import zstd  # Python 3.14+
except ImportError:
    zstd = None

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("build_demo_home", ROOT / "fixtures" / "build_demo_home.py")
B = importlib.util.module_from_spec(spec)
spec.loader.exec_module(B)

FOREIGN_HOME = re.compile(r"/Users/(?!demo/)[A-Za-z0-9._-]+|/home/[A-Za-z0-9._-]+")


def fixture_texts():
    """Every file in the demo HOME as text: JSONL as is, zstd logs decompressed, SQLite dumped."""
    for path in sorted(B.HOME.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix == ".zstd" and zstd is not None:
            yield path, zstd.decompress(path.read_bytes()).decode("utf-8")
        elif path.suffix == ".zstd":
            yield path, subprocess.run(["zstd", "-dc", str(path)], capture_output=True, text=True, check=True).stdout
        elif path.suffix in (".sqlite", ".db"):
            with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True) as db:
                yield path, "\n".join(db.iterdump())
        else:
            yield path, path.read_text(encoding="utf-8")


@unittest.skipUnless(zstd is not None or shutil.which("zstd"), "DSH logs need Python 3.14+ or the zstd command")
class DemoHome(unittest.TestCase):
    def test_ambiguous_demo_metadata_streams_and_commands(self):
        for cmd in ('read', 'export'):
            out = B.cli(B.HOME, cmd, 'c0ffee', '--section', '1')
            error = out['error']
            self.assertEqual((out['_exit'], error['code']), (3, 'SESSION_AMBIGUOUS'))
            self.assertEqual(error['next_command'], 'agent-sessions list -p claude-code --json')
            rows = error['details']['candidates']
            self.assertEqual([r['title'] for r in rows], ['无障碍检查', 'IndexedDB 存储方案'])
            self.assertEqual([r['last_activity'] for r in rows],
                             ['2026-11-28T16:25:35+08:00', '2026-11-25T21:00:35+08:00'])
            for row in rows:
                self.assertEqual(row['workspace'], '/Users/demo/work/garden-planner')
                self.assertNotIn(row['session_id'], error['hint'] + error['next_command'])
                self.assertEqual(shlex.split(row['read'])[1:], ['read', 'claude-code:' + row['session_id'],
                                                                '--section', '1', '--json'])
                code, preview = B.run_next(B.HOME, row['read'])
                self.assertEqual((code, preview['mode']), (0, 'section'))
                self.assertEqual({m['section'] for m in preview['messages']}, {1})
                if cmd == 'export':
                    code, exported = B.run_next(B.HOME, row['export'])
                    self.assertEqual((code, exported['sections']), (0, [1]))
            env = {k: v for k, v in os.environ.items() if k not in B.LEAKY_ENV}
            env.update(HOME=str(B.HOME), USERPROFILE=str(B.HOME))
            result = subprocess.run([sys.executable, '-B', str(B.CLI), cmd, 'c0ffee', '--text'],
                                    capture_output=True, encoding='utf-8', env=env)
            self.assertEqual((result.returncode, result.stdout), (3, ''))
            text = result.stderr
            self.assertLess(text.index('无障碍检查'), text.index('IndexedDB'))
            self.assertLess(text.index('IndexedDB'), text.index('Hint:'))
            self.assertLess(text.index('Hint:'), text.index('Next:'))
            self.assertIn('agent-sessions ' + cmd + ' claude-code:' + rows[0]['session_id'] + ' --text', text)
        for prefix, total in [('a', 2), ('c', 3)]:
            error = B.cli(B.HOME, 'read', prefix)['error']
            self.assertEqual(error['details']['total_candidates'], total)
            self.assertEqual(error['next_command'], 'agent-sessions list -p claude-code,agy --json')

    def test_spec_sessions_facts_errors_and_facts_md(self):
        # verify() also runs every error command in both modes: A carries no next step, and for keywords that
        # start with "-" the command B prints is executed and must return exactly the expected sessions.
        problems, data = B.verify()
        self.assertEqual(problems, [])
        rows = data["sessions"]
        self.assertGreaterEqual(len(rows), 29)
        self.assertEqual({platform for platform, _ in rows}, {"dsh", "codex", "claude-code", "agy"})
        self.assertTrue(all(data["errors"][c]["hits"] for c, *_ in B.DASH_KEYWORDS))
        committed = (B.HOME / "FACTS.md").read_text(encoding="utf-8")
        self.assertEqual(committed, B.render_facts(data), "FACTS.md is stale: run python3 fixtures/build_demo_home.py")

    def test_only_fictional_paths(self):
        hits = [(str(p.relative_to(B.HOME)), m) for p, text in fixture_texts() for m in set(FOREIGN_HOME.findall(text))]
        self.assertEqual(hits, [])


if __name__ == "__main__":
    unittest.main()
