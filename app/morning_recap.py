"""Local-only, bounded lookback over normal Coding and Cowork conversations."""
from datetime import datetime, timedelta, timezone
import json
import re
from pathlib import Path


def snapshot(backend):
    meta = backend.store.data.get('sessionMeta', {})
    rows = []
    for session in getattr(backend, '_sessions', ()):
        sid = session.get('id')
        flags = meta.get(sid, {})
        if (not sid or not session.get('file') or session.get('globalAgent') or session.get('archived')
                or flags.get('archived') or flags.get('pluginSession') or flags.get('globalAgent')):
            continue
        rows.append((sid, session['file'], (session.get('title') or '')[:100],
                     bool(session.get('cowork'))))
        if len(rows) >= 512:
            break
    return rows


def _date(value):
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / 1000, timezone.utc).astimezone()
    return datetime.fromisoformat(value.replace('Z', '+00:00')).astimezone()


def _excerpt(content):
    if isinstance(content, list):
        content = ' '.join(str(block.get('text', '')) for block in content
                           if isinstance(block, dict) and block.get('type') == 'text')
    return ' '.join(content.split())[:180] if isinstance(content, str) else ''


# Deliberately extractive: a turn only contributes outcomes or next steps it
# actually reports. A title, a question, and a missing reply prove no outcome.
_LABEL = re.compile(
    r'^(?P<label>已完成(?:事项)?|完成情况|已验证|验证结果|交付结果|做了什么|'
    r'待跟进(?:事项)?|待办(?:事项)?|尚待|尚未完成|下一步|剩余(?:工作|事项)|'
    r'completed(?: work)?|what was done|verified|results|'
    r'follow[ -]?ups?|next steps?|remaining(?: work)?|pending(?: tasks)?)'
    r'(?:\s*[:：]\s*|\s*$)', re.I)
_PENDING = re.compile(r'^(?:待跟进|待办|尚待|尚未|下一步|剩余|follow|next|remaining|pending)', re.I)
_ASSERTED = re.compile(
    r'^(?:我(?:已经|已)|(?:已经|已)(?:完成|修复|实现|新增|更新|验证|提交|生成|测试|复测|合入|整理|排查|确认)|'
    r'I(?:\x27ve| have)? (?:completed|fixed|implemented|added|updated|verified|submitted|generated|tested|merged|reviewed)\b)', re.I)
_UNCERTAIN = re.compile(r'^(?:无(?:[。.!！]|$)|无待|暂无|没有待|未记录|无需|不需要|none\b|nothing\b|n/a\b|no (?:follow|pending|remaining))', re.I)
_QUESTION = re.compile(r'[？?]$')
_FENCE = re.compile(r'^\s{0,3}(`{3,}|~{3,})')
_BULLET = re.compile(r'^\s*(?:[-*+•]\s+|\d+[.)、]\s*)')
_RESOLVED = re.compile(r'^(?:我(?:已经|已)|(?:已经|已)(?:完成|修复|实现|新增|更新|验证|提交|生成|测试|复测|合入|整理|排查|确认)|I(?:\x27ve| have)? (?:completed|fixed|implemented|added|updated|verified|submitted|generated|tested|merged|reviewed)\s+)', re.I)


def _observations(content):
    """Extract bounded text from a final reply, excluding quotes, code and questions."""
    if isinstance(content, list):
        content = '\n'.join(block['text'] for block in content if isinstance(block, dict)
                            and block.get('type') == 'text' and isinstance(block.get('text'), str))
    if not isinstance(content, str):
        return
    section = None
    fence = None
    for raw in content[:12000].splitlines():
        mark = _FENCE.match(raw)
        if mark:
            symbol = mark[1][0]
            if fence is None:
                fence = symbol
            elif symbol == fence:
                fence = None
            continue
        if fence or raw.startswith(('    ', '\t')) or raw.lstrip().startswith('>'):
            continue
        line = raw.strip()
        if not line:
            continue
        heading = re.match(r'^#{1,6}\s+', line)
        bullet = _BULLET.match(line)
        line = (_BULLET.sub('', re.sub(r'^#{1,6}\s+', '', line))
                .replace('**', '').replace('__', '').strip())
        label = _LABEL.match(line)
        if label:
            section = 'followUps' if _PENDING.match(label['label']) else 'outcomes'
            line = line[label.end():].strip()
            key = section
        elif heading:
            section = None
            continue
        elif _ASSERTED.match(line):
            key = 'outcomes'
        elif section and bullet:
            key = section
        else:
            section = None
            continue
        if not line or _UNCERTAIN.match(line) or _QUESTION.search(line):
            continue
        # Keep the source sentence as evidence without flattening a whole reply.
        line = re.split(r'(?<=[。！？.!])\s+(?=\S)|(?<=[。！？])(?=\S)', line, maxsplit=1)[0]
        if len(line) > 155:
            line = line[:154].rstrip() + '…'
        if line.strip(' .。'):
            yield key, line


def _evidence_key(text):
    return _RESOLVED.sub('', text).strip(' .。:：').casefold()



def review(rows, now, cancel):
    day = now.date() - timedelta(days=1)
    candidates = []
    for row in rows:
        if cancel.is_set():
            break
        try:
            path = Path(row[1])
            if path.suffix.lower() != '.jsonl' or not path.is_file():
                continue
            stat = path.stat()
            if datetime.fromtimestamp(stat.st_mtime).date() >= day:
                candidates.append((stat.st_mtime, stat.st_size, row))
        except (OSError, ValueError):
            continue
    entries = []
    for _, size, (sid, filename, title, cowork) in sorted(candidates, reverse=True)[:64]:
        if cancel.is_set():
            break
        try:
            with open(filename, 'rb') as stream:
                stream.seek(max(0, size - 256 * 1024))
                lines = stream.read(256 * 1024).splitlines()
        except OSError:
            continue
        latest, last_reply, turns = None, '', 0
        evidence = {"outcomes": [], "followUps": []}
        # A later, exact-matching report supersedes an earlier pending entry.
        seen = set()
        for line in reversed(lines):
            try:
                event = json.loads(line)
                if event.get('type') != 'message':
                    continue
                msg = event['message']
                when = _date(event.get('timestamp') or msg.get('timestamp'))
                if when.date() != day or msg.get('role') not in ('user', 'assistant'):
                    continue
                if msg['role'] == 'assistant':
                    if msg.get('stopReason') in ('error', 'aborted', 'toolUse'):
                        continue
                    content = msg.get('content')
                    last_reply = last_reply or _excerpt(content)
                    for key, item in _observations(content):
                        identity = _evidence_key(item)
                        if identity and identity not in seen:
                            seen.add(identity)
                            if len(evidence[key]) < 3:
                                evidence[key].append(item)
                else:
                    turns += 1
                latest = max(latest or when, when)
            except (AttributeError, TypeError, ValueError, OverflowError, OSError, KeyError, RecursionError):
                continue
        if latest:
            entries.append((latest.timestamp(), dict(id=sid, title=title or 'Untitled',
                            cowork=cowork, time=latest.strftime('%H:%M'), turns=turns,
                            excerpt=last_reply, **evidence)))
    return [item for _, item in sorted(entries, key=lambda pair: pair[0], reverse=True)[:12]]
