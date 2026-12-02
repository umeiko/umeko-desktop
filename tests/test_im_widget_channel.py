from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from app.global_agents import GlobalAgents
from app.im_widget_channel import ImWidgetChannel, OPERATIONS
from app.pi_sessions import SessionState


class AgentService:
    text = staticmethod(GlobalAgents.text)

    def __init__(self):
        self.agents = {'release': {'name': 'Release'}, 'operations': {'name': 'Operations'}}
        self.records = {key: SessionState(global_agent=key) for key in self.agents}
        self.member_sessions = {}
        self.group_chat = SimpleNamespace(active={})
        self.outbox = {}
        self.channel = ImWidgetChannel(self)
        self.im_channel = self.channel
        self.pet_assistant_id = ''
        self.active = True
        self.started = []
        self.b = SimpleNamespace(_pool=SimpleNamespace(write=Mock(), retire=Mock(), records={}, protected=lambda record: record.busy))
        self.m = SimpleNamespace(workers={'welink-cli': {'ready': True}}, enabled=lambda _: True, send=Mock())

    def record(self, identifier):
        return self.records[identifier.removeprefix('agent:')]

    def ensure(self, identifier):
        return self.records[identifier]

    running_count = GlobalAgents.running_count

    def start_direct_turn(self, record, text, *, im_turn=''):
        record.phase = 'running'
        self.started.append((record, text))
        record.ready = True

    def retire_turn(self, record):
        record.phase = 'idle'
        self.channel.interrupted(record)


class ImWidgetChannelTests(unittest.TestCase):
    def setUp(self):
        self.service = AgentService()
        self.channel = self.service.channel
        self.operations = {action: name for name, action in OPERATIONS.items() if not name.startswith('im.')}

    def request(self, action, **arguments):
        return self.channel.request(self.operations[action], arguments)

    def request_channel(self, action, **arguments):
        return self.channel.request('im.' + action, arguments)

    def start(self, digit, agent):
        return self.request('start', id=digit * 32, agent=agent, text='Question', sender='Member', group=agent)

    def test_ids_follow_the_original_turn_and_return_only_the_final_reply(self):
        self.assertEqual(self.start('a', 'release')['state'], 'running')
        self.assertEqual(self.start('b', 'release')['state'], 'busy')
        self.assertEqual(self.start('a', 'operations')['state'], 'running')
        self.assertEqual(self.start('b', 'operations')['state'], 'running')
        self.assertEqual(len(self.service.started), 2)
        first, second = self.service.records.values()
        self.channel.observe(first, {'type': 'message', 'role': 'assistant', 'text': 'Planning', 'stopReason': 'toolUse'})
        self.channel.observe(second, {'type': 'message', 'role': 'assistant', 'text': 'Second reply', 'stopReason': 'stop'})
        self.channel.observe(first, {'type': 'message', 'role': 'assistant', 'text': 'First reply', 'stopReason': 'stop'})
        self.assertEqual(self.request('status', id='a' * 32)['reply'], '')
        self.channel.observe(second, {'type': 'done'})
        self.channel.observe(first, {'type': 'done'})
        self.assertEqual(self.request('status', id='a' * 32)['reply'], 'First reply')
        self.assertEqual(self.start('b', 'release')['reply'], 'Second reply')
        self.assertEqual(len(self.service.started), 2)

    def test_cancel_and_stop_settle_while_late_events_cannot_publish(self):
        self.start('a', 'release')
        self.start('b', 'operations')
        self.assertEqual(self.request('cancel', id='a' * 32)['state'], 'cancelled')
        self.assertEqual(self.request('status', id='b' * 32)['state'], 'running')
        self.channel.stop()
        record = self.service.records['operations']
        self.channel.observe(record, {'type': 'message', 'role': 'assistant', 'text': 'Late reply'})
        self.channel.observe(record, {'type': 'done'})
        result = self.request('status', id='b' * 32)
        self.assertEqual((result['state'], result['reply']), ('cancelled', ''))
        self.assertFalse(self.channel.active)

    def test_interactive_turn_steers_and_acknowledges_separate_tool_sends(self):
        identifier = 'a' * 32
        stamp = '2026-12-01T15:00:00+08:00'
        first, other = self.service.records.values()
        self.request('startInteractive', id=identifier, agent='release', sender='Member',
                     group='WeLink group', text='Question', timestamp=stamp)
        self.assertIn('send_to_welink', self.service.started[0][1])
        self.assertIn(stamp, self.service.started[0][1])
        arguments = dict(id=identifier, inputId='b' * 32, sender='Other member', text='Update', timestamp=stamp)
        self.assertEqual(self.request('steer', **arguments), {'state': 'pending'})
        self.assertEqual(self.request('steer', **arguments), {'state': 'pending'})
        self.service.b._pool.write.assert_called_once()
        record, payload = self.service.b._pool.write.call_args.args
        self.assertIs(record, first)
        self.assertIn(stamp, payload['text'])
        self.channel.observe(first, {'type':'im_steered','turn':identifier,'messageId':'b' * 32,'accepted':True})
        self.assertEqual(self.request('steer', **arguments), {'state': 'steered'})

        replies = Mock()
        self.assertFalse(self.channel.send(other, {'turn': identifier, 'text': 'Wrong group'}, replies)['ok'])
        self.assertFalse(self.channel.send(first, {'turn': 'c' * 32, 'text': 'Stale turn'}, replies)['ok'])
        for update in ('A partial result', 'A second result'):
            self.assertIsNone(self.channel.send(first, {'turn': identifier, 'text': update}, replies))
            target, frame = self.service.m.send.call_args.args
            self.assertEqual(target, 'welink-cli')
            event = frame['arguments']['data']
            self.assertEqual((event['id'], event['text']), (identifier, update))
            self.request('sent', id=identifier, deliveryId=event['deliveryId'], ok=True, error='')
        self.assertEqual(replies.call_count, 2)
        self.channel.observe(first, {'type':'message','role':'assistant','text':'Do not send','stopReason':'stop'})
        self.channel.observe(first, {'type':'done'})
        self.assertEqual(self.request('status', id=identifier), {'state':'completed','reply':'','error':''})

    def test_one_agent_runs_isolated_channels_with_independent_prompts(self):
        with TemporaryDirectory() as temporary:
            self.service.root = Path(temporary)
            common = dict(agent='release', text='Question', sender='Member', timestamp='2026-12-02T12:00:00+08:00')
            first = dict(id='a' * 32, binding='1' * 32, group='first group', prompt='First custom instruction.', **common)
            second = dict(id='b' * 32, binding='2' * 32, group='second group', prompt='', **common)
            self.assertEqual(self.request_channel('startChannel', **first)['state'], 'running')
            self.assertEqual(self.request_channel('startChannel', **second)['state'], 'running')
            first_state, first_input = self.service.started[0]
            second_state, second_input = self.service.started[1]
            self.assertEqual(first_state.global_agent, second_state.global_agent)
            self.assertNotEqual(first_state.workspace, second_state.workspace)
            self.assertEqual(Path(first_state.workspace).parent.parent.name, 'im-channels')
            self.assertNotEqual(first_state.key, second_state.key)
            self.assertIn('First custom instruction.', first_input)
            self.assertNotIn('First custom instruction.', second_input)
            self.assertNotIn('有想法、进展', second_input)
            self.assertFalse(self.service.records['release'].busy)
            self.assertEqual(self.service.running_count(), 2)
            self.assertEqual(self.request_channel('startChannel', **dict(first, id='c' * 32))['state'], 'busy')
            callback = Mock()
            self.assertIsNone(self.channel.send(first_state, {'turn': first['id'], 'text': 'Channel reply'}, callback))
            sent = self.service.m.send.call_args.args[1]['arguments']
            self.assertEqual(sent['name'], 'im.send')
            self.request_channel('sent', id=first['id'], deliveryId=sent['data']['deliveryId'], ok=True, error='')
            callback.assert_called_once_with({'ok': True, 'status': 'sent'})
            self.assertEqual(self.request_channel('cancel', id=first['id'])['state'], 'cancelled')
            self.assertEqual(self.request_channel('status', id=second['id'])['state'], 'running')
            self.assertEqual(self.request_channel('startChannel', **dict(first, id='c' * 32))['state'], 'running')
            self.assertIs(self.service.started[-1][0], first_state)
