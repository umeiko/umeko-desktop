"""Binding identity, legacy packs, completion delivery and host speech budgets."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import QCoreApplication, QUrl
from PySide6.QtGui import QImage
from app.desktop_plugins import DesktopPlugins
from app.pi_sessions import SessionState
from app.pet_packs import read_pack, import_pack
from app.controller_runtime import PiControllerMixin
from tests.test_desktop_plugins import Host


class PetAssistantTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.host = Host(Path(self.temp.name))
        self.host.gateway = SimpleNamespace(models=lambda **_: [{'id':'fixture-model'}])
        self.host._pool.retire = Mock()
        self.host._command_pi = Mock(return_value=True)
        settings = self.host.store.directory / 'desktop-plugins/settings.json'
        settings.parent.mkdir(parents=True)
        settings.write_text(json.dumps({'config': {'desktop-pet': {'visible': False}}}), encoding='utf-8')
        self.manager = DesktopPlugins(self.host); self.addCleanup(self.manager.close)
        self.host._desktop_plugins = self.manager
        self.pet, self.bus = self.manager.pet, self.manager.global_agents
        self.reminders = self.manager.reminders
        self.reminders.start()
        self.helper = self.pet.assistant
        self.now = 1000.
        self.helper.clock = lambda:self.now
        # Keep interaction recency on the fake clock even on freshly booted runners.
        self.helper._idle_seconds = lambda: None
        self.helper.mark_user_activity()
        self.speech = []; self.pet.assistantSpeech.connect(self.speech.append)

    def bind(self):
        self.pet.configure({'visible':True})
        identifier = self.helper.identifier
        record = SessionState(global_agent=identifier, title='悬浮小助手', model='fixture-model')
        self.bus.records[identifier] = record
        self.host._pool.records[record.key] = record
        return record

    def checkin(self, record):
        def start(*args, **kwargs):
            if record.process is None:
                record.process = object()
            return True
        self.host._command_pi.side_effect = start
        self.assertTrue(self.bus.deliver_pet_soul_trigger({'candidate': {'scene_cue': 'Morning'}}))
        self.bus.observe(record, {'type': 'done'})

    def test_cold_checkin_releases_after_done_and_next_checkin_starts_again(self):
        record = self.bind()
        record.failed = True
        self.host._pool.retire_if_idle = Mock(side_effect=lambda r: setattr(r, 'process', None))
        self.checkin(record)
        previous = record.process
        self.assertTrue(self.bus._checkin_idle.isActive())
        self.host._pool.retire_if_idle.assert_not_called()
        self.bus._checkin_idle.timeout.emit()
        self.host._pool.retire_if_idle.assert_called_once_with(record)
        self.assertTrue(self.helper.submit('Hello', record.global_agent)['ok'])
        self.assertTrue(self.host._command_pi.call_args.kwargs['fromPet'])
        self.assertIsNot(record.process, previous)
        self.assertIsNotNone(record.process)
        record.process = None

    def test_checkin_never_claims_warm_replaced_selected_or_queued_agent(self):
        record = self.bind()
        self.host._pool.retire_if_idle = Mock()
        record.process = object()
        self.checkin(record)
        self.assertFalse(self.bus._checkin_idle.isActive())
        for reason in ('replacement', 'prompt', 'selected', 'request', 'briefing'):
            with self.subTest(reason=reason):
                record.process = None
                self.checkin(record)
                if reason == 'replacement':
                    record.process = object()
                elif reason == 'prompt':
                    self.bus._cancel_checkin_release(record, 'prompt')
                elif reason == 'selected':
                    self.bus.selected_conversation = record.global_agent
                elif reason == 'request':
                    self.bus.requests['one'] = dict(status='queued', source='user', target=self.bus.identifier(record))
                else:
                    self.helper.pending['one'] = {}
                self.bus._checkin_idle.timeout.emit()
                self.host._pool.retire_if_idle.assert_not_called()
                self.bus.selected_conversation = ''
                self.bus.requests.clear()
                self.helper.pending.clear()
        record.process = None

    def speak(self, record, text='任务完成啦。', binding=None):
        return self.helper.send(record, {'text':text, 'binding':self.helper.binding if binding is None else binding})

    def test_desktop_chat_keeps_pixels_for_new_and_busy_pets_without_a_provider_id(self):
        from app.controller import Controller
        record = self.bind()
        record.provider = 'umeko'
        self.host._file_attachment = Controller._file_attachment.__get__(self.host)
        self.host._image_data = Controller._image_data
        path = Path(self.temp.name) / '桌面 照片.jpg'
        image = QImage(8, 8, QImage.Format_RGB32)
        image.fill(0xff336699)
        self.assertTrue(image.save(str(path)))
        url = QUrl.fromLocalFile(str(path)).toString()
        self.assertTrue(self.helper.submit('这个很触动我', record.global_agent, [url])['ok'])
        payload = self.host._command_pi.call_args.kwargs
        self.assertTrue(payload['fromPet'])
        self.assertIn('- image: ' + str(path.resolve()), payload['text'])
        self.assertEqual(payload['images'][0]['mimeType'], 'image/png')
        self.assertTrue(payload['images'][0]['data'])
        record.ready, record.phase = True, 'running'
        self.host._pool.write = Mock()
        self.assertEqual(self.helper.submit('', record.global_agent, [url])['status'], 'queued')
        queued = self.host._pool.write.call_args.args[1]
        self.assertTrue(queued['fromPet'])
        self.assertEqual(queued['images'], payload['images'])

    def test_tool_status_uses_the_bound_pet_identity_and_visibility(self):
        record = self.bind()
        namesake = 'a' * 32
        self.bus.agents[namesake] = {'name': record.title}
        self.bus.records[namesake] = SessionState(global_agent=namesake, title=record.title)
        self.assertEqual(self.bus.automatic_tools(record.global_agent), ['umeko_desktop', 'super_agent', 'send_to_user', 'soul_note', 'reminder'])
        self.assertEqual(self.bus.automatic_tools(namesake), ['umeko_desktop', 'super_agent', 'reminder'])
        self.pet.configure({'visible': False})
        self.assertEqual(self.bus.automatic_tools(record.global_agent), ['umeko_desktop', 'super_agent', 'reminder'])
        self.manager.setEnabled('desktop-pet', False)
        self.assertEqual(self.bus.automatic_tools(record.global_agent), ['umeko_desktop', 'super_agent', 'reminder'])

    def test_binding_is_idempotent_durable_and_never_claims_a_user_namesake(self):
        namesake = 'a'*32
        self.bus.agents[namesake] = {'id':namesake,'name':'悬浮小助手','character':'yanami','model':'fixture-model'}
        self.pet.configure({'visible':True})
        identifier = self.helper.identifier
        self.assertNotEqual(identifier, namesake)
        self.assertEqual(self.bus.agents[identifier]['managedBy'], 'desktop-pet')
        for _ in range(10): self.helper.reconcile()
        self.assertEqual(len(self.bus.agents), 2)
        self.assertEqual(json.loads(self.bus.registry.read_text())['petAssistantId'], identifier)
        self.pet.configure({'visible':False}); self.assertFalse(self.helper.binding)
        self.pet.configure({'visible':True}); self.assertEqual(self.helper.identifier, identifier)
        self.assertNotIn('bridges', json.loads(self.bus.registry.read_text()))
        self.manager.close()
        restored = DesktopPlugins(self.host); self.addCleanup(restored.close)
        restored.pet.assistant.reconcile()
        self.assertEqual(restored.pet.assistant.identifier, identifier)
        self.assertEqual(len(restored.global_agents.agents), 2)

    def test_capacity_error_preserves_existing_agents(self):
        self.bus.agents = {f'{i:032x}':{'id':f'{i:032x}','name':str(i)} for i in range(16)}
        self.pet.configure({'visible':True})
        self.assertFalse(self.helper.identifier)
        self.assertIn('16', self.helper.error)
        self.assertEqual(len(self.bus.agents), 16)

    def test_time_hook_marks_day_only_after_deferred_delivery_receipt(self):
        from datetime import datetime
        record = self.bind()
        hook = {'id':'daily_first_greeting', 'name':'Morning', 'prompt':'hello'}
        with patch.object(self.helper.time_hooks, 'mark_triggered') as mark:
            for accepted in (False, True):
                record.phase, record.cancelled = 'running', True
                self.host._command_pi.return_value = accepted
                self.assertTrue(self.helper._deliver_time_hook(hook, now=datetime(2026, 12, 24)))
                mark.assert_not_called()
                record.phase = 'idle'
                self.bus.tick()
                if accepted:
                    mark.assert_not_called()
                    def receipt(status):
                        delivery = self.host._command_pi.call_args.kwargs['notification']['id']
                        self.bus.observe(record, {'type':'widget_delivery', 'id':delivery, 'status':status})
                    calls = self.host._command_pi.call_count
                    self.helper._deliver_time_hook(hook, now=datetime(2026, 12, 24))
                    self.assertEqual(self.host._command_pi.call_count, calls)
                    receipt('failed')
                    mark.assert_not_called()
                    self.assertTrue(self.helper._deliver_time_hook(hook, now=datetime(2026, 12, 24)))
                    self.assertEqual(self.host._command_pi.call_count, calls + 1)
                    mark.assert_not_called()
                    receipt('delivered')
                    receipt('delivered')
                    mark.assert_called_once_with(hook['id'], '2026-12-24')
                else:
                    mark.assert_not_called()

    def test_missing_greeting_receipts_do_not_starve_lunch(self):
        from datetime import datetime, timedelta
        record = self.bind()
        start = datetime(2026, 12, 24, 11, 55)
        ticks = {'daily_first_greeting': [], 'lunch_reminder': []}
        with patch.object(self.helper, 'is_user_active_recently', return_value=True):
            for tick in range(61):
                self.host._command_pi.reset_mock()
                self.helper._soul_time_tick(now=start + timedelta(seconds=30 * tick))
                for call in self.host._command_pi.call_args_list:
                    note = call.kwargs['notification']
                    hook = note['data']['soulTrigger']['kind'].removeprefix('time_hook:')
                    ticks[hook].append(tick)
                    if hook == 'lunch_reminder':
                        self.bus.observe(record, {'type': 'widget_delivery', 'id': note['id'], 'status': 'delivered'})
                    self.bus.observe(record, {'type': 'done'})
        morning = ticks['daily_first_greeting']
        self.assertIn(0, morning)
        self.assertLessEqual(len(morning), 3, ticks)
        self.assertEqual(ticks['lunch_reminder'], [1])

    def test_newly_due_lunch_precedes_eligible_retry_and_attempts_reset_daily(self):
        from datetime import datetime, timedelta
        hooks = self.helper.time_hooks
        lunch = datetime(2026, 12, 24, 11, 55)
        hooks.record_chat_attempt('daily_first_greeting', lunch - timedelta(minutes=1))
        self.assertEqual(hooks.due_hook(lunch)['id'], 'lunch_reminder')
        hooks.record_chat_attempt('daily_first_greeting', lunch)
        hooks.record_chat_attempt('daily_first_greeting', lunch + timedelta(minutes=1))
        self.assertIsNone(hooks.due_hook(lunch + timedelta(minutes=2), exclude={'lunch_reminder'}))
        tomorrow = lunch + timedelta(days=1)
        self.assertEqual(hooks.due_hook(tomorrow)['id'], 'daily_first_greeting')

    def test_failed_greeting_retries_after_cooldown_and_marks_once(self):
        from datetime import datetime, timedelta
        record = self.bind()
        start = datetime(2026, 12, 24, 7)
        hooks = self.helper.time_hooks
        with patch.object(hooks, 'mark_triggered', wraps=hooks.mark_triggered) as mark:
            self.helper._soul_time_tick(now=start)
            first = self.host._command_pi.call_args.kwargs['notification']['id']
            self.bus.observe(record, {'type': 'widget_delivery', 'id': first, 'status': 'failed'})
            self.bus.observe(record, {'type': 'done'})
            self.helper._soul_time_tick(now=start + timedelta(seconds=30))
            self.assertEqual(self.host._command_pi.call_count, 1)
            self.helper._soul_time_tick(now=start + timedelta(minutes=1))
            self.assertEqual(self.host._command_pi.call_count, 2)
            mark.assert_not_called()
            retry = self.host._command_pi.call_args.kwargs['notification']['id']
            self.assertNotEqual(first, retry)
            event = {'type': 'widget_delivery', 'id': retry, 'status': 'delivered'}
            self.bus.observe(record, event)
            self.bus.observe(record, event)
            mark.assert_called_once_with('daily_first_greeting', '2026-12-24')

    def test_missing_hook_receipt_expires_and_retirement_discards_callbacks(self):
        from datetime import datetime, timedelta
        record = self.bind()
        hook = {'id':'daily_first_greeting', 'name':'Morning', 'prompt':'hello'}
        with patch.object(self.helper.time_hooks, 'mark_triggered') as mark, patch('app.global_agents.time') as clock:
            clock.monotonic.return_value = 10
            self.host._command_pi.return_value = True
            start = datetime(2026, 12, 24, 7)
            self.assertTrue(self.helper._deliver_time_hook(hook, now=start))
            old = self.host._command_pi.call_args.kwargs['notification']['id']
            lunch = self.helper.time_hooks.due_hook(datetime(2026, 12, 24, 11, 55),
                                                    exclude=self.bus.pending_time_hooks())
            self.assertEqual(lunch['id'], 'lunch_reminder')
            clock.monotonic.return_value = 71
            self.assertFalse(self.bus.pending_time_hooks())
            self.assertTrue(self.helper._deliver_time_hook(hook, now=start + timedelta(seconds=61)))
            new = self.host._command_pi.call_args.kwargs['notification']['id']
            self.assertNotEqual(old, new)
            self.bus.observe(record, {'type':'widget_delivery', 'id':old, 'status':'delivered'})
            self.bus.halt(record.global_agent)
            self.assertFalse(self.bus.pending_hooks)
            self.bus.observe(record, {'type':'widget_delivery', 'id':new, 'status':'delivered'})
            mark.assert_not_called()

    def test_pet_input_reminders_briefing_and_hook_after_stop(self):
        record = self.bind()
        for warm in (True, False):
            record.process, record.ready = Mock() if warm else None, warm
            record.phase, record.cancelled = 'running', True
            self.assertEqual(self.pet.sendTask('new', record.global_agent)['status'], 'queued')
            self.assertTrue(self.bus.deliver_pet_soul_trigger({'candidate':{'scene_cue':'hello'}}))
            self.helper.pending['one'] = {'summary':'finished'}
            self.helper.next_brief = 0
            self.helper.flush()
            with patch.object(self.pet.reminders, 'pending_notifications', return_value=[{'id':'a'*32}]):
                self.helper.flush_reminders()
                self.host._command_pi.assert_not_called()
                self.assertFalse(self.host._pool.writes)
                record.phase = 'idle'
                self.bus.tick()
                self.assertTrue(self.host._command_pi.call_args.kwargs['fromPet'])
                self.bus.tick()
                self.assertIn('soulTrigger', self.host._command_pi.call_args.kwargs['notification']['data'])
                self.helper.flush()
                self.assertIn('taskBriefings', self.host._command_pi.call_args.kwargs['notification']['data'])
                self.helper.flush_reminders()
                self.assertIn('reminders', self.host._command_pi.call_args.kwargs['notification']['data'])
                self.helper.observe_reminders(record, {'type':'widget_delivery','id':'a'*32,'status':'cancelled'})
                self.assertIsNone(self.helper.reminder_flight)
            self.host._command_pi.reset_mock()

    def test_pet_task_targets_bound_agent_without_changing_visible_conversation(self):
        record = self.bind()
        self.bus.selected_conversation = 'another-agent'
        visible = self.host._view
        self.assertEqual(self.pet.sendTask('  检查当前任务  ', record.global_agent),
                         {'ok': True, 'status': 'accepted'})
        overlay = self.host._command_pi.call_args.kwargs['petSoulPrompt']
        self.assertIn('SOUL.md', overlay)
        self.host._command_pi.assert_called_once_with('prompt', record, text='检查当前任务', fromPet=True, petSoulPrompt=overlay)
        self.assertEqual(record.messages[0], {'role':'user', 'text':'检查当前任务', 'fromPet':True})
        self.assertNotIn('(input from pet)', self.bus.prompt(record))
        self.assertIs(self.host._view, visible)
        self.assertEqual(self.bus.selected_conversation, 'another-agent')

    def test_pet_task_uses_existing_busy_agent_queue(self):
        record = self.bind(); record.busy = True; record.ready = True
        self.assertEqual(self.pet.sendTask('继续检查', record.global_agent),
                         {'ok':True, 'status':'queued'})
        self.assertEqual(self.host._pool.writes[-1],
                         (record.key, {'type':'steer', 'text':'继续检查', 'fromPet':True}))
        self.host._command_pi.assert_not_called()

    def test_desktop_chat_marker_is_display_metadata_and_not_copied(self):
        record = self.bind()
        text = '检查项目状态\n然后告诉我结果'
        self.assertTrue(self.pet.sendTask(text, record.global_agent)['ok'])
        view = self.bus.select_conversation(record.global_agent)
        self.assertTrue(view.displayMessage(0)['fromPet'])
        self.assertEqual(view.displayMessage(0)['text'], text)
        self.host.copy = Mock()
        view.copyDisplayMessage(0)
        self.host.copy.assert_called_once_with(text)
        self.assertEqual(record.messages[0]['text'], text)
        self.assertTrue(self.bus.messages(record.messages)[0]['fromPet'])
        self.host.characterPacks = [{'id':'yanami', 'portrait':''}]
        self.assertEqual(self.bus.snapshot(record.global_agent)['messages'][0]['text'], text)

    def test_pet_task_never_creates_or_retargets_an_unbound_agent(self):
        self.assertEqual(self.pet.sendTask('检查', '')['status'], 'unavailable')
        self.assertFalse(self.bus.agents)
        record = self.bind()
        self.assertEqual(self.pet.sendTask('检查', 'another-agent')['status'], 'binding_changed')
        self.bus.agents.pop(record.global_agent)
        self.assertFalse(self.pet.assistantStatus['bound'])
        self.assertEqual(self.pet.sendTask('检查', record.global_agent)['status'], 'unavailable')
        self.host._command_pi.assert_not_called()

    def test_pet_task_rejects_empty_overlong_disabled_and_loading_input(self):
        record = self.bind()
        for text in ('', ' \n ', 'x'*16001):
            self.assertEqual(self.pet.sendTask(text, record.global_agent)['status'], 'invalid_text')
        record.busy = True; record.ready = False
        result = self.pet.sendTask('保留草稿', record.global_agent)
        self.assertFalse(result['ok']); self.assertIn('正在加载', result['error'])
        self.manager.setEnabled('global-agents', False)
        self.assertEqual(self.pet.sendTask('检查', record.global_agent)['status'], 'unavailable')
        self.host._command_pi.assert_not_called()

    def test_failed_pet_task_rolls_back_optimistic_messages(self):
        record = self.bind(); record.messages = [{'role':'user', 'text':'原有历史'}]
        self.host._command_pi.return_value = False
        result = self.pet.sendTask('检查', record.global_agent)
        self.assertFalse(result['ok']); self.assertIn('启动失败', result['error'])
        self.assertEqual(record.messages, [{'role':'user', 'text':'原有历史'}])

    def test_pet_task_without_a_model_prompts_for_settings_before_dispatch(self):
        record = self.bind()
        self.host.gateway.models = lambda **_: []
        notices = []
        self.pet.assistantModelUnavailable.connect(notices.append)
        self.assertEqual(self.pet.sendTask('检查', record.global_agent),
                         {'ok': False, 'status': 'model_unavailable'})
        self.assertEqual(notices, [True])
        self.assertEqual(record.messages, [])
        self.host._command_pi.assert_not_called()

    def test_pet_model_errors_speak_only_for_the_bound_assistant(self):
        record = self.bind()
        notices = []
        self.pet.assistantModelUnavailable.connect(notices.append)
        failed = {'state': 'failed', 'elapsed': 2}
        self.helper.completed(self.host._view, failed)
        self.helper.completed(record, {'state': 'finished', 'elapsed': 2})
        record.cancelled = True
        self.helper.completed(record, failed)
        record.cancelled = False
        self.helper.completed(record, failed)
        self.bus.agents[record.global_agent]['quotaPaused'] = True
        self.assertEqual(self.pet.sendTask('检查', record.global_agent)['status'], 'model_unavailable')
        self.assertEqual(notices, [False, False])
        self.host._command_pi.assert_not_called()

    def test_background_retries_do_not_keep_speaking_during_one_outage(self):
        record = self.bind()
        record.action = 'widget-notify'
        notices = []
        self.pet.assistantModelUnavailable.connect(notices.append)
        failed = {'state': 'failed', 'elapsed': 1}
        self.helper.completed(record, failed)
        self.helper.completed(record, failed)
        self.assertEqual(notices, [False])
        self.helper.completed(record, {'state': 'finished', 'elapsed': 1})
        self.helper.completed(record, failed)
        self.assertEqual(notices, [False, False])

    def test_persona_changes_invalidate_old_tool_binding_and_keep_user_preferences(self):
        self.pet.configure({'soulEnabled': False})  # Use the basic, per-skin persona.
        record = self.bind(); old = self.helper.binding
        self.assertIn('八奈见', self.helper.prompt(record))
        self.pet.handle('setPersona', {'id':'yanami','persona':'沉静，用一句话报告。'})
        self.assertNotEqual(old, self.helper.binding)
        self.assertTrue(record.stale)
        self.assertIn('沉静，用一句话报告。', self.bus.prompt(record))
        self.assertNotIn('开朗俏皮', self.bus.prompt(record))
        self.assertEqual(self.speak(record, binding=old)['status'], 'binding_changed')
        self.pet.handle('setPersona', {'id':'yanami','persona':''})
        self.assertEqual(self.pet.status()['persona'], '')
        self.pet.handle('setPersona', {'id':'yanami','reset':True})
        self.assertIn('八奈见', self.pet.status()['persona'])
        self.pet.configure({'appearance':'komari'})
        self.assertIn('小鞠', self.helper.prompt(record))
        self.assertNotIn('八奈见', self.helper.prompt(record))
        self.assertEqual(self.helper.identifier, record.global_agent)

    def test_legacy_pack_without_persona_imports_and_all_builtins_have_short_defaults(self):
        folder = Path(self.temp.name)/'legacy'; folder.mkdir()
        image = QImage(4,4,QImage.Format_ARGB32);image.fill(0);self.assertTrue(image.save(str(folder/'idle.png')))
        data = {'format':'umeko-pet','version':1,'id':'legacy','name':'Legacy','states':{'idle':'idle.png'}}
        (folder/'pet.json').write_text(json.dumps(data))
        self.assertNotIn('persona', import_pack(folder/'pet.json', Path(self.temp.name)/'installed'))
        for identifier, pack in self.pet._packs.items():
            self.assertTrue(0 < len(pack['persona']) < 200, identifier)
        data['persona'] = ['invalid'];(folder/'pet.json').write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError,'persona'): read_pack(folder)

    def test_speech_queue_preserves_order_and_enforces_identity(self):
        record = self.bind()
        def batch(more):
            return self.helper.send(record, {'binding':self.helper.binding, 'text':'第一条', 'followups':more})
        for invalid in ('bad', [''], ['字'*81], [1], ['句']*5):
            self.assertEqual(batch(invalid)['status'], 'invalid_text')
        self.assertFalse(self.spoken_text())
        self.assertEqual(batch(['第二条','第三条']), {'ok':True, 'status':'queued', 'count':3})
        self.assertEqual(self.spoken_text(), ['第一条'])
        self.assertTrue(self.pet._speech_advance_timer.isActive())
        for _ in range(9): self.assertTrue(self.speak(record)['ok'])
        self.assertEqual(batch(['超出'])['status'], 'queue_full')
        for _ in range(2): self.pet.notifyCaptionFinished()
        self.assertEqual(self.spoken_text(), ['第一条','第二条','第三条'])
        record.cancelled = True
        self.helper.completed(record, {'state':'stopped'})
        self.assertFalse(self.pet.hasQueuedSpeech())
        record.cancelled = False
        self.pet.configure({'appearance':'komari'})
        self.assertFalse(self.pet.hasQueuedSpeech())
        self.assertTrue(self.speak(record, '第三条')['ok'])
        other = SessionState(global_agent=record.global_agent)
        self.assertEqual(self.speak(other)['status'], 'unavailable')
        self.assertEqual(self.speak(self.host._view)['status'], 'unavailable')
        self.pet.configure({'visible':False})
        self.assertEqual(self.speak(record)['status'], 'unavailable')

    def test_pet_source_marker_keeps_input_limit_and_leaves_normal_chat_unchanged(self):
        record=self.bind();text='字'*16000
        self.assertTrue(self.pet.sendTask(text,record.global_agent)['ok'])
        self.assertEqual(self.host._command_pi.call_args.kwargs['text'],text)
        self.bus.handle('send',{'id':record.global_agent,'text':'普通聊天'})
        self.assertEqual(self.host._command_pi.call_args.kwargs['text'],'普通聊天')
        self.assertNotIn('fromPet', self.host._command_pi.call_args.kwargs)

    def test_legacy_pet_prefix_only_removed_on_read_of_untagged_history(self):
        record = self.bind()
        old = '(input from pet)\n以前的话'
        record.messages = [{'role':'user', 'text':old}]
        self.assertEqual(self.helper._recent_pet_transcript(), '用户: 以前的话')
        self.assertEqual(record.messages[0]['text'], old)
        self.bus.handle('send', {'id':record.global_agent, 'text':old, 'fromPet':True})
        self.assertNotIn('fromPet', self.host._command_pi.call_args.kwargs)
        view = self.bus.select_conversation(record.global_agent)
        self.assertTrue(view.displayMessage(0)['fromPet'])
        self.assertFalse(view.displayMessage(1).get('fromPet'))
        self.assertEqual(view.displayMessage(1)['text'], old)
        self.assertTrue(self.helper._recent_pet_transcript().endswith(old))

    def test_reading_duration_tracks_text_and_visible_graphemes(self):
        record=self.bind()
        for text,duration in [('Done.',1800),('One two three.',2454),('字'*30,5200),('字'*80,12200),('👩‍💻'*80,12200)]:
            self.assertEqual(self.pet.speechDuration(text),duration,text)
            self.assertTrue(self.speak(record,text)['ok'])
            self.assertEqual(self.pet._speech_advance_timer.interval(),duration)
            self.pet.notifyCaptionFinished()
        self.pet.configure({'speechIntervalMs': 140})
        self.assertTrue(self.speak(record, 'a'*80)['ok'])
        self.assertEqual(self.pet._speech_advance_timer.interval(),13380)

    def test_pet_timer_capture_and_delivery_are_bound_to_itself_after_restart(self):
        record = self.bind()
        host = self.manager._host_services.scheduled_service()
        source = host.capture(self.manager.bridge.snapshot(record))
        target = 'agent:' + record.global_agent
        self.assertEqual([row['id'] for row in source['timerTargets']], [target])
        self.assertEqual(source['timerOwnerTarget'], target)
        self.assertTrue(self.helper.allows_timer(record, 'widgets.docs', {'id':'scheduled-tasks'}))
        self.assertFalse(self.helper.allows_timer(record, 'widgets.call', {'id':'desktop-pet'}))
        request = {'widget':'scheduled-tasks','operation':'scheduledTasks.trigger','page':False,
                   'session':source,'arguments':{'run_id':'d'*32,'target':target,'text':'喝水时间到了'}}
        result = host.request(request)
        self.assertEqual(result['state'], 'queued')
        self.assertEqual(result['source']['timerAgentId'], record.global_agent)
        self.host._command_pi.assert_called_once()
        args, kwargs = self.host._command_pi.call_args
        self.assertIs(args[1], record)
        self.assertEqual(kwargs['notification']['message'], '喝水时间到了')
        self.assertFalse(self.bus.requests, 'Self wake must not use a self-dispatch bus request')
        old_key = record.key
        self.host._pool.records.pop(old_key)
        record.key = 'restarted-token'
        self.host._pool.records[record.key] = record
        self.assertIs(host.record(source), record)
        request['arguments'] = {'run_id':'e'*32,'target':'main','text':'不可改投前台'}
        with self.assertRaises(ValueError):host.request(request)
        self.pet.configure({'visible':False})
        with self.assertRaises(ValueError):host.capture(source)

    def test_reminder_tool_shared_crud_and_due_delivery_preserve_unread(self):
        from datetime import datetime,timedelta,timezone
        record=self.bind();binding=self.reminders.binding_for(record)
        def call(action,**values):return self.reminders.call(record,{'binding':binding,'action':action,**values})
        created=call('create',title='喝水',dueAt=(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat(),repeat='daily',timeZone='UTC')['item']
        self.assertEqual(created['agentId'],record.global_agent)
        self.assertEqual(call('list')['items'][0]['id'],created['id'])
        self.assertEqual(call('update',id=created['id'],notes='一杯温水')['item']['notes'],'一杯温水')
        self.assertEqual(call('get',id=created['id'])['item']['repeat'],'daily')
        self.assertEqual(self.reminders.call(self.host._view,{'binding':binding,'action':'list'})['status'],'unavailable')
        self.assertEqual(self.reminders.call(record,{'binding':'stale','action':'list'})['status'],'binding_changed')
        self.pet.reminders.clock=lambda:datetime.now(timezone.utc)+timedelta(hours=2)
        self.pet.reminders.check();self.helper.flush_reminders()
        self.assertEqual(len(self.pet.reminders.pending_notifications()),1)
        self.assertEqual(len(self.pet.reminders.unread_alerts()),1)
        self.host._command_pi.assert_called_once()
        self.assertIs(self.host._command_pi.call_args.kwargs['record'],record)
        self.assertIn('reminders',self.host._command_pi.call_args.kwargs['notification']['data'])
        notification=self.host._command_pi.call_args.kwargs['notification']
        self.assertRegex(notification['id'],r'^[a-f0-9]{32}$')
        self.helper.flush_reminders();self.host._command_pi.assert_called_once()
        self.helper.observe_reminders(record,{'type':'widget_delivery','id':notification['id'],'status':'queued'})
        self.assertEqual(len(self.pet.reminders.pending_notifications()),1)
        self.helper.observe_reminders(self.host._view,{'type':'widget_delivery','id':notification['id'],'status':'delivered'})
        self.assertEqual(len(self.pet.reminders.pending_notifications()),1)
        self.helper.observe_reminders(record,{'type':'widget_delivery','id':notification['id'],'status':'failed','error':'fixture failure'})
        self.helper.flush_reminders();self.host._command_pi.assert_called_once()
        self.now+=31;self.helper.flush_reminders();self.assertEqual(self.host._command_pi.call_count,2)
        self.helper.observe_reminders(record,{'type':'widget_delivery','id':notification['id'],'status':'delivered'})
        self.assertEqual(self.pet.reminders.pending_notifications(),[])
        self.assertEqual(len(self.pet.reminders.unread_alerts()),1)
        call('complete',id=created['id']);self.assertEqual(len(self.pet.reminders.unread_alerts()),1)
        self.assertFalse(call('complete',id=created['id'],completed=False)['item']['completed'])
        self.assertEqual(len(self.pet.reminders.unread_alerts()),1)
        self.pet.openReminders(created['id'],False);self.assertEqual(self.pet.reminders.unread_alerts(),[])
        call('delete',id=created['id']);self.assertEqual(call('list')['items'],[])

    def test_global_agent_reminders_are_scoped_and_work_with_the_pet_disabled(self):
        from datetime import datetime, timedelta, timezone
        self.manager.setEnabled('desktop-pet', False)
        self.host._pool.touch = Mock()
        for identifier, name in [('a' * 32, 'First agent'), ('b' * 32, 'Second agent')]:
            self.bus.agents[identifier] = {'id': identifier, 'name': name, 'model': 'fixture-model'}
        first, second = self.bus.ensure('a' * 32), self.bus.ensure('b' * 32)
        alerts = []
        self.reminders.systemDue.connect(alerts.extend)
        now = datetime(2026, 12, 2, 12, tzinfo=timezone.utc)
        self.reminders.clock = lambda: now
        binding = self.reminders.binding_for(first)
        self.assertTrue(binding)
        created = self.reminders.call(first, {'action': 'create', 'binding': binding, 'title': 'Check the build',
                                            'dueAt': (now + timedelta(minutes=1)).isoformat()})['item']
        self.assertEqual(created['agentId'], first.global_agent)
        self.assertEqual(self.reminders.call(second, {'action': 'list', 'binding': binding})['items'], [])
        with self.assertRaisesRegex(ValueError, 'another Agent'):
            self.reminders.call(second, {'action': 'complete', 'binding': binding, 'id': created['id']})
        now += timedelta(minutes=2)
        self.reminders.check()
        self.reminders.check()
        self.assertEqual([row['id'] for row in alerts], [created['id']])
        self.assertEqual(self.reminders.pending_notifications(), [])

    def test_visible_character_limit_and_reminder_priority(self):
        record = self.bind()
        too_long = self.speak(record, '字'*81)
        self.assertEqual(too_long['status'], 'invalid_text')
        self.assertIn('分多次调用 send_to_user', too_long['error'])
        self.assertIn('边 ReAct 边回复进展', self.helper.prompt(record))
        self.assertIn('followups', self.helper.prompt(record))
        self.assertEqual(self.speak(record, '<'*2000)['status'], 'invalid_text')
        self.assertEqual(self.speak(record, ' \n\t')['status'], 'invalid_text')
        self.pet._reminder_card = [{'id':'reminder'}]
        self.assertEqual(self.speak(record)['status'], 'unavailable')
        self.pet._reminder_card = []
        self.assertTrue(self.speak(record, '👩‍💻'*80)['ok'], 'Count visible graphemes, not UTF-16 units')
        self.assertEqual(len(self.spoken_text()), 1)

    def spoken_text(self): return [s for s in self.speech if s]

    def test_real_completion_hook_threshold_dedup_source_and_bounded_delivery(self):
        assistant = self.bind()
        record = SessionState(id='background-chat',title='后台长任务',action='prompt',prompt_started=self.now-90,
                              messages=[{'role':'assistant','text':'真实结果：完成。'+'x'*100000}])
        self.host.store.data['sessionMeta'] = {}; self.host.store.save = Mock()
        with patch('app.controller_runtime.time.monotonic', return_value=self.now):
            PiControllerMixin._finish_turn(self.host, record)
        self.assertFalse(self.helper.pending)
        record.prompt_started -= .001
        with patch('app.controller_runtime.time.monotonic', return_value=self.now):
            PiControllerMixin._finish_turn(self.host, record)
            PiControllerMixin._finish_turn(self.host, record)
        self.assertEqual(len(self.helper.pending), 1)
        brief = next(iter(self.helper.pending.values()))
        self.assertEqual(brief['sessionId'], 'background-chat')
        self.assertEqual(brief['source'], '后台长任务')
        self.assertEqual(len(brief['result']), 800)
        self.helper.flush()
        args = self.host._command_pi.call_args
        self.assertEqual(args.args, ('widget-notify',))
        self.assertIs(args.kwargs['record'], assistant)
        self.assertEqual(args.kwargs['notification']['data']['taskBriefings'][0], brief)
        self.assertFalse(self.helper.pending)
        self.helper.completed(assistant, {'elapsed':200,'state':'finished'})
        self.assertFalse(self.helper.pending, 'The assistant cannot notify itself recursively')

    def test_completion_storm_is_bounded_and_disabled_paths_do_not_backfill(self):
        self.bind()
        record = SessionState(id='task', title='任务', action='prompt')
        for i in range(200):
            record.prompt_started = i
            self.helper.completed(record, {'elapsed':100,'state':'finished'})
        self.assertEqual(len(self.helper.pending), 8)
        self.assertEqual(self.helper.overflow, 192)
        self.assertEqual(len(self.helper.seen), 128)
        self.manager.setEnabled('global-agents', False)
        self.assertFalse(self.helper.pending)
        self.assertFalse(self.helper.binding)
        self.helper.completed(record, {'elapsed':100,'state':'finished'})
        self.assertFalse(self.helper.pending)
        self.assertEqual(self.speak(self.bus.records[next(iter(self.bus.records))])['status'],'unavailable')

    def test_streaming_status_refresh_does_not_postpone_pending_delivery_timer(self):
        from PySide6.QtTest import QTest
        self.bind()
        record = SessionState(id='task', action='prompt', prompt_started=1)
        self.helper.completed(record, {'elapsed':100,'state':'finished'})
        remaining = self.helper.timer.remainingTime()
        QTest.qWait(100)
        self.helper.reconcile()
        record.prompt_started = 2
        self.helper.completed(record, {'elapsed':100,'state':'finished'})
        self.assertLess(self.helper.timer.remainingTime(), remaining - 50)


if __name__ == '__main__': unittest.main()
