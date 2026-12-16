#!/usr/bin/env python3
"""Local Antigravity (AgY) history reader. Standard library only; never writes history or caches."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
from urllib.parse import unquote, urlparse


def shanghai_timezone():
    try:
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

        try:
            return ZoneInfo('Asia/Shanghai')
        except ZoneInfoNotFoundError:
            pass
    except ImportError:
        pass
    return timezone(timedelta(hours=8))


TZ = shanghai_timezone()
UUID_RE = re.compile(r'^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$')
USER_REQ_RE = re.compile(r'<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>', re.S)
META_BLOCK_RE = re.compile(r'<ADDITIONAL_METADATA>(.*?)</ADDITIONAL_METADATA>', re.S)
MENTIONS_RE = re.compile(
    r'The user has mentioned some items in the form @\[ITEM\][^\n]*\n\s*(.*)',
    re.S,
)
WRAPPER_TAGS_RE = re.compile(
    r'<(?:ADDITIONAL_METADATA|USER_SETTINGS_CHANGE|ORCHESTRATOR)>.*?</(?:ADDITIONAL_METADATA|USER_SETTINGS_CHANGE|ORCHESTRATOR)>',
    re.S,
)


class HistoryError(Exception):
    def __init__(self, message, **details):
        super().__init__(message)
        self.details = details


def warn(warnings, message):
    if message not in warnings:
        warnings.append(message)


@contextmanager
def connect_ro(path):
    # Do not let SQLite create missing WAL shared-memory sidecars.
    if Path(str(path) + '-wal').exists() and not Path(str(path) + '-shm').exists():
        raise HistoryError(f'WAL exists without SHM; refusing possible sidecar creation: {path}')
    db = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)
    try:
        db.execute('PRAGMA query_only=ON')
        db.execute('PRAGMA temp_store=MEMORY')
        db.row_factory = sqlite3.Row
        yield db
    finally:
        db.close()


def timestamp_ms(value):
    if value is None or value == '':
        return 0
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return int(value if value > 100000000000 else value * 1000)
    raw = str(value).strip()
    if not raw or raw.startswith('0001-01-01'):
        return 0
    try:
        parsed = datetime.fromisoformat(raw.replace('Z', '+00:00'))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=TZ)
        ms = int(parsed.timestamp() * 1000)
        return ms if ms > 0 else 0
    except (ValueError, TypeError):
        raise HistoryError(f'Invalid timestamp: {value!r}; use ISO 8601 (default timezone Asia/Shanghai)')


def iso(ms):
    if not ms:
        return None
    return datetime.fromtimestamp(ms / 1000, TZ).isoformat(timespec='seconds')


def redact(text):
    # Equal-length masks keep character offsets stable across continuation reads.
    patterns = [
        r'\b(?:sk-[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[A-Z0-9]{16})\b',
        r'\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b',
        r'(?i)(?<=Bearer )[A-Za-z0-9._~+/=-]{8,}',
        r'(?i)(?:api[_-]?key|access[_-]?token|refresh[_-]?token|password|secret|token)["\x27]?\s*[:=]\s*["\x27]?([^\s"\x27,;&<>]{6,})',
    ]
    for pattern in patterns:
        def mask(match):
            if match.lastindex:
                start, end = match.span(1)
                return match.group(0)[:start - match.start()] + '*' * (end - start) + match.group(0)[end - match.start():]
            return '*' * len(match.group(0))
        text = re.sub(pattern, mask, text)
    return text


def safe_output(value):
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {k: safe_output(v) for k, v in value.items()}
    if isinstance(value, list):
        return [safe_output(v) for v in value]
    return value


def parse_workspaces(raw):
    if not raw:
        return []
    uris = []
    if isinstance(raw, str):
        stripped = raw.strip()
        if stripped.startswith('['):
            try:
                loaded = json.loads(stripped)
                if isinstance(loaded, list):
                    uris = [str(x) for x in loaded if x]
            except ValueError:
                uris = [stripped]
        elif stripped:
            uris = [stripped]
    elif isinstance(raw, list):
        uris = [str(x) for x in raw if x]
    paths = []
    for uri in uris:
        if uri.startswith('file://'):
            paths.append(unquote(urlparse(uri).path))
        else:
            paths.append(uri)
    return paths


def clean_user_content(raw_text, warnings, location):
    if not isinstance(raw_text, str):
        return ''
    req_match = USER_REQ_RE.search(raw_text)
    mentions = ''
    meta_match = META_BLOCK_RE.search(raw_text)
    if meta_match:
        mention_match = MENTIONS_RE.search(meta_match.group(1))
        if mention_match:
            mentions = mention_match.group(1).strip()
            # Drop trailing upload boilerplate if present after mentions.
            mentions = re.sub(
                r'\n+The user has uploaded \d+ image\(s\):.*$',
                '',
                mentions,
                flags=re.S,
            ).strip()
    if req_match:
        body = req_match.group(1).strip()
        if mentions:
            return f'{body}\n\n[引用上下文]\n{mentions}' if body else mentions
        return body
    if '<USER_REQUEST>' in raw_text or '</USER_REQUEST>' in raw_text:
        warn(warnings, f'{location}: user_request_tag_incomplete; wrapper retained')
        return raw_text.strip()
    stripped = WRAPPER_TAGS_RE.sub('', raw_text).strip()
    if mentions and mentions not in stripped:
        return f'{stripped}\n\n[引用上下文]\n{mentions}' if stripped else mentions
    return stripped


def extract_images(obj):
    media = obj.get('media')
    if not isinstance(media, list):
        return []
    images = []
    for item in media:
        if isinstance(item, dict) and item.get('uri'):
            images.append(str(item['uri']))
        elif isinstance(item, str) and item:
            images.append(item)
    return images


def load_full_overrides(full_path, needed_steps, warnings):
    overrides = {}
    if not needed_steps:
        return overrides
    if not full_path or not full_path.is_file():
        warn(warnings, f'{full_path or "transcript_full.jsonl"}: missing full transcript for truncated steps {sorted(needed_steps)}')
        return overrides
    try:
        with full_path.open('r', encoding='utf-8') as stream:
            for line_no, raw in enumerate(stream, 1):
                if not raw.strip():
                    continue
                try:
                    event = json.loads(raw)
                except ValueError as exc:
                    raise HistoryError(f'{full_path}:{line_no}: malformed JSONL: {exc}')
                if not isinstance(event, dict):
                    continue
                step_idx = event.get('step_index')
                if step_idx in needed_steps:
                    overrides[step_idx] = event
    except OSError as exc:
        warn(warnings, f'{full_path}: cannot read full transcript ({exc})')
    return overrides


def resolve_roots(root_args):
    if root_args:
        raw_roots = list(root_args)
        explicit = True
    elif os.environ.get('AGY_HOME'):
        raw_roots = [p for p in os.environ['AGY_HOME'].split(os.pathsep) if p.strip()]
        explicit = True
    else:
        raw_roots = [
            str(Path.home() / '.gemini' / 'antigravity'),
            str(Path.home() / '.gemini' / 'antigravity-cli'),
        ]
        explicit = False

    resolved = []
    seen = set()
    for raw in raw_roots:
        path = Path(raw).expanduser().resolve()
        key = str(path)
        if key in seen:
            continue
        seen.add(key)
        if explicit or path.is_dir():
            resolved.append(path)
    if not resolved:
        checked = ', '.join(str(Path(r).expanduser()) for r in raw_roots)
        raise HistoryError(f'No Antigravity home directory found (checked: {checked})')
    return resolved


def merge_session_records(existing, incoming):
    """Merge duplicate session_id entries across Desktop and CLI roots.

    Prefer the record that has a transcript on disk (and transcript_full.jsonl),
    then the more recently updated record, while backfilling empty metadata fields
    from the other record.
    """
    def rank(rec):
        return (
            1 if rec.get('has_transcript') else 0,
            1 if rec.get('has_transcript_full') else 0,
            rec.get('updated_at_ms') or 0,
            1 if rec.get('title') else 0,
        )

    primary, secondary = (incoming, existing) if rank(incoming) > rank(existing) else (existing, incoming)
    merged = dict(primary)
    for field in ('title', 'preview', 'workspace_uris', 'status', 'source', 'parent_conversation_id'):
        if not merged.get(field) and secondary.get(field):
            merged[field] = secondary[field]
    if not merged.get('workspaces') and secondary.get('workspaces'):
        merged['workspaces'] = secondary['workspaces']
    if not merged.get('step_count') and secondary.get('step_count'):
        merged['step_count'] = secondary['step_count']
    if not merged.get('last_user_input_at') and secondary.get('last_user_input_at'):
        merged['last_user_input_at'] = secondary['last_user_input_at']
    if (secondary.get('updated_at_ms') or 0) > (merged.get('updated_at_ms') or 0):
        merged['updated_at_ms'] = secondary['updated_at_ms']
        merged['updated_at'] = secondary['updated_at']
    if not merged.get('transcript_path') and secondary.get('transcript_path'):
        merged['transcript_path'] = secondary['transcript_path']
        merged['has_transcript'] = True
    if not merged.get('transcript_full_path') and secondary.get('transcript_full_path'):
        merged['transcript_full_path'] = secondary['transcript_full_path']
        merged['has_transcript_full'] = True
        merged['has_transcript'] = True
    merged['derived'] = bool(merged.get('derived') or secondary.get('derived'))
    return merged


def resolve_session(records, prefix):
    exact = [r for r in records if r['id'] == prefix]
    matches = exact or [r for r in records if r['id'].startswith(prefix)]
    if not matches:
        raise HistoryError('Session not found: ' + prefix)
    if len(matches) == 1:
        return matches[0]
    candidates = []
    for r in matches[:10]:
        row = dict(session_id=r['id'], title=r.get('title') or r.get('preview') or None,
                   last_activity=r.get('updated_at_ms') or None, workspace=(r.get('workspaces') or [None])[0])
        if r.get('has_transcript') is False:
            row['status'] = 'missing_body'
        candidates.append(row)
    raise HistoryError('Ambiguous session prefix: ' + ', '.join(c['session_id'] for c in candidates),
                       code='SESSION_AMBIGUOUS', candidates=candidates,
                       total_candidates=len(matches), candidates_truncated=len(matches) > 10)


class MultiStore:
    def __init__(self, roots):
        self.stores = [Store(r) for r in roots]
        self.roots = [s.root for s in self.stores]
        self.root = self.roots[0]
        self.warnings = []
        for s in self.stores:
            for w in s.warnings:
                warn(self.warnings, w)

    def catalog(self):
        merged = {}
        for s in self.stores:
            for rec in s.catalog():
                sid = rec['id']
                if sid in merged:
                    merged[sid] = merge_session_records(merged[sid], rec)
                else:
                    merged[sid] = rec
        return sorted(merged.values(), key=lambda r: (-r['updated_at_ms'], r['id']))

    def resolve(self, prefix):
        return resolve_session(self.catalog(), prefix)

    def messages(self, session, offset, limit, commentary=False, ordinal=None):
        return self.stores[0].messages(session, offset, limit, commentary=commentary, ordinal=ordinal)


class Store:
    def __init__(self, root):
        self.root = Path(root).expanduser().resolve()
        if not self.root.is_dir():
            raise HistoryError(f'Antigravity home does not exist: {self.root}')
        self.warnings = []
        self.db_path = self.root / 'conversation_summaries.db'
        self.brain_dir = self.root / 'brain'
        self.db_info = self._inspect_db()

    def _inspect_db(self):
        info = dict(
            source_path=str(self.db_path),
            exists=self.db_path.is_file(),
            supported=False,
            has_fts=False,
        )
        if not info['exists']:
            warn(self.warnings, f'{self.db_path}: conversation_summaries.db not found; falling back to brain/ scan')
            return info
        try:
            with connect_ro(self.db_path) as db:
                tables = {r['name'] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                info['tables'] = sorted(tables)
                if 'conversation_summaries' not in tables:
                    raise HistoryError('missing conversation_summaries table')
                columns = {r['name'] for r in db.execute('PRAGMA table_info(conversation_summaries)')}
                info['columns'] = sorted(columns)
                if not {'conversation_id', 'title', 'last_modified_time'} <= columns:
                    raise HistoryError('missing required columns in conversation_summaries')
                info['supported'] = True
                info['has_fts'] = 'conversations_fts' in tables
        except (sqlite3.Error, HistoryError, OSError) as exc:
            info['error'] = str(exc)
            warn(self.warnings, f'{self.db_path}: {exc}')
        return info

    def _transcript_paths(self, sid):
        if not self.brain_dir.is_dir():
            return None, None
        logs_dir = self.brain_dir / sid / '.system_generated' / 'logs'
        short = logs_dir / 'transcript.jsonl'
        full = logs_dir / 'transcript_full.jsonl'
        return (short if short.is_file() else None), (full if full.is_file() else None)

    def catalog(self):
        records = {}
        if self.db_info.get('supported'):
            try:
                with connect_ro(self.db_path) as db:
                    cols = set(self.db_info['columns'])
                    want = [
                        'conversation_id', 'title', 'preview', 'step_count',
                        'last_modified_time', 'last_user_input_time', 'workspace_uris',
                        'status', 'source', 'parent_conversation_id', 'nesting_depth',
                    ]
                    selected = [c for c in want if c in cols]
                    for row in db.execute('SELECT ' + ','.join(selected) + ' FROM conversation_summaries'):
                        r = dict(row)
                        sid = str(r['conversation_id'])
                        short, full = self._transcript_paths(sid)
                        mtime_ms = timestamp_ms(r.get('last_modified_time'))
                        u_ms = timestamp_ms(r.get('last_user_input_time'))
                        updated_ms = max(mtime_ms, u_ms)
                        if not updated_ms and short:
                            updated_ms = int(short.stat().st_mtime * 1000)
                        parent_id = r.get('parent_conversation_id') or ''
                        depth = int(r.get('nesting_depth') or 0)
                        workspaces = parse_workspaces(r.get('workspace_uris'))
                        records[sid] = dict(
                            id=sid,
                            title=r.get('title') or '',
                            preview=r.get('preview') or '',
                            step_count=int(r.get('step_count') or 0),
                            updated_at_ms=updated_ms,
                            updated_at=iso(updated_ms),
                            last_user_input_at=iso(u_ms),
                            workspaces=workspaces,
                            workspace_uris=r.get('workspace_uris') or '',
                            status=r.get('status') or '',
                            source=r.get('source') or '',
                            parent_conversation_id=parent_id,
                            nesting_depth=depth,
                            derived=bool(parent_id or depth > 0),
                            has_transcript=bool(short or full),
                            has_transcript_full=bool(full),
                            transcript_path=str(short) if short else None,
                            transcript_full_path=str(full) if full else None,
                            metadata_source=str(self.db_path),
                            root=str(self.root),
                        )
            except (sqlite3.Error, OSError) as exc:
                raise HistoryError(f'Cannot read catalog {self.db_path}: {exc}')

        if self.brain_dir.is_dir():
            for child in sorted(self.brain_dir.iterdir()):
                if not child.is_dir():
                    continue
                sid = child.name
                if not UUID_RE.match(sid) and not (child / '.system_generated' / 'logs').is_dir():
                    continue
                short, full = self._transcript_paths(sid)
                if not short and not full:
                    continue
                if sid not in records:
                    ref_file = short or full
                    mtime_ms = int(ref_file.stat().st_mtime * 1000)
                    records[sid] = dict(
                        id=sid,
                        title='',
                        preview='',
                        step_count=0,
                        updated_at_ms=mtime_ms,
                        updated_at=iso(mtime_ms),
                        last_user_input_at=None,
                        workspaces=[],
                        workspace_uris='',
                        status='',
                        source='',
                        parent_conversation_id='',
                        nesting_depth=0,
                        derived=False,
                        has_transcript=True,
                        has_transcript_full=bool(full),
                        transcript_path=str(short) if short else None,
                        transcript_full_path=str(full) if full else None,
                        metadata_source=str(ref_file),
                        root=str(self.root),
                    )
        if not records and not self.db_info.get('supported') and not self.brain_dir.is_dir():
            raise HistoryError('No compatible conversation_summaries.db or brain/ directory; run doctor')
        return sorted(records.values(), key=lambda r: (-r['updated_at_ms'], r['id']))

    def resolve(self, prefix):
        return resolve_session(self.catalog(), prefix)

    def messages(self, session, offset, limit, commentary=False, ordinal=None):
        sid = session['id']
        warnings = []
        short_path = Path(session['transcript_path']) if session.get('transcript_path') else None
        full_path = Path(session['transcript_full_path']) if session.get('transcript_full_path') else None
        primary = short_path or full_path
        if primary is None or not primary.is_file():
            detail = f'source={session.get("source")}' if session.get('source') else 'no transcript on disk'
            raise HistoryError(f'Transcript JSONL not found for {sid} ({detail})')

        raw_events = []
        needed_full = set()
        try:
            with primary.open('r', encoding='utf-8') as stream:
                for line_no, raw in enumerate(stream, 1):
                    if not raw.strip():
                        continue
                    try:
                        event = json.loads(raw)
                    except ValueError as exc:
                        raise HistoryError(f'{primary}:{line_no}: malformed JSONL: {exc}')
                    if not isinstance(event, dict):
                        raise HistoryError(f'{primary}:{line_no}: expected JSON object')
                    kind = event.get('type')
                    if kind not in ('USER_INPUT', 'PLANNER_RESPONSE'):
                        continue
                    step_idx = event.get('step_index')
                    if step_idx is None:
                        step_idx = line_no - 1
                    truncated = event.get('truncated_fields') or []
                    if primary == short_path and isinstance(truncated, list) and 'content' in truncated:
                        needed_full.add(step_idx)
                    raw_events.append((line_no, step_idx, event))
        except OSError as exc:
            raise HistoryError(f'Cannot read transcript {primary}: {exc}')

        overrides = load_full_overrides(full_path, needed_full, warnings) if needed_full else {}
        source_complete = True
        if needed_full and len(overrides) < len(needed_full):
            missing = sorted(needed_full - set(overrides.keys()))
            warn(warnings, f'{primary}: truncated content missing in transcript_full.jsonl for steps {missing}')
            source_complete = False

        items = []
        used_full = False
        for line_no, step_idx, event in raw_events:
            used_override = False
            if step_idx in overrides:
                event = overrides[step_idx]
                used_override = True
                used_full = True
            kind = event.get('type')
            if kind == 'USER_INPUT':
                role = 'user'
                phase = None
                text = clean_user_content(event.get('content') or '', warnings, f'{primary}:{line_no}')
                images = extract_images(event)
                if not text and not images:
                    continue
            else:
                role = 'assistant'
                content = event.get('content') or ''
                if not isinstance(content, str) or not content.strip():
                    continue
                has_tools = bool(event.get('tool_calls'))
                phase = 'commentary' if has_tools else 'final_answer'
                if phase != 'final_answer' and not commentary:
                    continue
                text = content.strip()
                images = []

            items.append(dict(
                session_id=sid,
                ordinal=step_idx,
                step_index=step_idx,
                line=line_no,
                role=role,
                phase=phase,
                model=event.get('model'),
                created_at=iso(timestamp_ms(event.get('created_at'))) or event.get('created_at'),
                text=text,
                images=images,
                image_understanding=False,
                source_path=str(full_path if used_override and full_path else primary),
            ))

        if ordinal is not None:
            items = [item for item in items if item['ordinal'] == ordinal]
        total = len(items)
        page = items[offset:offset + limit]
        details = dict(
            backend='transcript_jsonl',
            source_path=str(primary),
            full_source_path=str(full_path) if full_path else None,
            used_full_transcript=used_full,
            source_complete=source_complete,
        )
        return page, total, warnings, details


def filtered(records, args):
    since = timestamp_ms(args.since) if args.since else None
    until = timestamp_ms(args.until) if args.until else None
    if since is not None and until is not None and since >= until:
        raise HistoryError('--since must be earlier than --until (exclusive)')
    out = []
    for r in records:
        if r['derived'] and not args.include_derived:
            continue
        if not args.include_empty and not r['has_transcript'] and not r['step_count'] and not r['preview']:
            continue
        if args.title and args.title.casefold() not in r.get('title', '').casefold():
            continue
        if args.workspace:
            ws_target = args.workspace.casefold()
            if not any(ws_target in w.casefold() for w in r.get('workspaces', [])) and ws_target not in r.get('workspace_uris', '').casefold():
                continue
        if since is not None and r['updated_at_ms'] < since:
            continue
        if until is not None and r['updated_at_ms'] >= until:
            continue
        out.append(r)
    return out


def page_info(total, offset, limit):
    more = offset + limit < total
    return dict(total=total, offset=offset, limit=limit, has_more=more, next_offset=offset + limit if more else None)


def clip(item, char_offset, max_chars):
    result = dict(item)
    text = redact(result['text'])
    length = len(text)
    if char_offset > length:
        raise HistoryError(f'char-offset exceeds message length ({length})')
    end = min(length, char_offset + max_chars)
    result.update(
        text=text[char_offset:end],
        original_chars=length,
        char_offset=char_offset,
        truncated=char_offset > 0 or end < length,
        has_more_chars=end < length,
        next_char_offset=end if end < length else None,
        redacted=text != item['text'],
    )
    return result


def inspect_store(store):
    brain_dirs = 0
    transcript_count = 0
    full_count = 0
    if store.brain_dir.is_dir():
        for child in store.brain_dir.iterdir():
            if not child.is_dir():
                continue
            logs = child / '.system_generated' / 'logs'
            if logs.is_dir():
                brain_dirs += 1
                if (logs / 'transcript.jsonl').is_file():
                    transcript_count += 1
                if (logs / 'transcript_full.jsonl').is_file():
                    full_count += 1
    return dict(
        root=str(store.root),
        warnings=list(store.warnings),
        database=store.db_info,
        brain_dir=str(store.brain_dir),
        brain_exists=store.brain_dir.is_dir(),
        brain_sessions_with_logs=brain_dirs,
        transcript_files=transcript_count,
        transcript_full_files=full_count,
        read_only=True,
        sqlite_uri_mode='ro',
        query_only=True,
        usable_catalog=bool(store.db_info.get('supported') or transcript_count or full_count),
    )


def run(args):
    store = MultiStore(resolve_roots(args.root))
    base = dict(
        command=args.command,
        root=str(store.root),
        roots=[str(r) for r in store.roots],
        warnings=store.warnings,
    )
    if args.command == 'doctor':
        reports = [inspect_store(s) for s in store.stores]
        primary = reports[0]
        base.update(
            database=primary['database'],
            brain_dir=primary['brain_dir'],
            brain_exists=any(r['brain_exists'] for r in reports),
            brain_sessions_with_logs=sum(r['brain_sessions_with_logs'] for r in reports),
            transcript_files=sum(r['transcript_files'] for r in reports),
            transcript_full_files=sum(r['transcript_full_files'] for r in reports),
            read_only=True,
            sqlite_uri_mode='ro',
            query_only=True,
            usable_catalog=any(r['usable_catalog'] for r in reports),
            root_reports=reports,
        )
        return base, 1 if store.warnings or not base['usable_catalog'] else 0

    if args.command == 'list':
        records = filtered(store.catalog(), args)
        base.update(page_info(len(records), args.offset, args.limit), sessions=records[args.offset:args.offset + args.limit])
        base['coverage'] = dict(
            metadata_only=True,
            without_transcript=sum(not r['has_transcript'] for r in records),
        )
        return base, 0

    if args.command == 'read':
        session = store.resolve(args.session)
        sampling = args.head is not None or args.tail is not None
        if args.ordinal is not None:
            if args.offset or sampling:
                raise HistoryError('--ordinal cannot be combined with --offset, --head, or --tail')
            items, total, warnings, source = store.messages(session, 0, 2, args.commentary, args.ordinal)
            if len(items) != 1:
                raise HistoryError('Ordinal absent or ambiguous in selected scope; commentary needs --commentary')
            pagination = page_info(1, 0, 1)
        elif sampling:
            if args.offset:
                raise HistoryError('--offset cannot be combined with --head/--tail')
            if args.char_offset:
                raise HistoryError('--char-offset requires --ordinal')
            all_items, total, warnings, source = store.messages(session, 0, 100000, args.commentary)
            head_n = min(args.head or 0, total)
            tail_n = min(args.tail or 0, total)
            indices = sorted(set(range(head_n)) | set(range(max(0, total - tail_n), total)))
            items = [all_items[i] for i in indices]
            pagination = dict(
                mode='sample',
                total=total,
                returned=len(items),
                omitted_messages=total - len(items),
                has_more=len(items) < total,
                next_offset=None,
            )
        else:
            if args.char_offset:
                raise HistoryError('--char-offset requires --ordinal')
            items, total, warnings, source = store.messages(session, args.offset, args.limit, args.commentary)
            pagination = page_info(total, args.offset, args.limit)
        store.warnings.extend(w for w in warnings if w not in store.warnings)
        messages = [clip(x, args.char_offset, args.max_chars) for x in items]
        complete_in_resp = (
            args.ordinal is None
            and not sampling
            and args.offset == 0
            and not pagination['has_more']
            and source['source_complete']
            and not store.warnings
            and all(not m['truncated'] for m in messages)
        )
        if sampling and len(items) == total:
            complete_in_resp = source['source_complete'] and not store.warnings and all(not m['truncated'] for m in messages)
        base.update(
            pagination,
            session=session,
            messages=messages,
            source=source,
            coverage=dict(
                scope='user+assistant' if args.commentary else 'user+final_assistant',
                total_is_exact=source['source_complete'],
                page_bodies_complete=all(not m['truncated'] for m in messages),
                complete_session_in_this_response=complete_in_resp,
            ),
        )
        return base, 0

    # search
    if not args.query.strip():
        raise HistoryError('--query must not be blank')
    sessions = [store.resolve(args.session)] if args.session else filtered(store.catalog(), args)
    selected = sessions[args.session_offset:args.session_offset + args.max_sessions]
    hits, errors, scans = [], [], []
    q_re = re.compile(re.escape(args.query), flags=re.I)

    for session in selected:
        sid = session['id']
        if args.group_by_session and q_re.search(session.get('title', '')):
            hits.append(dict(session_id=sid, title=session.get('title', ''), match_type='title'))
        if not session.get('has_transcript'):
            warn(store.warnings, f'{sid}: no transcript JSONL on disk (index-only; source={session.get("source") or "unknown"})')
            if args.group_by_session and session.get('preview') and q_re.search(session['preview']):
                preview_item = dict(
                    session_id=sid,
                    ordinal=None,
                    step_index=None,
                    line=None,
                    role='user',
                    phase=None,
                    created_at=session.get('last_user_input_at') or session.get('updated_at'),
                    text=session['preview'],
                    match_type='preview',
                    source_path=session.get('metadata_source'),
                )
                m = q_re.search(session['preview'])
                hit = clip(preview_item, max(0, m.start() - args.max_chars // 4), args.max_chars)
                hit['title'] = session.get('title', '')
                hits.append(hit)
            scans.append(dict(
                session_id=sid,
                transcript_available=False,
                messages_scanned=0,
                eligible_messages=0,
                message_offset=args.message_offset,
                has_more_messages=False,
                next_message_offset=None,
                source_complete=False,
            ))
            continue

        try:
            items, total, warnings, source = store.messages(
                session, args.message_offset, args.max_messages, args.commentary,
            )
            store.warnings.extend(w for w in warnings if w not in store.warnings)
            scans.append(dict(
                session_id=sid,
                transcript_available=True,
                messages_scanned=len(items),
                eligible_messages=total,
                message_offset=args.message_offset,
                has_more_messages=args.message_offset + len(items) < total,
                next_message_offset=args.message_offset + len(items) if args.message_offset + len(items) < total else None,
                **source,
            ))
            for item in items:
                m = q_re.search(item['text'])
                if m:
                    hit = clip(item, max(0, m.start() - args.max_chars // 4), args.max_chars)
                    hit.update(session_id=sid, title=session.get('title', ''), match_type='message')
                    hits.append(hit)
        except (HistoryError, sqlite3.Error, OSError) as exc:
            errors.append(dict(session_id=sid, error=str(exc)))

    if args.group_by_session:
        metadata = {s['id']: s for s in selected}
        grouped = {}
        for hit in hits:
            sid = hit['session_id']
            session = metadata[sid]
            group = grouped.setdefault(sid, dict(
                session_id=sid,
                title=session.get('title', ''),
                updated_at_ms=session['updated_at_ms'],
                updated_at=session.get('updated_at'),
                workspaces=session.get('workspaces', []),
                has_transcript=session.get('has_transcript', False),
                metadata_source=session.get('metadata_source'),
                root=session.get('root'),
                title_match=False,
                message_matches=0,
                snippets=[],
                read_args=['read', '--session', sid],
            ))
            if hit.get('match_type') == 'title':
                group['title_match'] = True
            else:
                group['message_matches'] += 1
                if len(group['snippets']) < 3:
                    group['snippets'].append(hit)
        hits = list(grouped.values())
        base.update(result_unit='session', total_matched_sessions=len(hits))

    more_sessions = args.session_offset + len(selected) < len(sessions)
    base.update(
        page_info(len(hits), args.offset, args.limit),
        matches=hits[args.offset:args.offset + args.limit],
        errors=errors,
        coverage=dict(
            total_means='sessions within scanned scope' if args.group_by_session else 'matches within scanned scope',
            sessions_available=len(sessions),
            sessions_attempted=len(selected),
            session_offset=args.session_offset,
            max_sessions=args.max_sessions,
            max_messages_per_session=args.max_messages,
            has_more_sessions=more_sessions,
            next_session_offset=args.session_offset + len(selected) if more_sessions else None,
            scans=scans,
            complete=(
                not errors
                and not store.warnings
                and not more_sessions
                and args.session_offset == 0
                and args.message_offset == 0
                and all(not x['has_more_messages'] and x['source_complete'] for x in scans)
            ),
        ),
    )
    return base, 1 if errors else 0


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise HistoryError(message)


def integer(minimum):
    def parse(value):
        number = int(value)
        if number < minimum:
            raise argparse.ArgumentTypeError(f'must be >= {minimum}')
        return number
    return parse


def parser():
    p = Parser(description='只读检索本机 Antigravity (AgY) 历史对话；所有结果输出 JSON')
    p.add_argument(
        '--root',
        action='append',
        default=None,
        help='数据根目录，可重复传入多次；未指定且未设 AGY_HOME 时默认同时扫描 ~/.gemini/antigravity 与 ~/.gemini/antigravity-cli',
    )
    sub = p.add_subparsers(dest='command', required=True)
    sub.add_parser('doctor', help='诊断索引数据库与 brain 日志结构，不读取正文')
    for command in ('list', 'read', 'search'):
        s = sub.add_parser(command)
        s.add_argument('--offset', type=integer(0), default=0)
        s.add_argument('--limit', type=integer(1), default=20)
        if command in ('list', 'search'):
            s.add_argument('--title', help='标题子串匹配（不区分大小写）')
            s.add_argument('--workspace', help='工作区路径或 URI 子串匹配')
            s.add_argument('--since', help='含下界，ISO 8601，默认时区 Asia/Shanghai')
            s.add_argument('--until', help='不含上界，ISO 8601，默认时区 Asia/Shanghai')
            s.add_argument('--include-derived', action='store_true', help='包含子 Agent 派生会话')
            s.add_argument('--include-empty', action='store_true', help='包含无步数、无预览且无日志的空记录')
        if command in ('read', 'search'):
            s.add_argument('--session', required=command == 'read', help='完整 ID 或唯一前缀')
            s.add_argument('--commentary', action='store_true', help='包含带工具调用的助手过渡回复')
            s.add_argument('--max-chars', type=integer(1), default=6000 if command == 'read' else 1200)
        if command == 'read':
            s.add_argument('--ordinal', type=integer(0), help='按 step_index 精确定位单条消息')
            s.add_argument('--char-offset', type=integer(0), default=0)
            s.add_argument('--head', type=integer(0), help='取前 N 条可见消息')
            s.add_argument('--tail', type=integer(0), help='取后 N 条可见消息')
        if command == 'search':
            s.add_argument('--query', required=True, help='字面匹配关键词（不区分大小写）')
            s.add_argument('--group-by-session', action='store_true', help='按会话聚合，含标题命中与最多 3 条片段')
            s.add_argument('--session-offset', type=integer(0), default=0)
            s.add_argument('--max-sessions', type=integer(1), default=20)
            s.add_argument('--message-offset', type=integer(0), default=0)
            s.add_argument('--max-messages', type=integer(1), default=200)
    return p


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='replace')
    try:
        args = parser().parse_args()
        if getattr(args, 'query', None) == '':
            raise HistoryError('--query must not be empty')
        output, code = run(args)
    except (HistoryError, sqlite3.Error, OSError, ValueError) as exc:
        output, code = dict(error=str(exc), warnings=[], complete=False, **getattr(exc, 'details', {})), 2
    print(json.dumps(safe_output(output), ensure_ascii=False, indent=2))
    return code


if __name__ == '__main__':
    sys.exit(main())
