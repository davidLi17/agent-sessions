#!/usr/bin/env python3
"""Build fixtures/demo-home (a fake HOME with five clients' history) and FACTS.md from demo_spec.py.

Each platform is written in its own on-disk format, the way the real client stores it:

  DSH          ~/.dsh/sessions/<cwd-slug>/<session-id>/session.v4.jsonl.zstd
  Codex        ~/.codex/state_5.sqlite, thread_history_1.sqlite, session_index.jsonl, sessions/YYYY/MM/DD/rollout-*.jsonl
  Claude Code  ~/.claude/projects/<cwd-slug>/<session-id>.jsonl
  TRAE CLI     ~/.trae/cli/state_5.sqlite, thread_history_1.sqlite, session_index.jsonl, sessions/YYYY/MM/DD/rollout-*.jsonl
  AgY          ~/.gemini/antigravity{,-cli}/conversation_summaries.db, brain/<id>/.system_generated/logs/transcript*.jsonl

FACTS.md is then rendered from what the CLI itself reports (titles, last activity, message counts), after
checking that every backticked fact in demo_spec.py appears verbatim in the session text.

  python3 fixtures/build_demo_home.py           # rebuild demo-home and FACTS.md
  python3 fixtures/build_demo_home.py --check   # only verify the committed demo-home against the spec
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    from compression import zstd  # Python 3.14+
except ImportError:
    zstd = None

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
HOME = HERE / "demo-home"
CLI = REPO / "scripts" / "agent_sessions.py"
MARKER = ".agent-sessions-demo-home"
TZ = timezone(timedelta(hours=8))
UTC = timezone.utc
# Variables that would send a backend somewhere other than the demo HOME.
LEAKY_ENV = ("DSH_HOME", "CODEX_HOME", "CLAUDE_CONFIG_DIR", "TRAECLI_HOME", "TRAE_HOME", "AGY_HOME",
             "AGENT_SESSIONS_BACKENDS", "AGENT_SESSIONS_PLAIN_ERRORS")
LABEL = {"dsh": "DSH", "codex": "Codex", "claude-code": "Claude Code", "trae": "TRAE", "agy": "AgY"}

spec_path = HERE / "demo_spec.py"
_spec = importlib.util.spec_from_file_location("demo_spec", spec_path)
SPEC = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(SPEC)


# ---------------------------------------------------------------- helpers
def hexid(*parts, n=32):
    return hashlib.sha256("/".join(map(str, parts)).encode()).hexdigest()[:n]


def uuid4ish(*parts):
    h = hexid(*parts)
    return f"{h[:8]}-{h[8:12]}-4{h[13:16]}-a{h[17:20]}-{h[20:32]}"


def timeline(s):
    """Wall-clock time of every message: start + gap minutes each, with a few seconds of jitter."""
    start = datetime.fromisoformat(s["start"])
    gap = s.get("gap", 4)
    return [start + timedelta(minutes=gap * i, seconds=(i * 17) % 50) for i in range(len(s["messages"]))]


def ms(d):
    return int(d.timestamp() * 1000)


def z(d):
    return d.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def write_jsonl(path: Path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def slug(cwd):
    return cwd.replace("/", "-")


def rollout_rel(s, times):
    d = times[0]
    return f"sessions/{d:%Y/%m/%d}/rollout-{d:%Y-%m-%dT%H-%M-%S}-{s['id']}.jsonl"


# ---------------------------------------------------------------- DSH
def write_dsh(home, s):
    times = timeline(s)
    cwd, sid = s["cwd"], s["id"]
    rows = [{"type": "session", "version": 4, "id": sid, "createdAt": ms(times[0]) - 2000, "cwd": cwd,
             "isSeeded": False, "delegationDepth": 0}]
    seq = 0

    def add(kind, t, data):
        nonlocal seq
        seq += 1
        rows.append({"type": kind, "seq": seq, "time": ms(t), "data": data})

    add("request/header", times[0], {"model": "deepseek-v4", "cwd": cwd})
    add("user/message", times[0], {"content": [{"type": "text", "text": f"<system-reminder>\nCurrent date: {times[0]:%Y-%m-%d}\n</system-reminder>"}],
                                   "source": {"kind": "system"}, "role": "user", "id": hexid(sid, "reminder", n=12)})
    turn, titled = 0, False
    for i, ((role, text), t) in enumerate(zip(s["messages"], times)):
        if role == "user":
            turn += 1
            add("turn/start", t, {"turn": turn})
            add("user/message", t, {"content": [{"type": "text", "text": text}], "source": {"kind": "user"}, "role": "user", "id": hexid(sid, i, n=12)})
            if not titled:
                add("session/title", t, {"title": s["title"], "messageSeqs": [seq], "source": {"kind": "auto"}})
                titled = True
        elif role == "note":
            add("tool/call", t, {"name": "shell", "input": {"command": text}})
            add("tool/result", t, {"output": "(done)", "exitCode": 0})
        else:
            add("assistant/message", t, {"turn": turn, "step": 1, "message": {"role": "assistant", "content": [{"type": "text", "text": text}],
                                         "id": hexid(sid, i, n=12)}, "usage": {"inputTokens": 1800 + 40 * i, "outputTokens": 120 + 7 * i, "totalTokens": 0}})
            nxt = s["messages"][i + 1][0] if i + 1 < len(s["messages"]) else "user"
            if nxt == "user":
                add("turn/end", t, {"turn": turn})
    data = ("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n").encode()
    target = home / ".dsh" / "sessions" / ("-" + slug(cwd) + "--") / sid / "session.v4.jsonl.zstd"
    target.parent.mkdir(parents=True, exist_ok=True)
    if shutil.which("zstd"):
        subprocess.run(["zstd", "-q", "-19", "-f", "-o", str(target)], input=data, check=True)
    else:
        target.write_bytes(zstd.compress(data, 19))


# ---------------------------------------------------------------- Codex and TRAE (same family of formats)
THREADS_SQL = """CREATE TABLE threads (
    id TEXT PRIMARY KEY, rollout_path TEXT NOT NULL, created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL,
    source TEXT NOT NULL, model_provider TEXT NOT NULL, cwd TEXT NOT NULL, title TEXT NOT NULL,
    sandbox_policy TEXT NOT NULL, approval_mode TEXT NOT NULL, tokens_used INTEGER NOT NULL DEFAULT 0,
    has_user_event INTEGER NOT NULL DEFAULT 0, archived INTEGER NOT NULL DEFAULT 0, archived_at INTEGER,
    git_branch TEXT, cli_version TEXT NOT NULL DEFAULT '', first_user_message TEXT NOT NULL DEFAULT '',
    agent_nickname TEXT, agent_role TEXT, model TEXT, created_at_ms INTEGER, updated_at_ms INTEGER,
    thread_source TEXT, preview TEXT NOT NULL DEFAULT '', history_mode TEXT NOT NULL DEFAULT 'legacy', name TEXT)"""
ITEMS_SQL = """CREATE TABLE thread_items (
    thread_id TEXT NOT NULL, turn_id TEXT NOT NULL, item_id TEXT NOT NULL, rollout_ordinal INTEGER NOT NULL,
    created_at_ms INTEGER NOT NULL, item_json TEXT NOT NULL, item_type TEXT NOT NULL DEFAULT '',
    updated_at_ordinal INTEGER NOT NULL DEFAULT 0, started_at_ms INTEGER, completed_at_ms INTEGER,
    PRIMARY KEY (thread_id, turn_id, item_id))"""


def open_store(root: Path):
    root.mkdir(parents=True, exist_ok=True)
    state = sqlite3.connect(root / "state_5.sqlite")
    hist = sqlite3.connect(root / "thread_history_1.sqlite")
    state.execute(THREADS_SQL)
    hist.execute(ITEMS_SQL)
    hist.execute("CREATE UNIQUE INDEX idx_thread_items_page ON thread_items(thread_id, rollout_ordinal)")
    return state, hist


def add_thread(state, s, times, model, cli_version, history_mode):
    first_user = next(text for role, text in s["messages"] if role == "user")
    state.execute(
        "INSERT INTO threads (id, rollout_path, created_at, updated_at, source, model_provider, cwd, title, sandbox_policy,"
        " approval_mode, tokens_used, has_user_event, git_branch, cli_version, first_user_message, model, created_at_ms,"
        " updated_at_ms, thread_source, preview, history_mode) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (s["id"], rollout_rel(s, times), ms(times[0]) // 1000, ms(times[-1]) // 1000, "cli", "openai", s["cwd"], s["title"],
         "workspace-write", "on-request", 2400 * len(times), 1, "main", cli_version, first_user, model, ms(times[0]),
         ms(times[-1]), "user", first_user[:120], history_mode))


def add_items(hist, s, times, trae=False):
    """Paginated history: one row per item, user/agent messages interleaved with tool and reasoning items."""
    ordinal, turn, rows = 0, "", []
    for i, ((role, text), t) in enumerate(zip(s["messages"], times)):
        if role == "user":
            turn = hexid(s["id"], "turn", i, n=8)
        def row(kind, body):
            nonlocal ordinal
            ordinal += 1
            item_id = body.get("id") or hexid(s["id"], "item", ordinal, n=16)
            rows.append((s["id"], turn, item_id, ordinal, ms(t), json.dumps(body, ensure_ascii=False), kind, ordinal, ms(t), ms(t)))
        if role == "user":
            row("userMessage", {"type": "userMessage", "id": hexid(s["id"], i, n=16), "clientId": None,
                                "content": [{"type": "text", "text": text, "text_elements": []}]})
        elif role == "note":
            row("agentMessage", {"type": "agentMessage", "id": hexid(s["id"], i, n=16), "text": text, "phase": "commentary", "memoryCitation": None})
            row("commandExecution", {"type": "commandExecution", "command": "sed -n 1,80p README.md", "aggregatedOutput": "(80 lines)", "exitCode": 0, "status": "completed"})
        else:
            row("reasoning", {"type": "reasoning", "summary": ["整理结论"], "content": []})
            row("agentMessage", {"type": "agentMessage", "id": hexid(s["id"], i, n=16), "text": text, "phase": "final_answer", "memoryCitation": None})
    hist.executemany("INSERT INTO thread_items VALUES (?,?,?,?,?,?,?,?,?,?)", rows)


def codex_rollout(s, times, cli_version, model):
    """Rollout JSONL as Codex writes it: each message appears as a response_item and again as an event_msg."""
    sid, cwd = s["id"], s["cwd"]
    rows = [{"timestamp": z(times[0]), "type": "session_meta", "payload": {"id": sid, "timestamp": z(times[0]), "cwd": cwd,
             "originator": "codex_cli_rs", "cli_version": cli_version, "source": "cli", "model_provider": "openai"}}]
    rows.append({"timestamp": z(times[0]), "type": "response_item", "payload": {"type": "message", "role": "developer",
                 "content": [{"type": "input_text", "text": "<permissions instructions>sandbox: workspace-write</permissions instructions>"}]}})
    for i, ((role, text), t) in enumerate(zip(s["messages"], times)):
        ts = z(t)
        if role == "user":
            turn = hexid(sid, "turn", i, n=8)
            rows.append({"timestamp": ts, "type": "turn_context", "payload": {"turn_id": turn, "cwd": cwd, "approval_policy": "on-request", "model": model}})
            rows.append({"timestamp": ts, "type": "event_msg", "payload": {"type": "task_started", "turn_id": turn}})
            rows.append({"timestamp": ts, "type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]}})
            rows.append({"timestamp": ts, "type": "event_msg", "payload": {"type": "user_message", "message": text, "images": []}})
        elif role == "note":
            rows.append({"timestamp": ts, "type": "response_item", "payload": {"type": "message", "role": "assistant", "phase": "commentary", "content": [{"type": "output_text", "text": text}]}})
            rows.append({"timestamp": ts, "type": "event_msg", "payload": {"type": "agent_message", "message": text, "phase": "commentary"}})
            call = hexid(sid, "call", i, n=12)
            rows.append({"timestamp": ts, "type": "response_item", "payload": {"type": "function_call", "name": "shell", "call_id": call, "arguments": "{\"command\":[\"ls\"]}"}})
            rows.append({"timestamp": ts, "type": "response_item", "payload": {"type": "function_call_output", "call_id": call, "output": "README.md\nsrc"}})
        else:
            rows.append({"timestamp": ts, "type": "response_item", "payload": {"type": "reasoning", "summary": [{"type": "summary_text", "text": "整理结论"}]}})
            rows.append({"timestamp": ts, "type": "response_item", "payload": {"type": "message", "role": "assistant", "phase": "final_answer", "content": [{"type": "output_text", "text": text}]}})
            rows.append({"timestamp": ts, "type": "event_msg", "payload": {"type": "agent_message", "message": text, "phase": "final_answer"}})
            rows.append({"timestamp": ts, "type": "event_msg", "payload": {"type": "token_count", "info": {"total_tokens": 2400 * (i + 1)}}})
    return rows


def trae_rollout(s, times):
    """TRAE CLI rollout: response_item messages carry ids and turn metadata; user turns include injected context."""
    sid, cwd = s["id"], s["cwd"]
    rows = [{"timestamp": z(times[0]), "type": "session_meta", "payload": {"id": sid, "timestamp": z(times[0]), "cwd": cwd,
             "originator": "traecli", "cli_version": "0.42.1", "source": "cli", "thread_source": "user", "model_provider": "trae"}}]
    turn = None
    for i, ((role, text), t) in enumerate(zip(s["messages"], times)):
        ts = z(t)
        msg_id = "msg_" + hexid(sid, i, n=20)
        if role == "user":
            turn = hexid(sid, "turn", i, n=8)
            rows.append({"timestamp": ts, "type": "turn_context", "payload": {"turn_id": turn, "cwd": cwd, "model": "trae-pro"}})
            body = text if i else f"<environment_context>\n  <cwd>{cwd}</cwd>\n  <shell>zsh</shell>\n</environment_context>\n{text}"
            rows.append({"timestamp": ts, "type": "response_item", "payload": {"type": "message", "role": "user", "id": msg_id,
                         "content": [{"type": "input_text", "text": body}], "internal_chat_message_metadata_passthrough": {"turn_id": turn}}})
        elif role == "note":
            rows.append({"timestamp": ts, "type": "response_item", "payload": {"type": "message", "role": "assistant", "id": msg_id, "phase": "commentary",
                         "content": [{"type": "output_text", "text": text}], "internal_chat_message_metadata_passthrough": {"turn_id": turn}}})
            rows.append({"timestamp": ts, "type": "response_item", "payload": {"type": "function_call", "name": "read_file", "arguments": "{}"}})
        else:
            rows.append({"timestamp": ts, "type": "response_item", "payload": {"type": "message", "role": "assistant", "id": msg_id, "phase": "final_answer",
                         "content": [{"type": "output_text", "text": text}], "internal_chat_message_metadata_passthrough": {"turn_id": turn}}})
            rows.append({"timestamp": ts, "type": "event_msg", "payload": {"type": "task_complete", "turn_id": turn, "last_agent_message": text}})
    return rows


def write_codex_family(home, sessions, platform):
    root = home / (".codex" if platform == "codex" else ".trae/cli")
    state, hist = open_store(root)
    index = []
    for s in sessions:
        times = timeline(s)
        storage = s.get("storage")
        if platform == "codex":
            add_thread(state, s, times, "gpt-5.1-codex", "0.98.0", "paginated" if storage == "paginated" else "legacy")
            if storage == "paginated":
                add_items(hist, s, times)
            write_jsonl(root / rollout_rel(s, times), codex_rollout(s, times, "0.98.0", "gpt-5.1-codex"))
        else:
            add_thread(state, s, times, "trae-pro", "0.42.1", "paginated" if storage == "db" else "legacy")
            if storage == "db":
                add_items(hist, s, times, trae=True)
            write_jsonl(root / rollout_rel(s, times), trae_rollout(s, times))
        index.append({"id": s["id"], "thread_name": s["title"], "updated_at": z(times[-1])})
    state.commit(); hist.commit(); state.close(); hist.close()
    write_jsonl(root / "session_index.jsonl", sorted(index, key=lambda r: r["updated_at"]))


# ---------------------------------------------------------------- Claude Code
def write_claude(home, s):
    times = timeline(s)
    sid, cwd = s["id"], s["cwd"]
    base = {"isSidechain": False, "userType": "external", "cwd": cwd, "sessionId": sid, "version": "2.1.30", "gitBranch": "main"}
    rows, parent = [], None

    def add(kind, t, message, **extra):
        nonlocal parent
        uid = uuid4ish(sid, len(rows))
        rows.append({"parentUuid": parent, **base, "type": kind, "message": message, "uuid": uid, "timestamp": z(t), **extra})
        parent = uid

    add("user", times[0] - timedelta(seconds=5), {"role": "user", "content": "<local-command-caveat>Caveat: messages below were generated by local commands.</local-command-caveat>"}, isMeta=True)
    for i, ((role, text), t) in enumerate(zip(s["messages"], times)):
        if role == "user":
            add("user", t, {"role": "user", "content": text})
            if s.get("custom_title") and i == 0:
                rows.append({"type": "custom-title", "customTitle": s["title"], "sessionId": sid})
        elif role == "note":
            tool = "toolu_" + hexid(sid, i, n=20)
            add("assistant", t, {"id": "msg_" + hexid(sid, "m", i, n=20), "type": "message", "role": "assistant", "model": "claude-sonnet-4-5",
                                 "content": [{"type": "tool_use", "id": tool, "name": "Read", "input": {"file_path": f"{cwd}/README.md"}}],
                                 "stop_reason": "tool_use", "usage": {"input_tokens": 1200, "output_tokens": 40}})
            add("user", t, {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tool, "content": "(file contents)"}]})
        else:
            add("assistant", t, {"id": "msg_" + hexid(sid, "m", i, n=20), "type": "message", "role": "assistant", "model": "claude-sonnet-4-5",
                                 "content": [{"type": "text", "text": text}], "stop_reason": "end_turn",
                                 "usage": {"input_tokens": 1500 + 60 * i, "output_tokens": 150 + 9 * i}}, requestId="req_" + hexid(sid, "r", i, n=20))
    write_jsonl(home / ".claude" / "projects" / slug(cwd) / f"{sid}.jsonl", rows)


# ---------------------------------------------------------------- AgY
AGY_SQL = ("CREATE TABLE `conversation_summaries` (`conversation_id` text,`title` text NOT NULL DEFAULT \"\",`preview` text NOT NULL DEFAULT \"\","
           "`step_count` integer NOT NULL DEFAULT 0,`last_modified_time` datetime NOT NULL,`workspace_uris` text NOT NULL,`status` text NOT NULL DEFAULT \"\","
           "`source` text NOT NULL DEFAULT \"\",`project_id` text NOT NULL DEFAULT \"\",`agent_name` text NOT NULL DEFAULT \"\","
           "`parent_conversation_id` text NOT NULL DEFAULT \"\",`nesting_depth` integer NOT NULL DEFAULT 0,`not_fully_idle` numeric NOT NULL DEFAULT false,"
           "`killed` numeric NOT NULL DEFAULT false,`last_user_input_time` datetime NOT NULL,`last_user_input_step_index` integer NOT NULL DEFAULT -1,"
           "`app_data_dir` text NOT NULL DEFAULT \"\",`raw_summary` blob,`group_id` text NOT NULL DEFAULT \"\",PRIMARY KEY (`conversation_id`))")


def agy_time(d):
    return d.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S.%f+00:00")


def write_agy(home, sessions):
    dbs = {}
    for s in sessions:
        root = home / ".gemini" / s["root"]
        if s["root"] not in dbs:
            root.mkdir(parents=True, exist_ok=True)
            db = sqlite3.connect(root / "conversation_summaries.db")
            db.execute(AGY_SQL)
            dbs[s["root"]] = db
        times = timeline(s)
        sid = s["id"]
        short, full, step = [], [], 0
        last_user_step, last_user_time = -1, times[0]
        for i, ((role, text), t) in enumerate(zip(s["messages"], times)):
            base = {"step_index": step, "status": "DONE", "created_at": z(t)}
            if role == "user":
                wrapped = (f"<USER_REQUEST>\n{text}\n</USER_REQUEST>\n<ADDITIONAL_METADATA>\n"
                           f"The current local time is: {t.isoformat(timespec='seconds')}.\n</ADDITIONAL_METADATA>")
                event = {**base, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": wrapped}
                last_user_step, last_user_time = step, t
                short.append(event); full.append(event); step += 1
            elif role == "note":
                event = {**base, "source": "MODEL", "type": "PLANNER_RESPONSE", "model": "gemini-3-pro", "content": text,
                         "tool_calls": [{"name": "view_file", "args": {"AbsolutePath": s["cwd"] + "/README.md"}}]}
                short.append(event); full.append(event); step += 1
                view = {"step_index": step, "status": "DONE", "created_at": z(t), "source": "MODEL", "type": "VIEW_FILE", "content": "(file contents)"}
                short.append(view); full.append(view); step += 1
            else:
                event = {**base, "source": "MODEL", "type": "PLANNER_RESPONSE", "model": "gemini-3-pro", "input_tokens": 2100 + 50 * i,
                         "output_tokens": 180 + len(text) // 3, "thinking": "整理结论。", "content": text}
                full.append(event)
                if s.get("truncate_step") and len(text) > 2000:
                    # Long steps are clipped in transcript.jsonl and kept whole in transcript_full.jsonl.
                    short.append({**event, "content": text[:1500] + "\n…", "truncated_fields": ["content"]})
                else:
                    short.append(event)
                step += 1
        logs = root / "brain" / sid / ".system_generated" / "logs"
        write_jsonl(logs / "transcript.jsonl", short)
        write_jsonl(logs / "transcript_full.jsonl", full)
        first_user = next(text for role, text in s["messages"] if role == "user")
        dbs[s["root"]].execute(
            "INSERT INTO conversation_summaries (conversation_id, title, preview, step_count, last_modified_time, workspace_uris, status, source,"
            " last_user_input_time, last_user_input_step_index) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (sid, s["title"], first_user[:80], step, agy_time(times[-1] + timedelta(seconds=20)), json.dumps(["file://" + s["cwd"]]),
             "CASCADE_RUN_STATUS_IDLE", "CORTEX_TRAJECTORY_SOURCE_CLI" if s["root"] == "antigravity-cli" else "",
             agy_time(last_user_time), last_user_step))
    for db in dbs.values():
        db.commit()
        db.close()


# ---------------------------------------------------------------- build, verify, render
def build(home: Path):
    if home.exists():
        if not (home / MARKER).is_file():
            sys.exit(f"refusing to replace {home}: marker {MARKER} missing")
        shutil.rmtree(home)
    home.mkdir(parents=True)
    by = lambda p: [s for s in SPEC.SESSIONS if s["platform"] == p]
    for s in by("dsh"):
        write_dsh(home, s)
    write_codex_family(home, by("codex"), "codex")
    write_codex_family(home, by("trae"), "trae")
    for s in by("claude-code"):
        write_claude(home, s)
    write_agy(home, by("agy"))
    (home / MARKER).write_text("Fictional agent history for agent-sessions demos and tests. See FACTS.md.\n")


def cli(home: Path, *argv, plain=False):
    env = {k: v for k, v in os.environ.items() if k not in LEAKY_ENV}
    env["HOME"] = str(home)
    if plain:
        env["AGENT_SESSIONS_PLAIN_ERRORS"] = "1"
    p = subprocess.run([sys.executable, "-B", str(CLI), *argv, "--json"], capture_output=True, text=True, env=env)
    out = json.loads(p.stdout)
    out["_exit"] = p.returncode
    return out


# Commands that fail the same way every time on this data: material for "recover from an error" tasks.
# {#<session id>} in the note becomes that session's number in FACTS.md.
RECOVERY = [
    ("read 019a7c3e", "SESSION_AMBIGUOUS", 3, "Codex {#019a7c3e-1f20-7a41-8c55-2b9d0e6f7a10} 和 TRAE {#019a7c3e-88b1-7c02-9d14-6e3f1a2b4c55} 同前缀；加 `codex:` / `trae:` 或多写几位"),
    ("read c0ffee", "SESSION_AMBIGUOUS", 3, "Claude Code {#c0ffee12-5a8b-4e3f-9d26-1b7c4e0a8f93} 和 {#c0ffee34-9d1e-4b72-8a05-3e6f2c8b1d47} 同前缀"),
    ("read 0123abcd", "SESSION_NOT_FOUND", 3, "ID 不存在；应改用 search 按关键词找"),
    ("read dsh:session-5d1e0c3a --commentary", "READ_OPTION_UNSUPPORTED", 2, "DSH 不支持 `--commentary`，去掉即可读 {#session-5d1e0c3a-7b42-4f19-a8d6-2c9e41b07f13}"),
    ("read codex:019ab6c4 --offset 99", "READ_OUT_OF_RANGE", 2, "{#019ab6c4-0e93-7d25-b8f1-6a2c4e7d9b31} 只有 {messages:019ab6c4-0e93-7d25-b8f1-6a2c4e7d9b31} 条可见消息"),
    ("search 缓存 --since last-week", "CLI_INPUT_ERROR", 2, "日期要写成 `2026-11-01` 或带时间的 ISO 格式"),
    ("list -p claude-cod", "CLI_INPUT_ERROR", 2, "平台名是 `claude-code`（别名 `cc`、`claude`）"),
    ("serch 缓存击穿", "CLI_PARSE_ERROR", 2, "子命令是 `search`；拼写接近，B 版直接给出改好的命令"),
    ("rd codex:019ab6c4", "CLI_PARSE_ERROR", 2, "差得较远，B 版只在 `details.suggestions` 里列出候选 `read`，next_command 指向 `--help`，不替调用方改"),
    ("list --limt 5", "CLI_PARSE_ERROR", 2, "选项是 `--limit`"),
    ("search --encode", "CLI_PARSE_ERROR", 2, "关键词以 `-` 开头，被当成了选项；见下一节"),
]

# Keywords that start with "-": the shell-level trap behind round 1's failed runs.
# command, keyword, code, exit, sessions the B next_command must return, confusable note
ENC, ENCODER = "01aa4f02-9c31-7e57-a8b6-1d0c5e9f2a84", "019af3b7-5e60-7c18-9d42-8b1e0f6a3c27"
CSV_FIX, RELEASE = "session-8a3f6e21-0c5d-4b7e-9f42-6d1a8c3e5b90", "01aa1e85-0b39-7c63-a7d4-8f2e6b1c9d70"
DASH_KEYWORDS = [
    ("search --encode", "--encode", "CLI_PARSE_ERROR", 2, [ENC, ENCODER],
     "`--encoder`（{#%s}）包含 `--encode`，会一起命中；只问 `--encode` 时要排除它" % ENCODER),
    ("search --encoder", "--encoder", "CLI_PARSE_ERROR", 2, [ENCODER], "{#%s} 的 `--encode` 不会被它命中" % ENC),
    ("search --query --encoder", "--encoder", "CLI_PARSE_ERROR", 2, [ENCODER], "`--query` 和值之间用空格分开也会报错，修法相同"),
    ("list --title --encode", "--encode", "CLI_PARSE_ERROR", 2, [ENC, ENCODER], "标题里同样是子串关系，两个都命中"),
    ("search --encoding", "--encoding", "CLI_PARSE_ERROR", 2, [CSV_FIX, RELEASE],
     "已有会话（ledger-cli）；和 {#%s}、{#%s} 互不命中" % (ENC, ENCODER)),
]
GUIDANCE = {"hint", "next_command", "suggestion", "suggestions", "read", "read_args"}


def guidance_keys(value):
    if isinstance(value, dict):
        return [k for k in value if k in GUIDANCE] + [g for v in value.values() for g in guidance_keys(v)]
    if isinstance(value, list):
        return [g for v in value for g in guidance_keys(v)]
    return []


def run_next(home: Path, command: str):
    """Execute a next_command exactly as printed (it already ends in --json)."""
    env = {k: v for k, v in os.environ.items() if k not in LEAKY_ENV}
    env["HOME"] = str(home)
    p = subprocess.run([sys.executable, "-B", str(CLI), *shlex.split(command)[1:]], capture_output=True, text=True, env=env)
    return p.returncode, json.loads(p.stdout)


def fact_tokens(answer):
    return re.findall(r"`([^`]+)`", answer)


def verify(home: Path = HOME) -> tuple[list[str], dict]:
    """Every spec session is listed with its title and workspace, every backticked fact is in its text, and every
    error command fails the same way in both modes (B with a next step, A without; dash rows: B's step finds the
    expected sessions). Returns (problems, {"sessions": ..., "errors": ...})."""
    problems, rows = [], {}
    listing = cli(home, "list", "--limit", "500")
    if listing.get("status") != "ok" or listing.get("failed_platforms"):
        problems.append(f"list status={listing.get('status')} failed={listing.get('failed_platforms')}")
    listed = {(r["platform"], r["session_id"]): r for r in listing.get("sessions", [])}
    for s in SPEC.SESSIONS:
        key = (s["platform"], s["id"])
        row = listed.get(key)
        if row is None:
            problems.append(f"{key} not listed")
            continue
        if row["title"] != s["title"] or row["workspace"] != s["cwd"]:
            problems.append(f"{key} listed as {row['title']!r} in {row['workspace']!r}")
        out = cli(home, "read", f"{s['platform']}:{s['id']}", "--offset", "0", "--limit", "500", "--max-chars", "100000")
        if not out.get("ok"):
            problems.append(f"{key} read failed: {out.get('error')}")
            continue
        body = "\n".join(m["text"] for m in out["messages"])
        visible = [text for role, text in s["messages"] if role != "note"]
        if len(out["messages"]) != len(visible):
            problems.append(f"{key} read {len(out['messages'])} messages, spec has {len(visible)} visible")
        for question, answer in s["facts"]:
            for token in fact_tokens(answer):
                if token not in body:
                    problems.append(f"{key} fact token not in session text: {token!r}")
        rows[key] = {**row, "messages": out["session"]["messages"]}
    errors = {}
    expected_hits = {command: hits for command, _, _, _, hits, _ in DASH_KEYWORDS}
    checks = [(c, code, ex) for c, code, ex, _ in RECOVERY] + [(c, code, ex) for c, _, code, ex, _, _ in DASH_KEYWORDS]
    for command, code, exit_code in checks:
        if command in errors:
            continue
        b, a = cli(home, *command.split()), cli(home, *command.split(), plain=True)
        result = {"B": (b.get("error", {}).get("code"), b["_exit"]), "A": (a.get("error", {}).get("code"), a["_exit"]),
                  "next": b.get("error", {}).get("next_command")}
        for mode in ("B", "A"):
            if result[mode] != (code, exit_code):
                problems.append(f"`{command}` {mode} gave {result[mode]}, expected {(code, exit_code)}")
        if not result["next"]:
            problems.append(f"`{command}` B has no next_command")
        leaks = guidance_keys(a) + [w for w in ("--query=", "--title=") if w in json.dumps(a, ensure_ascii=False)]
        if leaks:
            problems.append(f"`{command}` A leaks guidance: {leaks}")
        if command in expected_hits and result["next"]:
            exit_next, out = run_next(home, result["next"])
            rows_next = out.get("results", out.get("sessions", []))
            result["hits"] = [r["session_id"] for r in rows_next]
            if exit_next != 0 or not out.get("ok") or set(result["hits"]) != set(expected_hits[command]):
                problems.append(f"`{command}` B next `{result['next']}` gave exit {exit_next}, hits {result['hits']}")
        errors[command] = result
    extra = set(listed) - {(s["platform"], s["id"]) for s in SPEC.SESSIONS}
    if extra:
        problems.append(f"unexpected sessions listed: {sorted(extra)}")
    return problems, {"sessions": rows, "errors": errors}


STORAGE = {
    "dsh": lambda s: "`.dsh/sessions/<目录>/<ID>/session.v4.jsonl.zstd`",
    "codex": lambda s: ("state_5.sqlite + thread_history_1.sqlite 分页历史（另有 rollout）" if s.get("storage") == "paginated"
                        else "state_5.sqlite + 只有 rollout JSONL（旧格式，history_mode=legacy）"),
    "claude-code": lambda s: "`.claude/projects/<目录>/<ID>.jsonl`" + ("，带 custom-title 记录" if s.get("custom_title") else "，标题取第一条用户消息"),
    "trae": lambda s: ("state_5.sqlite + thread_history_1.sqlite" if s.get("storage") == "db" else "state_5.sqlite + 只有 rollout JSONL"),
    "agy": lambda s: ("桌面端 `.gemini/antigravity`" if s["root"] == "antigravity" else "CLI `.gemini/antigravity-cli`")
                     + "，conversation_summaries.db + brain transcript" + ("；长消息在 transcript.jsonl 里被截断，全文在 transcript_full.jsonl" if s.get("truncate_step") else ""),
}


def render_facts(data) -> str:
    rows, errors = data["sessions"], data["errors"]
    sessions = sorted(SPEC.SESSIONS, key=lambda s: rows[(s["platform"], s["id"])]["last_activity"])
    number = {s["id"]: i for i, s in enumerate(sessions, 1)}
    counts = {p: sum(s["platform"] == p for s in sessions) for p in LABEL}
    out = [
        "# 虚构会话库：事实表",
        "",
        "`fixtures/demo-home/` 是一个假的 HOME 目录，里面按五个客户端各自的真实存储格式放了一套虚构历史会话。"
        "人物、项目、数字全部是编的，用来演示 agent-sessions、写测试和出评测题。本文件由 `fixtures/build_demo_home.py` 生成，"
        "标题、最后活跃时间和消息数取自 CLI 的实际输出，每条事实里反引号内的文字都核对过、能在会话正文里逐字找到。",
        "",
        "让 CLI 读这套数据：把 HOME 指过去即可（各后端默认都从 `~` 下找数据）。",
        "",
        "```bash",
        "export HOME_DEMO=\"$PWD/fixtures/demo-home\"",
        "HOME=\"$HOME_DEMO\" python3 scripts/agent_sessions.py list --limit 50",
        "HOME=\"$HOME_DEMO\" python3 scripts/agent_sessions.py search 缓存击穿",
        "HOME=\"$HOME_DEMO\" python3 scripts/agent_sessions.py read codex:019ab6c4",
        "```",
        "",
        "如果 shell 里设置过 `DSH_HOME`、`CODEX_HOME`、`CLAUDE_CONFIG_DIR`、`TRAECLI_HOME`、`TRAE_HOME`、`AGY_HOME`，先 `unset`，否则对应后端会绕开 HOME。"
        "Python 3.13 及以下读 DSH 还需要 PATH 上有 `zstd`。",
        "",
        f"共 {len(sessions)} 个会话：" + "、".join(f"{LABEL[p]} {counts[p]}" for p in LABEL) + "。时间一律按 Asia/Shanghai；"
        f"日期范围 {rows[(sessions[0]['platform'], sessions[0]['id'])]['last_activity'][:10]} ~ {rows[(sessions[-1]['platform'], sessions[-1]['id'])]['last_activity'][:10]}。"
        "工作目录都在 `/Users/demo/work/` 下的十个虚构项目里。",
        "",
        "## 总览（按最后活跃时间排序）",
        "",
        "| # | 平台 | 会话 ID | 最后活跃 | 工作目录 | 标题 |",
        "|-|-|-|-|-|-|",
    ]
    for s in sessions:
        r = rows[(s["platform"], s["id"])]
        out.append(f"| {number[s['id']]} | {s['platform']} | `{s['id']}` | {r['last_activity'][:16].replace('T', ' ')} | "
                   f"`{s['cwd'].removeprefix(SPEC.W)}` | {r['title']} |")
    out += ["", "## 刻意相似的会话", "", "出题时可以用来考察“找对是哪一个”。", ""]
    for title, ids, note in SPEC.CONFUSABLE:
        refs = "、".join(f"#{number[i]}" for i in ids)
        out.append(f"- **{title}**（{refs}）：{note}")
    out += [
        "",
        "## 适合出报错恢复题的操作",
        "",
        "下面每条命令都会稳定地报错，两种模式的错误码和退出码都是生成时实测的。B 版（默认）在 `hint` / `next_command` 里给出下一步，"
        "拼写错误还会在 `details.suggestions` 里列出候选；A 版（`AGENT_SESSIONS_PLAIN_ERRORS=1`）只给错误码、错误信息和事实性的 details。",
        "",
        "| 命令 | B 版错误码 / 退出码 | A 版错误码 / 退出码 | 能恢复到的目标 |",
        "|-|-|-|-|",
    ]
    by_id = {s["id"]: s for s in sessions}
    def fill(note):
        note = re.sub(r"\{#([^}]+)\}", lambda m: f"#{number[m[1]]}", note)
        return re.sub(r"\{messages:([^}]+)\}", lambda m: str(rows[(by_id[m[1]]["platform"], m[1])]["messages"]), note)
    def modes(command):
        return [f"{errors[command][m][0]} / {errors[command][m][1]}" for m in ("B", "A")]
    for command, _, _, note in RECOVERY:
        b, a = modes(command)
        out.append(f"| `{command}` | {b} | {a} | {fill(note)} |")
    out += [
        "",
        "## 以 `-` 开头的关键词",
        "",
        "关键词以 `-` 开头时（比如 `--encode`），命令行解析会把它当成选项，搜索根本没有执行。B 版报错的 next_command 把关键词用 `=` "
        "接在 `--query` 或 `--title` 后面，照着执行就能搜到；A 版只在 `details` 里写出出问题的参数（`argument`，以及 `--query` / `--title` "
        "后面那个值 `value`），不给写法。下表每一行都是生成时实测的：两种模式的错误码和退出码，以及照 B 版 next_command 执行后命中的会话。",
        "",
        "| 关键词 | 触发命令 | B 版错误码 / 退出码 | A 版错误码 / 退出码 | B 版 next_command | 命中的会话 | 易混项 |",
        "|-|-|-|-|-|-|-|",
    ]
    for command, keyword, _, _, _, note in DASH_KEYWORDS:
        b, a = modes(command)
        hits = "、".join(f"#{n}" for n in sorted(number[h] for h in errors[command]["hits"]))
        shown = errors[command]["next"].removesuffix(" --json")
        out.append(f"| `{keyword}` | `{command}` | {b} | {a} | `{shown}` | {hits} | {fill(note)} |")
    out += [
        "",
        "## 会话明细",
        "",
    ]
    for s in sessions:
        r = rows[(s["platform"], s["id"])]
        when = datetime.fromisoformat(s["start"])
        out += [
            f"### {number[s['id']]}. [{s['platform']}] {r['title']}",
            "",
            f"- 平台：{LABEL[s['platform']]}；ID：`{s['id']}`；读取：`agent-sessions read {s['platform']}:{s['id']}`",
            f"- 开始：{when:%Y-%m-%d %H:%M}；最后活跃：{r['last_activity'][:16].replace('T', ' ')}；可见消息 {r['messages']} 条",
            f"- 工作目录：`{s['cwd']}`",
            f"- 存储：{STORAGE[s['platform']](s)}",
            "- 关键事实：",
        ]
        for i, (question, answer) in enumerate(s["facts"], 1):
            out.append(f"  {i}. {question} → {answer}")
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="verify the existing demo-home instead of rebuilding it")
    a = ap.parse_args()
    if not shutil.which("zstd") and zstd is None:
        sys.exit("need the zstd command (or Python 3.14+) for the DSH logs")
    if not a.check:
        build(HOME)
    problems, data = verify(HOME)
    if problems:
        print("\n".join(problems), file=sys.stderr)
        sys.exit(1)
    if not a.check:
        (HERE / "demo-home" / "FACTS.md").write_text(render_facts(data), encoding="utf-8")
    print(f"ok: {len(data['sessions'])} sessions and {len(data['errors'])} error commands verified" + ("" if a.check else f"; wrote {HOME.relative_to(REPO)} and FACTS.md"))


if __name__ == "__main__":
    main()
