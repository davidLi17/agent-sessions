#!/usr/bin/env python3
"""Read Claude Code JSONL sessions locally; never writes history or caches."""
import argparse
import base64
import binascii
import datetime as dt
import json
import os
from pathlib import Path
import re
import sys

REDACTIONS = [
    re.compile(r'(?i)(bearer\s+)[A-Za-z0-9._~+/=-]{12,}'),
    re.compile(r'(?i)((?:api[_-]?key|access[_-]?token|refresh[_-]?token|authorization|password|cookie|client[_-]?secret)\s*[:=]\s*["\']?)[^\s"\',;}]{8,}'),
    re.compile(r'\beyJ[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b'),
]
IMAGE_REF = re.compile(r'\[Image #([0-9]+)\]')

def redact(text):
    for pattern in REDACTIONS:
        def repl(m):
            if m.lastindex:
                prefix = m.group(1)
                return prefix + '[REDACTED]'
            return '[REDACTED]'
        text = pattern.sub(repl, text)
    return text

def parse_time(value, date_end=False):
    if not value:
        return None
    if len(value) == 10:
        value += 'T00:00:00+08:00'
    x = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
    if x.tzinfo is None:
        x = x.replace(tzinfo=dt.timezone(dt.timedelta(hours=8)))
    return x.timestamp()

def timestamp(value):
    if not value:
        return None
    try:
        return dt.datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp()
    except (ValueError, TypeError, AttributeError):
        return None

def files(root, include_derived=False):
    projects = root / 'projects'
    if not projects.is_dir():
        raise ValueError(f'Claude projects directory not found: {projects}')
    for proj in sorted(projects.iterdir()):
        if not proj.is_dir():
            continue
        for f in sorted(proj.glob('*.jsonl')):
            if f.is_file():
                yield f, False
        if include_derived:
            for f in sorted(proj.glob('*/subagents/agent-*.jsonl')):
                if f.is_file():
                    yield f, True

def session_id(path, derived):
    return (path.parent.parent.name + '/' + path.stem) if derived else path.stem

def iter_records(path, warnings):
    try:
        with path.open('r', encoding='utf-8') as f:
            for number, line in enumerate(f, 1):
                try:
                    obj = json.loads(line)
                except (ValueError, UnicodeError):
                    warnings.append({'path': str(path), 'line': number, 'error': 'invalid_json'})
                    continue
                if isinstance(obj, dict):
                    yield number, obj
    except (OSError, UnicodeError) as exc:
        warnings.append({'path': str(path), 'error': type(exc).__name__, 'message': str(exc)})

def visible(obj, derived):
    typ = obj.get('type')
    if typ not in ('user', 'assistant') or obj.get('isMeta') or (obj.get('isSidechain') and not derived):
        return None
    msg = obj.get('message') or {}
    if not isinstance(msg, dict) or msg.get('role') not in ('user', 'assistant'):
        return None
    content = msg.get('content', '')
    parts, images = [], []
    if isinstance(content, str):
        parts.append(content)
    elif isinstance(content, list):
        for block in content:
            if not isinstance(block, dict):
                continue
            if block.get('type') == 'text' and isinstance(block.get('text'), str):
                parts.append(block['text'])
            elif block.get('type') == 'image':
                source = block.get('source') or {}
                images.append({'media_type': source.get('media_type'), 'source_type': source.get('type')})
    text = '\n'.join(parts).strip()
    if not text and not images:
        return None
    paste_ids = obj.get('imagePasteIds') or []
    if not isinstance(paste_ids, list):
        paste_ids = []
    return {'role': msg['role'], 'text': redact(text), 'images': images,
            'image_paste_ids': paste_ids, 'image_markers': IMAGE_REF.findall(text),
            'uuid': obj.get('uuid'), 'time': obj.get('timestamp'),
            'stop_reason': msg.get('stop_reason'), 'cwd': obj.get('cwd')}

def metadata(path, derived, warnings, want_messages=False):
    sid = session_id(path, derived)
    title, cwd, first, last, messages, count = None, None, None, None, [], 0
    for lineno, obj in iter_records(path, warnings):
        if obj.get('type') == 'custom-title' and isinstance(obj.get('customTitle'), str):
            title = redact(obj['customTitle'])
        m = visible(obj, derived)
        if not m:
            continue
        m['line'] = lineno
        m['message_index'] = count
        count += 1
        cwd = cwd or m.get('cwd')
        ts = timestamp(m.get('time'))
        if ts is not None:
            first = ts if first is None else min(first, ts)
            last = ts if last is None else max(last, ts)
        if not title and m['role'] == 'user' and m['text']:
            title = m['text'].replace('\n', ' ')[:120]
        if want_messages:
            messages.append(m)
    data = {'session_id': sid, 'source_path': str(path), 'workspace': cwd,
            'title': title, 'first_time': first, 'last_activity': last,
            'total_messages': count, 'derived': derived}
    return data, messages

class AmbiguousSession(ValueError):
    def __init__(self, candidates, total):
        super().__init__('Ambiguous session prefix: ' + ', '.join(c['session_id'] for c in candidates))
        self.details = dict(code='SESSION_AMBIGUOUS', candidates=candidates,
                            total_candidates=total, candidates_truncated=total > 10)


def file_mtime(item):
    try:
        return item[0].stat().st_mtime_ns
    except OSError:
        return 0


def select(root, session, derived):
    groups = {}
    for path, is_derived in files(root, derived):
        sid = session_id(path, is_derived)
        if sid.startswith(session):
            groups.setdefault(sid, []).append((path, is_derived))
    if session in groups:
        groups = {session: groups[session]}
    if not groups:
        raise ValueError('No matching session found in selected root')
    if len(groups) == 1:
        sources = next(iter(groups.values()))
        if len(sources) == 1:
            return sources[0]

    # Select by file age before scanning JSONL. Never open more than one file per ID.
    if len(groups) > 10:
        ids = sorted(groups, key=lambda sid: (-max(map(file_mtime, groups[sid])), sid))[:10]
    else:
        ids = sorted(groups)
    candidates = []
    for sid in ids:
        sources = groups[sid]
        row = dict(session_id=sid, title=None, last_activity=None, workspace=None)
        if len(sources) > 1:
            row.update(status='multiple_sources', source_count=len(sources),
                       source_dirs=[str(p.parent) for p, _ in sources])
        else:
            warnings = []
            try:
                meta, _ = metadata(*sources[0], warnings, want_messages=False)
                row.update(title=meta['title'] or None, last_activity=meta['last_activity'] or None,
                           workspace=meta['workspace'] or None)
                if not meta['total_messages']:
                    row['status'] = 'metadata_error' if warnings else 'missing_body'
            except (OSError, ValueError, TypeError, AttributeError, OverflowError):
                row['status'] = 'metadata_error'
        candidates.append(row)
    raise AmbiguousSession(candidates, len(groups))


def bounded(text, maximum, char_offset=0):
    part = text[char_offset:char_offset + maximum]
    end = char_offset + len(part)
    return {'text': part, 'char_offset': char_offset, 'original_chars': len(text),
            'truncated': end < len(text), 'next_char_offset': end if end < len(text) else None}

def fits(meta, args):
    if getattr(args, 'workspace', None) and args.workspace.casefold() not in (meta.get('workspace') or '').casefold() and args.workspace.casefold() not in meta['source_path'].casefold():
        return False
    if getattr(args, 'title', None) and args.title.casefold() not in (meta.get('title') or '').casefold():
        return False
    stamp = meta.get('last_activity')
    if getattr(args, 'since', None) and (stamp is None or stamp < parse_time(args.since)):
        return False
    if getattr(args, 'until', None) and (stamp is None or stamp >= parse_time(args.until)):
        return False
    return True

def run(args):
    root = Path(args.root).expanduser()
    if args.command == 'doctor':
        projects = root / 'projects'
        return {'root': str(root), 'projects_exists': projects.is_dir(), 'history_exists': (root/'history.jsonl').is_file(), 'python': sys.version.split()[0]}
    warnings = []
    if args.command == 'image':
        path, derived = select(root, args.session, args.include_derived)
        for number, obj in iter_records(path, warnings):
            if number != args.line:
                continue
            if not visible(obj, derived):
                raise ValueError('Selected line is not a visible user or assistant message')
            msg = obj.get('message') or {}
            content = msg.get('content') or []
            images = [b for b in content if isinstance(b, dict) and b.get('type') == 'image'] if isinstance(content, list) else []
            if args.index < 0 or args.index >= len(images):
                raise ValueError('Image index out of range for selected message')
            source = images[args.index].get('source') or {}
            encoded = source.get('data')
            if source.get('type') != 'base64' or not isinstance(encoded, str):
                raise ValueError('Image has no embedded base64 source')
            if len(encoded) > 28_000_000:
                raise ValueError('Embedded image exceeds 20 MB limit')
            try:
                data = base64.b64decode(encoded, validate=True)
            except (ValueError, binascii.Error):
                raise ValueError('Invalid embedded image data')
            if len(data) > 20_000_000:
                raise ValueError('Embedded image exceeds 20 MB limit')
            media = source.get('media_type')
            valid = ((media == 'image/png' and data.startswith(b'\x89PNG\r\n\x1a\n')) or
                     (media == 'image/jpeg' and data.startswith(b'\xff\xd8\xff')) or
                     (media == 'image/gif' and data.startswith((b'GIF87a', b'GIF89a'))) or
                     (media == 'image/webp' and data[:4] == b'RIFF' and data[8:12] == b'WEBP'))
            if not valid:
                raise ValueError('Unsupported image type or mismatched image bytes')
            output = Path(args.output).expanduser()
            with output.open('xb') as f:
                f.write(data)
            return {'source_path': str(path), 'line': number, 'index': args.index,
                    'output_path': str(output.resolve()), 'media_type': media, 'bytes': len(data),
                    'warnings': warnings}
        raise ValueError('Selected source line not found')
    if args.command == 'read':
        path, derived = select(root, args.session, args.include_derived)
        meta, messages = metadata(path, derived, warnings, True)
        if args.line is not None:
            chosen = [m for m in messages if m['line'] == args.line]
            if not chosen:
                raise ValueError('No visible message found at selected line')
        elif args.head is not None or args.tail is not None:
            n, t = args.head or 0, args.tail or 0
            idxs = sorted(set(range(min(n, len(messages)))) | set(range(max(0, len(messages)-t), len(messages))))
            chosen = [messages[i] for i in idxs]
        else:
            chosen = messages[args.offset:args.offset+args.limit]
        if args.char_offset and len(chosen) != 1:
            raise ValueError('--char-offset requires exactly one selected message, use --line')
        out = []
        for m in chosen:
            content = m.pop('text')
            out.append({**m, **bounded(content, args.max_chars, args.char_offset)})
        next_offset = None if args.line is not None or args.head is not None or args.tail is not None else min(args.offset+len(chosen),len(messages))
        return {'session': meta, 'messages': out, 'offset': args.offset,
                'next_offset': next_offset if next_offset is not None and next_offset < len(messages) else None,
                'warnings': warnings, 'complete_session_in_this_response': len(chosen)==len(messages) and all(not m['truncated'] and m['char_offset']==0 for m in out) and not warnings}
    metas = []
    if args.session:
        paths = [select(root, args.session, args.include_derived)]
    else:
        paths = list(files(root, args.include_derived))
    candidate_total = len(paths)
    search_next = None
    if args.command == 'search' and not args.session:
        paths.sort(key=file_mtime, reverse=True)
        start = args.session_offset
        paths = paths[start:start + args.max_sessions]
        search_next = start + len(paths) if start + len(paths) < candidate_total else None
    scanned = 0
    for path, derived in paths:
        meta, messages = metadata(path, derived, warnings, args.command == 'search')
        scanned += 1
        if not meta['total_messages'] or not fits(meta, args):
            continue
        if args.command == 'search':
            q = args.query.casefold()
            hits = [m for m in messages if q in m['text'].casefold()]
            if q not in (meta['title'] or '').casefold() and not hits:
                continue
            excerpts = []
            for m in hits[:3]:
                idx = m['text'].casefold().find(q)
                start = max(0, idx-args.max_chars//3)
                excerpt = m['text'][start:start+args.max_chars]
                excerpts.append({'line':m['line'], 'message_index':m['message_index'], 'role':m['role'], 'time':m['time'], 'excerpt':excerpt, 'excerpt_char_offset':start})
            meta.update({'title_match': q in (meta['title'] or '').casefold(), 'matching_messages':len(hits), 'excerpts':excerpts, 'read_args':{'session':meta['session_id']}})
        metas.append(meta)
    metas.sort(key=lambda x: (x.get('last_activity') or 0, x['session_id']), reverse=True)
    page = metas[args.offset:args.offset+args.limit]
    return {'results':page, 'offset':args.offset, 'next_offset':args.offset+len(page) if args.offset+len(page)<len(metas) else None,
            'total':len(metas), 'coverage':{'files_scanned':scanned, 'candidate_files':candidate_total, 'next_session_offset':search_next, 'scope':'selected root and derived sessions' if args.include_derived else 'selected root main sessions'},
            'warnings':warnings, 'partial':bool(warnings)}

def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='replace')
    p=argparse.ArgumentParser(description='Search and read local Claude Code sessions (read-only).')
    p.add_argument('--root', default=os.environ.get('CLAUDE_CONFIG_DIR') or '~/.claude')
    sp=p.add_subparsers(dest='command', required=True)
    sp.add_parser('doctor')
    image=sp.add_parser('image')
    image.add_argument('--session',required=True); image.add_argument('--line',type=int,required=True)
    image.add_argument('--index',type=int,default=0); image.add_argument('--output',required=True)
    image.add_argument('--include-derived',action='store_true')
    for command in ('list','search','read'):
        x=sp.add_parser(command)
        x.add_argument('--include-derived', action='store_true')
        x.add_argument('--session', required=(command=='read'))
        if command in ('list','search'):
            x.add_argument('--workspace');x.add_argument('--title');x.add_argument('--since');x.add_argument('--until')
            x.add_argument('--offset', type=int, default=0);x.add_argument('--limit',type=int,default=10)
        if command == 'search':
            x.add_argument('--query',required=True);x.add_argument('--max-chars',type=int,default=400)
            x.add_argument('--session-offset',type=int,default=0);x.add_argument('--max-sessions',type=int,default=20)
            x.add_argument('--group-by-session',action='store_true',help='Results are always grouped by session')
        if command == 'read':
            x.add_argument('--offset',type=int,default=0);x.add_argument('--limit',type=int,default=20)
            x.add_argument('--line',type=int);x.add_argument('--head',type=int);x.add_argument('--tail',type=int)
            x.add_argument('--char-offset',type=int,default=0);x.add_argument('--max-chars',type=int,default=6000)
    args=p.parse_args()
    for name in ('offset','limit','head','tail','char_offset','max_chars','session_offset','max_sessions'):
        val=getattr(args,name,None)
        if val is not None and (val<0 or (name in ('limit','max_chars','max_sessions') and val==0)):
            p.error(name+' must be nonnegative, and limit/max-chars must be positive')
    try:
        out=run(args)
        print(json.dumps(out,ensure_ascii=False))
        return 1 if out.get('partial') or out.get('warnings') else 0
    except (ValueError, OSError) as exc:
        print(json.dumps({'error': str(exc), **getattr(exc, 'details', {})}, ensure_ascii=False),file=sys.stderr)
        return 2

if __name__ == '__main__':
    sys.exit(main())
