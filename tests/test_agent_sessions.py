"""Unit tests for agent_sessions.py using fake backend scripts (never touches real history)."""
import errno
import importlib.util
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from argparse import Namespace
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("agent_sessions", HERE.parent / "scripts" / "agent_sessions.py")
AS = importlib.util.module_from_spec(spec)
spec.loader.exec_module(AS)

# A fake backend: behaviour driven by a JSON spec file next to it.
FAKE = textwrap.dedent('''
    import json, sys
    from pathlib import Path
    spec = json.loads(Path(__file__).with_suffix(".json").read_text())
    argv = sys.argv[1:]
    cmd = argv[0]
    def opt(name, default=None):
        for i, token in enumerate(argv):
            if token == name:
                return argv[i + 1]
            if token.startswith(name + "="):
                return token[len(name) + 1:]
        return default
    if cmd == "read":
        sid = opt("--session")
        hits = [s for s in spec["sessions"] if s["id"].startswith(sid)]
        if len(hits) != 1:
            print(json.dumps({"error": "Ambiguous session prefix: " + ", ".join(s["id"] for s in hits) if hits else "Session not found"})); sys.exit(2)
        s = hits[0]; msgs = s["messages"]
        if "--head" in argv and spec.get("no_head"):
            print("usage error", file=sys.stderr); sys.exit(2)
        off = int(opt("--offset", 0)); lim = int(opt("--limit", len(msgs)))
        if off and spec.get("fail_tail"):
            print(json.dumps({"error": "tail storage failed"})); sys.exit(2)
        page = msgs[off:off + lim]
        out = {"session": {"id": s["id"], "title": s["title"], "updated_at_ms": 1796000000000},
               "total": len(msgs), "messages": page, "warnings": []}
        out.update(spec.get("read_output", {}))
        print(json.dumps(out)); sys.exit(1 if spec.get("read_partial") else 0)
    if cmd == "search":
        q = opt("--query").lower()
        items = [{"session_id": s["id"], "title": s["title"], "last_activity": s["last"],
                  "message_matches": 1, "snippets": [{"ordinal": 0, "role": "user", "text": m["text"]}]}
                 for s in spec["sessions"] for m in s["messages"] if q in m["text"].lower()]
        key = spec.get("result_key", "results")
        items.sort(key=lambda item: item.get("last_activity") or "", reverse=True)
        out = {key: items[:int(opt("--limit", len(items)))], "warnings": spec.get("warnings", []), "errors": spec.get("errors", [])}
        if spec.get("include_total"):
            out["total_matched_sessions"] = len(items)
        print(json.dumps(out))
        sys.exit(1 if spec.get("partial") else 0)
    if cmd == "list":
        key = spec.get("list_key", "results")
        title = (opt("--title") or "").lower()
        print(json.dumps({key: [{"id": s["id"], "title": s["title"], "last_activity": s["last"]}
                                for s in spec["sessions"] if title in s["title"].lower()]}))
    if cmd == "doctor":
        print(json.dumps({"root": "fake history", "warnings": []}))
''')


def msgs(*texts):
    return [{"ordinal": i, "role": "user" if i % 2 == 0 else "assistant", "text": t} for i, t in enumerate(texts)]


def isolate_env(test):
    """Run the test with the developer's AGENT_SESSIONS_PLAIN_ERRORS removed; restored on cleanup."""
    patcher = patch.dict(AS.os.environ)
    patcher.start()
    test.addCleanup(patcher.stop)
    AS.os.environ.pop(AS.PLAIN_ERRORS_ENV, None)


class Base(unittest.TestCase):
    def setUp(self):
        isolate_env(self)
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = {n: dict(b) for n, b in AS.BACKENDS.items()}
        self.root = Path(self.tmp.name)

    def tearDown(self):
        for n, b in self.saved.items():
            AS.BACKENDS[n] = b
        self.tmp.cleanup()

    def fake(self, name, spec, **caps):
        script = self.root / f"{name}.py"
        script.write_text(FAKE)
        script.with_suffix(".json").write_text(json.dumps(spec))
        AS.BACKENDS[name] = {**self.saved[name], "script": script, **caps}

    def only(self, *names):
        for n in list(AS.BACKENDS):
            if n not in names:
                AS.BACKENDS[n] = {**self.saved[n], "script": self.root / "missing.py"}


def read_ns(session, **kw):
    base = dict(session=session, platform=None, head=None, tail=None, offset=None, limit=None,
                ordinal=None, char_offset=None, max_chars=100, commentary=False, raw=False)
    base.update(kw)
    return Namespace(**base)


class Helpers(unittest.TestCase):
    def test_iso_time(self):
        self.assertEqual(AS.iso_time(1796000000000), AS.iso_time(1796000000))
        self.assertTrue(AS.iso_time("2026-12-03T01:00:00Z").startswith("2026-12-03T09:00:00+08:00"))
        for value in (None, 0, False, "invalid", 10**100, "1970-01-01T00:00:00Z"):
            self.assertIsNone(AS.iso_time(value))

    def test_bound_time_adds_timezone(self):
        self.assertEqual(AS.bound_time("2026-12-01"), "2026-12-01T00:00:00+08:00")

    def test_split_platform_id(self):
        self.assertEqual(AS.split_platform_id("dsh:session-1"), ("dsh", "session-1"))
        self.assertEqual(AS.split_platform_id("antigravity:abc"), ("agy", "abc"))
        self.assertEqual(AS.split_platform_id("abc:def"), (None, "abc:def"))

    def test_typo_suggestions_only_autocorrect_clear_winners(self):
        # options only correct to options, subcommands only to subcommands
        self.assertEqual([v for v, _ in AS.rank_suggestions("--limt", ["--limit", "list"])], ["--limit"])
        self.assertTrue(AS.confident([("--limit", 0.92)]))
        self.assertTrue(AS.confident([("--title", 0.92), ("--until", 0.77)]))
        self.assertFalse(AS.confident([("--tail", 0.8), ("--title", 0.73)]))  # near tie
        self.assertFalse(AS.confident([("read", 0.67)]))  # too far off
        self.assertFalse(AS.confident([]))


class Process(unittest.TestCase):
    def test_cli_streams_use_utf8_even_with_ascii_environment(self):
        env = {**os.environ, "PYTHONUTF8": "0", "PYTHONIOENCODING": "ascii:strict"}
        p = subprocess.run([sys.executable, "-B", AS.__file__, "serch", "--text"],
                           capture_output=True, encoding="utf-8", env=env, timeout=10)
        self.assertEqual(p.returncode, 2)
        self.assertIn("✗", p.stderr)

    @unittest.skipIf(AS.WINDOWS, "the Windows installer uses a .cmd launcher instead of a symlink")
    def test_cli_runs_through_symlinked_entry(self):
        with tempfile.TemporaryDirectory() as tmp:
            link = Path(tmp) / "agent-sessions"
            link.symlink_to(Path(AS.__file__).resolve())
            p = subprocess.run([sys.executable, "-B", str(link), "--help"],
                               capture_output=True, encoding="utf-8", timeout=10)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("usage: agent-sessions", p.stdout)

    def test_backend_utf8_and_invalid_bytes(self):
        env = {"PYTHONUTF8": "0", "PYTHONIOENCODING": "ascii:strict"}
        script = ("import os, sys; print(os.environ['PYTHONUTF8']); print('中文'); "
                  "sys.stderr.buffer.write(bytes([255]))")
        with patch.dict(os.environ, env):
            p = AS.spawn_backend([sys.executable, "-B", "-c", script], 10)
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "1\n中文\n", "\ufffd"))

    def test_windows_timeout_falls_back_when_taskkill_fails(self):
        cmd = [sys.executable, "-B", "slow.py"]
        with patch.object(AS, "WINDOWS", True), \
             patch.object(subprocess, "CREATE_NEW_PROCESS_GROUP", 512, create=True), \
             patch.object(subprocess, "Popen") as popen, \
             patch.object(subprocess, "run", side_effect=OSError("taskkill unavailable")) as taskkill:
            proc = popen.return_value
            proc.pid = 12345
            proc.communicate.side_effect = [subprocess.TimeoutExpired(cmd, 1), ("", "")]
            with self.assertRaises(subprocess.TimeoutExpired):
                AS.spawn_backend(cmd, 1)
            self.assertEqual(popen.call_args.kwargs["creationflags"], 512)
            self.assertNotIn("start_new_session", popen.call_args.kwargs)
            self.assertEqual(taskkill.call_args.args[0], ["taskkill", "/T", "/F", "/PID", "12345"])
            proc.kill.assert_called_once_with()

    @unittest.skipUnless(AS.WINDOWS, "requires Windows process-tree cleanup")
    def test_windows_timeout_terminates_backend_and_child(self):
        with tempfile.TemporaryDirectory() as tmp:
            parent_pid = Path(tmp) / "parent.pid"
            child_pid = Path(tmp) / "child.pid"
            child = "import os, sys, time; from pathlib import Path; Path(sys.argv[1]).write_text(str(os.getpid())); time.sleep(20)"
            parent = textwrap.dedent('''
                import os, subprocess, sys, time
                from pathlib import Path
                Path(sys.argv[1]).write_text(str(os.getpid()))
                subprocess.Popen([sys.executable, "-B", "-c", sys.argv[3], sys.argv[2]])
                time.sleep(20)
            ''')
            with self.assertRaises(subprocess.TimeoutExpired):
                AS.spawn_backend([sys.executable, "-B", "-c", parent, str(parent_pid), str(child_pid), child], 2)
            for pid_file in (parent_pid, child_pid):
                pid = pid_file.read_text(encoding="ascii")
                with self.subTest(pid=pid):
                    result = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                                            capture_output=True, check=True, timeout=10)
                    self.assertNotIn(f',"{pid}",'.encode("ascii"), result.stdout)


class Read(Base):
    def test_autodetects_platform(self):
        self.only("dsh", "agy")
        self.fake("dsh", {"sessions": [{"id": "session-aaa", "title": "D", "last": "", "messages": msgs("x")}]})
        self.fake("agy", {"sessions": [{"id": "2876e311", "title": "A", "last": "", "messages": msgs("a", "b", "c")}]})
        out = AS.cmd_read(read_ns("2876", offset=0, limit=2))
        self.assertEqual(out["platform"], "agy")
        self.assertEqual(out["session"]["title"], "A")
        self.assertEqual(out["session"]["messages"], 3)
        self.assertEqual([m["text"] for m in out["messages"]], ["a", "b"])

    def test_ambiguous_across_platforms(self):
        self.only("codex", "claude-code")
        self.fake("codex", {"sessions": [{"id": "01a1", "title": "C", "last": "", "messages": msgs("x")}]})
        self.fake("claude-code", {"sessions": [{"id": "01a2", "title": "T", "last": "", "messages": msgs("y")}]})
        with self.assertRaises(LookupError) as cm:
            AS.cmd_read(read_ns("01a"))
        self.assertIn("ambiguous", str(cm.exception))
        # platform prefix resolves it
        self.assertEqual(AS.cmd_read(read_ns("claude-code:01a", offset=0, limit=1))["platform"], "claude-code")

    def test_not_found(self):
        self.only("dsh")
        self.fake("dsh", {"sessions": []})
        with self.assertRaises(LookupError):
            AS.cmd_read(read_ns("nope"))

    def test_head_tail_emulated_without_backend_support(self):
        self.only("codex")
        self.fake("codex", {"no_head": True, "sessions": [
            {"id": "c1", "title": "C", "last": "", "messages": msgs(*"abcdefghij")}]},
            read_flags={"ordinal"})
        out = AS.cmd_read(read_ns("c1", head=2, tail=3))
        self.assertEqual([m["text"] for m in out["messages"]], ["a", "b", "h", "i", "j"])
        self.assertEqual(out["omitted_messages"], 5)


class Search(Base):
    def test_merges_results_and_matches_and_flags_partial(self):
        self.only("dsh", "codex")
        self.fake("dsh", {"result_key": "results", "sessions": [
            {"id": "session-1", "title": "old", "last": "2026-11-01T00:00:00+08:00", "messages": msgs("CDN here")}]})
        self.fake("codex", {"result_key": "matches", "partial": True, "warnings": ["w1"], "sessions": [
            {"id": "c1", "title": "new", "last": "2026-12-01T00:00:00+08:00", "messages": msgs("cdn link")}]})
        a = Namespace(query="CDN", platform=None, title=None, workspace=None, since=None, until=None,
                      limit=10, offset=0, max_chars=50, full_scan=True)
        out = AS.cmd_search(a)
        self.assertEqual([r["platform"] for r in out["results"]], ["codex", "dsh"])  # newest first
        self.assertEqual(out["results"][0]["snippets"][0]["text"], "cdn link")
        st = {p["platform"]: p for p in out["platforms"]}
        self.assertTrue(st["codex"]["partial"])
        self.assertFalse(st["claude-code"]["ok"])  # missing backend is reported, not fatal


# Every error code the dispatcher can raise from the CLI, with its exit code.
ERROR_CASES = [
    (["search"], "CLI_ARGS_MISSING", 2),
    (["read"], "CLI_ARGS_MISSING", 2),
    ([], "CLI_ARGS_MISSING", 2),
    (["frob"], "CLI_PARSE_ERROR", 2),
    (["serch"], "CLI_PARSE_ERROR", 2),
    (["rd", "x"], "CLI_PARSE_ERROR", 2),
    (["list", "--bogus"], "CLI_PARSE_ERROR", 2),
    (["list", "--limt", "2"], "CLI_PARSE_ERROR", 2),
    (["list", "--limit", "abc"], "CLI_PARSE_ERROR", 2),
    (["list", "--since", "yesterday"], "CLI_INPUT_ERROR", 2),
    (["list", "--until", "2026-13-45"], "CLI_INPUT_ERROR", 2),
    (["list", "-p", "foo"], "CLI_INPUT_ERROR", 2),
    (["list", "--limit", "0"], "CLI_INPUT_ERROR", 2),
    (["search", "foo", "--max-chars", "0"], "CLI_INPUT_ERROR", 2),
    (["search", "foo", "--offset", "-5"], "CLI_INPUT_ERROR", 2),
    (["search", "foo", "--offset=-5"], "CLI_INPUT_ERROR", 2),
    (["search", " "], "CLI_INPUT_ERROR", 2),
    (["read", "dsh:session-1", "--head", "0", "--tail", "0"], "CLI_INPUT_ERROR", 2),
    (["read", "nope", "-p", "dsh"], "SESSION_NOT_FOUND", 3),
    (["read", "foo:bar", "-p", "dsh"], "SESSION_NOT_FOUND", 3),
    (["read", "01a", "-p", "codex,claude-code"], "SESSION_AMBIGUOUS", 3),
    (["read", "dsh:session-1", "--char-offset", "100"], "CLI_INPUT_ERROR", 2),
    (["read", "dsh:session-1", "--commentary"], "READ_OPTION_UNSUPPORTED", 2),
    (["read", "dsh:session-1", "--offset", "999"], "READ_OUT_OF_RANGE", 2),
    (["list", "-p", "agy"], "BACKEND_UNAVAILABLE", 1),
    (["read", "agy:missing"], "BACKEND_MISSING", 1),
    (["list", "--json", "--text"], "CLI_PARSE_ERROR", 2),
    (["search", "--encode"], "CLI_PARSE_ERROR", 2),
    (["search", "--query", "--encode"], "CLI_PARSE_ERROR", 2),
    (["list", "--title", "--encode"], "CLI_PARSE_ERROR", 2),
]


class Output(Base):
    def invoke(self, argv):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            exit_code = AS.main(argv)
        return exit_code, stdout.getvalue(), stderr.getvalue()

    def test_error_matrix_and_streams(self):
        self.only("dsh", "codex", "claude-code")
        for name, sid in (("dsh", "session-1"), ("codex", "01a1"), ("claude-code", "01a2")):
            self.fake(name, {"sessions": [{"id": sid, "title": name, "last": "", "messages": msgs("x", "y")} ]})
        for argv, code, expected_exit in ERROR_CASES:
            with self.subTest(argv=argv):
                exit_code, stdout, stderr = self.invoke([*argv, "--json"])
                out = json.loads(stdout)
                self.assertEqual((exit_code, out["status"], out["error"]["code"]), (expected_exit, "error", code))
                self.assertFalse(out["ok"])
                self.assertEqual(out["schema_version"], "agent-sessions/3")
                self.assertIn("agent-sessions ", out["error"]["hint"])
                self.assertTrue(out["error"]["next_command"].startswith("agent-sessions "))
                self.assertTrue(out["error"]["next_command"].endswith(" --json"))
                self.assertEqual(stderr, "")
                if "--limt" in argv:
                    self.assertEqual(out["error"]["details"]["suggestion"], "--limit")
                    # a close typo hands back the caller's own command, corrected
                    self.assertEqual(out["error"]["next_command"], "agent-sessions list --limit 2 --json")
                if "serch" in argv:
                    self.assertEqual(out["error"]["details"]["suggestion"], "search")
                    self.assertTrue(out["error"]["next_command"].startswith("agent-sessions search"))
                if argv[:1] == ["rd"]:
                    # a weak guess is listed, never auto-applied
                    self.assertNotIn("suggestion", out["error"]["details"])
                    self.assertEqual(out["error"]["details"]["suggestions"][0]["value"], "read")
                    self.assertEqual(out["error"]["details"]["suggestions"][0]["command"], "agent-sessions read x --json")
                    self.assertEqual(out["error"]["next_command"], "agent-sessions --help --json")
                if code == "SESSION_AMBIGUOUS":
                    self.assertEqual([c["session_id"] for c in out["error"]["details"]["candidates"]], ["01a2", "01a1"])
                    self.assertEqual(out["error"]["next_command"], "agent-sessions list -p codex,claude-code --json")
                    for row in out["error"]["details"]["candidates"]:
                        self.assertNotIn(row["session_id"], out["error"]["hint"] + out["error"]["next_command"])
                        self.assertNotIn("export", row)
        with patch.object(AS, "fan_out", side_effect=AssertionError("validation must precede fan-out")):
            for argv in (["list", "--since", "yesterday"], ["read", "dsh:missing", "--char-offset", "2"]):
                self.assertEqual(self.invoke([*argv, "--json"])[0], 2)
        exit_code, stdout, stderr = self.invoke(["search", "--text"])
        self.assertEqual((exit_code, stdout), (2, ""))
        self.assertIn("✗ Missing --query\n  Hint:", stderr)
        self.assertIn("\n  Next: agent-sessions ", stderr)
        self.assertNotIn("--json", stderr)

    def test_ambiguity_rebuilds_selectors_and_sorts_activity(self):
        for name, stamp in (("codex", 1796000000000), ("claude-code", 1795000000000),
                            ("dsh", 0), ("agy", 1794000000000)):
            self.fake(name, {"sessions": [{"id": "same", "title": "untrusted\n\t--raw", "messages": msgs("x")}],
                             "read_output": {"session": {"id": "same", "title": "title\n\x1b--bad",
                                                         "cwd": "foo\rbar", "updated_at_ms": stamp}}})
        for flags in (["--offset", "0", "--limit", "1", "--char-offset", "0"],
                      ["--head", "0", "--tail", "2"], ["--ordinal", "0", "--char-offset", "1"],
                      ["--section", "1,3-5"]):
            argv = ["-p=cc", "read", "-pall", "sa", "--session=sa", "--commentary", "--raw",
                    "--keep-injected", "--max-chars=4000", *flags, "--json"]
            code, stdout, _ = self.invoke(argv)
            self.assertEqual(code, 3)
            error = json.loads(stdout)["error"]
            rows = error["details"]["candidates"]
            self.assertEqual([r["platform"] for r in rows], ["codex", "claude-code", "agy", "dsh"])
            self.assertEqual(error["details"]["total_candidates"], 4)
            self.assertIn("--commentary", error["hint"])
            for row in rows:
                args = shlex.split(row["read"])[1:]
                self.assertEqual(args[:2], ["read", row["platform"] + ":same"])
                self.assertEqual(row["title"], "title --bad")
                self.assertEqual(row["workspace"], "foo bar")
                self.assertNotIn("--bad", args)
                self.assertEqual("--commentary" in args, row["platform"] in ("agy", "codex"))
                for value in flags + ["--json", "--keep-injected", "--raw", "--max-chars", "4000"]:
                    self.assertIn(value, args)
                parsed = AS.build_parser().parse_args(args)
                self.assertIsNone(parsed.session_named)
                self.assertIsNone(parsed.platform)

    def test_ambiguity_legacy_truncation_and_partial_detection(self):
        legacy = AS.backend_failure("agy", "Ambiguous session prefix: " + ", ".join(f"x{i}" for i in range(10)))
        timeout = AS.backend_failure("codex", "timeout", code="BACKEND_TIMEOUT")
        with patch.object(AS, "fan_out", return_value={"agy": legacy, "codex": timeout}):
            err = json.loads(self.invoke(["read", "x", "--json"])[1])["error"]
        self.assertEqual(err["next_command"], "agent-sessions list -p agy --json")
        self.assertIsNone(err["details"]["total_candidates"])
        self.assertTrue(err["details"]["candidates_truncated"])
        self.assertEqual(err["details"]["failed_platforms"], ["codex"])
        self.assertNotIn("--max-chars", err["details"]["candidates"][0]["read"])
        for value in (["read", "--session="], ["read", "cc:"], ["export", "agy:  "]):
            with patch.object(AS, "fan_out") as fan:
                code, out, _ = self.invoke([*value, "--json"])
                self.assertEqual((code, json.loads(out)["error"]["code"]), (2, "CLI_INPUT_ERROR"))
                fan.assert_not_called()
        with patch.object(AS, "run_backend", return_value=legacy), self.assertRaises(AS.CliError) as exc:
            AS.load_conversation("agy", "x", read_ns("x"))
        self.assertEqual(exc.exception.code, "SESSION_IDENTITY_UNCONFIRMED")

    def test_structured_error_streams_and_counts(self):
        payload = dict(code="SESSION_AMBIGUOUS", message="Ambiguous", candidates=["x1", "x2"],
                       total_candidates=13, candidates_truncated=True)
        bad = json.dumps(dict(code="UNRECOGNIZED", error="oops"))
        for stdout, stderr in [("invalid", json.dumps({"error": payload})),
                               (json.dumps(dict(payload, error="ambiguous")), bad)]:
            with patch.object(AS, "spawn_backend", return_value=subprocess.CompletedProcess([], 2, stdout, stderr)):
                result = AS._run_backend("claude-code", [])
            self.assertEqual(result["code"], "SESSION_AMBIGUOUS")
            err = AS.ambiguity_error(read_ns("x"), "x", {"claude-code": result, "agy": {"ok": True, "data": {"id": "x"}}})
            self.assertEqual(err.details["total_candidates"], 14)
            self.assertTrue(err.details["candidates_truncated"])
            self.assertEqual(len(err.details["candidates"]), 3)
        with patch.object(AS, "spawn_backend", return_value=subprocess.CompletedProcess([], 2, bad, "")):
            self.assertEqual(AS._run_backend("dsh", [])["code"], "BACKEND_ERROR")

    def test_merge_before_limit_and_block_unresolved_candidates(self):
        rows = [dict(session_id=f"x{i}", last_activity=1795000000+i) for i in range(10)]
        rows[9].update(status="identity_conflict", header_id="different")
        rows[8].update(status="multiple_sources", source_count=2, source_dirs=["one", "two"])
        rows[7].update(status="missing_body")
        failure = AS.backend_failure("dsh", "ambiguous", code="SESSION_AMBIGUOUS",
                                     backend_error=dict(candidates=rows, total_candidates=10, candidates_truncated=False))
        probe = {"dsh": failure, "agy": {"ok": True, "data": {"id": "x9", "updated_at_ms": 1796000000000}}}
        with patch.object(AS, "fan_out", return_value=probe):
            code, out, _ = self.invoke(["export", "x", "--json"])
        self.assertEqual(code, 3)
        details = json.loads(out)["error"]["details"]
        self.assertEqual(details["total_candidates"], 11)
        self.assertTrue(details["candidates_truncated"])
        shown = details["candidates"]
        self.assertEqual(len(shown), 10)
        self.assertEqual(shown[0]["platform"], "agy")
        self.assertEqual(shown[-1]["session_id"], "x1")
        for row in shown[1:4]:
            self.assertNotIn("read", row)
            self.assertNotIn("export", row)

    def test_json_help_tree_options_and_examples(self):
        for path in ([], ["read"], ["skill"], ["skill", "install"], ["search"], ["list"], ["doctor"],
                     ["export"], ["skill", "status"], ["skill", "uninstall"]):
            with self.subTest(path=path):
                code, stdout, stderr = self.invoke([*path, "--json", "--help"])
                self.assertEqual((code, stderr), (0, ""))
                self.assertNotIn("==SUPPRESS==", stdout)
                doc = json.loads(stdout)
                self.assertEqual((doc["command"], doc["status"], doc["ok"]), ("help", "ok", True))
                schema = doc["help"]
                self.assertEqual(schema["path"], ["agent-sessions", *path])
                self.assertEqual(schema["name"], schema["path"][-1])
                self.assertTrue(schema["description"])
                self.assertTrue(schema["usage"].startswith(" ".join(schema["path"])))
                self.assertIn(["--json", "--text"], schema["mutually_exclusive"])
                self.assertTrue(schema["examples"])
                for example in schema["examples"]:
                    AS.build_parser().parse_args(shlex.split(example)[1:])
                options = {o["long"]: o for o in schema["options"]}
                self.assertFalse(options["--help"]["takes_value"])
                self.assertTrue(options["--platform"]["takes_value"])
                self.assertEqual(options["--platform"]["short"], "-p")
                if path == ["search"]:
                    self.assertFalse(options["--recent-only"]["takes_value"])
                    self.assertIn("agent-sessions search --query=--encode", schema["examples"])
                if path == ["read"]:
                    self.assertEqual(options["--max-chars"]["default"], 4000)
                    self.assertEqual(schema["arguments"][0]["name"], "session")
                if path in ([], ["skill"]):
                    self.assertTrue(schema["subcommands"])
                    self.assertTrue(all(sub["description"] for sub in schema["subcommands"]))

    def test_help_order_native_help_typos_and_literal_queries(self):
        for argv, name in ((["--help", "--json"], "agent-sessions"), (["read", "--json", "-h"], "read"),
                           (["-p", "codex", "skill", "--platform=agy", "install", "--help", "--json"], "install")):
            self.assertEqual(json.loads(self.invoke(argv)[1])["help"]["name"], name)
        stdout = io.StringIO()
        with self.assertRaises(SystemExit) as exc, redirect_stdout(stdout):
            AS.main(["--help"])
        self.assertEqual(exc.exception.code, 0)
        self.assertTrue(stdout.getvalue().startswith("usage: agent-sessions"))
        for argv in (["--json", "--text", "--help"], ["serch", "--json", "--help"],
                     ["skill", "instal", "--help", "--json"], ["search", "--", "--help", "--json"]):
            code, out, _ = self.invoke(argv)
            self.assertEqual((code, json.loads(out)["error"]["code"]), (2, "CLI_PARSE_ERROR"))
            if "serch" in argv:
                self.assertEqual(json.loads(out)["error"]["details"]["suggestion"], "search")
        self.only("codex")
        self.fake("codex", {"sessions": []})
        literal = self.invoke(["search", "--query=--help", "--json"])
        self.assertEqual(json.loads(literal[1])["query"], "--help")
        next_cmd = json.loads(self.invoke(["rd", "x", "--json"])[1])["error"]["next_command"]
        self.assertEqual(json.loads(self.invoke(shlex.split(next_cmd)[1:])[1])["command"], "help")

    def test_partial_diagnostics_aliases_and_doctor(self):
        self.only("dsh")
        self.fake("dsh", {"partial": True, "warnings": ["one", '{"session_id":"s","error":"two"}', "three", "four"],
                          "errors": [{"session_id": "s", "error": "missing content"}], "sessions": []})
        for argv in (["search", "--query", "none", "-p", "dsh,agy"], ["-p", "dsh,", "search", "none"]):
            exit_code, stdout, stderr = self.invoke([*argv, "--json"])
            out = json.loads(stdout)
            self.assertEqual((exit_code, out["status"], out["complete"], stderr), (0, "partial" if "dsh,agy" in argv else "ok", False, ""))
            row = out["platforms"][0]
            self.assertEqual(row["warnings_omitted"], 1)
            self.assertEqual(row["warnings"][1]["session_id"], "s")
            self.assertEqual(row["errors"][0]["message"], "missing content")
            if "agy" in argv[-1]:
                self.assertEqual(out["failed_platforms"], ["agy"])
        self.assertEqual(self.invoke(["doctor", "-p", "dsh,agy", "--json"])[0], 1)
        self.assertEqual(self.invoke(["doctor", "-p", "dsh", "--json"])[0], 0)
        self.assertEqual(AS.widen_command(Namespace(platform=None, json=True)), "agent-sessions list --json")
        exit_code, stdout, _ = self.invoke(["search", "none", "-p", "dsh", "--text"])
        self.assertEqual(exit_code, 0)
        self.assertIn("no matches", stdout)
        self.assertIn("* = partial", stdout)

    def test_search_paging_counts_and_followable_commands(self):
        self.only("dsh")
        self.fake("dsh", {"include_total": True, "sessions": [
            {"id": f"s{i}", "title": "topic", "last": f"2026-12-0{i+1}T00:00:00+08:00", "messages": msgs("CDN here")} for i in range(5)]})
        argv = ["search", "CDN", "-p", "dsh", "--title", "topic", "--since", "2026-12-01", "--recent-only", "--limit", "2", "--json"]
        seen = []
        for expected_offset in (0, 2, 4):
            exit_code, stdout, _ = self.invoke(argv)
            out = json.loads(stdout)
            self.assertEqual((exit_code, out["offset"], out["matched_sessions"]), (0, expected_offset, 5))
            seen += [r["session_id"] for r in out["results"]]
            if expected_offset < 4:
                self.assertTrue(out["has_more"])
                self.assertGreater(out["next_offset"], expected_offset)
                argv = shlex.split(out["next_command"])[1:]
                self.assertIn("--recent-only", argv)
                self.assertIn("2026-12-01", argv)
            else:
                self.assertFalse(out["has_more"])
                self.assertIsNone(out["next_offset"])
        self.assertEqual(len(set(seen)), 5)
        out = json.loads(self.invoke(["list", "-p", "dsh", "--limit", "2", "--json"])[1])
        self.assertEqual((out["limit"], out["returned"], out["has_more"], out["truncated"]), (2, 2, True, True))

    def test_message_continuation_and_sample_paging(self):
        self.only("dsh", "agy", "claude-code")
        for name in ("dsh", "agy", "claude-code"):
            self.fake(name, {"sessions": [{"id": "s1", "title": "title", "last": "", "messages": msgs("x"*104, "b")}]})
            argv = ["read", "--session", f"{name}:s1", "--offset", "0", "--limit", "1", "--max-chars", "100", "--json"]
            out = json.loads(self.invoke(argv)[1])
            message = out["messages"][0]
            self.assertTrue(message["truncated"])
            self.assertEqual(message["next_char_offset"], 100)
            command = message["next_command"]
            self.assertIn("--ordinal 0", command)
            self.assertIn("--char-offset 100", command)
            self.assertTrue(command.endswith(" --json"))
            follow = json.loads(self.invoke(shlex.split(command)[1:])[1])
            self.assertEqual(follow["messages"][0]["text"], "xxxx")
            self.assertEqual(follow["messages"][0]["char_offset"], 100)
            self.assertFalse(follow["complete"])
        self.assertEqual(AS.public_command(["search", "a' b; $(ignored)"], Namespace(json=True)), "agent-sessions search 'a'\"'\"' b; $(ignored)' --json")

    def test_sampling_from_single_scan_and_backend_partial_read(self):
        self.only("codex")
        for spec_extra in ({"fail_tail": True}, {"read_partial": True}, {}):
            with self.subTest(spec_extra=spec_extra):
                self.fake("codex", {**spec_extra, "sessions": [{"id": "c1", "title": "C", "last": "", "messages": msgs(*"abcdefghij")}]}, read_flags={"ordinal"})
                exit_code, stdout, _ = self.invoke(["read", "codex:c1", "--head", "2", "--tail", "3", "--json"])
                out = json.loads(stdout)
                self.assertEqual(exit_code, 0)
                self.assertEqual(out["status"], "partial" if spec_extra.get("read_partial") else "ok")
                # One scan supplies both ends; a second tail request is no longer needed.
                self.assertEqual(out["returned"], 5)
                self.assertEqual(out["next_offset"], 2)
                self.assertIn("--offset 2", out["next_command"])
        for head, tail, expected in ((0, 3, "hij"), (2, 0, "ab")):
            out = json.loads(self.invoke(["read", "codex:c1", "--head", str(head), "--tail", str(tail), "--json"])[1])
            self.assertEqual("".join(m["text"] for m in out["messages"]), expected)

    def test_backend_errors_internal_errors_and_source_guard(self):
        self.only("dsh")
        self.fake("dsh", {"sessions": []})
        for r, code in ((AS.backend_failure("dsh", "timeout", code="BACKEND_TIMEOUT"), "BACKEND_TIMEOUT"),
                        (AS.backend_failure("dsh", "sessions.py read --session s1: raise --max-chars"), "BACKEND_ERROR"),
                        (AS.backend_failure("dsh", "char-offset exceeds message length (3)"), "READ_OUT_OF_RANGE")):
            with patch.object(AS, "fan_out", return_value={"dsh": {"ok": True, "data": {"session": {"id": "s1"}, "total": 1}}}), patch.object(AS, "run_backend", return_value=r):
                exit_code, stdout, stderr = self.invoke(["read", "dsh:s1", "--offset", "0", "--limit", "1", "--json"])
            out = json.loads(stdout)
            self.assertEqual(out["error"]["code"], code)
            self.assertEqual(exit_code, 2 if code == "READ_OUT_OF_RANGE" else 1)
            self.assertNotIn("sessions.py", out["error"]["message"])
            self.assertEqual(stderr, "")
        with patch.object(AS, "cmd_list", side_effect=RuntimeError("unexpected")):
            exit_code, stdout, stderr = self.invoke(["list", "--json"])
        self.assertEqual((exit_code, json.loads(stdout)["error"]["code"], stderr), (1, "CLI_INTERNAL_ERROR", ""))
        for outcome, code in ((subprocess.TimeoutExpired("fake", 180), "BACKEND_TIMEOUT"),
                              (subprocess.CompletedProcess([], 2, "", "usage: sessions.py read"), "BACKEND_ERROR")):
            with patch.object(AS, "spawn_backend", side_effect=outcome if isinstance(outcome, Exception) else None,
                              return_value=outcome if not isinstance(outcome, Exception) else None):
                result = AS._run_backend("dsh", ["read", "--session", "s1"])
            self.assertFalse(result["ok"])
            self.assertEqual(result["code"], code)
        payload = {"error": "storage cap", "hint": "Try `python3 sessions.py read --session s1 --offset 0 --limit 1 --max-chars 20000`."}
        with patch.object(AS, "spawn_backend", return_value=subprocess.CompletedProcess([], 2, json.dumps(payload), "")):
            result = AS._run_backend("dsh", ["read", "--session", "s1"])
        a = read_ns("dsh:s1")
        a.json = True
        err = AS.to_error_payload(AS.backend_error("dsh", result, a, "s1"), a, [])
        self.assertNotIn("sessions.py", err["hint"])
        self.assertEqual(err["next_command"], "agent-sessions read dsh:s1 --offset 0 --limit 1 --max-chars 20000 --json")
        failure = AS.backend_failure("dsh", "session selector matched 2 logs: session-111, session-222")
        self.assertEqual(failure["code"], "SESSION_AMBIGUOUS")
        self.assertEqual([r["session_id"] for r in AS.ambiguity_candidates("dsh", failure, a)], ["session-111", "session-222"])
        source = (HERE.parent / "scripts" / "agent_sessions.py").read_text(encoding="utf-8")
        for forbidden in ('sys.exit("', 'sys.exit(f"', 'LookupError(json.dumps'):
            self.assertNotIn(forbidden, source)


def guidance_paths(value, path="$"):
    """Where next-step guidance keys occur anywhere inside a payload."""
    found = []
    if isinstance(value, dict):
        for key, item in value.items():
            if key in AS.GUIDANCE_KEYS:
                found.append(f"{path}.{key}")
            found += guidance_paths(item, f"{path}.{key}")
    elif isinstance(value, list):
        for i, item in enumerate(value):
            found += guidance_paths(item, f"{path}[{i}]")
    return found


class PlainErrors(Base):
    """AGENT_SESSIONS_PLAIN_ERRORS=1 is the baseline arm of the hint A/B evaluation."""
    invoke = Output.invoke

    def setUp(self):
        super().setUp()
        self.only("dsh", "codex", "claude-code")
        for name, sid in (("dsh", "session-1"), ("codex", "01a1"), ("claude-code", "01a2")):
            self.fake(name, {"sessions": [{"id": sid, "title": name, "last": "", "messages": msgs("x", "y")}]})

    def run_both(self, argv):
        normal = self.invoke(argv)
        with patch.dict(AS.os.environ, {AS.PLAIN_ERRORS_ENV: "1"}):
            plain = self.invoke(argv)
        return normal, plain

    def test_error_matrix_keeps_code_message_and_facts_drops_guidance(self):
        for argv, code, expected_exit in ERROR_CASES:
            with self.subTest(argv=argv):
                (n_exit, n_out, n_err), (p_exit, p_out, p_err) = self.run_both([*argv, "--json"])
                normal, plain = json.loads(n_out), json.loads(p_out)
                self.assertEqual((p_exit, plain["status"], plain["ok"], plain["error"]["code"]), (expected_exit, "error", False, code))
                self.assertEqual(p_exit, n_exit)
                # same message, minus argparse's own typo suggestion (Python 3.15+ adds it by default)
                self.assertEqual(plain["error"]["message"], re.sub(r", maybe you meant '[^']*'\?", "", normal["error"]["message"]))
                self.assertEqual(plain["error"]["details"], AS.strip_guidance(normal["error"]["details"]))
                self.assertEqual(set(plain["error"]), {"code", "message", "details"})
                self.assertEqual(guidance_paths(plain), [])
                self.assertIn("next_command", normal["error"])  # switch off: unchanged
                self.assertEqual((n_err, p_err), ("", ""))
                if code == "SESSION_AMBIGUOUS":
                    # candidate IDs are facts about the error; their ready-made read commands are guidance
                    self.assertEqual([c["session_id"] for c in plain["error"]["details"]["candidates"]], ["01a2", "01a1"])
                    self.assertIn("read", normal["error"]["details"]["candidates"][0])
                if "serch" in argv or "--limt" in argv:
                    self.assertIn("suggestion", normal["error"]["details"])
                    self.assertNotIn("Did you mean", p_out)
                    self.assertNotIn("maybe you meant", plain["error"]["message"])  # argparse's own, Python 3.15+
                if argv[:1] == ["rd"]:
                    # weak guesses: the ranked candidate list and its commands are guidance too
                    self.assertIn("Not sure what", normal["error"]["hint"])
                    self.assertEqual(normal["error"]["details"]["suggestions"][0]["value"], "read")
                    self.assertNotIn("suggestions", plain["error"]["details"])
                    self.assertNotIn("Candidates", p_out)

    def test_ambiguous_plain_export_preserves_facts_and_strips_nested_raw(self):
        for command in ("read", "export"):
            (_, normal, _), (_, plain, _) = self.run_both([command, "01a", "--json"])
            self.assertEqual(json.loads(plain)["command"], command)
            for row in json.loads(plain)["error"]["details"]["candidates"]:
                self.assertEqual(set(row), {"session_id", "platform", "title", "last_activity", "workspace"})
            first = json.loads(normal)["error"]["details"]["candidates"][0]
            self.assertIn("read", first)
            self.assertEqual("export" in first, command == "export")
            (_, _, full), (code, out, short) = self.run_both([command, "01a", "--text"])
            self.assertEqual((code, out, short), (3, "", full.splitlines()[0] + "\n"))
            self.assertIn("1. [claude-code]", full)
        raw = json.dumps({"candidates": [{"read": "r", "export": "e", "session_id": "s"}],
                          "raw": json.dumps([{"hint": "h", "next_command": "n"}])})
        cleaned = json.loads(AS.strip_guidance({"raw": raw})["raw"])
        self.assertEqual(cleaned["candidates"], [{"session_id": "s"}])
        self.assertEqual(json.loads(cleaned["raw"]), [{}])

    def test_text_mode_prints_only_the_message(self):
        (n_exit, n_out, n_err), (p_exit, p_out, p_err) = self.run_both(["search", "--text"])
        self.assertEqual((n_exit, p_exit, n_out, p_out), (2, 2, "", ""))
        self.assertIn("  Hint: ", n_err)
        self.assertEqual(p_err, "✗ Missing --query\n")
        (_, _, n_err), (_, _, p_err) = self.run_both(["skill", "instal", "--text"])
        self.assertIn("Did you mean", n_err)
        self.assertEqual(p_err.count("\n"), 1)
        self.assertNotIn("Next:", p_err)
        self.assertNotIn("maybe you meant", p_err)

    def test_failed_platform_rows_and_doctor(self):
        for argv in (["search", "x", "-p", "dsh,agy"], ["list", "-p", "dsh,agy"], ["doctor", "-p", "dsh,agy"]):
            with self.subTest(argv=argv):
                (n_exit, n_out, _), (p_exit, p_out, _) = self.run_both([*argv, "--json"])
                normal, plain = json.loads(n_out), json.loads(p_out)
                self.assertEqual(p_exit, n_exit)
                n_row, p_row = normal["platforms"][1], plain["platforms"][1]
                self.assertEqual((p_row["platform"], p_row["ok"], p_row["code"]), ("agy", False, "BACKEND_MISSING"))
                self.assertEqual(p_row["error"], n_row["error"])
                self.assertIn("hint", n_row)
                self.assertEqual(guidance_paths(p_row), [])
                self.assertEqual(plain["platforms"][0], normal["platforms"][0] | {"elapsed_s": plain["platforms"][0]["elapsed_s"]})
        (_, n_text, _), (_, p_text, _) = self.run_both(["doctor", "-p", "dsh,agy", "--text"])
        self.assertIn("Hint:", n_text)
        self.assertNotIn("Hint:", p_text)
        self.assertIn("[ERR] agy", p_text)

    def test_backend_supplied_hints_are_stripped_from_raw_details(self):
        payload = {"error": "storage cap", "hint": "Try `python3 sessions.py read --session s1 --offset 0 --limit 1`.",
                   "next_command": "python3 sessions.py read --session s1"}
        done = subprocess.CompletedProcess([], 2, json.dumps(payload), "")
        with patch.object(AS, "spawn_backend", return_value=done):
            (_, n_out, _), (_, p_out, _) = self.run_both(["read", "dsh:s1", "--json"])
        self.assertIn("Try `agent-sessions read", json.loads(n_out)["error"]["hint"])
        plain = json.loads(p_out)
        self.assertEqual((plain["error"]["code"], plain["error"]["message"]), ("BACKEND_ERROR", "storage cap"))
        self.assertNotIn("hint", p_out)
        self.assertNotIn("next_command", p_out)

    def test_switch_values(self):
        for value, expected in (("1", True), ("true", True), (" YES ", True), ("on", True), ("", False), ("0", False), ("no", False)):
            with self.subTest(value=value), patch.dict(AS.os.environ, {AS.PLAIN_ERRORS_ENV: value}):
                self.assertIs(AS.plain_errors(), expected)
        AS.os.environ.pop(AS.PLAIN_ERRORS_ENV, None)
        self.assertFalse(AS.plain_errors())
        # successful output (pagination commands, empty-result hints) is not error output and stays as is
        with patch.dict(AS.os.environ, {AS.PLAIN_ERRORS_ENV: "1"}):
            out = json.loads(self.invoke(["search", "nothing-matches", "-p", "dsh", "--json"])[1])
        self.assertEqual(out["status"], "ok")
        self.assertIn("next_command", out)


class DashKeywords(Base):
    """Free-text values that start with "-": B hands back a command that runs, A states only facts."""

    def setUp(self):
        super().setUp()
        self.only("dsh", "codex")
        self.fake("dsh", {"sessions": [
            {"id": "session-enc", "title": "thumbnail --encode flag", "last": "2026-12-05T09:00:00+08:00", "messages": msgs("added --encode webp")},
            {"id": "session-race", "title": "go tests", "last": "2026-12-04T09:00:00+08:00", "messages": msgs("run go test -race ./...")}]})
        self.fake("codex", {"list_key": "sessions", "sessions": [
            {"id": "c-encoder", "title": "nvr --encoder", "last": "2026-12-05T20:00:00+08:00", "messages": msgs("pick --encoder hevc")}]})

    def invoke(self, argv, plain=False):
        with patch.dict(AS.os.environ, {AS.PLAIN_ERRORS_ENV: "1"} if plain else {}):
            return Output.invoke(self, argv)

    CASES = [
        # argv, facts expected in details, sessions the repaired command must return
        (["search", "--encode"], {"argument": "--encode"}, {"session-enc", "c-encoder"}),
        (["search", "--encoder", "-p", "codex"], {"argument": "--encoder"}, {"c-encoder"}),
        (["-p", "dsh", "search", "-race"], {"argument": "-race"}, {"session-race"}),
        (["search", "--query", "--encoder"], {"argument": "--query", "value": "--encoder"}, {"c-encoder"}),
        (["search", "--limit", "5", "--", "--encode"], {"argument": "--json"}, {"session-enc", "c-encoder"}),
        (["search", "webp", "--title", "--encode"], {"argument": "--title", "value": "--encode"}, {"session-enc"}),
        (["list", "--title", "--encode"], {"argument": "--title", "value": "--encode"}, {"session-enc", "c-encoder"}),
    ]

    def test_b_next_command_runs_and_returns_the_sessions(self):
        for argv, facts, expected in self.CASES:
            with self.subTest(argv=argv):
                exit_code, stdout, _ = self.invoke([*argv, "--json"])
                err = json.loads(stdout)["error"]
                self.assertEqual((exit_code, err["code"]), (2, "CLI_PARSE_ERROR"))
                self.assertEqual({k: err["details"][k] for k in facts}, facts)
                self.assertIn(f"`{err['next_command']}`", err["hint"])
                self.assertIn("=", err["next_command"])
                exit_code, stdout, _ = self.invoke(shlex.split(err["next_command"])[1:])
                out = json.loads(stdout)
                self.assertEqual((exit_code, out["ok"]), (0, True))  # "partial" only because 3 platforms are absent here
                self.assertTrue(all(p["ok"] for p in out["platforms"] if p["platform"] in ("dsh", "codex")))
                rows = out["results"] if out["command"] == "search" else out["sessions"]
                self.assertEqual({r["session_id"] for r in rows}, expected)

    def test_a_keeps_only_code_message_and_facts(self):
        for argv, facts, _ in self.CASES:
            for fmt in ("--json", "--text"):
                with self.subTest(argv=argv, fmt=fmt):
                    exit_code, stdout, stderr = self.invoke([*argv, fmt], plain=True)
                    self.assertEqual(exit_code, 2)
                    text = stdout + stderr
                    for leak in ("--query=", "--title=", "Run `", "Hint", "Next", "agent-sessions search --", "agent-sessions list --"):
                        self.assertNotIn(leak, text)
                    if fmt == "--json":
                        err = json.loads(stdout)["error"]
                        self.assertEqual(set(err), {"code", "message", "details"})
                        self.assertEqual(guidance_paths(err), [])
                        self.assertEqual({k: err["details"][k] for k in facts}, facts)
                    else:
                        self.assertEqual(stderr.count("\n"), 1)

    def test_quoting_paging_and_untouched_paths(self):
        self.fake("dsh", {"include_total": True, "sessions": [
            {"id": f"s{i}", "title": "t", "last": f"2026-12-0{i + 1}T00:00:00+08:00", "messages": msgs("x --encode y; rm -$x")} for i in range(3)]})
        # shell metacharacters survive the round trip through shlex
        err = json.loads(self.invoke(["search", "-$x", "-p", "dsh", "--json"])[1])["error"]
        self.assertEqual(err["next_command"], "agent-sessions search '--query=-$x' -p dsh --json")
        self.assertEqual(json.loads(self.invoke(shlex.split(err["next_command"])[1:])[1])["returned"], 3)
        # paging a dash keyword keeps it attached with "="
        out = json.loads(self.invoke(["search", "--query=--encode", "-p", "dsh", "--limit", "1", "--title=-t", "--json"])[1])
        self.assertIn("--query=--encode", out["next_command"])
        self.assertIn("--title=-t", out["next_command"])
        page2 = json.loads(self.invoke(shlex.split(out["next_command"])[1:])[1])
        self.assertEqual((page2["ok"], page2["offset"], page2["returned"]), (True, 1, 1))
        # ordinary typos and options without a value keep their earlier handling
        for argv, expected_next in ((["search", "x", "--limt", "2"], "agent-sessions search x --limit 2 --json"),
                                    (["search", "x", "--title", "--json"], "agent-sessions search --help --json"),
                                    (["read", "--foo"], "agent-sessions read --help --json")):
            with self.subTest(argv=argv):
                err = json.loads(self.invoke([*argv, "--json"])[1])["error"]
                self.assertEqual(err["next_command"], expected_next)
                self.assertNotIn("starts with a dash", err["hint"])


class Skill(unittest.TestCase):
    def setUp(self):
        isolate_env(self)
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.home = self.base / "home"
        self.home.mkdir()
        self.repo = self.base / "repo"
        (self.repo / "scripts").mkdir(parents=True)
        (self.repo / "backends" / "dsh").mkdir(parents=True)
        (self.repo / "SKILL.md").write_text("---\nname: agent-sessions\ndescription: test\n---\n# agent-sessions\n")
        (self.repo / "README.md").write_text("# readme\n")
        (self.repo / "scripts" / "agent_sessions.py").write_text("#!/usr/bin/env python3\n")
        (self.repo / "backends" / "dsh" / "sessions.py").write_text("# backend\n")
        self.link_mode = "symlink"
        if AS.WINDOWS:
            probe = self.base / "symlink-probe"
            try:
                probe.symlink_to(self.repo, target_is_directory=True)
            except OSError as err:
                if not AS.windows_symlink_unavailable(err):
                    raise
                self.link_mode = "copy"
            else:
                probe.unlink()

    def tearDown(self):
        self.tmp.cleanup()

    def invoke(self, argv, env_path=None):
        stdout, stderr = io.StringIO(), io.StringIO()
        env = {"PATH": str(env_path if env_path is not None else self.home / ".local" / "bin")}
        with patch.object(AS, "HOME", self.home), patch.object(AS, "SKILL_ROOT", self.repo), patch.dict(AS.os.environ, env):
            with redirect_stdout(stdout), redirect_stderr(stderr):
                code = AS.main(argv)
        return code, stdout.getvalue(), stderr.getvalue()

    def test_install_detected_idempotent_status_and_uninstall(self):
        (self.home / ".claude").mkdir()
        (self.home / ".codex").mkdir()
        (self.home / ".gemini" / "antigravity").mkdir(parents=True)
        code, stdout, stderr = self.invoke(["skill", "install", "--json"])
        out = json.loads(stdout)
        self.assertEqual((code, out["status"], out["skill_name"], stderr), (0, "ok", "agent-sessions", ""))
        by_p = {r["platform"]: r for r in out["platforms"]}
        for p in ("claude-code", "codex", "agy"):
            self.assertEqual((by_p[p]["action"], by_p[p]["mode"], by_p[p]["installed"]), ("installed", self.link_mode, True))
            self.assertEqual(Path(by_p[p]["path"]).is_symlink(), self.link_mode == "symlink")
        for p in ("dsh",):
            self.assertEqual((by_p[p]["action"], by_p[p]["installed"]), ("skipped", False))
            self.assertFalse(Path(by_p[p]["path"]).exists())
        self.assertEqual((out["bin"]["action"], out["bin"]["installed"], out["bin"]["in_path"]), ("installed", True, True))
        self.assertEqual(out["bin"]["mode"], "cmd" if AS.WINDOWS else "symlink")
        self.assertEqual([w["code"] for w in out["warnings"]], ["SKILL_SYMLINK_FALLBACK"] * 3 if self.link_mode == "copy" else [])

        # Re-running is idempotent
        code2, stdout2, _ = self.invoke(["skill", "install", "--json"])
        out2 = json.loads(stdout2)
        self.assertEqual(code2, 0)
        for p in ("claude-code", "codex", "agy"):
            self.assertEqual({r["platform"]: r for r in out2["platforms"]}[p]["action"], "unchanged")
        self.assertEqual(out2["bin"]["action"], "unchanged")

        # Status reflects installed symlinks; text mode renders cleanly
        code_s, text_s, _ = self.invoke(["skill", "status", "--text"])
        self.assertEqual(code_s, 0)
        self.assertIn("[ok ] claude-code", text_s)
        self.assertIn("[ok ] bin", text_s)

        # Uninstall cleans symlinks without touching source repo
        code_u, stdout_u, _ = self.invoke(["skill", "uninstall", "--json"])
        out_u = json.loads(stdout_u)
        self.assertEqual(code_u, 0)
        for p in ("claude-code", "codex", "agy"):
            self.assertEqual({r["platform"]: r for r in out_u["platforms"]}[p]["action"], "removed")
        self.assertEqual(out_u["bin"]["action"], "removed")
        self.assertTrue((self.repo / "SKILL.md").is_file())

    def test_source_inside_skills_dir_is_preserved(self):
        src_in_claude = self.home / ".claude" / "skills" / "agent-sessions"
        (src_in_claude / "scripts").mkdir(parents=True)
        (src_in_claude / "SKILL.md").write_text("---\nname: agent-sessions\n---\n")
        (src_in_claude / "scripts" / "agent_sessions.py").write_text("#!/usr/bin/env python3\n")
        (self.home / ".codex").mkdir()
        self.repo = src_in_claude
        code, stdout, _ = self.invoke(["skill", "install", "--json"])
        out = json.loads(stdout)
        self.assertEqual(code, 0)
        by_p = {r["platform"]: r for r in out["platforms"]}
        self.assertEqual((by_p["claude-code"]["mode"], by_p["claude-code"]["action"]), ("source", "unchanged"))
        self.assertFalse(src_in_claude.is_symlink())
        self.assertEqual((by_p["codex"]["mode"], by_p["codex"]["action"]), (self.link_mode, "installed"))
        # Uninstall never deletes the active source directory
        code_u, stdout_u, _ = self.invoke(["skill", "uninstall", "--json"])
        out_u = json.loads(stdout_u)
        self.assertEqual(code_u, 0)
        self.assertEqual({r["platform"]: r for r in out_u["platforms"]}["claude-code"]["action"], "kept_source")
        self.assertTrue((src_in_claude / "SKILL.md").is_file())

    def test_copy_mode_conflicts_force_and_bare_home_fallback(self):
        # Bare home with zero clients -> falls back to universal ~/.agents/skills + PATH warning
        code, stdout, _ = self.invoke(["skill", "install", "--copy", "--json"], env_path="/usr/bin")
        out = json.loads(stdout)
        self.assertEqual(code, 0)
        by_p = {r["platform"]: r for r in out["platforms"]}
        self.assertEqual((by_p["agy"]["action"], by_p["agy"]["mode"]), ("installed", "copy"))
        self.assertTrue((Path(by_p["agy"]["path"]) / "backends" / "dsh" / "sessions.py").is_file())
        # In --copy mode, bin points to the copied skill script so temp checkouts can be deleted
        path = Path(out["bin"]["path"])
        bin_target = AS.windows_launcher_target(path) if AS.WINDOWS else path.resolve()
        self.assertEqual(bin_target.resolve(), (Path(by_p["agy"]["path"]) / "scripts" / "agent_sessions.py").resolve())
        self.assertEqual({w["code"] for w in out["warnings"]}, {"NO_CLIENTS_DETECTED", "BIN_NOT_IN_PATH"})
        path_warning = next(w["message"] for w in out["warnings"] if w["code"] == "BIN_NOT_IN_PATH")
        self.assertIn("$env:Path = " if AS.WINDOWS else "export PATH=", path_warning)

        # Switching from --copy to symlink without --force reports conflict, then --force updates it
        code_c, stdout_c, _ = self.invoke(["skill", "install", "-p", "agy", "--no-bin", "--json"])
        out_c = json.loads(stdout_c)
        self.assertEqual((code_c, out_c["status"], out_c["error"]["code"]), (1, "error", "SKILL_CONFLICT"))
        self.assertIn("--force", out_c["error"]["next_command"])

        code_f, stdout_f, _ = self.invoke(["skill", "install", "-p", "agy", "--no-bin", "--force", "--json"])
        out_f = json.loads(stdout_f)
        self.assertEqual((code_f, out_f["platforms"][0]["action"], out_f["platforms"][0]["mode"]), (0, "updated", self.link_mode))

        # Unrelated non-skill directory is never deleted even with --force
        unrelated = self.home / ".dsh" / "skills" / "agent-sessions"
        unrelated.mkdir(parents=True)
        (unrelated / "keep.txt").write_text("user data")
        code_u, stdout_u, _ = self.invoke(["skill", "install", "-p", "dsh", "--no-bin", "--force", "--json"])
        out_u = json.loads(stdout_u)
        self.assertEqual((code_u, out_u["error"]["code"]), (1, "SKILL_CONFLICT"))
        self.assertTrue((unrelated / "keep.txt").is_file())

    def test_windows_symlink_permission_fallback_and_other_errors(self):
        privilege_error = OSError("symlink privilege not held")
        privilege_error.winerror = 1314
        for platform, exc in (("codex", PermissionError("access denied")), ("agy", privilege_error),
                              ("claude-code", OSError(errno.ENOSPC, "disk full"))):
            with self.subTest(platform=platform), patch.object(AS, "WINDOWS", True), \
                 patch.object(Path, "symlink_to", autospec=True, side_effect=exc) as symlink:
                code, stdout, stderr = self.invoke(["skill", "install", "-p", platform, "--no-bin", "--json"])
                out = json.loads(stdout)
                self.assertTrue(symlink.call_args.kwargs["target_is_directory"])
                self.assertEqual(stderr, "")
                if isinstance(exc, PermissionError) or exc is privilege_error:
                    self.assertEqual((code, out["platforms"][0]["mode"]), (0, "copy"))
                    self.assertEqual([w["code"] for w in out["warnings"]], ["SKILL_SYMLINK_FALLBACK"])
                    self.assertIn(str(exc), out["warnings"][0]["message"])
                    self.assertTrue((Path(out["platforms"][0]["path"]) / "SKILL.md").is_file())
                else:
                    self.assertEqual((code, out["error"]["code"]), (1, "CLI_INTERNAL_ERROR"))
                    self.assertIn("disk full", out["error"]["message"])

    def test_windows_launcher_conflict_force_status_and_precise_uninstall(self):
        with patch.object(AS, "WINDOWS", True):
            bin_dir = self.home / ".local" / "bin"
            bin_dir.mkdir(parents=True)
            launcher = bin_dir / "agent-sessions.cmd"
            launcher.write_bytes(b"@echo user launcher\r\n")
            args = ["-p", "codex", "--json"]

            for argv in (["skill", "status"], ["skill", "uninstall"], ["skill", "install", "--copy"]):
                code, stdout, _ = self.invoke([*argv, *args])
                self.assertEqual((code, json.loads(stdout)["bin"]["action"]), (1, "conflict"))
                self.assertEqual(launcher.read_bytes(), b"@echo user launcher\r\n")

            foreign = self.base / "other" / "scripts" / "agent_sessions.py"
            foreign.parent.mkdir(parents=True)
            foreign.touch()
            AS.write_windows_launcher(launcher, foreign)
            code, stdout, _ = self.invoke(["skill", "uninstall", *args])
            self.assertEqual((code, json.loads(stdout)["bin"]["action"]), (1, "conflict"))
            self.assertEqual(AS.windows_launcher_target(launcher), foreign)

            code, stdout, _ = self.invoke(["skill", "install", "--copy", "--force", *args])
            out = json.loads(stdout)
            copy_script = Path(out["platforms"][0]["path"]) / "scripts" / "agent_sessions.py"
            self.assertEqual((code, out["bin"]["mode"], out["bin"]["action"]), (0, "cmd", "updated"))
            self.assertEqual(AS.windows_launcher_target(launcher), copy_script)
            self.assertIn(AS.CMD_MARKER, launcher.read_text(encoding="utf-8"))

            # The launcher is global even when status is filtered to another client.
            code, stdout, _ = self.invoke(["skill", "status", "-p", "agy", "--json"])
            self.assertEqual((code, json.loads(stdout)["bin"]["source"]), (0, str(copy_script)))

            code, stdout, _ = self.invoke(["skill", "uninstall", "--no-bin", *args])
            self.assertEqual((code, json.loads(stdout)["bin"]), (0, None))
            self.assertTrue(launcher.is_file())
            self.assertFalse(copy_script.exists())
            code, stdout, _ = self.invoke(["skill", "status", *args])
            self.assertEqual((code, json.loads(stdout)["bin"]["action"]), (0, "not_installed"))

            code, stdout, _ = self.invoke(["skill", "uninstall", *args])
            self.assertEqual((code, json.loads(stdout)["bin"]["action"]), (0, "removed"))
            self.assertFalse(launcher.exists())
            self.assertTrue((self.repo / "SKILL.md").is_file())

    @unittest.skipUnless(AS.WINDOWS, "requires executing a real Windows .cmd launcher")
    def test_windows_launcher_executes_help_and_forwards_chinese_with_exit_code(self):
        self.home = self.base / "测试 Home %VARIABLE%!&"
        shutil.copy2(AS.__file__, self.repo / "scripts" / "agent_sessions.py")
        shutil.copy2(Path(AS.__file__).with_name("conversation.py"), self.repo / "scripts" / "conversation.py")
        bin_dir = self.base / "test bin"
        args = ["-p", "codex", "--bin-dir", str(bin_dir), "--json"]
        code, stdout, _ = self.invoke(["skill", "install", "--copy", *args])
        self.assertEqual(code, 0, stdout)
        launcher = json.loads(stdout)["bin"]["path"]
        options = {"capture_output": True, "encoding": "utf-8", "timeout": 10}
        help_result = subprocess.run([launcher, "--help"], **options)
        self.assertEqual(help_result.returncode, 0, help_result.stderr)
        self.assertIn("usage: agent-sessions", help_result.stdout)
        result = subprocess.run([launcher, "skill", "install", "--name", "中文 名称", "--json"], **options)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("中文 名称", json.loads(result.stdout)["error"]["message"])
        code, stdout, _ = self.invoke(["skill", "uninstall", *args])
        self.assertEqual((code, json.loads(stdout)["bin"]["action"]), (0, "removed"))

    def test_typos_and_validation_errors(self):
        for argv, code, expected_next in (
            (["skill"], "CLI_ARGS_MISSING", "agent-sessions skill install --json"),
            (["skil", "install"], "CLI_PARSE_ERROR", "agent-sessions skill install --json"),
            (["skill", "instal"], "CLI_PARSE_ERROR", "agent-sessions skill install --json"),
            (["skill", "install", "--frce"], "CLI_PARSE_ERROR", "agent-sessions skill install --force --json"),
            (["skill", "install", "--all", "-p", "codex"], "CLI_INPUT_ERROR", "agent-sessions skill install --all --json"),
            (["skill", "install", "--name", "../bad"], "CLI_INPUT_ERROR", "agent-sessions skill install --json"),
        ):
            with self.subTest(argv=argv):
                exit_code, stdout, stderr = self.invoke([*argv, "--json"])
                out = json.loads(stdout)
                self.assertEqual((exit_code, out["error"]["code"], stderr), (2, code, ""))
                self.assertEqual(out["error"]["next_command"], expected_next)

        (self.repo / "SKILL.md").unlink()
        exit_code, stdout, _ = self.invoke(["skill", "status", "--json"])
        self.assertEqual((exit_code, json.loads(stdout)["error"]["code"]), (1, "SKILL_SOURCE_MISSING"))


if __name__ == "__main__":
    unittest.main()
