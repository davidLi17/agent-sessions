"""Read-only adapters for Pi/OMP JSONL and Freehand transcript snapshots."""
import argparse
import datetime as dt
import json
import os
from pathlib import Path
import re
import sys


TZ = dt.timezone(dt.timedelta(hours=8))
EVENT_TYPE = re.compile(rb'^\s*\{\s*"type"\s*:\s*"([^"]+)"')
PI_TYPES = {b'session', b'title', b'title_change', b'session_info', b'message'}


def session_root(platform):
    default = Path.home() / f'.{platform}'
    if platform == 'freehand':
        return Path(os.environ.get('FREEHAND_HOME') or default).expanduser() / 'sessions'
    override = os.environ.get(f'{platform.upper()}_CODING_AGENT_DIR')
    return Path(override or default / 'agent').expanduser() / 'sessions'


def paths(platform, root):
    if platform == 'freehand':
        return root.glob('*/session.json')
    # Only session files, not nested sidecars (logs, attachments, etc.).
    return (p for pattern in ('*.jsonl', '*/*.jsonl') for p in root.glob(pattern))


def read_json(path):
    with path.open(encoding='utf-8') as stream:
        return json.load(stream)


def read_object(path):
    value = read_json(path)
    if not isinstance(value, dict):
        raise ValueError('expected a JSON object')
    return value


def events(stream, warnings):
    for number, line in enumerate(stream, 1):
        match = EVENT_TYPE.match(line)
        if (match and match[1] not in PI_TYPES) or not line.strip():
            continue
        try:
            event = json.loads(line)
            if isinstance(event, dict):
                yield event
            else:
                warnings.append(f'Expected an object at line {number}')
        except (ValueError, UnicodeError):
            warnings.append(f'Invalid JSON at line {number}')


def header(stream, warnings):
    rows = events(stream, warnings)
    title = None
    for row in rows:
        if row.get('type') == 'session' and row.get('id'):
            return row, title, rows
        if row.get('type') != 'title':
            break
        title = row.get('title') or title
    raise ValueError('missing session header')


def message(row, time, messages):
    if not isinstance(row, dict) or row.get('role') not in ('user', 'assistant'):
        return
    content = row.get('content')
    if isinstance(content, list):
        content = '\n'.join(part['text'] for part in content if isinstance(part, dict)
                            and part.get('type') in ('text', 'input_text', 'output_text')
                            and isinstance(part.get('text'), str))
    if isinstance(content, str) and content.strip():
        messages.append(dict(index=len(messages), role=row['role'], text=content.strip(),
                             time=row.get('timestamp') or time))


def matches(meta, args):
    workspace = getattr(args, 'workspace', None)
    if workspace and workspace.casefold() not in (meta['workspace'] or '').casefold():
        return False
    activity = meta['last_activity']
    return ((not getattr(args, 'since', None) or activity >= date(args.since))
            and (not getattr(args, 'until', None) or activity <= date(args.until)))


def date(value):
    parsed = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=TZ)


def activity_time(platform, path):
    if platform == 'freehand':
        return max(mtime(p) for p in (path, path.with_name('transcript.json'), path.with_name('messages.json')))
    return mtime(path)


def load(platform, path, args, *, identity_only=False):
    warnings, messages = [], []
    if platform == 'freehand':
        row = read_object(path)
        if identity_only:
            return row.get('id')
        transcript = path.with_name('transcript.json')
        activity = activity_time(platform, path)
        meta = dict(session_id=row['id'], workspace=row.get('cwd') or row.get('project'),
                    last_activity=dt.datetime.fromtimestamp(activity, TZ), source_path=str(transcript))
        if not matches(meta, args):
            return None
        try:
            data = read_json(transcript)
            items = data.get('items') if isinstance(data, dict) else data
            if not isinstance(items, list):
                raise ValueError('expected transcript items')
        except FileNotFoundError:
            items = []
            meta['source_path'] = str(path)
            if path.with_name('messages.json').exists():
                warnings.append('Transcript is missing; message history may be incomplete')
        for item in items:
            if isinstance(item, dict) and item.get('type') in (None, 'message'):
                message(item, None, messages)
        title = row.get('title')
    else:
        with path.open('rb') as stream:
            row, title, rows = header(stream, warnings)
            if identity_only:
                return row['id']
            meta = dict(session_id=row['id'], workspace=row.get('cwd'), source_path=str(path),
                        last_activity=dt.datetime.fromtimestamp(os.fstat(stream.fileno()).st_mtime, TZ))
            if not matches(meta, args):
                return None
            for event in rows:
                kind = event.get('type')
                if kind == 'message':
                    message(event.get('message'), event.get('timestamp'), messages)
                elif kind in ('title', 'title_change', 'session_info'):
                    title = event.get('title') or event.get('name') or title
    if not isinstance(title, str) or not title.strip():
        first_user = next((m['text'] for m in messages if m['role'] == 'user'), '')
        if platform == 'freehand' and first_user.startswith('<context>'):
            first_user = first_user.split('</context>', 1)[-1]
        title = ' '.join(first_user.split())[:120] or None
    meta.update(title=title, total_messages=len(messages), last_activity=meta['last_activity'].isoformat())
    return meta, messages, warnings


def clip(row, maximum, offset=0):
    text = row['text']
    end = offset + maximum
    more = end < len(text)
    return dict(row, text=text[offset:end], original_chars=len(text), char_offset=offset,
                has_more_chars=more, next_char_offset=end if more else None)


def snippet(row, folded_position, maximum):
    # Map the match back to source characters (e.g. casefold expands ß to ss).
    if folded_position < maximum // 2:
        return clip(row, maximum)
    position = 0
    for position, char in enumerate(row['text']):
        folded_position -= len(char.casefold())
        if folded_position < 0:
            break
    return clip(row, maximum, max(0, position - maximum // 3))


def dispatch(platform, args):
    root = session_root(platform)
    if args.command == 'doctor':
        return {'root': str(root)} if root.is_dir() else {'error': f'Session directory not found: {root}'}
    if args.command == 'read':
        exact, prefixes = [], []
        for path in paths(platform, root):
            try:
                sid = load(platform, path, args, identity_only=True)
            except (OSError, ValueError, KeyError):
                continue
            if not isinstance(sid, str):
                continue
            if sid.casefold() == args.session.casefold():
                exact.append((sid, path))
            elif sid.casefold().startswith(args.session.casefold()):
                prefixes.append((sid, path))
        candidates = exact or prefixes
        if not candidates:
            return {'error': f'Session not found: {args.session}'}
        if len(candidates) > 1:
            return {'error': f'Ambiguous session prefix: {args.session}',
                    'candidates': [sid for sid, _ in sorted(candidates)]}
        meta, messages, warnings = load(platform, candidates[0][1], args)
        if args.head is not None or args.tail is not None:
            positions = sorted(set(range(min(args.head or 0, len(messages)))) |
                               set(range(max(0, len(messages) - (args.tail or 0)), len(messages))))
            page = [messages[i] for i in positions]
        else:
            page = messages[args.offset:args.offset + args.limit]
        return dict(session=meta, messages=[clip(m, args.max_chars, args.char_offset) for m in page],
                    partial=bool(warnings), warnings=warnings)

    results, warnings = [], []
    files = paths(platform, root)
    if args.command == 'search' and args.recent_only:
        files = sorted(files, key=lambda path: activity_time(platform, path), reverse=True)[:100]
    for path in files:
        try:
            loaded = load(platform, path, args)
        except (OSError, ValueError, KeyError) as err:
            warnings.append(f'{path}: {err}')
            continue
        if loaded is None:
            continue
        meta, messages, issues = loaded
        warnings.extend(f'{path}: {issue}' for issue in issues)
        title = (meta['title'] or '').casefold()
        if args.title and args.title.casefold() not in title:
            continue
        if args.command == 'search':
            query = args.query.casefold()
            hits = [(m, pos) for m in messages if (pos := m['text'].casefold().find(query)) >= 0]
            title_match = query in title
            if not (hits or title_match):
                continue
            meta.update(title_match=title_match, message_matches=len(hits),
                        snippets=[snippet(m, pos, args.max_chars) for m, pos in hits[:3]])
        results.append(meta)
    results.sort(key=lambda m: (date(m['last_activity']), m['session_id']), reverse=True)
    return dict(root=str(root), total=len(results), results=results[:args.limit],
                warnings=warnings[:20], partial=bool(warnings))


def mtime(path):
    try:
        return path.stat().st_mtime
    except OSError:
        return 0


def main(platform):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('doctor')
    for name in ('list', 'search', 'read'):
        p = sub.add_parser(name)
        p.add_argument('--limit', type=int, default=20)
        if name != 'read':
            for flag in ('title', 'workspace', 'since', 'until'):
                p.add_argument('--' + flag)
        if name != 'list':
            p.add_argument('--max-chars', type=int, default=4000)
        if name == 'search':
            p.add_argument('--query', required=True)
            p.add_argument('--group-by-session', action='store_true')
            p.add_argument('--recent-only', action='store_true')
        if name == 'read':
            p.add_argument('--session', required=True)
            p.add_argument('--offset', type=int, default=0)
            p.add_argument('--head', type=int)
            p.add_argument('--tail', type=int)
            p.add_argument('--char-offset', type=int, default=0)
    args = parser.parse_args()
    try:
        result = dispatch(platform, args)
    except (OSError, ValueError, KeyError) as err:
        result = {'error': str(err)}
    print(json.dumps(result))
    return 2 if 'error' in result else int(bool(result.get('partial')))
