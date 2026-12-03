"""Unit tests for agent_sessions.py using fake backend scripts (never touches real history)."""
import importlib.util
import io
import json
import shlex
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
        return argv[argv.index(name) + 1] if name in argv else default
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
        print(json.dumps({key: [{"id": s["id"], "title": s["title"], "last_activity": s["last"]} for s in spec["sessions"]]}))
    if cmd == "doctor":
        print(json.dumps({"root": "fake history", "warnings": []}))
''')


def msgs(*texts):
    return [{"ordinal": i, "role": "user" if i % 2 == 0 else "assistant", "text": t} for i, t in enumerate(texts)]


class Base(unittest.TestCase):
    def setUp(self):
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
        self.assertIsNone(AS.iso_time(None))

    def test_bound_time_adds_timezone(self):
        self.assertEqual(AS.bound_time("2026-12-01"), "2026-12-01T00:00:00+08:00")

    def test_split_platform_id(self):
        self.assertEqual(AS.split_platform_id("dsh:session-1"), ("dsh", "session-1"))
        self.assertEqual(AS.split_platform_id("antigravity:abc"), ("agy", "abc"))
        self.assertEqual(AS.split_platform_id("abc:def"), (None, "abc:def"))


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
        self.only("codex", "trae")
        self.fake("codex", {"sessions": [{"id": "01a1", "title": "C", "last": "", "messages": msgs("x")}]})
        self.fake("trae", {"sessions": [{"id": "01a2", "title": "T", "last": "", "messages": msgs("y")}]})
        with self.assertRaises(LookupError) as cm:
            AS.cmd_read(read_ns("01a"))
        self.assertIn("ambiguous", str(cm.exception))
        # platform prefix resolves it
        self.assertEqual(AS.cmd_read(read_ns("trae:01a", offset=0, limit=1))["platform"], "trae")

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


class Output(Base):
    def invoke(self, argv):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            exit_code = AS.main(argv)
        return exit_code, stdout.getvalue(), stderr.getvalue()

    def test_error_matrix_and_streams(self):
        self.only("dsh", "codex", "trae")
        for name, sid in (("dsh", "session-1"), ("codex", "01a1"), ("trae", "01a2")):
            self.fake(name, {"sessions": [{"id": sid, "title": name, "last": "", "messages": msgs("x", "y")} ]})
        cases = [
            (["search"], "CLI_ARGS_MISSING", 2),
            (["read"], "CLI_ARGS_MISSING", 2),
            ([], "CLI_ARGS_MISSING", 2),
            (["frob"], "CLI_PARSE_ERROR", 2),
            (["serch"], "CLI_PARSE_ERROR", 2),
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
            (["read", "01a", "-p", "codex,trae"], "SESSION_AMBIGUOUS", 3),
            (["read", "dsh:session-1", "--char-offset", "100"], "READ_OPTION_UNSUPPORTED", 2),
            (["read", "dsh:session-1", "--commentary"], "READ_OPTION_UNSUPPORTED", 2),
            (["read", "dsh:session-1", "--offset", "999"], "READ_OUT_OF_RANGE", 2),
            (["list", "-p", "agy"], "BACKEND_UNAVAILABLE", 1),
            (["read", "agy:missing"], "BACKEND_MISSING", 1),
            (["list", "--json", "--text"], "CLI_PARSE_ERROR", 2),
        ]
        for argv, code, expected_exit in cases:
            with self.subTest(argv=argv):
                exit_code, stdout, stderr = self.invoke([*argv, "--json"])
                out = json.loads(stdout)
                self.assertEqual((exit_code, out["status"], out["error"]["code"]), (expected_exit, "error", code))
                self.assertFalse(out["ok"])
                self.assertEqual(out["schema_version"], "agent-sessions/2")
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
                if code == "SESSION_AMBIGUOUS":
                    self.assertEqual([c["session_id"] for c in out["error"]["details"]["candidates"]], ["01a1", "01a2"])
        with patch.object(AS, "fan_out", side_effect=AssertionError("validation must precede fan-out")):
            for argv in (["list", "--since", "yesterday"], ["read", "dsh:missing", "--char-offset", "2"]):
                self.assertEqual(self.invoke([*argv, "--json"])[0], 2)
        exit_code, stdout, stderr = self.invoke(["search", "--text"])
        self.assertEqual((exit_code, stdout), (2, ""))
        self.assertIn("✗ Missing --query\n  Hint:", stderr)
        self.assertIn("\n  Next: agent-sessions ", stderr)
        self.assertNotIn("--json", stderr)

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
            self.fake(name, {"sessions": [{"id": "s1", "title": "title", "last": "", "messages": msgs("a", "b")}],
                             "read_output": {"messages": [{"ordinal": 0, "role": "user", "text": "rest", "truncated": True,
                                                           "has_more_chars": False, "char_offset": 100, "original_chars": 104}]}})
            argv = ["read", "--session", f"{name}:s1", "--offset", "0", "--limit", "1", "--json"]
            out = json.loads(self.invoke(argv)[1])
            self.assertNotIn("truncated", out["messages"][0])
            self.assertEqual(out["messages"][0]["char_offset"], 100)
            self.assertIsInstance(out["complete"], bool)
            spec_path = self.root / f"{name}.json"
            spec_data = json.loads(spec_path.read_text())
            spec_data["read_output"]["messages"][0].update(has_more_chars=True, next_char_offset=104)
            spec_path.write_text(json.dumps(spec_data))
            out = json.loads(self.invoke(argv)[1])
            command = out["messages"][0]["next_command"]
            self.assertIn("--ordinal 0" if name == "agy" else "--offset 0 --limit 1", command)
            self.assertEqual("--char-offset" in command, name != "dsh")
            self.assertTrue(command.endswith(" --json"))
        self.assertEqual(AS.public_command(["search", "a' b; $(ignored)"], Namespace(json=True)), "agent-sessions search 'a'\"'\"' b; $(ignored)' --json")

    def test_tail_failure_and_backend_partial_read(self):
        self.only("codex")
        for spec_extra in ({"fail_tail": True}, {"read_partial": True}, {}):
            with self.subTest(spec_extra=spec_extra):
                self.fake("codex", {**spec_extra, "sessions": [{"id": "c1", "title": "C", "last": "", "messages": msgs(*"abcdefghij")}]}, read_flags={"ordinal"})
                exit_code, stdout, _ = self.invoke(["read", "codex:c1", "--head", "2", "--tail", "3", "--json"])
                out = json.loads(stdout)
                self.assertEqual(exit_code, 0)
                self.assertEqual(out["status"], "partial" if spec_extra else "ok")
                if spec_extra.get("fail_tail"):
                    self.assertEqual(out["warnings"][-1]["code"], "TAIL_READ_FAILED")
                    self.assertEqual(out["returned"], 2)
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
            with patch.object(AS.subprocess, "run", side_effect=outcome if isinstance(outcome, Exception) else None,
                              return_value=outcome if not isinstance(outcome, Exception) else None):
                result = AS._run_backend("dsh", ["read", "--session", "s1"])
            self.assertFalse(result["ok"])
            self.assertEqual(result["code"], code)
        payload = {"error": "storage cap", "hint": "Try `python3 sessions.py read --session s1 --offset 0 --limit 1 --max-chars 20000`."}
        with patch.object(AS.subprocess, "run", return_value=subprocess.CompletedProcess([], 2, json.dumps(payload), "")):
            result = AS._run_backend("dsh", ["read", "--session", "s1"])
        a = read_ns("dsh:s1")
        a.json = True
        err = AS.to_error_payload(AS.backend_error("dsh", result, a, "s1"), a, [])
        self.assertNotIn("sessions.py", err["hint"])
        self.assertEqual(err["next_command"], "agent-sessions read dsh:s1 --offset 0 --limit 1 --max-chars 20000 --json")
        failure = AS.backend_failure("dsh", "session selector matched 2 logs: session-111, session-222")
        self.assertEqual(failure["code"], "SESSION_AMBIGUOUS")
        self.assertEqual([r["session_id"] for r in AS.ambiguity_candidates("dsh", failure, a)], ["session-111", "session-222"])
        source = (HERE.parent / "scripts" / "agent_sessions.py").read_text()
        for forbidden in ('sys.exit("', 'sys.exit(f"', 'LookupError(json.dumps'):
            self.assertNotIn(forbidden, source)


if __name__ == "__main__":
    unittest.main()
