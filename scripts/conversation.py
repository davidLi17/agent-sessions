"""Deterministic sections over normalized user/assistant messages. No I/O."""
import re
import json


_TAG = re.compile(r'''<(/?)([A-Za-z_][\w:.-]*)(?:\s+(?:[^<>"']|"[^"]*"|'[^']*')*)?\s*/?>''')
_CONTINUATION = 'This session is being continued from a previous conversation'
_INJECTED_TAGS = frozenset({
    'persona-context', 'system-reminder', 'local-command-caveat',
    'local-command-stdout', 'local-command-stderr', 'command-name',
    'command-message', 'command-args', 'persona-supervision',
})
_SUPERVISION = re.compile(r'^📋\s*督办\s*[：:]?\s*')


def block_ranges(text):
    """Match each opening tag once; unpaired HTML tags have no range."""
    ranges, pending = {}, {}
    for tag in _TAG.finditer(text):
        name = tag[2]
        if tag[1]:
            stack = pending.get(name)
            if stack:
                opening = stack.pop()
                ranges[opening.start()] = (name, opening[0], opening.end(), tag.start(), tag.end())
        elif tag[0].endswith('/>'):
            ranges[tag.start()] = (name, tag[0], tag.end(), tag.end(), tag.end())
        else:
            pending.setdefault(name, []).append(tag)
    return ranges


def leading_block(text, start=0, *, ranges=None):
    """Find one leading paired tag block, including nested blocks of the same name."""
    if ranges is not None:
        block = ranges.get(start)
        if block is None:
            return None
        name, opening, body_start, body_end, end = block
        return name, opening, text[body_start:body_end], end
    opening = _TAG.match(text, start)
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


def attribute(opening, name):
    match = re.search(r"\s" + re.escape(name) + r"\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s/>]+))", opening)
    return next((value for value in match.groups() if value is not None), '') if match else ''


def forwarded_blocks(text):
    """Retain forwarded material even when it is nested in a system wrapper."""
    if '<persona-context' not in text:
        return []
    ranges = block_ranges(text)
    blocks, position = [], 0
    while (tag := _TAG.search(text, position)) is not None:
        position = tag.end()
        if tag[1] or tag[2] != 'persona-context' or attribute(tag[0], 'kind') != 'forward':
            continue
        block = leading_block(text, tag.start(), ranges=ranges)
        if block is not None:
            blocks.append(text[tag.start():block[3]])
            position = block[3]
    return blocks


def strip_injected(text):
    """Remove known system blocks at line starts; protect code and user markup."""
    parts, position, line_start = [], 0, 0
    hints = dict(command=None, supervision=False, continuation=False, removed=False)
    if not any('<' + name in text for name in _INJECTED_TAGS):
        return text, hints
    ranges = block_ranges(text)
    while position < len(text):
        end = position + 1
        at_head = False
        if text[position] in ('<', '`', '~'):
            prefix = text[line_start:position]
            at_head = not prefix.strip() and len(prefix.expandtabs(4)) <= 3
        if text[position] in ('`', '~'):
            run = re.match(r'`+|~+', text[position:])[0]
            if at_head and len(run) >= 3:
                opening_end = text.find('\n', position)
                closing = (re.compile(r'(?m)^[ \t]{0,3}' + re.escape(run[0]) + '{' + str(len(run)) + r',}[ \t]*(?:\r?\n|$)')
                           .search(text, opening_end + 1)) if opening_end >= 0 else None
                end = closing.end() if closing else len(text)
            elif run[0] == '`':
                closing = re.compile(r'(?<!`)`{' + str(len(run)) + r'}(?!`)').search(text, position + len(run))
                end = closing.end() if closing else position + len(run)
        elif text[position] == '<':
            block = leading_block(text, position, ranges=ranges)
            if block is not None:
                name, opening, body, end = block
                injected = at_head and name in _INJECTED_TAGS and not (name == 'persona-context' and attribute(opening, 'kind') == 'forward')
                if injected:
                    hints['removed'] = True
                    if name == 'command-name':
                        match = re.match(r'/[^\s<>]+', body.strip())
                        if match:
                            hints['command'] = match[0]
                    if name == 'persona-context':
                        hints['supervision'] |= attribute(opening, 'kind') == 'supervision'
                        try:
                            metadata = json.loads(body)
                            hints['supervision'] |= isinstance(metadata, dict) and metadata.get('kind') == 'supervision'
                        except ValueError:
                            pass
                    hints['continuation'] |= body.lstrip().startswith(_CONTINUATION)
                    forwarded = forwarded_blocks(body)
                    if forwarded:
                        parts.append('\n'.join(forwarded) + '\n')
                    # An adjacent system block is still at the logical start of the line.
                    position = line_start = end
                    continue
        parts.append(text[position:end])
        last_newline = text.rfind('\n', position, end)
        if last_newline >= 0:
            line_start = last_newline + 1
        position = end
    cleaned = ''.join(parts).strip('\r\n') if hints['removed'] else text
    return cleaned, hints


def preview_text(text, hints):
    remaining = text.lstrip()
    if hints['supervision'] or _SUPERVISION.match(remaining):
        sentence = _SUPERVISION.sub('', remaining)
        sentence = re.split(r'(?<=[。！？])|(?<=[.!?])\s+|[\r\n]', sentence, maxsplit=1)[0]
        return ('[督办消息]' + (' ' + ' '.join(sentence.split()) if sentence.strip() else ''))[:60]
    if remaining.startswith(_CONTINUATION) or not remaining and hints['continuation']:
        return '[压缩续接]'
    slash = re.match(r'/[^\s<>]+', remaining)
    if slash or not remaining and hints['command']:
        return f"[命令 {slash[0] if slash else hints['command']}]"[:60]
    block = leading_block(remaining) if remaining.startswith('<persona-context') else None
    if block and block[0] == 'persona-context' and attribute(block[1], 'kind') == 'forward':
        return ('[转发原文] ' + ' '.join(block[2].split()))[:60]
    return ' '.join(remaining.split())[:60] if remaining else '[系统注入]'


def body_and_preview(text):
    """Prepare both views from one scan of the original body."""
    cleaned, hints = strip_injected(text)
    preview = preview_text(cleaned, hints)
    body = preview if hints['removed'] and not cleaned.strip() else cleaned
    return body, preview


def clean_body(text):
    return body_and_preview(text)[0]


def user_preview(text):
    """Use the same injection recognition as read/export, preserving forwarded material."""
    return body_and_preview(text)[1]


def make_sections(messages, previews=None):
    directory = []
    number = 0
    current = None
    for position, message in enumerate(messages):
        if message['role'] == 'user':
            number += 1
            current = None
        if current is None:
            current = dict(section=number, preview=((previews[position] if previews is not None else user_preview(message['text']))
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
