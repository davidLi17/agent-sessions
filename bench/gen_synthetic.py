#!/usr/bin/env python3
"""Generate a synthetic HOME with DSH and Codex history at real-world scale, for benchmarks only.

Contents are random words, no real conversations. The default mix mirrors one author's machine
measured on 2026-12-05 (counts and sizes only):

  DSH    637 sessions, 62% subagent; ~2.4 MB uncompressed (~0.8 MB zstd) per session on average
  Codex  671 active + 1739 archived threads; 517 active threads have paginated history in
         thread_history_1.sqlite (~1.1 MB of item_json each, median 0.25 MB); 150 have no history
         items and a stale rollout_path, so the backend locates their rollout (~50 KB) by session ID

Usage:
  python3 bench/gen_synthetic.py --out bench/.data/home            # ~1 GB on disk, a few seconds
  python3 bench/gen_synthetic.py --out /tmp/h --dsh 60 --codex 60   # small smoke run
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import shutil
import sqlite3
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    from compression import zstd  # Python 3.14+
except ImportError:
    zstd = None

TZ = timezone(timedelta(hours=8))
# Planted in ~2% of user/assistant messages so `search` has real hits to group and snippet.
KEYWORD = "kestrel-retry"
EPOCH = datetime(2026, 7, 1, tzinfo=TZ)
SPAN_DAYS = 157  # 2026-07-01 .. 2026-12-05
WORKSPACES = [f"/Users/demo/work/{name}" for name in (
    "harbor-shop", "ledger-cli", "weather-bot", "photo-sorter", "blog-site",
    "infra-notes", "garden-planner", "chess-engine", "recipe-app", "dotfiles")]
POOL_WORDS = 4_000_000

_pool = ""


def init_pool(seed: int):
    """A shared ~28 MB block of random words. Slices of it compress like real logs (~2.7x with zstd)."""
    global _pool
    rng = random.Random(seed)
    letters = "abcdefghijklmnopqrstuvwxyz"
    vocab = ["".join(rng.choices(letters, k=rng.randint(2, 10))) for _ in range(8000)]
    vocab += ["def", "return", "import", "async", "await", "const", "error:", "{", "}", "=>", "==", "//", "#", "0", "1", "200", "404"]
    _pool = " ".join(rng.choices(vocab, k=POOL_WORDS))


def text(rng: random.Random, n: int, plant: float = 0.0) -> str:
    n = max(1, min(int(n), len(_pool) - 1))
    start = rng.randrange(0, len(_pool) - n)
    out = _pool[start:start + n]
    if plant and rng.random() < plant:
        cut = rng.randrange(0, len(out))
        out = out[:cut] + f" {KEYWORD} " + out[cut:]
    return out


def lognormal(rng, median, sigma, lo, hi):
    return int(min(hi, max(lo, rng.lognormvariate(math.log(median), sigma))))


def uuid_from(rng: random.Random, ms: int) -> str:
    """UUIDv7-shaped: time-ordered prefix like real Codex / DSH IDs."""
    h = f"{ms:012x}"
    r = "".join(rng.choices("0123456789abcdef", k=19))
    return f"{h[:8]}-{h[8:12]}-7{r[:3]}-{rng.choice('89ab')}{r[3:6]}-{r[6:18]}"


def iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


# ---------------------------------------------------------------- DSH
def dsh_dir_name(cwd: str) -> str:
    return "-" + cwd.replace("/", "-") + "--"


# (event type, share of uncompressed bytes, mean line bytes) measured on a sample of real DSH logs.
# Message lines carry ~37% of the bytes (the parser JSON-decodes those); the rest is skipped by prefix.
DSH_MIX = [("assistant/message", 0.304, 18_000), ("tool/ptc-dispatch", 0.265, 7_400), ("tool/result", 0.151, 8_400),
           ("system/message", 0.127, 77_000), ("user/message", 0.072, 7_600), ("tool/ptc-dispatch-start", 0.031, 900),
           ("tool/call", 0.016, 1_000), ("agent/inbox/spliced", 0.011, 1_000), ("job/settled", 0.005, 630),
           ("request/header", 0.004, 3_750), ("job/registered", 0.004, 520)]


def dsh_event(rng, kind, size, seq, t, turn):
    size = max(60, size)
    if kind == "assistant/message":
        visible = min(size, rng.randint(200, 3000))
        data = {"turn": turn, "step": seq, "message": {"role": "assistant", "id": f"a{seq}", "source": {"kind": "model"},
                "content": [{"type": "text", "text": text(rng, visible, 0.02)}]},
                "usage": {"inputTokens": rng.randint(1000, 90000), "outputTokens": rng.randint(50, 4000), "totalTokens": 0},
                "stream": [{"type": "reasoning", "text": text(rng, size - visible)}]}
    elif kind == "user/message":
        if rng.random() < 0.3:  # injected reminders: real logs have them, the parser filters them as noise
            body = "<system-reminder>" + text(rng, size) + "</system-reminder>"
            data = {"content": [{"type": "text", "text": body}], "source": {"kind": "system"}, "role": "user", "id": f"u{seq}"}
        else:
            data = {"content": [{"type": "text", "text": text(rng, min(size, 6000), 0.02)}], "source": {"kind": "user"}, "role": "user", "id": f"u{seq}"}
    else:
        data = {"turn": turn, "payload": text(rng, size)}
    return {"type": kind, "seq": seq, "time": t, "data": data}


def build_dsh_session(job):
    index, seed, root = job
    rng = random.Random(seed * 1_000_003 + index)
    start_ms = int((EPOCH + timedelta(seconds=rng.uniform(0, SPAN_DAYS * 86400))).timestamp() * 1000)
    sid = "session-" + uuid_from(rng, start_ms)
    cwd = rng.choice(WORKSPACES)
    subagent = rng.random() < 0.62
    budget = lognormal(rng, 1_300_000, 1.11, 40_000, 30_000_000)
    header = {"type": "session", "version": 4, "id": sid, "createdAt": start_ms, "cwd": cwd}
    if subagent:
        header.update(parentSession="session-" + uuid_from(rng, start_ms - 60_000), origin="subagent", delegationDepth=1, agentPreset="worker")
    kinds = []
    for kind, share, mean in DSH_MIX:
        count = budget * share / mean
        kinds += [kind] * (int(count) + (1 if rng.random() < count - int(count) else 0))
    rng.shuffle(kinds)
    kinds = ["user/message", "assistant/message"] + kinds  # every session has at least one exchange
    means = {k: m for k, _, m in DSH_MIX}
    lines = [json.dumps(header)]
    t, turn = start_ms, 1
    title = f"synthetic task {index:04d} " + text(rng, 30)
    lines.append(json.dumps({"type": "session/title", "seq": 1, "time": t, "data": {"title": title, "messageSeqs": [2], "source": {"kind": "auto"}}}))
    for seq, kind in enumerate(kinds, 2):
        t += rng.randint(1_000, 60_000)
        if kind == "user/message":
            turn += 1
        size = int(rng.expovariate(1 / means[kind]))
        lines.append(json.dumps(dsh_event(rng, kind, size, seq, t, turn), ensure_ascii=False))
    data = ("\n".join(lines) + "\n").encode()
    target = Path(root) / dsh_dir_name(cwd) / sid / "session.v4.jsonl.zstd"
    target.parent.mkdir(parents=True, exist_ok=True)
    if zstd is not None:
        target.write_bytes(zstd.compress(data, 3))
    else:
        subprocess.run(["zstd", "-q", "-3", "-f", "-o", str(target)], input=data, check=True)
    return len(data), target.stat().st_size, subagent


def make_dsh(home: Path, n: int, seed: int, workers: int):
    root = home / ".dsh" / "sessions"
    jobs = [(i, seed, str(root)) for i in range(n)]
    with ProcessPoolExecutor(max_workers=workers, initializer=init_pool, initargs=(seed,)) as pool:
        stats = list(pool.map(build_dsh_session, jobs, chunksize=4))
    raw = sum(s[0] for s in stats)
    packed = sum(s[1] for s in stats)
    return {"sessions": n, "subagent": sum(s[2] for s in stats), "uncompressed_mb": round(raw / 1e6), "zstd_mb": round(packed / 1e6)}


# ---------------------------------------------------------------- Codex
THREADS_SQL = """CREATE TABLE threads (
    id TEXT PRIMARY KEY, rollout_path TEXT NOT NULL, created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL,
    source TEXT NOT NULL, model_provider TEXT NOT NULL, cwd TEXT NOT NULL, title TEXT NOT NULL,
    sandbox_policy TEXT NOT NULL, approval_mode TEXT NOT NULL, tokens_used INTEGER NOT NULL DEFAULT 0,
    has_user_event INTEGER NOT NULL DEFAULT 0, archived INTEGER NOT NULL DEFAULT 0, archived_at INTEGER,
    cli_version TEXT NOT NULL DEFAULT '', first_user_message TEXT NOT NULL DEFAULT '', created_at_ms INTEGER,
    updated_at_ms INTEGER, thread_source TEXT, preview TEXT NOT NULL DEFAULT '',
    history_mode TEXT NOT NULL DEFAULT 'legacy', name TEXT)"""
# Column order matters for speed: item_type sits after the large item_json, as in the real file.
ITEMS_SQL = """CREATE TABLE thread_items (
    thread_id TEXT NOT NULL, turn_id TEXT NOT NULL, item_id TEXT NOT NULL, rollout_ordinal INTEGER NOT NULL,
    created_at_ms INTEGER NOT NULL, item_json TEXT NOT NULL, item_type TEXT NOT NULL DEFAULT '',
    updated_at_ordinal INTEGER NOT NULL DEFAULT 0, started_at_ms INTEGER, completed_at_ms INTEGER,
    PRIMARY KEY (thread_id, turn_id, item_id))"""
ITEM_INDEXES = [
    "CREATE UNIQUE INDEX idx_thread_items_page ON thread_items(thread_id, rollout_ordinal)",
    "CREATE INDEX idx_thread_items_by_turn_page ON thread_items(thread_id, turn_id, rollout_ordinal)",
    "CREATE INDEX idx_thread_items_user_messages ON thread_items(thread_id, rollout_ordinal) WHERE item_type = 'userMessage'",
]
# (item type, share of items, mean item_json bytes) from the measured history database
ITEM_MIX = [("userMessage", 0.034, 58_000), ("agentMessage", 0.11, 660), ("reasoning", 0.372, 150),
            ("commandExecution", 0.357, 9_500), ("mcpToolCall", 0.039, 99_000), ("fileChange", 0.018, 5_000),
            ("subAgentActivity", 0.039, 3_000), ("imageView", 0.031, 400)]


def codex_item(rng, kind, size, item_id):
    if kind == "userMessage":
        return {"type": kind, "id": item_id, "clientId": None, "content": [{"type": "text", "text": text(rng, size, 0.02), "text_elements": []}]}
    if kind == "agentMessage":
        return {"type": kind, "id": item_id, "text": text(rng, size, 0.02), "phase": "commentary" if rng.random() < 0.7 else "final_answer", "memoryCitation": None}
    if kind == "commandExecution":
        return {"type": kind, "id": item_id, "command": text(rng, 60), "aggregatedOutput": text(rng, size), "exitCode": 0, "status": "completed"}
    if kind == "mcpToolCall":
        return {"type": kind, "id": item_id, "server": "browser", "tool": "snapshot", "status": "completed",
                "result": {"content": [{"type": "text", "text": text(rng, size)}]}}
    return {"type": kind, "id": item_id, "summary": [text(rng, size)]}


def rollout_lines(rng, sid, ms, cwd, n_messages):
    lines = [{"timestamp": iso(ms), "type": "session_meta", "payload": {"id": sid, "timestamp": iso(ms), "cwd": cwd, "originator": "codex_cli_rs",
                                                                       "cli_version": "0.98.0", "source": "cli", "model_provider": "openai"}}]
    turn = None
    for i in range(n_messages):
        ms += rng.randint(5_000, 120_000)
        if i % 2 == 0:
            turn = f"turn-{i}"
            lines.append({"timestamp": iso(ms), "type": "turn_context", "payload": {"turn_id": turn, "cwd": cwd, "model": "gpt-5"}})
            lines.append({"timestamp": iso(ms), "type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": text(rng, rng.randint(40, 1500), 0.02)}]}})
        else:
            lines.append({"timestamp": iso(ms), "type": "response_item", "payload": {"type": "function_call", "name": "shell", "arguments": text(rng, 80)}})
            lines.append({"timestamp": iso(ms), "type": "response_item", "payload": {"type": "function_call_output", "output": text(rng, rng.randint(500, 8000))}})
            lines.append({"timestamp": iso(ms), "type": "response_item", "payload": {"type": "message", "role": "assistant", "phase": "final_answer", "content": [{"type": "output_text", "text": text(rng, rng.randint(100, 2000), 0.02)}]}})
    return lines


def write_jsonl(path: Path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def make_codex(home: Path, active: int, archived: int, seed: int):
    init_pool(seed)
    rng = random.Random(seed + 7)
    root = home / ".codex"
    root.mkdir(parents=True, exist_ok=True)
    state = sqlite3.connect(root / "state_5.sqlite")
    hist = sqlite3.connect(root / "thread_history_1.sqlite")
    state.execute(THREADS_SQL)
    hist.execute(ITEMS_SQL)
    for sql in ITEM_INDEXES:
        hist.execute(sql)
    kinds = [k for k, _, _ in ITEM_MIX]
    weights = [w for _, w, _ in ITEM_MIX]
    means = dict((k, m) for k, _, m in ITEM_MIX)
    counts = {"with_history": 0, "with_history_and_rollout": 0, "stale_rollout_path": 0, "missing_everything": 0,
              "legacy_rollout": 0, "item_mb": 0}
    index_rows = []
    for i in range(active + archived):
        is_archived = i >= active
        ms = int((EPOCH + timedelta(seconds=rng.uniform(0, SPAN_DAYS * 86400))).timestamp() * 1000)
        sid = uuid_from(rng, ms)
        cwd = rng.choice(WORKSPACES)
        day = datetime.fromtimestamp(ms / 1000, TZ)
        folder = "archived_sessions" if is_archived else "sessions"
        rollout = root / folder / day.strftime("%Y/%m/%d") / f"rollout-{day.strftime('%Y-%m-%dT%H-%M-%S')}-{sid}.jsonl"
        updated = ms + rng.randint(60_000, 6 * 3600_000)
        title = f"synthetic thread {i:04d} " + text(rng, 30)
        # Mirrors the measured active mix: 77% paginated history (35% of those still have a rollout at the
        # stored path); 22.4% without history items whose stored rollout_path is stale while the file exists
        # under another name (the backend finds it by ID); 0.3% with nothing left; 0.3% legacy at the stored path.
        roll = rng.random()
        if is_archived:
            write_jsonl(rollout, rollout_lines(rng, sid, ms, cwd, 0))
        elif roll < 0.77:
            counts["with_history"] += 1
            budget = lognormal(rng, 250_000, 1.71, 5_000, 20_000_000)
            n_items = max(6, min(2500, budget // 9_000))
            chosen = rng.choices(kinds, weights, k=n_items)
            chosen[0] = "userMessage"
            scale = budget / sum(means[k] for k in chosen)
            rows, t = [], ms
            for ordinal, kind in enumerate(chosen):
                t += rng.randint(500, 60_000)
                size = max(20, int(rng.expovariate(1 / (means[kind] * scale))))
                item_id = f"item-{i}-{ordinal}"
                body = json.dumps(codex_item(rng, kind, size, item_id), ensure_ascii=False)
                counts["item_mb"] += len(body)
                rows.append((sid, f"turn-{ordinal // 12}", item_id, ordinal, t, body, kind, ordinal, t, t))
            hist.executemany("INSERT INTO thread_items VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
            if rng.random() < 0.35:
                counts["with_history_and_rollout"] += 1
                write_jsonl(rollout, rollout_lines(rng, sid, ms, cwd, 2))
        elif roll < 0.994:
            counts["stale_rollout_path"] += 1
            moved = day + timedelta(seconds=rng.randint(1, 3600))
            actual = root / "sessions" / moved.strftime("%Y/%m/%d") / f"rollout-{moved.strftime('%Y-%m-%dT%H-%M-%S')}-{sid}.jsonl"
            target_bytes = lognormal(rng, 43_000, 0.6, 3_000, 220_000)
            write_jsonl(actual, rollout_lines(rng, sid, ms, cwd, max(2, target_bytes // 4_500)))
        elif roll < 0.997:
            counts["missing_everything"] += 1
        else:
            counts["legacy_rollout"] += 1
            write_jsonl(rollout, rollout_lines(rng, sid, ms, cwd, rng.randint(6, 30)))
        state.execute("INSERT INTO threads (id, rollout_path, created_at, updated_at, source, model_provider, cwd, title, sandbox_policy,"
                      " approval_mode, has_user_event, archived, archived_at, cli_version, first_user_message, created_at_ms, updated_at_ms,"
                      " thread_source, preview, history_mode) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (sid, str(rollout), ms // 1000, updated // 1000, "cli", "openai", cwd, title, "workspace-write", "on-request", 1,
                       int(is_archived), updated // 1000 if is_archived else None, "0.98.0", title, ms, updated, "user", title, "paginated"))
        if rng.random() < 0.38:
            index_rows.append({"id": sid, "thread_name": title, "updated_at": iso(updated)})
    state.commit()
    hist.commit()
    state.close()
    hist.close()
    write_jsonl(root / "session_index.jsonl", index_rows)
    counts["item_mb"] = round(counts["item_mb"] / 1e6)
    return {"active": active, "archived": archived, **counts}


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", type=Path, required=True, help="directory to use as HOME (replaced if it holds a previous run)")
    p.add_argument("--dsh", type=int, default=600, help="DSH sessions (default 600)")
    p.add_argument("--codex", type=int, default=600, help="active Codex threads (default 600)")
    p.add_argument("--codex-archived", type=int, default=None, help="archived Codex threads (default 2.6x active, as measured)")
    p.add_argument("--seed", type=int, default=20261205)
    p.add_argument("--workers", type=int, default=min(8, os.cpu_count() or 1))
    a = p.parse_args()
    if zstd is None and not shutil.which("zstd"):
        sys.exit("need Python 3.14+ or the zstd command to write DSH logs")
    out = a.out.expanduser().resolve()
    marker = out / ".agent-sessions-synthetic"
    if out.exists():
        if not marker.is_file():
            sys.exit(f"refusing to overwrite {out}: not created by this script")
        shutil.rmtree(out)
    out.mkdir(parents=True)
    t0 = time.monotonic()
    dsh = make_dsh(out, a.dsh, a.seed, a.workers)
    codex = make_codex(out, a.codex, round(a.codex * 2.6) if a.codex_archived is None else a.codex_archived, a.seed)
    summary = {"home": str(out), "keyword": KEYWORD, "seed": a.seed, "dsh": dsh, "codex": codex,
               "generated_in_s": round(time.monotonic() - t0, 1)}
    marker.write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
