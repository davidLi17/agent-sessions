#!/usr/bin/env python3
"""Read-only TRAE CLI (traex / traecli) history reader.

Standard library only. Never writes history, caches, or configuration.
"""
import argparse
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
import sys

TZ = timezone(timedelta(hours=8))
MESSAGE_TYPES = {
    'userMessage': 'user', 'UserMessage': 'user',
    'agentMessage': 'assistant', 'AgentMessage': 'assistant',
}
TOP_LEVEL_TYPES = {
    'session_meta', 'turn_context', 'response_item', 'event_msg',
    'token_usage_record', 'world_state', 'history_mutation',
}
IGNORED_RESPONSE_TYPES = {
    'reasoning', 'function_call', 'function_call_output',
    'custom_tool_call', 'custom_tool_call_output', 'local_shell_call',
    'web_search_call', 'compaction', 'trae_extra_info',
}
INJECTED_PATTERNS = [
    r'<system-reminder>.*?</system-reminder>',
    r'<environment_context>.*?</environment_context>',
    r'<model_switch>.*?</model_switch>',
    r'<spawned_agent_context>.*?</spawned_agent_context>',
    r'<skills_instructions>.*?</skills_instructions>',
    r'<INSTRUCTIONS>.*?</INSTRUCTIONS>',
    r'# AGENTS\.md instructions for [^\n]*',
]
LEFTOVER_TAGS = re.compile(
    r'</?(?:system-reminder|environment_context|INSTRUCTIONS|model_switch|'
    r'spawned_agent_context|skills_instructions)>',
    re.I,
)


class HistoryError(Exception):
    pass


def warn(warnings, message):
    if message not in warnings:
        warnings.append(message)


@contextmanager
def connect_ro(path):
    # Do not let SQLite create missing WAL shared-memory sidecars.
    if Path(str(path) + '-wal').exists() and not Path(str(path) + '-shm').exists():
        raise HistoryError(f'WAL exists without SHM; refusing possible sidecar creation: {path}')
    db = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True)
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
    if isinstance(value, (int, float)):
        number = float(value)
        return int(number if number > 100000000000 else number * 1000)
    try:
        parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except (ValueError, TypeError):
        raise HistoryError('Invalid timestamp; use ISO 8601 with explicit time zone')
    if parsed.tzinfo is None:
        raise HistoryError('Invalid timestamp; time zone is required')
    return int(parsed.timestamp() * 1000)


def iso_ms(value):
    if not value:
        return None
    return datetime.fromtimestamp(value / 1000, TZ).isoformat()


def redact(text):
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
        return {key: safe_output(item) for key, item in value.items()}
    if isinstance(value, list):
        return [safe_output(item) for item in value]
    return value


def clean_user_text(text):
    if not isinstance(text, str):
        return ''
    for pattern in INJECTED_PATTERNS:
        text = re.sub(pattern, '', text, flags=re.S | re.I)
    text = LEFTOVER_TAGS.sub('', text)
    text = re.sub(r'\n{3,}', '\n\n', text)
    return text.strip()


def extract_text(value):
    pieces, images = [], []
    if isinstance(value, str):
        return value, images
    if not isinstance(value, list):
        return '', images
    for part in value:
        if not isinstance(part, dict):
            continue
        kind = part.get('type')
        if kind in ('text', 'input_text', 'output_text', 'Text', 'InputText', 'OutputText'):
            text = part.get('text')
            if isinstance(text, str):
                pieces.append(text)
        elif kind in ('image', 'input_image', 'localImage', 'image_url'):
            ref = part.get('path', part.get('url', part.get('image_url')))
            if isinstance(ref, dict):
                ref = ref.get('url')
            if not isinstance(ref, str) or ref.startswith('data:'):
                images.append('(embedded image present)')
            else:
                images.append(ref)
    return '\n'.join(pieces), images


def make_item(role, text, phase, turn_id, created_at_ms, ordinal, item_id, representation, warnings, source_path):
    if role == 'user':
        text = clean_user_text(text)
    if not text or not text.strip():
        return None
    return dict(
        ordinal=ordinal, role=role, phase=phase, text=text,
        turn_id=turn_id, created_at_ms=created_at_ms, item_id=item_id,
        representation=representation, source_path=str(source_path),
        images=[],
    )


def db_raw_messages(rows, source_path, warnings):
    raw, seen = [], set()
    for row in rows:
        try:
            obj = json.loads(row['item_json'])
        except (ValueError, TypeError):
            warn(warnings, f'{source_path}:{row["rollout_ordinal"]}: malformed item_json')
            continue
        if not isinstance(obj, dict):
            warn(warnings, f'{source_path}:{row["rollout_ordinal"]}: item_json is not an object')
            continue
        kind = obj.get('type') or row['item_type']
        role = MESSAGE_TYPES.get(kind)
        if role is None:
            continue
        if role == 'user':
            text, images = extract_text(obj.get('content'))
        else:
            if isinstance(obj.get('text'), str):
                text, images = obj['text'], []
            else:
                text, images = extract_text(obj.get('content'))
        item = make_item(role, text, obj.get('phase'), row['turn_id'],
                         row['created_at_ms'] or 0, row['rollout_ordinal'],
                         obj.get('id'), 'db', warnings, source_path)
        if item is None:
            continue
        item['images'] = images
        key = obj.get('id') or (row['turn_id'], role, item['text'])
        if key in seen:
            continue
        seen.add(key)
        raw.append(item)
    return raw


def jsonl_raw_messages(path, warnings):
    raw, seen, pending_complete = [], set(), []
    current_turn = None
    meta = {}
    lines = 0
    try:
        stream = path.open(encoding='utf-8', errors='replace')
    except OSError as exc:
        raise HistoryError(f'Cannot read rollout {path}: {exc}')

    def add(role, text, phase, turn, created_at, ordinal, item_id, representation):
        item = make_item(role, text, phase, turn or current_turn, created_at,
                         ordinal, item_id, representation, warnings, path)
        if item is None:
            return
        key = item_id or (turn or current_turn, role, item['text'])
        if key in seen:
            return
        seen.add(key)
        raw.append(item)

    with stream:
        for line_no, line in enumerate(stream, 1):
            lines = line_no
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except (ValueError, UnicodeError):
                warn(warnings, f'{path}:{line_no}: malformed JSONL line')
                continue
            if not isinstance(event, dict):
                warn(warnings, f'{path}:{line_no}: invalid rollout event')
                continue
            kind = event.get('type')
            payload = event.get('payload') or {}
            if not isinstance(payload, dict):
                payload = {}
            created_at = timestamp_ms(event.get('timestamp')) if event.get('timestamp') else 0
            if kind == 'session_meta':
                meta = payload
                continue
            if kind == 'turn_context':
                current_turn = payload.get('turn_id', current_turn)
                continue
            if kind == 'history_mutation':
                turn = payload.get('turn_id') or current_turn
                for entry in payload.get('items') or []:
                    if not isinstance(entry, dict):
                        continue
                    role = entry.get('role')
                    if role not in ('user', 'assistant'):
                        continue
                    text, images = extract_text(entry.get('content'))
                    item = make_item(role, text, entry.get('phase'), turn,
                                     created_at, line_no, entry.get('id'),
                                     'history_mutation', warnings, path)
                    if item is None:
                        continue
                    item['images'] = images
                    key = entry.get('id') or (turn, role, item['text'])
                    if key in seen:
                        continue
                    seen.add(key)
                    raw.append(item)
                continue
            if kind == 'response_item':
                response_type = payload.get('type')
                if response_type == 'message' and payload.get('role') in ('user', 'assistant'):
                    role = payload['role']
                    text, images = extract_text(payload.get('content'))
                    turn = (payload.get('internal_chat_message_metadata_passthrough') or {}).get('turn_id')
                    item = make_item(role, text, payload.get('phase'), turn or current_turn,
                                     created_at, line_no, payload.get('id'),
                                     'response_item', warnings, path)
                    if item is not None:
                        item['images'] = images
                        key = payload.get('id') or (turn or current_turn, role, item['text'])
                        if key not in seen:
                            seen.add(key)
                            raw.append(item)
                elif response_type == 'message':
                    # system/developer/tool messages are context, not conversation.
                    continue
                elif response_type not in IGNORED_RESPONSE_TYPES:
                    warn(warnings, f'{path}:{line_no}: unsupported response_item type={response_type}')
                continue
            if kind == 'event_msg':
                event_type = payload.get('type')
                if event_type == 'item_completed':
                    item_payload = payload.get('item') or {}
                    role = MESSAGE_TYPES.get(item_payload.get('type'))
                    if role:
                        if role == 'user':
                            text, images = extract_text(item_payload.get('content'))
                        else:
                            if isinstance(item_payload.get('text'), str):
                                text, images = item_payload['text'], []
                            else:
                                text, images = extract_text(item_payload.get('content'))
                        add(role, text, item_payload.get('phase'),
                            payload.get('turn_id'), created_at, line_no,
                            item_payload.get('id'), 'item_completed')
                elif event_type in ('user_message', 'agent_message'):
                    role = 'user' if event_type == 'user_message' else 'assistant'
                    text = payload.get('message')
                    if isinstance(text, str):
                        images = []
                        for image in (payload.get('images') or []) + (payload.get('local_images') or []):
                            images.append('(embedded image present)' if str(image).startswith('data:') else str(image))
                        item = make_item(role, text, payload.get('phase'), current_turn,
                                         created_at, line_no, payload.get('id'),
                                         'event_msg', warnings, path)
                        if item is not None:
                            item['images'] = images
                            key = payload.get('id') or (current_turn, role, item['text'])
                            if key not in seen:
                                seen.add(key)
                                raw.append(item)
                elif event_type == 'task_complete':
                    last = payload.get('last_agent_message')
                    if isinstance(last, str) and last.strip():
                        pending_complete.append((payload.get('turn_id'), last, created_at, line_no))
                continue
            if kind not in TOP_LEVEL_TYPES:
                warn(warnings, f'{path}:{line_no}: unsupported rollout record type={kind}')
    # Only use task_complete as a fallback when the turn has no assistant message.
    assistant_turns = {item['turn_id'] for item in raw if item['role'] == 'assistant'}
    for turn, text, created_at, line_no in pending_complete:
        if turn not in assistant_turns:
            add('assistant', text, 'final_answer', turn, created_at, line_no,
                f'task_complete:{turn}', 'task_complete')
    meta_keys = ('id', 'timestamp', 'cwd', 'originator', 'cli_version', 'source',
                 'thread_source', 'model_provider', 'history_mode', 'history_format')
    meta_out = {key: meta[key] for key in meta_keys if key in meta}
    # JSONL ordinals are the extracted message order; keep the raw line separately.
    for index, item in enumerate(raw, 1):
        item['line'] = item['ordinal']
        item['ordinal'] = index
    return raw, dict(lines_scanned=lines, session_meta=meta_out)


def select_messages(raw, commentary, warnings):
    last_assistant = {}
    for index, item in enumerate(raw):
        if item['role'] == 'assistant':
            last_assistant[item['turn_id']] = index
    selected = []
    for index, item in enumerate(raw):
        if item['role'] == 'user':
            selected.append(item)
            continue
        phase = item.get('phase')
        if phase is None:
            phase = 'final_answer' if last_assistant.get(item['turn_id']) == index else 'commentary'
            item['phase'] = phase
            warn(warnings, 'Assistant phase missing; inferred from turn position')
        if phase == 'final_answer':
            selected.append(item)
        elif phase == 'commentary':
            if commentary:
                selected.append(item)
        else:
            warn(warnings, f'Unknown assistant phase={phase}; included')
            selected.append(item)
    return selected


class Store:
    def __init__(self, root):
        self.root = Path(root).expanduser().resolve()
        if not self.root.is_dir():
            raise HistoryError(f'TRAECLI home does not exist: {self.root}')
        self.warnings, self.diagnostics = [], []
        self.state = self._newest('state')
        self.history = self._newest('thread_history')
        self.index_path = self.root / 'session_index.jsonl'
        self.sessions_dir = self.root / 'sessions'

    def _newest(self, prefix):
        candidates = []
        for path in self.root.iterdir():
            match = re.fullmatch(prefix + r'_(\d+)\.sqlite', path.name)
            if match and path.is_file():
                candidates.append((int(match[1]), path))
        for _, path in sorted(candidates, reverse=True):
            info = dict(kind=prefix, source_path=str(path), supported=False)
            try:
                with connect_ro(path) as db:
                    if prefix == 'state':
                        columns = {row['name'] for row in db.execute('PRAGMA table_info(threads)')}
                        if not {'id'} <= columns:
                            raise HistoryError('missing threads table')
                    else:
                        columns = {row['name'] for row in db.execute('PRAGMA table_info(thread_items)')}
                        if not {'thread_id', 'rollout_ordinal', 'item_json'} <= columns:
                            raise HistoryError('missing thread_items table')
                    info['columns'] = sorted(columns)
                    info['supported'] = True
                self.diagnostics.append(info)
                return path
            except (sqlite3.Error, HistoryError, OSError) as exc:
                info['error'] = str(exc)
                warn(self.warnings, f'{path}: {exc}')
                self.diagnostics.append(info)
        return None

    def _state_records(self):
        records = {}
        if not self.state:
            return records
        try:
            with connect_ro(self.state) as db:
                columns = {row['name'] for row in db.execute('PRAGMA table_info(threads)')}
                wanted = [
                    'id', 'title', 'name', 'cwd', 'rollout_path', 'history_mode',
                    'originator', 'source', 'thread_source', 'archived',
                    'updated_at_ms', 'updated_at', 'created_at_ms', 'created_at',
                    'agent_nickname', 'agent_role', 'model', 'git_branch',
                    'preview', 'first_user_message', 'has_additional_history',
                ]
                fields = [field for field in wanted if field in columns]
                for row in db.execute('SELECT ' + ','.join(fields) + ' FROM threads'):
                    record = dict(row)
                    record['title'] = record.get('name') or record.get('title') or ''
                    record['updated_at_ms'] = record.get('updated_at_ms') or timestamp_ms(record.get('updated_at'))
                    record['created_at_ms'] = record.get('created_at_ms') or timestamp_ms(record.get('created_at'))
                    record['archived'] = bool(record.get('archived'))
                    record['derived'] = self._is_derived(record)
                    record['metadata_source'] = str(self.state)
                    records[record['id']] = record
        except (sqlite3.Error, OSError) as exc:
            raise HistoryError(f'Cannot read catalog {self.state}: {exc}')
        return records

    @staticmethod
    def _is_derived(record):
        thread_source = str(record.get('thread_source') or '').lower()
        if thread_source in ('subagent', 'side', 'derived'):
            return True
        source = record.get('source')
        if isinstance(source, str):
            try:
                source = json.loads(source)
            except (ValueError, TypeError):
                source = None
        if isinstance(source, dict) and ('subagent' in source or 'side' in source):
            return True
        return bool(record.get('agent_nickname') or record.get('agent_role'))

    def _index_records(self):
        latest = {}
        if not self.index_path.is_file():
            return latest
        try:
            with self.index_path.open(encoding='utf-8') as stream:
                for line_no, raw in enumerate(stream, 1):
                    if not raw.strip():
                        continue
                    try:
                        entry = json.loads(raw)
                        if not isinstance(entry, dict) or not isinstance(entry.get('id'), str) or not isinstance(entry.get('thread_name'), str):
                            raise ValueError('expected id and thread_name')
                        entry['updated_at_ms'] = timestamp_ms(entry.get('updated_at'))
                        entry['line'] = line_no
                    except (ValueError, HistoryError) as exc:
                        warn(self.warnings, f'{self.index_path}:{line_no}: invalid index entry: {exc}')
                        continue
                    old = latest.get(entry['id'])
                    if old is None or entry['updated_at_ms'] >= old['updated_at_ms']:
                        latest[entry['id']] = entry
        except (OSError, UnicodeError) as exc:
            raise HistoryError(f'Cannot read index {self.index_path}: {exc}')
        return latest

    def _rollout_records(self, known):
        records = {}
        if not self.sessions_dir.is_dir():
            return records
        for path in sorted(self.sessions_dir.glob('**/rollout-*.jsonl')):
            match = re.search(r'-([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.jsonl$', path.name)
            session_id = match.group(1) if match else None
            if not session_id or session_id in known:
                continue
            meta = {}
            try:
                with path.open(encoding='utf-8', errors='replace') as stream:
                    first = stream.readline()
                event = json.loads(first)
                if event.get('type') == 'session_meta':
                    meta = event.get('payload') or {}
            except (OSError, ValueError, UnicodeError):
                meta = {}
            session_id = meta.get('id') or session_id
            if session_id in known:
                continue
            source = meta.get('source')
            records[session_id] = dict(
                id=session_id,
                title=meta.get('title') or '',
                cwd=meta.get('cwd') or '',
                rollout_path=str(path),
                updated_at_ms=timestamp_ms(meta.get('timestamp')) if meta.get('timestamp') else int(path.stat().st_mtime * 1000),
                created_at_ms=timestamp_ms(meta.get('timestamp')) if meta.get('timestamp') else 0,
                archived=False,
                derived=self._is_derived(dict(source=source, thread_source=meta.get('thread_source'),
                                               agent_nickname=meta.get('agent_nickname'),
                                               agent_role=meta.get('agent_role'))),
                metadata_source='rollout',
                source=source,
                thread_source=meta.get('thread_source'),
                preview='',
                first_user_message='',
            )
        return records

    def db_item_counts(self):
        counts = {}
        if not self.history:
            return counts
        try:
            with connect_ro(self.history) as db:
                for row in db.execute('SELECT thread_id, count(*) AS n FROM thread_items GROUP BY thread_id'):
                    counts[row['thread_id']] = row['n']
        except (sqlite3.Error, OSError) as exc:
            warn(self.warnings, f'Cannot count history items {self.history}: {exc}')
        return counts

    def catalog(self):
        records = self._state_records()
        index = self._index_records()
        for session_id, entry in index.items():
            record = records.setdefault(session_id, dict(
                id=session_id, title='', cwd='', rollout_path=None,
                updated_at_ms=0, created_at_ms=0, archived=None, derived=False,
                metadata_source=str(self.index_path), preview='', first_user_message='',
            ))
            if not record.get('title'):
                record['title'] = entry['thread_name']
            record['updated_at_ms'] = max(record.get('updated_at_ms') or 0, entry['updated_at_ms'])
            record['index_line'] = entry['line']
        for session_id, record in self._rollout_records(set(records)).items():
            records[session_id] = record
        counts = self.db_item_counts()
        for session_id, record in records.items():
            record['db_items'] = counts.get(session_id, 0)
            record['rollout_exists'] = self._rollout_exists(record)
            record['updated_at'] = iso_ms(record.get('updated_at_ms'))
            record['created_at'] = iso_ms(record.get('created_at_ms'))
            record['title_truncated'] = len(record.get('title') or '') > 500
            if record['title_truncated']:
                record['title'] = record['title'][:500]
            preview = record.get('preview') or record.get('first_user_message') or ''
            record['preview'] = preview[:200]
        return sorted(records.values(), key=lambda item: (-(item.get('updated_at_ms') or 0), item['id']))

    def _rollout_exists(self, record):
        path = record.get('rollout_path')
        if not path:
            return False
        try:
            return self._resolve_rollout_path(record) is not None
        except HistoryError:
            return False

    def _resolve_rollout_path(self, record):
        session_id = record['id']
        candidates = []
        path = record.get('rollout_path')
        if path:
            candidate = Path(path).expanduser()
            candidates.append(candidate)
            if not candidate.is_absolute():
                candidates.append(self.root / candidate)
            parts = candidate.parts
            if 'sessions' in parts:
                index = len(parts) - 1 - parts[::-1].index('sessions')
                candidates.append(self.root.joinpath(*parts[index:]))
        for base in ('sessions', 'archived_sessions'):
            directory = self.root / base
            if directory.is_dir():
                candidates.extend(directory.glob(f'**/*{session_id}.jsonl'))
        for candidate in candidates:
            try:
                resolved = candidate.resolve()
            except OSError:
                continue
            if resolved.is_file() and any(resolved.is_relative_to(self.root / folder) for folder in ('sessions', 'archived_sessions')):
                return resolved
        return None

    def rollout(self, record):
        path = self._resolve_rollout_path(record)
        if path is None:
            raise HistoryError(
                f'No rollout file for session {record["id"]}. '
                'The session metadata still exists, but the JSONL source is missing. '
                'Check ~/.trae/cli/state_5.sqlite rollout_migration_skipped_rollouts and '
                '~/.trae/cli/memories/rollout_summaries/ for a surviving summary.'
            )
        return path

    def resolve(self, prefix):
        records = self.catalog()
        exact = [record for record in records if record['id'] == prefix]
        matches = exact or [record for record in records if record['id'].startswith(prefix)]
        if not matches:
            raise HistoryError(f'Session not found: {prefix}')
        if len(matches) > 1:
            raise HistoryError('Ambiguous session prefix: ' + ', '.join(record['id'] for record in matches))
        return matches[0]

    def db_rows(self, session_id):
        if not self.history:
            return []
        try:
            with connect_ro(self.history) as db:
                return db.execute(
                    'SELECT turn_id, rollout_ordinal, item_type, item_json, created_at_ms '
                    'FROM thread_items WHERE thread_id=? '
                    "AND (item_type IN ('userMessage','agentMessage') "
                    "OR item_json LIKE '%userMessage%' OR item_json LIKE '%agentMessage%') "
                    'ORDER BY rollout_ordinal, turn_id',
                    (session_id,),
                ).fetchall()
        except sqlite3.Error as exc:
            raise HistoryError(f'Cannot read history {self.history}: {exc}')

    def raw_messages(self, session, source='auto', commentary=False):
        warnings = []
        raw, info = None, None
        if source in ('auto', 'db') and self.history:
            rows = self.db_rows(session['id'])
            if rows:
                raw = db_raw_messages(rows, self.history, warnings)
                info = dict(backend='sqlite', source_path=str(self.history),
                            source_complete=True, db_rows=len(rows))
        if (raw is None or not raw) and source in ('auto', 'jsonl'):
            path = self.rollout(session)
            raw, details = jsonl_raw_messages(path, warnings)
            info = dict(backend='jsonl', source_path=str(path),
                        source_complete=True, **details)
        if raw is None:
            raise HistoryError(
                f'No readable message source for session {session["id"]}; '
                'run doctor to inspect storage and migration state.'
            )
        selected = select_messages(raw, commentary, warnings)
        return selected, info, warnings


def filtered(records, args):
    since = timestamp_ms(args.since) if getattr(args, 'since', None) else None
    until = timestamp_ms(args.until) if getattr(args, 'until', None) else None
    result = []
    for record in records:
        if not getattr(args, 'include_archived', False) and record.get('archived'):
            continue
        if not getattr(args, 'include_derived', False) and record.get('derived'):
            continue
        if getattr(args, 'title', None) and args.title.casefold() not in (record.get('title') or '').casefold():
            continue
        if getattr(args, 'cwd', None) and args.cwd.casefold() not in (record.get('cwd') or '').casefold():
            continue
        if since is not None and (record.get('updated_at_ms') or 0) < since:
            continue
        if until is not None and (record.get('updated_at_ms') or 0) >= until:
            continue
        result.append(record)
    return result


def page_info(total, offset, limit):
    more = offset + limit < total
    return dict(total=total, offset=offset, limit=limit,
                has_more=more, next_offset=offset + limit if more else None)


def clip(item, char_offset, max_chars):
    result = dict(item)
    text = redact(result['text'])
    length = len(text)
    if char_offset > length:
        raise HistoryError(f'char-offset exceeds message length ({length})')
    end = min(length, char_offset + max_chars)
    result.update(
        text=text[char_offset:end], original_chars=length, char_offset=char_offset,
        truncated=char_offset > 0 or end < length,
        has_more_chars=end < length,
        next_char_offset=end if end < length else None,
    )
    return result


def session_summary(record):
    keys = [
        'id', 'title', 'title_truncated', 'cwd', 'created_at', 'updated_at',
        'updated_at_ms', 'archived', 'derived', 'thread_source', 'agent_nickname',
        'agent_role', 'model', 'git_branch', 'rollout_path', 'rollout_exists',
        'db_items', 'metadata_source', 'preview',
    ]
    return {key: record.get(key) for key in keys if key in record}


def migration_report(store):
    report = dict(table='rollout_migration_skipped_rollouts', rows=0, missing=0, reasons={}, missing_paths=[])
    if not store.state:
        return report
    try:
        with connect_ro(store.state) as db:
            columns = {row['name'] for row in db.execute('PRAGMA table_info(rollout_migration_skipped_rollouts)')}
            if not {'rollout_path', 'skip_reason'} <= columns:
                return report
            for row in db.execute('SELECT rollout_path, skip_reason, rollout_size_bytes FROM rollout_migration_skipped_rollouts'):
                report['rows'] += 1
                reason = row['skip_reason'] or 'unknown'
                report['reasons'][reason] = report['reasons'].get(reason, 0) + 1
                path = Path(row['rollout_path'])
                if not path.is_absolute():
                    path = store.root / path
                if not path.is_file():
                    report['missing'] += 1
                    if len(report['missing_paths']) < 20:
                        report['missing_paths'].append(str(path))
    except (sqlite3.Error, OSError) as exc:
        warn(store.warnings, f'Cannot read migration state: {exc}')
    return report


def run(args):
    store = Store(args.root)
    base = dict(command=args.command, root=str(store.root), warnings=store.warnings)
    if args.command == 'doctor':
        counts = dict(threads=0, archived=0, derived=0, with_rollout=0, missing_rollout=0)
        try:
            records = store.catalog()
            counts['threads'] = len(records)
            counts['archived'] = sum(1 for record in records if record.get('archived'))
            counts['derived'] = sum(1 for record in records if record.get('derived'))
            counts['with_rollout'] = sum(1 for record in records if record.get('rollout_exists'))
            counts['missing_rollout'] = sum(1 for record in records if record.get('rollout_path') and not record.get('rollout_exists'))
        except HistoryError as exc:
            warn(store.warnings, str(exc))
        history_counts = dict(items=0, threads=0)
        if store.history:
            try:
                with connect_ro(store.history) as db:
                    history_counts['items'] = db.execute('SELECT count(*) FROM thread_items').fetchone()[0]
                    history_counts['threads'] = db.execute('SELECT count(DISTINCT thread_id) FROM thread_items').fetchone()[0]
            except (sqlite3.Error, OSError) as exc:
                warn(store.warnings, f'Cannot count history items: {exc}')
        rollout_files = list(store.sessions_dir.glob('**/rollout-*.jsonl')) if store.sessions_dir.is_dir() else []
        migration = migration_report(store)
        if counts['missing_rollout']:
            warn(store.warnings, f"{counts['missing_rollout']} sessions have metadata but no readable rollout file")
        if migration['missing']:
            warn(store.warnings, f"{migration['missing']} rollout migration rows point to missing files")
        base.update(
            state_db=str(store.state) if store.state else None,
            history_db=str(store.history) if store.history else None,
            index_path=str(store.index_path),
            index_exists=store.index_path.is_file(),
            sessions_dir=str(store.sessions_dir),
            sessions_dir_exists=store.sessions_dir.is_dir(),
            rollout_files=len(rollout_files),
            threads=counts,
            history=history_counts,
            migration=migration,
            diagnostics=store.diagnostics,
            read_only=True,
            sqlite_uri_mode='ro',
            query_only=True,
        )
        return base, 1 if store.warnings else 0

    if args.command == 'list':
        records = filtered(store.catalog(), args)
        page = page_info(len(records), args.offset, args.limit)
        base.update(page, sessions=[session_summary(record) for record in records[args.offset:args.offset + args.limit]])
        base['coverage'] = dict(
            metadata_only=True,
            archive_status_unknown=sum(1 for record in records if record.get('archived') is None),
        )
        return base, 0

    if args.command == 'read':
        record = store.resolve(args.session)
        if args.ordinal is not None and args.offset:
            raise HistoryError('--ordinal cannot be combined with --offset')
        if args.char_offset and args.ordinal is None:
            raise HistoryError('--char-offset requires --ordinal')
        messages, source, warnings = store.raw_messages(record, args.source, args.commentary)
        store.warnings.extend(item for item in warnings if item not in store.warnings)
        if args.ordinal is not None:
            messages = [message for message in messages if message['ordinal'] == args.ordinal]
            if len(messages) != 1:
                raise HistoryError('Ordinal absent or ambiguous in selected scope; commentary needs --commentary')
            page = page_info(1, 0, 1)
        else:
            total_before = len(messages)
            if args.head is not None:
                messages = messages[:args.head]
                page = page_info(total_before, 0, args.head)
            elif args.tail is not None:
                start = max(0, total_before - args.tail)
                messages = messages[start:]
                page = page_info(total_before, start, args.tail)
            else:
                page = page_info(total_before, args.offset, args.limit)
                messages = messages[args.offset:args.offset + args.limit]
        output = [clip(message, args.char_offset, args.max_chars) for message in messages]
        base.update(
            page,
            session=session_summary(record),
            messages=output,
            source=source,
            coverage=dict(
                scope='user+assistant' if args.commentary else 'user+final_assistant',
                total_is_exact=source.get('source_complete', False),
                page_bodies_complete=all(not message['truncated'] for message in output),
                complete_session_in_this_response=(
                    args.ordinal is None and args.head is None and args.tail is None
                    and args.offset == 0 and not page['has_more']
                    and source.get('source_complete', False)
                    and not store.warnings
                    and all(not message['truncated'] for message in output)
                ),
            ),
        )
        return base, 0

    if not args.query.strip():
        raise HistoryError('--query must not be blank')
    sessions = [store.resolve(args.session)] if args.session else filtered(store.catalog(), args)
    selected = sessions[args.session_offset:args.session_offset + args.max_sessions]
    hits, errors, scans = [], [], []
    for record in selected:
        title_hit = re.search(re.escape(args.query), record.get('title') or '', flags=re.I) is not None
        try:
            messages, source, warnings = store.raw_messages(record, args.source, args.commentary)
            store.warnings.extend(item for item in warnings if item not in store.warnings)
            window = messages[args.message_offset:args.message_offset + args.max_messages]
            scans.append(dict(
                session_id=record['id'],
                messages_scanned=len(window),
                eligible_messages=len(messages),
                message_offset=args.message_offset,
                has_more_messages=args.message_offset + len(window) < len(messages),
                next_message_offset=args.message_offset + len(window) if args.message_offset + len(window) < len(messages) else None,
                **source,
            ))
            if args.group_by_session and title_hit:
                hits.append(dict(session_id=record['id'], title=record.get('title'), match_type='title'))
            for message in window:
                match = re.search(re.escape(args.query), message['text'], flags=re.I)
                if match:
                    hit = clip(message, max(0, match.start() - args.max_chars // 4), args.max_chars)
                    hit.update(session_id=record['id'], title=record.get('title'))
                    hits.append(hit)
        except (HistoryError, sqlite3.Error, OSError) as exc:
            errors.append(dict(session_id=record['id'], error=str(exc)))
    if args.group_by_session:
        metadata = {record['id']: record for record in selected}
        grouped = {}
        for hit in hits:
            session_id = hit['session_id']
            record = metadata[session_id]
            group = grouped.setdefault(session_id, dict(
                session_id=session_id, title=record.get('title'),
                updated_at=record.get('updated_at'), updated_at_ms=record.get('updated_at_ms'),
                cwd=record.get('cwd'), derived=record.get('derived'),
                title_match=False, message_matches=0, snippets=[],
                read_args=['read', '--session', session_id],
            ))
            if hit.get('match_type') == 'title':
                group['title_match'] = True
            else:
                group['message_matches'] += 1
                if len(group['snippets']) < 3:
                    group['snippets'].append(hit)
        hits = list(grouped.values())
        base['result_unit'] = 'session'
        base['total_matched_sessions'] = len(hits)
    more_sessions = args.session_offset + len(selected) < len(sessions)
    base.update(
        page_info(len(hits), args.offset, args.limit),
        query=args.query,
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
                not errors and not store.warnings and not more_sessions
                and args.session_offset == 0 and args.message_offset == 0
                and all(not scan['has_more_messages'] and scan.get('source_complete') for scan in scans)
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


def default_root():
    if os.environ.get('TRAECLI_HOME'):
        return os.environ['TRAECLI_HOME']
    if os.environ.get('TRAE_HOME'):
        return str(Path(os.environ['TRAE_HOME']) / 'cli')
    return str(Path.home() / '.trae' / 'cli')


def parser():
    p = Parser(description='只读检索本机 TRAE CLI (traex / traecli) 历史；输出 JSON')
    p.add_argument('--root', default=default_root(), help='TRAECLI_HOME，默认 ~/.trae/cli')
    sub = p.add_subparsers(dest='command', required=True)
    sub.add_parser('doctor', help='诊断存储、迁移状态和缺失的 rollout')

    list_parser = sub.add_parser('list', help='列出会话元数据')
    for command in (list_parser,):
        command.add_argument('--offset', type=integer(0), default=0)
        command.add_argument('--limit', type=integer(1), default=20)

    read_parser = sub.add_parser('read', help='读取一个会话的用户与助手正文')
    read_parser.add_argument('--session', required=True, help='完整 ID 或唯一前缀')
    read_parser.add_argument('--offset', type=integer(0), default=0)
    read_parser.add_argument('--limit', type=integer(1), default=20)
    read_parser.add_argument('--head', type=integer(1))
    read_parser.add_argument('--tail', type=integer(1))
    read_parser.add_argument('--ordinal', type=integer(0), help='数据库 rollout_ordinal 或 JSONL 行号')
    read_parser.add_argument('--char-offset', type=integer(0), default=0)
    read_parser.add_argument('--max-chars', type=integer(1), default=6000)
    read_parser.add_argument('--commentary', action='store_true', help='包含助手过程消息')
    read_parser.add_argument('--source', choices=('auto', 'db', 'jsonl'), default='auto')

    search_parser = sub.add_parser('search', help='跨会话检索标题和正文')
    search_parser.add_argument('--query', required=True)
    search_parser.add_argument('--session', help='限定单个会话')
    search_parser.add_argument('--offset', type=integer(0), default=0)
    search_parser.add_argument('--limit', type=integer(1), default=20)
    search_parser.add_argument('--session-offset', type=integer(0), default=0)
    search_parser.add_argument('--max-sessions', type=integer(1), default=20)
    search_parser.add_argument('--message-offset', type=integer(0), default=0)
    search_parser.add_argument('--max-messages', type=integer(1), default=200)
    search_parser.add_argument('--max-chars', type=integer(1), default=400)
    search_parser.add_argument('--group-by-session', action='store_true')
    search_parser.add_argument('--commentary', action='store_true')
    search_parser.add_argument('--source', choices=('auto', 'db', 'jsonl'), default='auto')

    for command in (list_parser, search_parser):
        command.add_argument('--title')
        command.add_argument('--cwd')
        command.add_argument('--since', help='含下界，ISO 8601，必须带时区')
        command.add_argument('--until', help='不含上界，ISO 8601，必须带时区')
        command.add_argument('--include-archived', action='store_true')
        command.add_argument('--include-derived', action='store_true', help='包含 subagent/side 会话')
    return p


def main():
    try:
        args = parser().parse_args()
        if getattr(args, 'query', None) == '':
            raise HistoryError('--query must not be empty')
        output, code = run(args)
    except (HistoryError, sqlite3.Error, OSError, ValueError) as exc:
        output, code = dict(error=str(exc), warnings=[], complete=False), 2
    print(json.dumps(safe_output(output), ensure_ascii=False, indent=2))
    return code


if __name__ == '__main__':
    sys.exit(main())
