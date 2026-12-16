#!/usr/bin/env python3
"""Read-only DSH v4 session discovery, text search and context extraction."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from contextlib import closing
import datetime as dt
from functools import partial
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

try:
    from compression import zstd
except ImportError:  # Python 3.10–3.13 use the existing zstd command.
    zstd = None


def shanghai_timezone():
    try:
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

        try:
            return ZoneInfo("Asia/Shanghai")
        except ZoneInfoNotFoundError:
            pass
    except ImportError:
        pass
    return dt.timezone(dt.timedelta(hours=8))


TZ = shanghai_timezone()
ZSTD_REQUIRED = "zstd is required on PATH (macOS: brew install zstd; Windows: winget install Meta.Zstandard)"
TYPES = {"session", "session/title", "user/message", "assistant/message"}
TYPE_PREFIX = re.compile(r'^\s*\{\s*"type"\s*:\s*"([^\"]+)"')
NOISE_PREFIXES = (
    "<system-reminder>", "<skill_content>", "Current runtime context.",
    "Time sampled while preparing", "Background subagent ", "background job ",
    "Side conversation boundary.", "[model changed:",
    "Generated a ", "<path>", "The approval policy changed from ",
)


def timestamp(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value / 1000
    if isinstance(value, str):
        try:
            return parse_date(value)
        except ValueError:
            pass
    return None


def iso(value):
    return dt.datetime.fromtimestamp(value, TZ).isoformat(timespec="seconds") if value is not None else None


def parse_date(value):
    parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed.replace(tzinfo=TZ).timestamp() if parsed.tzinfo is None else parsed.timestamp()


def text_parts(content):
    if isinstance(content, str):
        return content.strip()
    if not isinstance(content, list):
        return ""
    return "\n".join(
        part["text"] for part in content
        if isinstance(part, dict) and part.get("type") == "text" and isinstance(part.get("text"), str)
    ).strip()


def is_noise(text):
    if text.startswith(NOISE_PREFIXES):
        return True
    if re.match(r"^Agent \S+ sent a message:", text):
        return True
    return "The following skills are available in this session:" in text


def redact(text):
    # Common literal credential forms only; do not hide ordinary technical identifiers.
    text = re.sub(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{12,}", "Bearer [REDACTED]", text)
    return re.sub(r"\bsk-[A-Za-z0-9_-]{20,}", "[REDACTED_API_KEY]", text)


def cli_lines(path):
    try:
        proc = subprocess.Popen(["zstd", "-dc", str(path)], stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, encoding="utf-8")
    except FileNotFoundError:
        raise ValueError(ZSTD_REQUIRED) from None
    try:
        yield from proc.stdout
        stderr = proc.stderr.read()
        code = proc.wait()
        if code != 0:
            raise ValueError(f"zstd exited {code}: {stderr.strip()[:600]}")
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        proc.stdout.close()
        proc.stderr.close()


def parse_session(path, lines, *, keep_text=True):
    header = None
    titles, messages, seen = [], [], set()
    boundary = None
    warnings = []
    for number, line in enumerate(lines, 1):
        match = TYPE_PREFIX.match(line)
        if match and match.group(1) not in TYPES:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"invalid JSON at line {number}: {exc.msg}") from exc
        if not isinstance(event, dict):
            raise ValueError(f"expected JSON object at line {number}")
        kind = event.get("type")
        if number == 1:
            if kind != "session":
                raise ValueError("first line is not a session header")
            header = event
        data = event.get("data", {})
        if not isinstance(data, dict):
            continue
        if kind == "session/title":
            title = data.get("title")
            if isinstance(title, str) and title and (not titles or titles[-1] != title):
                titles.append(title)
        if kind not in {"user/message", "assistant/message"}:
            continue
        role = "user" if kind == "user/message" else "assistant"
        msg = data if role == "user" else data.get("message", {})
        if not isinstance(msg, dict):
            continue
        text = text_parts(msg.get("content"))
        if role == "user" and text.startswith("Side conversation boundary."):
            boundary = number
            continue
        if not text or (role == "user" and is_noise(text)):
            continue
        message_id = msg.get("id")
        if message_id and (role, str(message_id)) in seen:
            continue
        if message_id:
            seen.add((role, str(message_id)))
        messages.append({"line": number, "role": role, "message_id": message_id,
                         "time_epoch": timestamp(event.get("time")), "text": redact(text) if keep_text else ""})
    if header is None:
        raise ValueError("missing session header")
    if header.get("version") != 4:
        warnings.append(f"unverified log version: {header.get('version')}")
    created = timestamp(header.get("createdAt"))
    derived = header.get("origin") in {"subagent", "side"}
    for index, message in enumerate(messages):
        time = message.pop("time_epoch")
        message.update({"index": index, "time": iso(time),
                        "inherited_hint": bool((boundary and message["line"] < boundary) or
                                               (derived and created is not None and time is not None and time < created))})
        message["_epoch"] = time
    activity = max((m["_epoch"] for m in messages if m["_epoch"] is not None), default=None)
    return {"id": header.get("id", path.parent.name), "title": titles[-1] if titles else "",
            "title_history": titles, "workspace": header.get("cwd", ""), "origin": header.get("origin", "main"),
            "parent_session": header.get("parentSession"), "agent_preset": header.get("agentPreset"),
            "created_at": iso(created), "last_activity": iso(activity), "derived": derived,
            "source_path": str(path.resolve()), "boundary": boundary, "total_messages": len(messages),
            "user_messages": sum(m["role"] == "user" for m in messages), "warnings": warnings,
            "_activity": activity if activity is not None else path.stat().st_mtime, "_messages": messages}


def load_session(path, *, keep_text=True):
    if zstd is not None:
        try:
            with zstd.open(path, "rt", encoding="utf-8") as lines:
                return parse_session(path, lines, keep_text=keep_text)
        except (EOFError, OSError, ValueError, zstd.ZstdError) as exc:
            # Replay failures through the original reader when available to preserve its diagnostics.
            if not shutil.which("zstd"):
                if isinstance(exc, (EOFError, zstd.ZstdError)):
                    raise ValueError(f"Cannot decompress session: {exc}") from exc
                raise
    with closing(cli_lines(path)) as lines:
        return parse_session(path, lines, keep_text=keep_text)


def public(record):
    return {k: v for k, v in record.items() if not k.startswith("_")}


def selected_message(message, max_chars, char_offset=0):
    out = public(message)
    out["original_chars"] = len(out["text"])
    if char_offset > out["original_chars"]:
        raise ValueError("char-offset exceeds message length")
    out["text"] = out["text"][char_offset:char_offset + max_chars]
    end = char_offset + len(out["text"])
    out["char_offset"] = char_offset
    out["truncated"] = end < out["original_chars"]
    out["next_char_offset"] = end if out["truncated"] else None
    return out


def scan_one(path, *, query, include_derived):
    try:
        record = load_session(path, keep_text=query is not None)
        if query is not None and record["user_messages"] and (include_derived or not record["derived"]):
            record["_messages"] = [m for m in record["_messages"] if query in m["text"].casefold()]
        else:
            record["_messages"] = []
        return record, None
    except (OSError, ValueError, UnicodeError) as exc:
        return None, {"source_path": str(path), "error": str(exc)}


def scan(paths, args):
    query = args.query.casefold() if args.command == "search" and args.query.strip() else None
    worker = partial(scan_one, query=query, include_derived=args.include_derived)
    sessions, errors = [], []
    workers = min(8, os.cpu_count() or 1, len(paths))
    if not paths:
        return sessions, errors
    submitted = {}
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for path in paths:
            try:
                submitted[path] = pool.submit(worker, path)
            except BrokenProcessPool:
                break

    # Shutdown has settled every submitted future, including out-of-order results.
    for path in paths:
        future = submitted.pop(path, None)
        if future is None or isinstance(future.exception(), BrokenProcessPool):
            record, error = worker(path)
        else:
            record, error = future.result()
        if error is None:
            sessions.append(record)
        else:
            errors.append(error)
    return sessions, errors


def filter_sessions(records, args):
    since = parse_date(args.since) if args.since else None
    until = parse_date(args.until) if args.until else None
    if since is not None and until is not None and since >= until:
        raise ValueError("--since must be earlier than --until (exclusive)")
    out = []
    for r in records:
        if (r["derived"] and not args.include_derived) or not r["user_messages"]:
            continue
        if args.title and not any(args.title.casefold() in title.casefold() for title in r["title_history"]):
            continue
        if args.workspace and args.workspace.casefold() not in r["workspace"].casefold():
            continue
        if (since is not None and r["_activity"] < since) or (until is not None and r["_activity"] >= until):
            continue
        out.append(r)
    return sorted(out, key=lambda r: (r["_activity"], r["id"]), reverse=True)


def folded_match_offset(text, folded_query):
    """Map a Unicode casefold match back to an original-text character index."""
    position = text.casefold().find(folded_query)
    if position < 0:
        return -1
    consumed = 0
    for index, char in enumerate(text):
        consumed += len(char.casefold())
        if consumed > position:
            return index
    return len(text)


def nonnegative(value):
    n = int(value)
    if n < 0:
        raise argparse.ArgumentTypeError("must be >= 0")
    return n


def positive(value):
    n = int(value)
    if n <= 0:
        raise argparse.ArgumentTypeError("must be > 0")
    return n


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    home = Path(os.environ.get("DSH_HOME") or (Path.home() / ".dsh"))
    p.add_argument("--root", type=Path, default=home / "sessions", help="session log root (read only)")
    commands = p.add_subparsers(dest="command", required=True)
    for name in ("list", "search"):
        cmd = commands.add_parser(name)
        cmd.add_argument("--title", default="")
        cmd.add_argument("--workspace", default="")
        cmd.add_argument("--since", help="inclusive last-activity time, default timezone Asia/Shanghai")
        cmd.add_argument("--until", help="exclusive last-activity time")
        cmd.add_argument("--include-derived", action="store_true")
        cmd.add_argument("--offset", type=nonnegative, default=0)
        cmd.add_argument("--limit", type=positive, default=10)
        if name == "search":
            cmd.add_argument("--query", required=True, help="literal case-insensitive substring")
            cmd.add_argument("--group-by-session", action="store_true", help="one result per session, up to 3 matching excerpts")
            cmd.add_argument("--max-chars", type=positive, default=900)
    read = commands.add_parser("read")
    read.add_argument("--session", required=True, help="exact ID or unique directory-ID prefix")
    read.add_argument("--offset", type=nonnegative, default=0)
    read.add_argument("--limit", type=positive, default=20)
    read.add_argument("--head", type=nonnegative)
    read.add_argument("--tail", type=nonnegative)
    read.add_argument("--max-chars", type=positive, default=4000)
    read.add_argument("--char-offset", type=nonnegative, default=0)
    return p


def file_mtime(path):
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return 0


def ambiguity(matches):
    groups = {}
    for path in matches:
        groups.setdefault(path.parent.name, []).append(path)
    if len(groups) > 10:
        ids = sorted(groups, key=lambda sid: (-max(map(file_mtime, groups[sid])), sid))[:10]
    else:
        ids = sorted(groups)
    candidates = []
    for sid in ids:
        sources = groups[sid]
        row = dict(session_id=sid, title=None, last_activity=None, workspace=None)
        if len(sources) > 1:
            row.update(status="multiple_sources", source_count=len(sources),
                       source_dirs=[str(p.parent) for p in sources])
        else:
            try:
                record = load_session(sources[0], keep_text=False)
                row.update(title=redact(record["title"]) or None, workspace=record["workspace"] or None,
                           last_activity=record["last_activity"] if record["_activity"] else None)
                if record["id"] != sid:
                    row.update(status="identity_conflict", header_id=record["id"])
                elif not record["total_messages"]:
                    row["status"] = "missing_body"
            except (OSError, ValueError, TypeError, AttributeError, OverflowError):
                row["status"] = "metadata_error"
        candidates.append(row)
    return dict(error=f"session selector matched {len(matches)} logs: " + ", ".join(ids),
                code="SESSION_AMBIGUOUS", candidates=candidates, total_candidates=len(groups),
                candidates_truncated=len(groups) > 10)


def run(args):
    root = args.root.expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f"session root does not exist: {root}")
    if zstd is None and not shutil.which("zstd"):
        raise ValueError(ZSTD_REQUIRED)
    paths = sorted(root.glob("*/*/session.v4.jsonl.zstd"))
    if args.command == "read":
        exact = [p for p in paths if p.parent.name == args.session]
        matches = exact or [p for p in paths if p.parent.name.startswith(args.session)]
        if not matches:
            raise ValueError("session selector matched 0 logs: ")
        if len(matches) > 1:
            return ambiguity(matches), 2
        r = load_session(matches[0])
        sid = matches[0].parent.name
        if r["id"] != sid:
            return dict(error="Session header ID differs from directory ID", code="SESSION_IDENTITY_UNCONFIRMED",
                        session_id=sid, header_id=r["id"], status="identity_conflict"), 2
        messages = r["_messages"]
        sampling = args.head is not None or args.tail is not None
        if sampling and args.offset:
            raise ValueError("--offset cannot be combined with --head/--tail")
        if sampling:
            indices = sorted(set(range(min(args.head or 0, len(messages)))) |
                             set(range(max(0, len(messages) - (args.tail or 0)), len(messages))))
        else:
            indices = list(range(args.offset, min(args.offset + args.limit, len(messages))))
        if args.char_offset and len(indices) != 1:
            raise ValueError("--char-offset requires exactly one message (--offset N --limit 1)")
        out = public(r)
        out.update({"mode": "sample" if sampling else "page", "returned": len(indices),
                    "omitted_messages": len(messages) - len(indices),
                    "next_offset": None if sampling or args.offset + len(indices) >= len(messages) else args.offset + len(indices),
                    "messages": [selected_message(messages[i], args.max_chars, args.char_offset) for i in indices]})
        return out, 0
    sessions, errors = scan(paths, args)
    records = filter_sessions(sessions, args)
    out = {"root": str(root), "scanned_files": len(paths), "readable_files": len(sessions),
           "errors": errors, "partial": bool(errors)}
    if args.command == "list":
        results = [public(r) for r in records]
    else:
        if not args.query.strip():
            raise ValueError("--query must not be blank")
        query = args.query.casefold()
        results = []
        for r in records:
            matched_titles = [title for title in r["title_history"] if query in title.casefold()]
            if matched_titles:
                results.append({"session_id": r["id"], "title": r["title"], "source_path": r["source_path"],
                                "match_type": "title", "matched_titles": matched_titles, "line": None})
            for m in r["_messages"]:
                pos = folded_match_offset(m["text"], query)
                if pos < 0:
                    continue
                start = max(0, pos - args.max_chars // 4)
                end = min(len(m["text"]), start + args.max_chars)
                results.append({"session_id": r["id"], "title": r["title"], "source_path": r["source_path"],
                                "match_type": "message", "message_index": m["index"], "line": m["line"],
                                "role": m["role"], "message_id": m["message_id"], "time": m["time"],
                                "inherited_hint": m["inherited_hint"], "snippet": m["text"][start:end],
                                "snippet_start": start, "truncated": start > 0 or end < len(m["text"])})
    if args.command == "search" and args.group_by_session:
        metadata = {r["id"]: r for r in records}
        grouped = {}
        for hit in results:
            sid = hit["session_id"]
            r = metadata[sid]
            group = grouped.setdefault(sid, {"session_id": sid, "title": r["title"],
                "last_activity": r["last_activity"], "workspace": r["workspace"],
                "source_path": r["source_path"], "title_match": False, "message_matches": 0,
                "snippets": [], "read_args": ["read", "--session", sid]})
            if hit["match_type"] == "title":
                group["title_match"] = True
                group["matched_titles"] = hit["matched_titles"]
            else:
                group["message_matches"] += 1
                if len(group["snippets"]) < 3:
                    group["snippets"].append(hit)
        results = list(grouped.values())
        out["total_matched_sessions"] = len(results)
        out["result_unit"] = "session"
    page = results[args.offset:args.offset + args.limit]
    out.update({"total_matches": len(results), "offset": args.offset, "returned": len(page),
                "next_offset": args.offset + len(page) if args.offset + len(page) < len(results) else None,
                "results": page})
    return out, 1 if errors else 0


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        out, code = run(parser().parse_args())
    except (OSError, ValueError, UnicodeError) as exc:
        out, code = {"error": str(exc)}, 2
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
