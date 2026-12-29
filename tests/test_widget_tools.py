from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from app.im_widget_channel import WIDGET_ID
from app.widget_tools import WidgetTools


class WidgetToolTests(unittest.TestCase):
    def setUp(self):
        self.agent = 'a' * 32
        self.record = SimpleNamespace(global_agent=self.agent, key='record', id='session', process=None)
        bus = SimpleNamespace(active=True, agents={self.agent: {}}, pet_assistant_id='', changed=Mock(),
                              im_channel=SimpleNamespace(active={}))
        self.manager = SimpleNamespace(entries={}, workers={}, enabled=lambda _: True, global_agents=bus,
                                       b=SimpleNamespace(_pool=SimpleNamespace(records={})), call_for=Mock(return_value='rpc'))
        self.tools = WidgetTools(self.manager)

    def install(self, widget, name, scope):
        self.manager.entries[widget] = {'lifecycle': 'application', 'permissions': ['sessions.manage'],
            'name': 'Fixture Widget', 'version': '1.0.0', 'agent': {
                'methods': {'query': {'description': 'Fixture method', 'parameters': {'type': 'object'}}},
                'tools': {name: {'method': 'query', 'scope': scope}},
            }}
        self.manager.workers[widget] = {'ready': True}

    def test_direct_reply_without_builtin_worker(self):
        self.install('sample', 'widget_send', 'channel')
        channel = self.manager.global_agents.im_channel
        channel.is_trusted_direct_widget = lambda widget: widget == 'sample'
        channel.is_direct = lambda record: True
        channel.active[self.record.key] = SimpleNamespace(record=self.record, widget='sample',
                                                         interactive=True, uses_direct_reply=True)
        self.manager.workers.clear()
        self.assertEqual(self.tools.active(self.record), [])
        self.assertCountEqual([t['name'] for t in self.tools.runtime_tools(self.record)], ['widget_send', 'IM_reply'])
        self.manager.workers['sample'] = {'ready': True}
        self.assertCountEqual([t['name'] for t in self.tools.active(self.record)], ['widget_send', 'IM_reply'])
        channel.is_direct = lambda record: False
        self.assertNotIn('IM_reply', [tool['name'] for tool in self.tools.active(self.record)])

    def install_shared_tools(self, count):
        self.install('lookup', 'widget_1', 'global')
        tools = self.manager.entries['lookup']['agent']['tools']
        for i in range(2, count + 1):
            tools[f'widget_{i}'] = {'method': 'query', 'scope': 'global'}
        return list(tools)

    def test_all_shared_tools_are_registered_and_available(self):
        chat = SimpleNamespace(global_agent='', key='chat', id='chat')
        self.manager.b.store = SimpleNamespace(data={})
        self.manager.session_enabled_for = Mock(return_value=True)
        for count in (17, 32, 65):
            with self.subTest(count=count):
                names = self.install_shared_tools(count)
                for rows in (self.tools.declarations('lookup'), self.tools.catalog(), self.tools.active(chat),
                             self.tools.runtime_tools(chat), self.tools.configurable(chat)):
                    self.assertCountEqual([row['name'] for row in rows], names)

    def test_late_tools_dispatch_to_shared_method(self):
        self.install_shared_tools(65)
        for index in (32, 65):
            with self.subTest(index=index):
                reply = Mock()
                args = {'name': f'widget_{index}', 'arguments': {'value': index}}
                self.assertIsNone(self.tools.call(self.record, args, reply))
                self.manager.call_for.assert_called_once()
                self.assertEqual(self.manager.call_for.call_args.args, ('lookup', 'query', f'{{"value": {index}}}'))
                self.tools.complete('rpc', {'ok': True})
                reply.assert_called_once_with({'ok': True})
                self.manager.call_for.reset_mock()

    def test_non_mapping_tools_are_ignored(self):
        self.install('lookup', 'widget_lookup', 'global')
        self.manager.entries['lookup']['agent']['tools'] = []
        self.assertEqual(self.tools.declarations('lookup'), [])

    def test_catalog_drops_only_colliding_names(self):
        names = self.install_shared_tools(65)
        self.install('other', 'widget_65', 'global')
        self.assertCountEqual([row['name'] for row in self.tools.catalog()], names[:-1])

    def test_binding_still_limits_agents_to_sixteen(self):
        self.install('lookup', 'widget_lookup', 'binding')
        agents = [f'{i:032x}' for i in range(17)]
        self.manager.global_agents.agents = {agent: {} for agent in agents}
        self.tools.bind('lookup', {'agents': agents[:16]})
        with self.assertRaisesRegex(ValueError, 'Invalid Widget tool bindings'):
            self.tools.bind('lookup', {'agents': agents})
        self.assertEqual(self.tools.bindings['lookup', 'binding'], set(agents[:16]))

    def test_session_tool_routes_to_the_calling_conversation_and_checks_activation(self):
        self.install('lookup', 'widget_lookup', 'session')
        self.manager.entries['lookup'].update(lifecycle='session', permissions=[])
        current = SimpleNamespace(global_agent='', key='chat-key', id='chat-id', workspace='/project')
        self.manager.b._view = current
        self.manager.b.store = SimpleNamespace(data={})
        self.manager.application = lambda _: False
        self.manager.session_enabled_for = Mock(return_value=True)
        self.manager.bridge = SimpleNamespace(remember=Mock(), snapshot=lambda record: {
            'token':record.key, 'id':record.id, 'workspace':record.workspace})
        self.manager.workers.clear()
        args = {'name':'widget_lookup', 'arguments':{}}
        reply = Mock()
        self.assertIsNone(self.tools.call(current, args, reply))
        self.assertEqual(self.manager.call_for.call_args.kwargs['session']['workspace'], '/project')
        self.assertEqual([tool['name'] for tool in self.tools.active(current)], ['widget_lookup'])
        current.pi_capabilities = {'preset': 'custom', 'custom': {'tools': {'widget_lookup': False}}}
        self.assertFalse(self.tools.active(current))
        self.assertFalse(self.tools.call(current, args, reply)['ok'])
        self.assertEqual([tool['name'] for tool in self.tools.configurable(current)], ['widget_lookup'])
        current.pi_capabilities = {}
        self.manager.session_enabled_for.return_value = False
        self.assertFalse(self.tools.configurable(current))
        self.tools.complete('rpc', {'ok':True, 'result':{'value':1}})
        self.assertFalse(reply.call_args.args[0]['ok'])
        self.manager.session_enabled_for.return_value = True
        self.manager.b._view = object()
        self.assertFalse(self.tools.call(current, args, reply)['ok'])
        self.assertEqual(self.tools.active(self.record), [])

    def test_global_tool_reaches_normal_pet_private_and_group_turns_and_rechecks_access(self):
        self.install('directory', 'widget_directory', 'global')
        entry = self.manager.entries['directory']
        entry['permissions'] = []
        bus = self.manager.global_agents
        self.manager.session_enabled_for = Mock(return_value=True)
        self.manager.b.store = SimpleNamespace(data={})
        chat = SimpleNamespace(global_agent='', key='chat', id='chat')
        self.assertEqual(self.tools.active(chat)[0]['scope'], 'global')
        chat.blocked_tools = ['widget_directory']
        self.assertFalse(self.tools.active(chat))
        self.assertEqual(len(self.tools.configurable(chat)), 1)
        self.assertEqual(self.tools.active(agent=self.agent)[0]['name'], 'widget_directory')
        bus.im_channel.active[self.record.key] = SimpleNamespace(widget='another', record=self.record)
        reply = Mock()
        self.assertIsNone(self.tools.call(self.record, {'name':'widget_directory','arguments':{}}, reply))
        self.assertEqual(self.manager.call_for.call_args.kwargs['session']['boundAgent'], self.agent)
        bus.pet_assistant_id = self.agent
        self.manager.pet = SimpleNamespace(assistant=SimpleNamespace(owns=Mock(return_value=True)))
        self.assertTrue(self.tools.active(self.record))
        self.manager.pet.assistant.owns.return_value = False
        self.tools.complete('rpc', {'ok':True})
        self.assertFalse(reply.call_args.args[0]['ok'])
        entry['lifecycle'] = 'session'
        self.assertFalse(self.tools.catalog())

    def test_any_application_provider_can_declare_a_bound_tool_and_revocation_drops_in_flight_result(self):
        self.install('history-widget', 'widget_lookup', 'binding')
        lookup = {'name': 'widget_lookup', 'arguments': {}}
        self.assertFalse(self.tools.call(self.record, lookup, Mock())['ok'])
        self.tools.bind('history-widget', {'agents': [self.agent]})
        reply = Mock()
        self.assertIsNone(self.tools.call(self.record, lookup, reply))
        _, method, arguments = self.manager.call_for.call_args.args
        self.assertEqual((method, arguments), ('query', '{}'))
        self.assertEqual(self.manager.call_for.call_args.kwargs['session']['boundAgent'], self.agent)
        self.tools.bind('history-widget', {'agents': []})
        self.tools.complete('rpc', {'ok': True, 'result': 'hidden history'})
        self.assertFalse(reply.call_args.args[0]['ok'])

    def test_channel_tool_accepts_only_its_widget_and_current_turn(self):
        self.install('channel-widget', 'widget_channel_reply', 'channel')
        reply = Mock()
        args = {'name': 'widget_channel_reply', 'arguments': {}}
        turns = self.manager.global_agents.im_channel.active
        turns[self.record.key] = SimpleNamespace(widget='other-widget', id='turn', interactive=True, record=self.record)
        self.assertFalse(self.tools.call(self.record, args, reply)['ok'])
        turns[self.record.key].widget = 'channel-widget'
        self.assertIsNone(self.tools.call(self.record, args, reply))
        self.assertEqual(self.manager.call_for.call_args.kwargs['session']['channelTurn'], 'turn')
        turns[self.record.key].id = 'next'
        self.tools.complete('rpc', {'ok': True, 'result': 'from previous turn'})
        self.assertFalse(reply.call_args.args[0]['ok'])

    def test_old_adapter_is_warned_once_and_upgraded_widget_is_accepted(self):
        legacy = {'name': 'Legacy Widget', 'version': '1.0.0', 'agent': {'methods': {}}}
        old_notice = self.tools.ready(WIDGET_ID, legacy)
        self.assertIn('Legacy Widget', old_notice)
        self.assertIn('请卸载当前 Widget 并安装最新版', old_notice)
        self.assertEqual(self.tools.ready(WIDGET_ID, legacy), '')
        self.install(WIDGET_ID, 'widget_channel_reply', 'channel')
        upgraded = {**self.manager.entries[WIDGET_ID], 'version': '2.0.0'}
        self.assertEqual(self.tools.ready(WIDGET_ID, upgraded), '')

    def test_private_tools_are_granted_separately_and_hidden_during_group_turns(self):
        self.install('history-widget', 'widget_lookup', 'binding')
        self.install('sender-widget', 'widget_send_group', 'private')
        args = {'name': 'widget_send_group', 'arguments': {}}
        self.tools.bind('sender-widget', {'agents': [self.agent], 'scope': 'private'})
        self.assertEqual([row['name'] for row in self.tools.active(self.record)], ['widget_send_group'])
        reply = Mock()
        self.assertIsNone(self.tools.call(self.record, args, reply))
        self.assertEqual(self.manager.call_for.call_args.kwargs['session']['boundAgent'], self.agent)
        bus = self.manager.global_agents
        bus.im_channel.active[self.record.key] = SimpleNamespace(widget='other-widget', id='turn', interactive=True,
                                                                  record=self.record)
        self.assertFalse(self.tools.call(self.record, args, Mock())['ok'])
        self.tools.complete('rpc', {'ok': True})
        self.assertFalse(reply.call_args.args[0]['ok'])
        bus.im_channel.active.clear()
        self.tools.bind('sender-widget', {'agents': [], 'scope': 'private'})
        self.assertFalse(self.tools.active(self.record))
