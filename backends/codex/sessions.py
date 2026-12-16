#!/usr/bin/env python3
"""Local Codex history reader. Standard library only; never writes history or caches."""
import argparse
from collections import Counter
from contextlib import ExitStack, contextmanager
from datetime import datetime
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys

try:
    from compression import zstd
except ImportError:
    zstd = None


class HistoryError(Exception):
    def __init__(self, message, **details):
        super().__init__(message)
        self.details = details


ROLLOUT_DIRS = ('sessions', 'archived_sessions')
ROLLOUT_NAME = re.compile(
    r'^rollout-.*(?P<id>[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12})\.jsonl(?:\.zst)?$',
    re.I,
)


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


def timestamp(value):
    if value is None or value == '':
        return 0
    if isinstance(value, (int, float)):
        return int(value if value > 100000000000 else value * 1000)
    try:
        dt = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        if dt.tzinfo is None:
            raise ValueError('time zone required')
        return int(dt.timestamp() * 1000)
    except (ValueError, TypeError):
        raise HistoryError('Invalid timestamp; use ISO 8601 with explicit time zone')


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
                return match.group(0)[:start-match.start()] + '*' * (end-start) + match.group(0)[end-match.start():]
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


def image_ref(value):
    if not isinstance(value, str):
        return '(image present)'
    return '(embedded image present)' if value.startswith('data:') else value


def user_text(text, warnings, location):
    """Extract annotations BEFORE removing the editor's request wrapper."""
    extras, count = [], 0

    def annotation_block(match):
        nonlocal count
        raw = match.group(1)
        try:
            data = json.loads(raw)
            if isinstance(data, dict) and 'annotations' in data:
                data = data['annotations']
            if isinstance(data, dict) and 'text' in data:
                data = [data]
            if not isinstance(data, list):
                raise ValueError('expected annotation list')
            for entry in data:
                if not isinstance(entry, dict) or not isinstance(entry.get('text'), str):
                    raise ValueError('expected text string')
                if 'annotation' in entry and not isinstance(entry['annotation'], str):
                    raise ValueError('annotation must be a string when present')
            for entry in data:
                source = json.dumps(entry.get('source'), ensure_ascii=False) if entry.get('source') is not None else ''
                if 'annotation' in entry:
                    count += 1
                    rendered = f'[批注 {count}]\n引用：{entry["text"]}\n批注：{entry["annotation"]}'
                else:
                    rendered = f'[引文]\n引用：{entry["text"]}'
                extras.append(rendered + (f'\n来源：{source}' if source else ''))
        except (ValueError, TypeError):
            warn(warnings, f'{location}: annotation_parse_failed; raw annotation preserved')
            extras.append('[未解析批注原文]\n' + raw)
        return ''

    text = re.sub(r'<response-annotations>(.*?)</response-annotations>', annotation_block, text, flags=re.S)
    # A damaged opening tag must survive wrapper removal as well.
    if '<response-annotations>' in text or '</response-annotations>' in text:
        warn(warnings, f'{location}: annotation_tag_incomplete; wrapper retained')
    else:
        marker = re.search(r'^## My request(?: for Codex)?:\s*$', text, flags=re.M)
        if marker:
            prefix = text[:marker.start()]
            if re.search(r'(?im)^#*\s*Files mentioned\b|^# Context from my IDE setup', prefix):
                text = text[marker.end():]
    return '\n\n'.join([x for x in [text.strip()] + extras if x]), count


def normalize(obj, role, phase, ordinal, source, warnings, **metadata):
    if not isinstance(obj, dict):
        raise HistoryError(f'{source}:{ordinal}: message must be an object')
    images, pieces = [], []
    if role == 'assistant' and isinstance(obj.get('text'), str):
        pieces.append(obj['text'])
    elif isinstance(obj.get('content'), list):
        for part in obj['content']:
            if not isinstance(part, dict):
                raise HistoryError(f'{source}:{ordinal}: invalid content part')
            kind = part.get('type')
            if kind in ('text', 'input_text', 'output_text') and isinstance(part.get('text'), str):
                pieces.append(part['text'])
            elif kind in ('localImage', 'image', 'input_image', 'image_url'):
                ref = part.get('path', part.get('url', part.get('image_url')))
                if isinstance(ref, dict):
                    ref = ref.get('url')
                images.append(image_ref(ref))
            else:
                warn(warnings, f'{source}:{ordinal}: unsupported_content_part={kind}')
    elif isinstance(obj.get('content'), str):
        pieces.append(obj['content'])
    else:
        raise HistoryError(f'{source}:{ordinal}: unsupported message content')
    text = '\n'.join(pieces)
    annotations = 0
    if role == 'user':
        text, annotations = user_text(text, warnings, f'{source}:{ordinal}')
    return dict(ordinal=ordinal, role=role, phase=phase, text=text,
                images=images, image_understanding=False, annotations_count=annotations,
                source_path=str(source), **metadata)


class Store:
    def __init__(self, root):
        self.root = Path(root).expanduser().resolve()
        if not self.root.is_dir():
            raise HistoryError(f'Codex home does not exist: {self.root}')
        self.warnings, self.diagnostics = [], []
        self.state = self.history = None
        for prefix, table, required in [
            ('state', 'threads', {'id'}),
            ('thread_history', 'thread_items', {'thread_id', 'turn_id', 'rollout_ordinal', 'item_type', 'item_json', 'created_at_ms'}),
        ]:
            candidates = []
            for path in self.root.iterdir():
                match = re.fullmatch(prefix + r'_(\d+)\.sqlite', path.name)
                if match and path.is_file():
                    candidates.append((int(match[1]), path))
            for _, path in sorted(candidates, reverse=True):
                info = dict(kind=prefix, source_path=str(path), supported=False)
                try:
                    with connect_ro(path) as db:
                        columns = {row['name'] for row in db.execute(f'PRAGMA table_info({table})')}
                        info['columns'] = sorted(columns)
                        if not required <= columns or (prefix == 'state' and not {'title', 'name'} & columns):
                            raise HistoryError(f'missing required schema in {table}')
                        if prefix == 'thread_history':
                            db.execute("SELECT json_valid('{}'), json_extract('{}', '$.phase')").fetchone()
                        info['supported'] = True
                        attr = 'state' if prefix == 'state' else 'history'
                        if getattr(self, attr) is None:
                            setattr(self, attr, path)
                except (sqlite3.Error, HistoryError, OSError) as exc:
                    info['error'] = str(exc)
                    warn(self.warnings, f'{path}: {exc}')
                self.diagnostics.append(info)
        self.index_path = self.root / 'session_index.jsonl'
        self._rollout_paths = None
        self._history_scope = None
        self._history_db = None

    @contextmanager
    def history_connection(self):
        # Full searches reuse the read-only connection and SQLite's in-memory
        # page cache. ExitStack closes it even when a session fails to parse.
        if self._history_scope is None:
            with connect_ro(self.history) as db:
                yield db
        else:
            if self._history_db is None:
                self._history_db = self._history_scope.enter_context(connect_ro(self.history))
            yield self._history_db

    def catalog(self):
        records = {}
        if self.state:
            try:
                with connect_ro(self.state) as db:
                    columns = {r['name'] for r in db.execute('PRAGMA table_info(threads)')}
                    fields = ['id', 'name', 'title', 'cwd', 'rollout_path', 'history_mode', 'originator', 'source',
                              'thread_source', 'archived', 'updated_at_ms', 'updated_at']
                    fields = [f for f in fields if f in columns]
                    for row in db.execute('SELECT ' + ','.join(fields) + ' FROM threads'):
                        r = dict(row)
                        r['title'] = r.get('name') or r.get('title') or ''
                        r['updated_at_ms'] = r.get('updated_at_ms') or timestamp(r.get('updated_at'))
                        r['metadata_source'] = str(self.state)
                        records[r['id']] = r
            except (sqlite3.Error, OSError) as exc:
                raise HistoryError(f'Cannot read catalog {self.state}: {exc}')
        if self.index_path.is_file():
            latest = {}
            try:
                with self.index_path.open(encoding='utf-8') as stream:
                    for line, raw in enumerate(stream, 1):
                        if not raw.strip():
                            continue
                        try:
                            entry = json.loads(raw)
                            if not isinstance(entry, dict) or not isinstance(entry.get('id'), str) or not isinstance(entry.get('thread_name'), str):
                                raise ValueError('expected id and thread_name')
                            entry['updated_at_ms'] = timestamp(entry.get('updated_at'))
                            entry['index_line'] = line
                            old = latest.get(entry['id'])
                            if old is None or entry['updated_at_ms'] >= old['updated_at_ms']:
                                latest[entry['id']] = entry
                        except (ValueError, HistoryError) as exc:
                            warn(self.warnings, f'{self.index_path}:{line}: invalid index entry: {exc}')
                for sid, entry in latest.items():
                    r = records.setdefault(sid, dict(id=sid, title='', updated_at_ms=0, archived=None, metadata_source=str(self.index_path)))
                    # name is the DB's explicit rename; title can be the initial prompt.
                    if not r.get('name') or entry['updated_at_ms'] >= r['updated_at_ms']:
                        r['title'] = entry['thread_name']
                    r['updated_at_ms'] = max(r['updated_at_ms'], entry['updated_at_ms'])
                    r['index_source'] = str(self.index_path)
                    r['index_line'] = entry['index_line']
            except (OSError, UnicodeError) as exc:
                raise HistoryError(f'Cannot read index {self.index_path}: {exc}')
        if not self.state and not self.index_path.is_file():
            raise HistoryError('No compatible state database or session_index.jsonl; run doctor')
        return sorted(records.values(), key=lambda r: (-r['updated_at_ms'], r['id']))

    def resolve(self, prefix):
        records = self.catalog() if self.state or self.index_path.is_file() else []
        exact = [r for r in records if r['id'] == prefix]
        matches = exact or [r for r in records if r['id'].startswith(prefix)]
        filename = ROLLOUT_NAME.fullmatch(f'rollout-{prefix}.jsonl')
        if not matches and filename and filename['id'] == prefix:
            path = self.rollout({'id': prefix})
            with rollout_input(path) as (stream, _):
                canonical = rollout_session_meta(stream.readline(1024 * 1024), path)['id']
            return dict(id=canonical, title='', rollout_path=str(path), metadata_source=str(path),
                        archived=path.is_relative_to(self.root / 'archived_sessions'))
        if not matches:
            raise HistoryError('Session not found: ' + prefix)
        if len(matches) > 1:
            candidates = [dict(session_id=r['id'], title=r.get('title') or None,
                               last_activity=r.get('updated_at_ms') or None, workspace=r.get('cwd') or None)
                          for r in matches[:10]]
            raise HistoryError('Ambiguous session prefix: ' + ', '.join(c['session_id'] for c in candidates),
                               code='SESSION_AMBIGUOUS', candidates=candidates,
                               total_candidates=len(matches), candidates_truncated=len(matches) > 10)
        return matches[0]

    def rollout(self, session):
        path = session.get('rollout_path')
        if path:
            path = Path(path).expanduser()
            path = path if path.is_absolute() else self.root / path
            path = path.resolve()
            if not any(path.is_relative_to(self.root / folder) for folder in ('sessions', 'archived_sessions')):
                raise HistoryError(f'rollout_path outside sessions/archived_sessions: {path}')
            if path.is_file():
                return path
            warn(self.warnings, f'Missing rollout_path: {path}; trying ID-scoped legacy discovery')
        sid = session['id']
        if not re.fullmatch(r'[A-Za-z0-9_-]+', sid):
            raise HistoryError('Invalid session ID for legacy discovery')
        # Discover once per invocation. Repeating the recursive glob for each
        # session dominates full searches; keep only paths in memory, never a
        # persistent index. Retain suffix matching (including legacy aliases)
        # and the original folder/suffix order and ambiguity checks.
        if self._rollout_paths is None:
            self._rollout_paths = []
            for folder in ROLLOUT_DIRS:
                for suffix in ('.jsonl', '.jsonl.zst'):
                    self._rollout_paths.extend(self.root.glob(f'{folder}/**/*{suffix}'))
        paths = [p for p in self._rollout_paths
                 if p.name.endswith((sid + '.jsonl', sid + '.jsonl.zst'))]
        # Logs can appear or move to archived_sessions after discovery. Retry
        # this ID against disk if the snapshot missed it or any candidate moved.
        if not paths or any(not p.is_file() for p in paths):
            paths = []
            for folder in ROLLOUT_DIRS:
                for suffix in ('.jsonl', '.jsonl.zst'):
                    paths.extend(self.root.glob(f'{folder}/**/*{sid}{suffix}'))
        paths = [p.resolve() for p in paths if p.is_file()]
        if len(paths) > 1:
            row = dict(session_id=sid, title=session.get('title') or None,
                       last_activity=session.get('updated_at_ms') or None, workspace=session.get('cwd') or None,
                       status='multiple_sources', source_count=len(paths), source_dirs=[str(p.parent) for p in paths])
            raise HistoryError('Ambiguous session prefix: ' + sid, code='SESSION_AMBIGUOUS',
                               candidates=[row], total_candidates=1, candidates_truncated=False)
        if not paths:
            raise HistoryError(f'Legacy source count={len(paths)} for {sid}; need exactly one rollout')
        if not any(paths[0].is_relative_to(self.root / folder) for folder in ('sessions', 'archived_sessions')):
            raise HistoryError('Legacy source resolves outside session directories')
        return paths[0]

    def messages(self, session, offset, limit, commentary=False, legacy_max_lines=50000, legacy_max_bytes=16777216, ordinal=None):
        sid = session['id']
        warnings = []
        if self.history:
            try:
                with self.history_connection() as db:
                    all_count = db.execute('SELECT count(*) FROM thread_items WHERE thread_id=?', (sid,)).fetchone()[0]
                    if all_count:
                        phase = "CASE WHEN json_valid(item_json) THEN json_extract(item_json, '$.phase') ELSE '__invalid__' END"
                        phases = "'final_answer','__invalid__'" + (",'commentary'" if commentary else '')
                        where = f"thread_id=? AND (item_type='userMessage' OR (item_type='agentMessage' AND ({phase} IN ({phases}) OR {phase} IS NULL)))"
                        params = (sid,)
                        if ordinal is not None:
                            where += ' AND rollout_ordinal=?'
                            params += (ordinal,)
                        total = db.execute('SELECT count(*) FROM thread_items WHERE ' + where, params).fetchone()[0]
                        if ordinal is None and total == 0:
                            raise HistoryError('Stored items contain no supported user/final messages in this scope')
                        rows = db.execute('SELECT turn_id,rollout_ordinal,item_type,item_json,created_at_ms FROM thread_items WHERE ' + where + ' ORDER BY rollout_ordinal,turn_id LIMIT ? OFFSET ?', params + (limit, offset))
                        result = []
                        for row in rows:
                            try:
                                obj = json.loads(row['item_json'])
                            except (ValueError, TypeError):
                                raise HistoryError(f'{self.history}:{row["rollout_ordinal"]}: malformed item_json')
                            role = 'user' if row['item_type'] == 'userMessage' else 'assistant'
                            phase_value = obj.get('phase') if isinstance(obj, dict) else None
                            if role == 'assistant' and phase_value is None:
                                warn(warnings, 'Assistant phase missing; included as legacy final answer')
                            result.append(normalize(obj, role, phase_value, row['rollout_ordinal'], self.history, warnings, session_id=sid, turn_id=row['turn_id'], created_at_ms=row['created_at_ms']))
                        return result, total, warnings, dict(backend='sqlite', source_path=str(self.history), source_complete=True)
            except sqlite3.Error as exc:
                raise HistoryError(f'Cannot read history {self.history}: {exc}')
        path = self.rollout(session)
        result, details = legacy_messages(path, commentary, legacy_max_lines, legacy_max_bytes, warnings)
        if session.get('history_mode') == 'paginated':
            warn(warnings, 'Paginated history unavailable; rollout fallback may be incomplete')
            details['source_complete'] = False
        for item in result:
            item['session_id'] = sid
        if ordinal is not None:
            result = [item for item in result if item['ordinal'] == ordinal]
        return result[offset:offset+limit], len(result), warnings, details


@contextmanager
def rollout_input(path):
    if path.suffix != '.zst':
        with path.open('rb') as stream:
            yield stream, lambda: None
        return
    if zstd is not None:
        try:
            with zstd.open(path, 'rb') as stream:
                yield stream, lambda: None
        except (EOFError, zstd.ZstdError) as exc:
            raise HistoryError(f'Cannot decompress rollout: {path}') from exc
        return
    try:
        process = subprocess.Popen(['zstd', '-dc', '--', str(path)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except FileNotFoundError:
        raise HistoryError('zstd is required to read .jsonl.zst rollouts (macOS: brew install zstd; '
                           'Windows: winget install Meta.Zstandard)') from None

    def verify_eof():
        if process.wait():
            raise HistoryError(f'Cannot decompress rollout: {path}')

    with process:
        try:
            yield process.stdout, verify_eof
        finally:
            if process.poll() is None:
                process.terminate()


def legacy_messages(path, commentary, max_lines, max_bytes, warnings):
    candidates, recognized, lines, size, complete = [], False, 0, 0, True
    current_turn = None
    try:
        with rollout_input(path) as (stream, verify_eof):
            while True:
                raw = stream.readline(max_bytes - size + 1)
                if not raw:
                    verify_eof()
                    break
                size += len(raw)
                if lines >= max_lines or size > max_bytes:
                    complete = False
                    warn(warnings, 'Legacy scan bound reached; raise --legacy-max-lines/--legacy-max-bytes to continue coverage')
                    break
                lines += 1
                if not raw.strip():
                    continue
                try:
                    event = json.loads(raw)
                except (ValueError, UnicodeError):
                    raise HistoryError(f'{path}:{lines}: malformed JSONL')
                if not isinstance(event, dict):
                    raise HistoryError(f'{path}:{lines}: invalid rollout event')
                kind, payload = event.get('type'), event.get('payload')
                if kind == 'session_meta':
                    recognized = True
                    continue
                if kind == 'turn_context':
                    if isinstance(payload, dict):
                        current_turn = payload.get('turn_id', current_turn)
                    recognized = True
                    continue
                if kind not in ('response_item', 'event_msg') or not isinstance(payload, dict):
                    warn(warnings, f'{path}:{lines}: unsupported rollout record')
                    complete = False
                    continue
                if payload.get('turn_id'):
                    current_turn = payload['turn_id']
                role, obj, phase = None, None, payload.get('phase')
                if kind == 'response_item' and payload.get('type') == 'message' and payload.get('role') in ('user', 'assistant'):
                    role, obj = payload['role'], payload
                elif kind == 'event_msg' and payload.get('type') in ('user_message', 'agent_message'):
                    role = 'user' if payload['type'] == 'user_message' else 'assistant'
                    if not isinstance(payload.get('message'), str):
                        raise HistoryError(f'{path}:{lines}: unsupported event message')
                    content = [{'type': 'text', 'text': payload['message']}]
                    for image in (payload.get('images') or []) + (payload.get('local_images') or []):
                        content.append({'type': 'localImage', 'path': image})
                    obj = dict(content=content)
                if role is None:
                    ignored_response = {'reasoning', 'function_call', 'function_call_output', 'custom_tool_call', 'custom_tool_call_output', 'local_shell_call', 'web_search_call', 'compaction'}
                    ignored_event = {'token_count', 'task_started', 'task_complete', 'task_aborted', 'turn_started', 'turn_complete', 'turn_aborted', 'agent_reasoning', 'agent_reasoning_raw_content', 'agent_reasoning_section_break', 'context_compacted', 'warning', 'error'}
                    ignored = (kind == 'response_item' and (payload.get('type') in ignored_response or (payload.get('type') == 'message' and payload.get('role') in ('system', 'developer', 'tool')))) or (kind == 'event_msg' and (payload.get('type') in ignored_event or str(payload.get('type', '')).endswith(('_begin', '_end', '_output_delta'))))
                    if ignored:
                        recognized = True
                    else:
                        warn(warnings, f'{path}:{lines}: unsupported payload type={payload.get("type")}')
                        complete = False
                    continue  # system, developer, tools and reasoning never become messages
                recognized = True
                item = normalize(obj, role, phase, lines, path, warnings, line=lines, turn_id=current_turn, timestamp=event.get('timestamp'), representation=kind)
                # Paired response/event representations are adjacent among eligible bodies.
                # Pair once; repeated same-representation messages remain separate.
                if candidates:
                    prev = candidates[-1]
                    same_turn = not prev['turn_id'] or not item['turn_id'] or prev['turn_id'] == item['turn_id']
                    if same_turn and prev['role'] == role and prev['text'] == item['text'] and prev['images'] == item['images'] and prev['representation'] != kind and not prev.get('duplicate_lines'):
                        prev['duplicate_lines'] = [lines]
                        if kind == 'response_item':
                            prev['phase'] = phase
                        continue
                candidates.append(item)
    except OSError as exc:
        raise HistoryError(f'Cannot read rollout {path}: {exc}')
    if not recognized:
        raise HistoryError(f'{path}: unsupported or empty rollout format')
    selected = []
    for item in candidates:
        if item['role'] == 'assistant':
            if item['phase'] is None:
                warn(warnings, 'Assistant phase missing; included as legacy final answer')
            elif item['phase'] != 'final_answer' and not (commentary and item['phase'] == 'commentary'):
                continue
        selected.append(item)
    return selected, dict(backend='legacy_jsonl', source_path=str(path), source_complete=complete, lines_scanned=lines, bytes_scanned=min(size, max_bytes), max_lines=max_lines, max_bytes=max_bytes)


def filtered(records, args):
    since = timestamp(args.since) if args.since else None
    until = timestamp(args.until) if args.until else None
    result = []
    for r in records:
        if not args.include_archived and r.get('archived'):
            continue
        if getattr(args, 'title', None) and args.title.casefold() not in r.get('title', '').casefold():
            continue
        if args.cwd and args.cwd.casefold() not in (r.get('cwd') or '').casefold():
            continue
        if since is not None and r['updated_at_ms'] < since:
            continue
        if until is not None and r['updated_at_ms'] >= until:
            continue
        result.append(r)
    return result


def rollout_session_meta(raw, path):
    event = json.loads(raw)
    meta = event.get('payload')
    sid = meta.get('id') if isinstance(meta, dict) else None
    match = ROLLOUT_NAME.fullmatch(f'rollout-{sid}.jsonl')
    if event.get('type') != 'session_meta' or not match or match['id'] != sid or sid not in path.name:
        raise HistoryError('Invalid session_meta or rollout filename')
    return meta


def rollout_metadata(path, archived, max_bytes, records):
    with rollout_input(path) as (stream, verify_eof):
        first = stream.readline(max_bytes + 1)
        if len(first) > max_bytes:
            raise HistoryError('Rollout scan byte limit reached')
        meta = rollout_session_meta(first, path)
        sid = meta['id']
        prior = records.get(sid)
        if prior and prior.get('cwd') and session_kind(prior) != 'unknown':
            return dict(id=sid)
        updated = timestamp(json.loads(first).get('timestamp') or meta.get('timestamp'))
        size = len(first)
        while raw := stream.readline(max_bytes - size + 1):
            size += len(raw)
            if size > max_bytes:
                raise HistoryError('Rollout scan byte limit reached')
            match = re.match(rb'\{\s*"timestamp"\s*:\s*"([^"]+)"', raw)
            if match:
                updated = max(updated, timestamp(match[1].decode('ascii')))
            elif raw.strip():
                updated = max(updated, timestamp(json.loads(raw).get('timestamp')))
        verify_eof()
    if not updated:
        raise HistoryError('No event timestamp in rollout')
    return dict(id=sid, title='', cwd=meta.get('cwd'), source=meta.get('source'),
                archived=archived, updated_at_ms=updated, metadata_source=str(path))


def session_kind(session):
    source = session.get('source')
    thread_source = session.get('thread_source')
    if thread_source and thread_source not in ('subagent', 'user'):
        return 'other'
    if isinstance(source, str) and source.startswith('{'):
        try:
            source = json.loads(source)
        except ValueError:
            return 'unknown'
    if thread_source == 'subagent' or isinstance(source, dict) and 'subagent' in source:
        return 'subagent'
    if source == 'exec':
        return 'exec'
    if thread_source == 'user' or source in ('cli', 'vscode'):
        return 'interactive'
    return 'other' if thread_source or source else 'unknown'


def usage_stats(store, args):
    indexed = store.catalog() if store.state or store.index_path.is_file() else []
    records = {r['id']: r for r in indexed}
    missing_paths, checked, failures = set(), Counter(), []
    for folder in ROLLOUT_DIRS if args.include_archived else ROLLOUT_DIRS[:1]:
        directory = store.root / folder
        for path in sorted(directory.rglob('rollout-*.jsonl*')):
            match = ROLLOUT_NAME.fullmatch(path.name)
            if not match or not path.is_file():
                continue
            checked['rollout_files_found'] += 1
            sid = match['id']
            old = records.get(sid)
            if old and old.get('cwd') and session_kind(old) != 'unknown':
                continue
            missing_paths.add(sid)
            try:
                if not path.resolve().is_relative_to(directory.resolve()) or directory.is_symlink():
                    raise HistoryError('Rollout outside history directory')
                new = rollout_metadata(path, folder == 'archived_sessions', args.rollout_max_bytes, records)
            except (HistoryError, OSError, ValueError, AttributeError) as exc:
                failures.append(dict(session_id=sid, error=str(exc)))
                continue
            if new['id'] != sid:
                checked['rollout_aliases'] += 1
            if 'updated_at_ms' not in new:
                continue
            old = records.get(new['id'])
            if old:
                for key in ('cwd', 'source', 'archived'):
                    if old.get(key) in (None, ''):
                        old[key] = new[key]
                old['updated_at_ms'] = max(old['updated_at_ms'], new['updated_at_ms'])
            else:
                records[new['id']] = new
            checked['rollouts_recovered'] += 1

    selected = filtered(records.values(), args)
    by_kind = Counter()
    workspaces = {}
    for session in sorted(selected, key=lambda r: (-r['updated_at_ms'], r['id'])):
        kind = session_kind(session)
        by_kind[kind] += 1
        cwd = session.get('cwd')
        row = workspaces.setdefault(cwd, dict(cwd=cwd, total=0, by_kind=Counter(), samples=[]))
        row['total'] += 1
        row['by_kind'][kind] += 1
        if kind == 'interactive' and len(row['samples']) < args.sample:
            row['samples'].append(dict(session_id=session['id'], updated_at_ms=session['updated_at_ms']))
    complete = bool(store.state or store.index_path.is_file() or checked['rollout_files_found']) and not failures and not store.warnings
    return dict(total=len(selected), by_kind=by_kind,
                workspaces=sorted(workspaces.values(), key=lambda row: (-row['total'], row['cwd'] or '')),
                filters=dict(cwd=args.cwd, since=args.since, until=args.until, include_archived=args.include_archived),
                coverage=dict(indexed_sessions=len(indexed), supplemental_session_ids=len(missing_paths),
                              archive_status_unknown=sum(r.get('archived') is None for r in selected),
                              rollout_files_found=checked['rollout_files_found'],
                              rollouts_recovered=checked['rollouts_recovered'],
                              rollout_aliases=checked['rollout_aliases'],
                              rollout_max_bytes=args.rollout_max_bytes, failed_rollouts=len(failures),
                              complete=complete,
                              activity_basis='catalog updated_at or latest timestamp in supplemental rollout',
                              interactive_scope='catalog user or CLI/Desktop; includes externally delegated interactive sessions'),
                errors=failures[:20]), 0 if complete else 1


def page_info(total, offset, limit):
    more = offset + limit < total
    return dict(total=total, offset=offset, limit=limit, has_more=more, next_offset=offset+limit if more else None)


def clip(item, char_offset, max_chars):
    result = dict(item)
    text = redact(result['text'])
    length = len(text)
    if char_offset > length:
        raise HistoryError(f'char-offset exceeds message length ({length})')
    end = min(length, char_offset + max_chars)
    result.update(text=text[char_offset:end], original_chars=length, char_offset=char_offset,
                  truncated=char_offset > 0 or end < length, has_more_chars=end < length,
                  next_char_offset=end if end < length else None, redacted=text != item['text'])
    return result


def run(args):
    store = Store(args.root)
    with ExitStack() as history_scope:
        if args.command == 'search':
            store._history_scope = history_scope
        return run_command(args, store)


def run_command(args, store):
    base = dict(command=args.command, root=str(store.root), warnings=store.warnings)
    if args.command == 'doctor':
        base.update(databases=store.diagnostics, selected_state=str(store.state) if store.state else None,
                    selected_history=str(store.history) if store.history else None,
                    index_path=str(store.index_path), index_exists=store.index_path.is_file(),
                    legacy_directories=[str(store.root / x) for x in ('sessions', 'archived_sessions') if (store.root / x).is_dir()],
                    read_only=True, sqlite_uri_mode='ro', query_only=True,
                    usable_catalog=bool(store.state or store.index_path.is_file()))
        return base, 1 if store.warnings or not base['usable_catalog'] else 0
    if args.command == 'list':
        records = filtered(store.catalog(), args)
        base.update(page_info(len(records), args.offset, args.limit), sessions=records[args.offset:args.offset+args.limit])
        base['coverage'] = dict(metadata_only=True, archive_status_unknown=sum(r.get('archived') is None for r in records))
        return base, 0
    if args.command == 'stats':
        counts, code = usage_stats(store, args)
        return dict(base, **counts), code
    if args.command == 'read':
        session = store.resolve(args.session)
        # --ordinal selects the storage ordinal, independent of commentary filtering.
        if args.ordinal is not None:
            if args.offset:
                raise HistoryError('--ordinal cannot be combined with --offset')
            items, total, warnings, source = store.messages(session, 0, 2, args.commentary, args.legacy_max_lines, args.legacy_max_bytes, args.ordinal)
            if len(items) != 1:
                raise HistoryError('Ordinal absent or ambiguous in selected scope; commentary needs --commentary')
            pagination = page_info(1, 0, 1)
        else:
            if args.char_offset:
                raise HistoryError('--char-offset requires --ordinal')
            items, total, warnings, source = store.messages(session, args.offset, args.limit, args.commentary, args.legacy_max_lines, args.legacy_max_bytes)
            pagination = page_info(total, args.offset, args.limit)
        store.warnings.extend(w for w in warnings if w not in store.warnings)
        messages = [clip(x, args.char_offset, args.max_chars) for x in items]
        base.update(pagination, session=session, messages=messages, source=source,
                    coverage=dict(scope='user+assistant' if args.commentary else 'user+final_assistant',
                                  total_is_exact=source['source_complete'],
                                  annotations='inline in text; same character pagination',
                                  page_bodies_complete=all(not m['truncated'] for m in messages),
                                  complete_session_in_this_response=args.ordinal is None and args.offset == 0 and not pagination['has_more'] and source['source_complete'] and not store.warnings and all(not m['truncated'] for m in messages)))
        return base, 0
    if not args.query.strip():
        raise HistoryError('--query must not be blank')
    sessions = [store.resolve(args.session)] if args.session else filtered(store.catalog(), args)
    selected = sessions[args.session_offset:args.session_offset+args.max_sessions]
    hits, errors, scans = [], [], []
    for session in selected:
        if args.group_by_session and re.search(re.escape(args.query), session['title'], flags=re.I):
            hits.append(dict(session_id=session['id'], title=session['title'], match_type='title'))
        try:
            items, total, warnings, source = store.messages(session, args.message_offset, args.max_messages, args.commentary, args.legacy_max_lines, args.legacy_max_bytes)
            store.warnings.extend(w for w in warnings if w not in store.warnings)
            scans.append(dict(session_id=session['id'], messages_scanned=len(items), eligible_messages=total,
                              message_offset=args.message_offset, has_more_messages=args.message_offset+len(items) < total,
                              next_message_offset=args.message_offset+len(items) if args.message_offset+len(items) < total else None, **source))
            for item in items:
                match = re.search(re.escape(args.query), item['text'], flags=re.I)
                if match:
                    hit = clip(item, max(0, match.start() - args.max_chars // 4), args.max_chars)
                    hit.update(session_id=session['id'], title=session['title'])
                    hits.append(hit)
        except (HistoryError, sqlite3.Error, OSError) as exc:
            errors.append(dict(session_id=session['id'], error=str(exc)))
    if args.group_by_session:
        metadata = {s['id']: s for s in selected}
        grouped = {}
        for hit in hits:
            sid = hit['session_id']
            session = metadata[sid]
            group = grouped.setdefault(sid, dict(session_id=sid, title=session['title'],
                updated_at_ms=session['updated_at_ms'], cwd=session.get('cwd'),
                metadata_source=session.get('metadata_source'), title_match=False, message_matches=0,
                snippets=[], read_args=['read', '--session', sid]))
            if hit.get('match_type') == 'title':
                group['title_match'] = True
            else:
                group['message_matches'] += 1
                if len(group['snippets']) < 3:
                    group['snippets'].append(hit)
        hits = list(grouped.values())
        base.update(result_unit='session', total_matched_sessions=len(hits))
    more_sessions = args.session_offset + len(selected) < len(sessions)
    base.update(page_info(len(hits), args.offset, args.limit), matches=hits[args.offset:args.offset+args.limit], errors=errors,
                coverage=dict(total_means='sessions within scanned scope' if args.group_by_session else 'matches within scanned scope', sessions_available=len(sessions), sessions_attempted=len(selected),
                              session_offset=args.session_offset, max_sessions=args.max_sessions, max_messages_per_session=args.max_messages,
                              has_more_sessions=more_sessions, next_session_offset=args.session_offset+len(selected) if more_sessions else None,
                              scans=scans, complete=not errors and not store.warnings and not more_sessions and args.session_offset == 0 and args.message_offset == 0 and all(not x['has_more_messages'] and x['source_complete'] for x in scans)))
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
    p = Parser(description='只读检索本机 Codex 历史；所有结果输出 JSON')
    p.add_argument('--root', default=os.environ.get('CODEX_HOME') or str(Path.home() / '.codex'))
    sub = p.add_subparsers(dest='command', required=True)
    sub.add_parser('doctor', help='诊断根目录直属数据库结构，不读取正文')
    stats = sub.add_parser('stats', help='只读统计会话来源和工作目录，补扫索引外日志')
    stats.add_argument('--cwd', help='工作目录包含匹配')
    stats.add_argument('--since', help='含下界，ISO 8601，必须带时区')
    stats.add_argument('--until', help='不含上界，ISO 8601，必须带时区')
    stats.add_argument('--include-archived', action='store_true')
    stats.add_argument('--sample', type=integer(0), default=0, help='每工作目录最多返回多少条交互会话 ID')
    stats.add_argument('--rollout-max-bytes', type=integer(1), default=256 * 1024 * 1024,
                       help='每个需补扫日志的解压后字节上限')
    for command in ('list', 'read', 'search'):
        s = sub.add_parser(command)
        s.add_argument('--offset', type=integer(0), default=0)
        s.add_argument('--limit', type=integer(1), default=20)
        if command in ('list', 'search'):
            s.add_argument('--title')
            s.add_argument('--cwd')
            s.add_argument('--since', help='含下界，ISO 8601，必须带时区')
            s.add_argument('--until', help='不含上界，ISO 8601，必须带时区')
            s.add_argument('--include-archived', action='store_true')
        if command in ('read', 'search'):
            s.add_argument('--session', required=command == 'read', help='完整 ID 或唯一前缀')
            s.add_argument('--commentary', action='store_true')
            s.add_argument('--max-chars', type=integer(1), default=6000 if command == 'read' else 1200)
            s.add_argument('--legacy-max-lines', type=integer(1), default=50000)
            s.add_argument('--legacy-max-bytes', type=integer(1), default=16777216)
        if command == 'read':
            s.add_argument('--ordinal', type=integer(0))
            s.add_argument('--char-offset', type=integer(0), default=0)
        if command == 'search':
            s.add_argument('--query', required=True)
            s.add_argument('--group-by-session', action='store_true', help='one result per session, including title hits and up to 3 excerpts')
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
