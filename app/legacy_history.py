"""Read display snapshots written by the retired conversation backend."""

import json
import re


def is_history_only(session):
    return isinstance(session, dict) and session.get('backend') == 'dsh'


def read_history(directory, session_id):
    if not isinstance(session_id, str) or not re.fullmatch(r'dsh-[A-Za-z0-9]+', session_id):
        raise ValueError('会话编号无效')
    root = directory.resolve()
    transcripts = root / 'dsh' / 'transcripts'
    path = transcripts / (session_id + '.json')
    if path.resolve() != path:
        raise ValueError('会话文件不在本地历史目录')
    snapshot = json.loads(path.read_text(encoding='utf-8', errors='replace'))
    if not isinstance(snapshot, dict):
        raise ValueError('会话记录格式无效')
    messages = snapshot.get('messages')
    if not isinstance(messages, list):
        raise ValueError('会话记录格式无效')
    messages = [row for row in messages if isinstance(row, dict)]
    for row in messages:
        if row.get('customType') == 'umeko-dsh-interruption':
            row.update(customType='umeko-interruption', text='已停止上一条请求')
    return messages
