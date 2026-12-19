"""Backend unit tests for group chat multi-mentions and previous-target fallback."""
import json
from contextlib import closing, contextmanager
from pathlib import Path
import os
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QObject
from PySide6.QtTest import QTest

from app.controller import Controller
from app.group_chat import GroupChat
from app.storage import Store


class _BusFixture(QObject):
    def __init__(self, root: Path, agents: dict[str, dict]):
        super().__init__()
        self.root = root
        self.database = root / 'group.sqlite3'
        self.agents = dict(agents)
        self.outbox = {}
        self.b = type('BackendStub', (), {})()
        self.enqueued = []
        with self.connection() as db:
            db.execute('CREATE TABLE IF NOT EXISTS global_chat_messages (id INTEGER PRIMARY KEY AUTOINCREMENT, message TEXT NOT NULL)')

    @contextmanager
    def connection(self):
        with closing(sqlite3.connect(self.database)) as db:
            db.row_factory = sqlite3.Row
            with db:
                yield db

    def group_chat_store(self):
        return self

    @staticmethod
    def text(args, name, maximum, required=True):
        value = args.get(name, '')
        if not isinstance(value, str) or len(value) > maximum or (required and not value.strip()):
            raise ValueError(name + ' 无效或过长')
        return value.strip()

    def enqueue_group_message(self, member, message, sender, context):
        self.enqueued.append((member['targetId'], message, context))
        self.outbox[f"{message['id']}:{member['targetId']}"] = {'groupChat': True, 'target': member['targetId']}

    def changed(self, *, persist=False):
        pass


class GroupChatMentionsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory(prefix='umeko-group-mentions-')
        self.addCleanup(self.tmp.cleanup)
        self.bus = _BusFixture(Path(self.tmp.name), {
            'a': {'name': '研发甲'},
            'b': {'name': '复核乙'},
            'c': {'name': '资料丙'},
        })
        self.chat = GroupChat(self.bus)

    def test_first_message_without_mention_defaults_to_all_members(self):
        result = self.chat.send(self.bus, {'text': '大家好'}, poke=False)
        message = result['message']
        self.assertEqual(message['recipient'], 'all')
        self.assertEqual(message['recipients'], ['all'])
        self.assertEqual([target for target, _, _ in self.bus.enqueued], ['agent:a', 'agent:b', 'agent:c'])

    def test_multi_mention_delivers_to_all_selected_and_subsequent_message_inherits_them(self):
        first = self.chat.send(self.bus, {
            'recipients': ['agent:a', 'agent:b', 'agent:a'],
            'text': '请 @研发甲 和 @复核乙 一起看看',
        }, poke=False)['message']
        self.assertEqual(first['recipient'], 'agent:a')
        self.assertEqual(first['recipients'], ['agent:a', 'agent:b'])
        self.assertEqual([target for target, _, _ in self.bus.enqueued], ['agent:a', 'agent:b'])
        self.bus.enqueued.clear()

        # A poke must not overwrite the last user message's @ targets.
        self.chat.send(self.bus, {'recipient': 'agent:c'}, poke=True)
        self.bus.enqueued.clear()

        # Sending without explicit recipients inherits ['agent:a', 'agent:b'].
        followup = self.chat.send(self.bus, {'text': '补充一段上下文'}, poke=False)['message']
        self.assertEqual(followup['recipient'], 'agent:a')
        self.assertEqual(followup['recipients'], ['agent:a', 'agent:b'])
        self.assertEqual([target for target, _, _ in self.bus.enqueued], ['agent:a', 'agent:b'])

    def test_only_single_effective_user_target_is_eligible_for_history_mirror(self):
        a, b, c = ('agent:a', 'agent:b', 'agent:c')

        def check(args, expected, *, poke=False):
            self.bus.enqueued.clear()
            result = self.chat.send(self.bus, args, poke=poke)['message']
            self.assertEqual([(target, context['directUserMessage'])
                              for target, _, context in self.bus.enqueued], expected)
            return result

        check({'recipients': [a], 'text': 'Only A'}, [(a, True)])
        attachment = self.bus.root / 'inert.txt'
        attachment.write_text('fixture', encoding='utf-8')
        followup = check({'files': [attachment.as_uri()]}, [(a, True)])
        self.assertEqual(followup['recipients'], [a])
        self.assertEqual([file['name'] for file in followup['files']], ['inert.txt'])
        check({'recipient': b, 'text': 'Only B'}, [(b, True)])
        check({'recipients': [a, b], 'text': 'A and B'}, [(a, False), (b, False)])
        check({'recipients': [b, a], 'text': 'B and A'}, [(b, False), (a, False)])
        check({'text': 'Inherit both'}, [(b, False), (a, False)])
        check({'recipient': 'all', 'text': 'Broadcast'}, [(a, False), (b, False), (c, False)])
        check({'recipient': a}, [(a, False)], poke=True)
        self.bus.enqueued.clear()
        self.chat.enqueue({'targetId': b}, {'id': 999, 'author': a, 'recipient': b,
                          'files': [], 'poke': False}, {'invited': {a, b}, 'forwarded': True})
        self.assertFalse(self.bus.enqueued[0][2]['directUserMessage'])

    def test_removed_previous_targets_fall_back_gracefully_and_clear_resets_to_all(self):
        self.chat.send(self.bus, {'recipients': ['agent:a', 'agent:b'], 'text': '先看这里'}, poke=False)
        self.bus.enqueued.clear()
        del self.bus.agents['a']
        # Only 'agent:b' remains from previous targets -> inherit ['agent:b'].
        msg2 = self.chat.send(self.bus, {'text': '继续'}, poke=False)['message']
        self.assertEqual(msg2['recipients'], ['agent:b'])
        self.assertEqual([target for target, _, _ in self.bus.enqueued], ['agent:b'])
        self.bus.enqueued.clear()

        # Remove remaining previous target 'b' -> fall back to 'all' ('agent:c').
        del self.bus.agents['b']
        msg3 = self.chat.send(self.bus, {'text': '还有谁在'}, poke=False)['message']
        self.assertEqual(msg3['recipient'], 'all')
        self.assertEqual(msg3['recipients'], ['all'])
        self.assertEqual([target for target, _, _ in self.bus.enqueued], ['agent:c'])
        self.bus.enqueued.clear()

        # Clear history -> no previous user message -> defaults to 'all'.
        self.bus.agents['d'] = {'name': '测试丁'}
        self.chat.send(self.bus, {'recipients': ['agent:d'], 'text': '只发给丁'}, poke=False)
        self.chat.clear_history(self.bus)
        self.bus.enqueued.clear()
        msg4 = self.chat.send(self.bus, {'text': '清空后的第一条'}, poke=False)['message']
        self.assertEqual(msg4['recipient'], 'all')
        self.assertEqual(msg4['recipients'], ['all'])
        self.assertEqual([target for target, _, _ in self.bus.enqueued], ['agent:c', 'agent:d'])

    def test_mixed_all_and_member_normalizes_to_single_broadcast(self):
        msg = self.chat.send(self.bus, {
            'recipients': ['agent:a', 'all', 'agent:b'],
            'text': '同步给所有人',
        }, poke=False)['message']
        self.assertEqual(msg['recipient'], 'all')
        self.assertEqual(msg['recipients'], ['all'])
        self.assertEqual([target for target, _, _ in self.bus.enqueued], ['agent:a', 'agent:b', 'agent:c'])


class ColdBusyGroupSessionOpenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def test_opening_unopened_busy_group_session_loads_history_and_keeps_live_reply(self):
        root = Path(__file__).resolve().parents[1]
        with TemporaryDirectory(prefix='umeko-cold-group-open-') as folder:
            base = Path(folder)
            workspace = base / 'never-opened-dir'
            workspace.mkdir()
            profile = base / 'profile'
            session_id = '018faaaa-0000-7000-8000-000000000099'
            sessions_dir = profile / 'pi/sessions'
            sessions_dir.mkdir(parents=True, exist_ok=True)
            transcript = sessions_dir / f'2026-12-13T00-00-00Z_{session_id}.jsonl'
            rows = [
                {'type': 'session', 'id': session_id, 'version': 3, 'timestamp': '2026-12-13T00:00:00Z', 'cwd': str(workspace)},
                {'type': 'session_info', 'id': 'info-1', 'parentId': None, 'timestamp': '2026-12-13T00:00:00Z', 'name': '冷目录会话'},
                {'type': 'message', 'id': 'msg-u1', 'parentId': 'info-1', 'timestamp': '2026-12-13T00:00:01Z',
                 'message': {'role': 'user', 'content': '历史问题一', 'timestamp': 1}},
                {'type': 'message', 'id': 'msg-a1', 'parentId': 'msg-u1', 'timestamp': '2026-12-13T00:00:02Z',
                 'message': {'role': 'assistant', 'content': [{'type': 'text', 'text': '历史回答一'}], 'timestamp': 2}},
            ]
            transcript.write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows), encoding='utf-8')
            with patch.dict(os.environ, {'UMEKO_DATA_DIR': str(profile), 'PI_CODING_AGENT_DIR': str(base / 'agent')}):
                store = Store(profile)
                store.save_sessions([{
                    'id': session_id, 'file': str(transcript), 'workspace': str(workspace),
                    'title': '冷目录会话', 'model': '', 'provider': '',
                }])
                controller = Controller(root)
                try:
                    saved = next(row for row in controller._sessions if row['id'] == session_id)
                    # Simulate SessionGroup.drain creating a cold record and starting Pi in background.
                    record = controller._saved_pi_record(saved, read_transcript=False)
                    self.assertFalse(record.loaded)
                    controller._pool.touch(record, dirty=False)
                    record.phase = 'running'
                    record.action = 'widget-notify'
                    record.messages = [
                        {'role': 'assistant', 'text': '历史回答一', 'entryId': 'msg-a1', 'error': False},
                        {'role': 'assistant', 'text': '正在处理群聊任务…', 'error': False},
                    ]
                    self.assertTrue(record.busy)

                    # Opening this busy cold session via SessionPreview must load history AND keep the live reply.
                    ready = []
                    controller.sessionPreview.ready.connect(lambda tok, ok: ready.append((tok, ok)))
                    controller.sessionPreview.prepare(session_id, 1)
                    for _ in range(200):
                        if ready:
                            break
                        QTest.qWait(15)
                    self.assertEqual(ready, [(1, True)])
                    self.assertTrue(controller.sessionPreview.activate(1))
                    self.assertIs(controller._view, record)
                    self.assertTrue(record.loaded)
                    self.assertIsNotNone(record.transcript)
                    self.assertEqual(record.transcript.count, 2)
                    # Duplicate entryId 'msg-a1' was pruned; live streaming reply remains intact.
                    self.assertEqual(len(record.messages), 1)
                    self.assertEqual(record.messages[0]['text'], '正在处理群聊任务…')
                    # Combined model has 2 historical rows + 1 live streaming row -> NOT blank home page!
                    self.assertEqual(controller.messageCount, 3)
                finally:
                    controller.close()


if __name__ == '__main__':
    unittest.main()
