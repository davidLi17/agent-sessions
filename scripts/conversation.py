"""Deterministic sections over normalized user/assistant messages. No I/O."""
import re
import json


_TAG = re.compile(r'''<(/?)([A-Za-z_][\w:.-]*)(?:\s+(?:[^<>"']|"[^"]*"|'[^']*')*)?\s*/?>''')
_CONTINUATION = 'This session is being continued from a previous conversation'
_SUPERVISION = re.compile(r'^📋\s*督办\s*[：:]?\s*')


def leading_block(text):
    """Find one leading paired tag block, including nested blocks of the same name."""
    opening = _TAG.match(text)
    if opening is None or opening[1]:
        return None
    name = opening[2]
    if opening[0].endswith('/>'):
        return name, opening[0], '', opening.end()
    depth = 1
    for tag in _TAG.finditer(text, opening.end()):
        if tag[2] != name:
            continue
        if tag[1]:
            depth -= 1
        elif not tag[0].endswith('/>'):
            depth += 1
        if depth == 0:
            return name, opening[0], text[opening.end():tag.start()], tag.end()
    return None


def user_preview(text):
    """Strip leading injected blocks for the directory only; retain the original body."""
    remaining = text.lstrip()
    command, supervision, continuation = None, False, False
    while (block := leading_block(remaining)) is not None:
        name, opening, body, end = block
        if name == 'command-name':
            match = re.match(r'/[^\s<>]+', body.strip())
            if match:
                command = match[0]
        if name == 'persona-context':
            supervision |= bool(re.search(r'''\bkind\s*=\s*["']supervision["']''', opening))
            try:
                metadata = json.loads(body)
                supervision |= isinstance(metadata, dict) and metadata.get('kind') == 'supervision'
            except ValueError:
                pass
        continuation |= body.lstrip().startswith(_CONTINUATION)
        remaining = remaining[end:].lstrip()
    if supervision or _SUPERVISION.match(remaining):
        sentence = _SUPERVISION.sub('', remaining)
        sentence = re.split(r'(?<=[。！？])|(?<=[.!?])\s+|[\r\n]', sentence, maxsplit=1)[0]
        return ('[督办消息]' + (' ' + ' '.join(sentence.split()) if sentence.strip() else ''))[:60]
    if remaining.startswith(_CONTINUATION) or not remaining and continuation:
        return '[压缩续接]'
    slash = re.match(r'/[^\s<>]+', remaining)
    if slash or not remaining and command:
        return f'[命令 {slash[0] if slash else command}]'[:60]
    return ' '.join(remaining.split())[:60] if remaining else '[系统注入]'


def make_sections(messages):
    directory = []
    number = 0
    current = None
    for position, message in enumerate(messages):
        if message['role'] == 'user':
            number += 1
            current = None
        if current is None:
            current = dict(section=number, preview=(user_preview(message['text'])
                           if message['role'] == 'user' else '(首次提问前的助手回复)'),
                           time=message.get('time'), assistant_chars=0,
                           start_position=position, end_position=position, message_count=0)
            directory.append(current)
        message.update(position=position, section=number)
        current['end_position'] = position
        current['message_count'] += 1
        if message['role'] == 'assistant':
            current['assistant_chars'] += len(message['text'])
    return directory


def select_sections(value, directory):
    """Return ascending distinct section numbers; reject malformed or absent ones."""
    if not value or not re.fullmatch(r'\d+(?:-\d+)?(?:,\d+(?:-\d+)?)*', value):
        raise ValueError('Use --section 3, --section 3,7 or --section 3-5')
    available = {row['section'] for row in directory}
    chosen = set()
    for part in value.split(','):
        bounds = list(map(int, part.split('-')))
        start, end = bounds[0], bounds[-1]
        if end < start:
            raise ValueError('Section range must be ascending')
        # Check before constructing a possibly enormous range.
        if start not in available or end not in available:
            raise IndexError(f'Section {part} is out of range')
        chosen.update(range(start, end + 1))
    if not chosen <= available:
        raise IndexError('Section is out of range')
    return sorted(chosen)


def unread_ranges(total, positions):
    read = set(positions)
    ranges = []
    for position in range(total):
        if position in read:
            continue
        if ranges and ranges[-1]['end'] == position - 1:
            ranges[-1]['end'] = position
        else:
            ranges.append(dict(start=position, end=position))
    return ranges


def markdown(messages):
    lines = ['# 会话记录', '']
    previous = None
    for message in messages:
        if message['section'] != previous:
            previous = message['section']
            lines.extend([f'## 第 {previous} 节', ''])
        role = '用户' if message['role'] == 'user' else '助手'
        lines.extend([f'### {role}', '', message['text'], ''])
    return '\n'.join(lines)
