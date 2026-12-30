import os, tempfile, unittest, uuid, json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from PySide6.QtCore import QObject, QCoreApplication, QUrl
from app.global_agents import GlobalAgents
from app.group_chat import open_attachment
from app.pi_sessions import SessionState, PiSessionPool

class Backend(QObject):
    def __init__(self,directory):
        super().__init__();self.store=SimpleNamespace(directory=Path(directory),data={'selectedModel':'test'})
        self.characterPacks=[{'id':v,'portrait':v+'.png','name':v} for v in ('yanami','komari','kaju')]
        self.characterStyle={'id':'komari'};self.gateway=SimpleNamespace(models=lambda **_:[{'id':'test'}]);self._sessions=[]
        self._pool=PiSessionPool(self);self._view=SessionState(workspace='/work/one');self._pool.touch(self._view)
        self._command_pi=Mock(return_value=True)
class Manager(QObject):
    def __init__(self,b):
        super().__init__();self.b=b;self.openPage=Mock(return_value=True);self.bridge=SimpleNamespace(notify=Mock())
class GlobalAgentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QCoreApplication.instance() or QCoreApplication([])
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.b=Backend(self.temp.name);self.m=Manager(self.b);self.g=GlobalAgents(self.m);self.g.start()
        self.id=self.g.handle('create',{'name':'协调员'})['id'];self.source=self.g.ensure(self.id)
    def tearDown(self):self.g.close();self.temp.cleanup()
    def dispatch(self):return self.g.execute('chat',{'targetId':self.g.identifier(self.b._view),'text':'检查测试'},self.source)

    def test_group_file_uses_the_windows_https_handler(self):
        attachment = Path(self.temp.name) / '交付 包.zip'
        browser = Path(self.temp.name) / 'Default Browser.exe'

        def association(flags, kind, protocol, verb, output, _length):
            self.assertEqual((flags, kind, protocol, verb), (0x1000, 2, 'https', 'open'))
            output.value = str(browser)
            return 0

        with (patch('app.group_chat.sys.platform', 'win32'),
              patch('ctypes.WinDLL', create=True) as win_dll,
              patch('app.group_chat.subprocess.DETACHED_PROCESS', 8, create=True),
              patch('app.group_chat.subprocess.CREATE_NEW_PROCESS_GROUP', 0x200, create=True),
              patch('app.group_chat.subprocess.CREATE_BREAKAWAY_FROM_JOB', 0x1000000, create=True),
              patch('app.group_chat.subprocess.Popen') as launch):
            query = win_dll.return_value.AssocQueryStringW
            query.side_effect = association
            self.assertTrue(open_attachment(attachment))
            url = bytes(QUrl.fromLocalFile(str(attachment)).toEncoded()).decode('ascii')
            launch.assert_called_once_with([str(browser), url], creationflags=0x1000208, cwd=str(browser.parent))
            query.side_effect = None
            query.return_value = 1
            self.assertFalse(open_attachment(attachment))
            launch.assert_called_once()
            query.return_value = 0
            query.side_effect = association
            denied = PermissionError()
            denied.winerror = 5
            launch.side_effect = denied
            with patch('app.group_chat.os.startfile', create=True) as shell:
                self.assertTrue(open_attachment(attachment))
                shell.assert_called_once_with(str(browser), 'open', url, str(browser.parent))

    def test_automatic_worktrees_never_use_a_cowork_folder(self):
        self.b.store.data['agent'] = {'automaticWorktrees': True}
        cowork = SessionState(cowork='fixed-role', workspace=str(self.temp.name))
        ordinary = SessionState(workspace=str(self.temp.name))
        self.g.agents[self.id]['tools'] = ['write']
        self.assertEqual(self.g.task_scope(cowork, self.source, ''), {})
        self.assertEqual(self.g.task_scope(self.source, cowork, ''), {})
        self.b._view = cowork
        self.assertEqual(self.g.task_scope(self.source, self.source, ''), {})
        with self.assertRaisesRegex(ValueError, 'Cowork'):
            self.g.task_scope(cowork, self.source, 'write')
        self.assertEqual(self.g.task_scope(ordinary, self.source, 'write')['access'], 'write')

    def test_worktree_inspection_defers_git_and_returns_only_short_display_names(self):
        identifier = uuid.uuid4().hex
        session_id = uuid.uuid4().hex
        info = {'path': str(self.g.worktrees.directory / identifier), 'branch': 'umeko/task-' + identifier}
        row = {'id': identifier, 'status': 'running', 'text': 'Update parser',
               'worktree': info, 'taskSessionId': session_id}
        self.g.requests[identifier] = row
        self.b._job = Mock()
        reply = Mock()
        with patch.object(self.g.worktrees, 'files', return_value=['draft.txt']) as files:
            self.g.handle('inspectWorktree', {'id': identifier}, reply=reply)
            files.assert_not_called()
            reply.assert_not_called()
            name, inspect = self.b._job.call_args.args
            row['status'] = 'failed'
            self.g._worktree_finished(name, {'ok': True, 'value': inspect()})
        details = reply.call_args.args[0]['result']
        self.assertEqual(details['sessions'], [session_id[:8]])
        self.assertEqual(details['files'], ['draft.txt'])
        self.assertEqual(details['running'], [])
        self.assertNotIn(identifier, details['branch'])
        self.assertNotIn(identifier, details['path'])
        self.assertEqual(row['worktree'], info)

    def test_first_pi_prompt_keeps_the_request_at_native_identity(self):
        caller = self.b._view
        caller.id = 'pending-' + caller.key
        request = self.dispatch()['requestId']
        self.g.observe(caller, {'type':'subagents'})
        caller.id = 'native-session'
        self.g.observe(caller, {'type':'session'})
        self.assertEqual(self.g.requests[request]['target'], 'session:native-session')

    def test_task_tool_approval_is_answered_in_the_task_session(self):
        task = SessionState(global_agent=self.id, agent_task_id='task',
                            approval={'id':'approval','method':'confirm'})
        self.g.member_sessions[self.id] = task
        with patch.object(self.b._pool, 'write') as write:
            result = self.g.handle('respond', {'id':self.id,'requestId':'approval','value':True})
        self.assertEqual(result, {'status':'answered'})
        write.assert_called_once_with(task, {'type':'ui_response','id':'approval','value':True})
    def create_request(self,key='first',**fields):
        return self.g.execute('create',{'requestKey':key,**fields},self.b._view)
    def test_agent_stop_state_tracks_pending_dispatch_without_a_requests_tab(self):
        identifier=self.dispatch()['requestId']
        self.assertNotIn('requests', self.g.snapshot())
        self.assertTrue(self.g.snapshot(self.id)['hasPendingDispatch'])
        self.g.finish(self.g.requests[identifier],'completed','真实完成结果')
        self.assertFalse(self.g.snapshot(self.id)['hasPendingDispatch'])
        self.assertEqual(self.g.requests[identifier]['result'],'真实完成结果')
        with self.assertRaises(ValueError):self.g.execute('reply',{'requestId':identifier,'result':'重复'},self.b._view)
    def test_each_global_agent_has_default_empty_persistent_skill_selection(self):
        self.assertEqual(self.g.snapshot()['agents'][0]['skills'],[])
        self.assertEqual(self.g.skill_config(self.source)['coordinatorSkills'],[])
        self.g.handle('update',{'id':self.id,'skills':['builtin:humanizer','builtin:humanizer','imported:personal']})
        self.assertEqual(self.g.agents[self.id]['skills'],['builtin:humanizer','imported:personal'])
        second=self.g.handle('create',{'name':'另一个'})['id']
        self.assertEqual(self.g.agents[second]['skills'],[])
        self.g.handle('update',{'id':self.id,'name':'保留选择'})
        self.assertEqual(self.g.agents[self.id]['skills'],['builtin:humanizer','imported:personal'])
        loaded=GlobalAgents(self.m)
        self.assertEqual(loaded.agents[self.id]['skills'],['builtin:humanizer','imported:personal']);loaded.close()
        self.g.handle('update',{'id':self.id,'skills':[]});self.assertEqual(self.g.agents[self.id]['skills'],[])
    def test_skill_configuration_is_validated_before_changing_the_agent(self):
        before=dict(self.g.agents[self.id])
        for skills in (True,{},['builtin:..'],['builtin:../secret'],['/etc/passwd'],[4],['builtin:a']*33):
            with self.assertRaises(ValueError):self.g.handle('update',{'id':self.id,'skills':skills})
            self.assertEqual(self.g.agents[self.id],before)
        for method in ('listSkills','importSkills','skillsJob'):
            with self.assertRaises(ValueError):self.g.handle(method,{},agent=True)
    def test_super_agent_creates_loads_and_detaches_its_own_skill(self):
        other = self.g.handle('create', {'name':'另一位'})['id']
        args = {'name':'weekly-brief', 'description':'Summarize: "work"\n---\nname: other', 'content':'# 周报\n记录进度'}
        result = self.g.execute('create_skill', args, self.source)
        path = self.g.root/'agent/skills/weekly-brief/SKILL.md'
        self.assertEqual(result['created'], 'imported:weekly-brief')
        self.assertEqual(result['skills'], ['imported:weekly-brief'])
        self.assertIn('记录进度', path.read_text(encoding='utf-8'))
        self.assertEqual(json.loads(path.read_text(encoding='utf-8').splitlines()[2].split(': ', 1)[1]), args['description'])
        with self.assertRaises(ValueError):
            self.g.execute('create_skill', {**args, 'content':'replace'}, self.source)
        self.assertIn('记录进度', path.read_text(encoding='utf-8'))
        state = self.g.execute('unmount', {'skills':result['skills']}, self.source)
        self.assertEqual(state, {'tools':[], 'skills':[]})
        self.assertTrue(path.exists())
        mount = {'skills':result['skills'], 'tools':['ls', 'read']}
        for _ in range(2):
            self.assertEqual(self.g.execute('mount', mount, self.source), mount)
        self.g.execute('unmount', {'tools':['ls']}, self.source)
        loaded = GlobalAgents(self.m)
        try:
            self.assertEqual(loaded.agents[self.id]['skills'], result['skills'])
            self.assertEqual(loaded.agents[self.id]['tools'], ['read'])
            self.assertEqual(loaded.agents[other]['skills'], [])
            self.assertEqual(loaded.agents[other]['tools'], [])
        finally:
            loaded.close()

    def test_self_management_rejects_other_targets_invalid_paths_and_borrowed_roles(self):
        for args in ({'tools':['super_agent']}, {'tools':['reminder']}, {'tools':['bash'], 'targetId':'agent:other'},
                     {'tools':['write'], 'skills':['imported:absent']}, {'skills':['builtin:../file']}, {}):
            with self.assertRaises(ValueError):
                self.g.execute('mount', args, self.source)
        for name in ('..', 'con', 'a--b', '/tmp/escape', 'a/b', 'bad\nname', 'builtin:pdf', 'humanizer'):
            with self.assertRaises(ValueError):
                self.g.execute('create_skill', {'name':name, 'description':'Test', 'content':'test'}, self.source)
        for record in (self.b._view, SessionState(global_agent=self.id, agent_task_read_only=True),
                       SessionState(global_agent=self.id, im_channel='unverified')):
            with self.assertRaises(ValueError):
                self.g.execute('mount', {'tools':['write']}, record)
        self.assertEqual(self.g.execute('self_status', {}, self.source), {'tools':[], 'skills':[]})

    def test_cancel_between_save_and_reload_rebuilds_at_next_turn(self):
        self.g.execute('mount', {'tools':['ls']}, self.source)
        self.assertTrue(self.source.coordinator_reload_pending)
        self.g.observe(self.source, {'type':'done'})
        self.assertTrue(self.source.stale)
        self.assertFalse(self.source.coordinator_reload_pending)
        self.assertEqual(self.g.skill_config(self.source)['coordinatorTools'], ['ls'])

    def test_skill_creation_rejects_linked_roots(self):
        outside = self.g.root/'outside'
        outside.mkdir()
        library = self.g.root/'agent/skills'
        library.parent.mkdir(exist_ok=True)
        try:
            library.symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest('Symlink creation unavailable')
        with self.assertRaises(ValueError):
            self.g.execute('create_skill', {'name':'escape', 'description':'test', 'content':'test'}, self.source)
        self.assertEqual(list(outside.iterdir()), [])

    def test_skill_creation_rolls_back_on_save_failure(self):
        with patch.object(self.g, 'save', side_effect=OSError('disk full')), self.assertRaises(OSError):
            self.g.execute('create_skill', {'name':'failed', 'description':'test', 'content':'test'}, self.source)
        self.assertFalse((self.g.root/'agent/skills/failed').exists())
        self.assertEqual(self.g.agents[self.id]['skills'], [])

    def test_legacy_weixin_history_is_display_only_and_bound_to_one_agent(self):
        channel = self.g.im_channel
        token = channel.link(self.id, 'b' * 32)
        folder = self.g.root / 'im-channels' / token / 'sessions'
        folder.mkdir(parents=True)
        text = '【外部私聊】\n' + json.dumps({'message': 'Old Weixin message'})
        entries = [{'type': 'session', 'id': 'old', 'cwd': str(folder.parent / 'workspace')},
                   {'type': 'message', 'id': 'a', 'parentId': None,
                    'message': {'role': 'user', 'content': text}}]
        (folder / 'old.jsonl').write_text(''.join(json.dumps(v) + '\n' for v in entries))
        view = self.g.select_conversation(self.id)
        self.g.weixin.job.result(timeout=3)
        self.app.processEvents()
        self.assertEqual(view.displayMessage(0)['text'], 'Old Weixin message')
        self.assertEqual(view.displayMessage(0)['imSource'], 'IM_weixin')
        self.assertFalse(self.source.messages)
        self.assertFalse(channel.channels)
        other = self.g.handle('create', {'name': 'Other'})['id']
        self.g.select_conversation(other)
        self.assertEqual(view.messageCount, 0)

    def test_external_turn_denies_collaboration_and_self_management(self):
        self.g.start_direct_turn = Mock()
        self.g.im_channel.start('a'*32, dict(agent=self.id, group='room', text='hello'), 'start', 'sample')
        for method, actions in [
            (self.g.execute, ('list', 'chat', 'reply', 'requests', 'set_model')),
            (self.g.manage_self, ('self_status', 'create_skill', 'mount', 'unmount')),
        ]:
            for action in actions:
                with self.subTest(action=action), self.assertRaisesRegex(ValueError, '外部 IM'):
                    method(action, {}, self.source)

    def test_channel_tool_delegation_resumes_without_builtin_reply(self):
        self.g.start_direct_turn = Mock()
        self.b.store.data['trustedDirectImWidgets'] = ['sample']
        self.m.entries = {'sample': {'lifecycle': 'application', 'permissions': ['sessions.manage']}}
        self.m.widget_tools = SimpleNamespace(declarations=lambda _: [{'scope': 'channel'}])
        bus = self.g.im_channel
        args = dict(id='a'*32, binding='b'*32, group='private', agent=self.id,
                    sender='Owner', text='Delegate', timestamp='now', replyMode='channel')
        bus.request('im.startDirect', args, 'sample')
        run = bus.active[self.source.key]
        result = self.dispatch()
        self.assertIn('private channel', result['next'])
        self.assertNotIn('IM_reply', result['next'])
        self.g.tick()
        self.assertEqual(run.delegations, {result['requestId']})
        self.g.observe(self.source, {'type': 'done'})
        self.assertTrue(run.waiting)
        self.b._command_pi.reset_mock()
        self.g.execute('reply', {'requestId': result['requestId'], 'result': 'ready'}, self.b._view)
        self.g.tick()
        self.b._command_pi.assert_called_once()
        call = self.b._command_pi.call_args
        self.assertEqual(call.args, ('widget-notify', self.source))
        self.assertEqual(call.kwargs['imTurn'], run.id)
        self.assertEqual(call.kwargs['notification']['data']['result'], 'ready')
        self.assertNotIn('IM_reply', call.kwargs['notification']['message'])
        self.assertFalse(run.waiting)
        self.assertFalse(run.delegations)

    def start_im_dispatch(self, channel='weixin'):
        self.g.start_direct_turn = Mock()
        bus = self.g.im_channel
        self.m.send = Mock()
        args = dict(id='a'*32, binding='b'*32, group='private', agent=self.id,
                    channel=channel, sender='Owner', text='Delegate a poem', timestamp='now')
        self.assertEqual(bus.request('im.startDirect', args, 'im-bot')['state'], 'running')
        run = bus.runs[args['id']]
        request = self.dispatch()['requestId']
        self.g.tick()
        self.assertEqual(run.delegations, {request})
        self.b._command_pi.reset_mock()
        return bus, run, request

    def im_delivery(self, bus, run, progress):
        done = Mock()
        bus.send_reply(self.source, {'text':'progress' if progress else 'answer', 'progress':progress}, done)
        delivery = self.m.send.call_args.args[1]['arguments']['data']
        self.assertEqual(delivery['id'], run.id)
        bus.request('im.sent', dict(id=run.id, deliveryId=delivery['deliveryId'], ok=True, error=''), 'im-bot')
        done.assert_called_once_with({'ok':True, 'status':'sent'})

    def test_warm_im_result_after_stop(self):
        with patch.object(self.source, 'process', Mock()), patch.object(self.source, 'ready', True):
            self.check_im_result_after_stop()

    def test_cold_im_result_after_stop(self):
        self.check_im_result_after_stop()

    def check_im_result_after_stop(self):
        bus, run, request = self.start_im_dispatch()
        self.g.observe(self.source, {'type':'done'})
        self.g.execute('reply', {'requestId':request, 'result':'answer'}, self.b._view)
        self.source.phase, self.source.cancelled, self.source.ready = 'running', True, True
        self.g.tick()
        self.b._command_pi.assert_not_called()
        self.assertIn(request, run.delegations)
        self.source.phase = 'idle'
        self.g.observe(self.source, {'type':'done'})
        self.g.tick()
        self.assertEqual(self.b._command_pi.call_args.kwargs['imTurn'], run.id)
        self.assertFalse(run.waiting or run.delegations)

    def test_direct_and_group_input_wait_for_stop(self):
        self.b._pool.write = Mock()
        for warm in (True, False):
            self.source.process, self.source.ready = Mock() if warm else None, warm
            self.source.phase, self.source.cancelled = 'running', True
            self.assertEqual(self.g.handle('send', {'id':self.id, 'text':'direct'})['status'], 'queued')
            self.g.tick()
            self.b._pool.write.assert_not_called()
            self.b._command_pi.assert_not_called()
            self.source.phase = 'idle'
            self.g.tick()
            self.assertEqual(self.b._command_pi.call_args.kwargs['text'], 'direct')
            self.assertEqual(self.g.handle('send', {'id':self.id, 'text':'idle'})['status'], 'accepted')
            self.assertEqual(self.b._command_pi.call_args.kwargs['text'], 'idle')
            self.b._command_pi.reset_mock()
            self.source.phase = 'running'
            self.g.enqueue_group_message({'targetId':'agent:'+self.id, 'name':'one'},
                {'author':'user','id':1,'text':'group','poke':False}, 'user',
                {'members':[], 'files':[], 'instruction':'read', 'chain':'chain'})
            self.g.tick()
            self.b._pool.write.assert_not_called()
            self.b._command_pi.assert_not_called()
            self.source.phase = 'idle'
            self.g.tick()
            update = self.b._command_pi.call_args.kwargs['notification']
            self.assertEqual(update['data']['text'], 'group')
            self.g.observe(self.source, {'type':'widget_delivery', 'id':update['id'], 'status':'delivered'})
            self.assertFalse(self.g.outbox)
            self.b._command_pi.reset_mock()

    def test_warm_chat_task_and_reply_after_stop(self):
        with patch.object(self.source, 'process', Mock()), patch.object(self.source, 'ready', True), \
                patch.object(self.b._view, 'process', Mock()), patch.object(self.b._view, 'ready', True):
            self.check_chat_task_and_reply_after_stop()

    def test_cold_chat_task_and_reply_after_stop(self):
        self.check_chat_task_and_reply_after_stop()

    def check_chat_task_and_reply_after_stop(self):
        caller = self.b._view
        caller.workspace = self.temp.name
        for access in ('', 'read'):
            self.source.phase, self.source.cancelled = 'running', True
            request = self.g.execute('chat', {'targetId':'agent:'+self.id, 'text':'question', 'access':access}, caller)['requestId']
            self.g.tick()
            self.b._command_pi.assert_not_called()
            self.source.phase = 'idle'
            self.g.observe(self.source, {'type':'done'})
            self.g.tick()
            target = self.b._command_pi.call_args.args[1]
            update = self.b._command_pi.call_args.kwargs['notification']
            self.assertEqual(update['requestId'], request)
            self.g.observe(target, {'type':'widget_delivery', 'id':update['id'], 'status':'delivered'})
            self.assertEqual(self.g.requests[request]['status'], 'running')
            self.b._command_pi.reset_mock()
            caller.phase, caller.cancelled = 'running', True
            self.g.execute('reply', {'requestId':request,'result':'answer'}, target)
            self.g.tick()
            self.b._command_pi.assert_not_called()
            caller.phase = 'idle'
            self.g.tick()
            reply = self.b._command_pi.call_args.kwargs['notification']
            self.assertEqual(reply['data']['result'], 'answer')
            self.g.observe(caller, {'type':'widget_delivery', 'id':reply['id'], 'status':'delivered'})
            self.b._command_pi.reset_mock()

    def test_failed_reply_and_cancelled_group_are_reported(self):
        self.b.toast = Mock()
        key = self.dispatch()['requestId']
        self.g.tick()
        update = self.b._command_pi.call_args.kwargs['notification']
        self.g.observe(self.b._view, {'type':'widget_delivery','id':update['id'],'status':'delivered'})
        self.g.execute('reply', {'requestId':key,'result':'answer'}, self.b._view)
        self.g.tick()
        reply = self.b._command_pi.call_args.kwargs['notification']
        self.g.observe(self.source, {'type':'widget_delivery','id':reply['id'],'status':'failed','error':'offline'})
        self.assertEqual(self.g.requests[key]['status'], 'failed')
        self.assertEqual(self.g.requests[key]['replyDelivery'], 'failed')
        self.assertIn('offline', self.g.error)
        self.g.enqueue_group_message({'targetId':'agent:'+self.id, 'name':'one'},
            {'author':'user','id':42,'text':'group','poke':False}, 'user',
            {'members':[], 'files':[], 'instruction':'read', 'chain':'chain'})
        self.g.tick()
        group = self.b._command_pi.call_args.kwargs['notification']
        self.g.observe(self.source, {'type':'widget_delivery','id':group['id'],'status':'cancelled'})
        self.assertEqual(self.g.group_deliveries[group['id']]['status'], 'cancelled')
        self.assertIn('#42', self.g.error)
        self.assertEqual(self.b.toast.emit.call_count, 2)

    def test_wrong_session_receipt_cannot_fail_request(self):
        key = self.dispatch()['requestId']
        self.g.tick()
        delivery = self.b._command_pi.call_args.kwargs['notification']['id']
        event = {'type':'widget_delivery', 'id':delivery, 'status':'failed'}
        self.g.observe(self.source, event)
        self.assertEqual(self.g.requests[key]['status'], 'sending')
        self.assertIn(delivery, self.g.outbox)
        self.g.observe(self.b._view, event)
        self.assertEqual(self.g.requests[key]['status'], 'failed')

    def test_cancelled_delivery_settles_without_timeout(self):
        key = self.dispatch()['requestId']
        self.g.tick()
        update = self.b._command_pi.call_args.kwargs['notification']
        self.g.observe(self.b._view, {'type':'widget_delivery','id':update['id'],'status':'cancelled'})
        self.assertNotIn(update['id'], self.g.outbox)
        self.assertEqual(self.g.requests[key]['status'], 'failed')

    def test_late_delegation_restores_im_tool_and_requires_a_new_delivery(self):
        bus, run, request = self.start_im_dispatch()
        self.im_delivery(bus, run, True)
        self.g.observe(self.source, {'type':'done'})
        self.assertTrue(run.waiting)
        self.assertEqual(bus.request('im.status', {'id':run.id}, 'im-bot')['state'], 'running')
        self.assertFalse(bus.send_reply(self.source, {'text':'unrelated'}, Mock())['ok'])
        self.g.execute('reply', {'requestId':request, 'result':'poem'}, self.b._view)
        self.g.tick()
        self.b._command_pi.assert_called_once()
        action, record = self.b._command_pi.call_args.args
        self.assertIs(record, self.source)
        self.assertEqual(action, 'widget-notify')
        kwargs = self.b._command_pi.call_args.kwargs
        self.assertEqual(kwargs['imTurn'], run.id)
        self.assertIn('微信', kwargs['directImPrompt'])
        self.assertEqual(kwargs['notification']['data']['result'], 'poem')
        self.assertNotIn(run.id, str(kwargs['notification']))
        self.assertFalse(run.delivered)
        self.assertFalse(run.waiting)
        self.im_delivery(bus, run, False)
        self.g.observe(self.source, {'type':'done'})
        self.assertEqual(run.state, 'completed')
        self.assertFalse(bus.owns(self.source))

    def test_early_result_waits_until_current_im_generation_finishes(self):
        bus, run, request = self.start_im_dispatch('feishu')
        self.g.execute('reply', {'requestId':request, 'result':'first'}, self.b._view)
        self.g.tick()
        self.b._command_pi.assert_not_called()
        self.g.observe(self.source, {'type':'done'})
        self.g.tick()
        self.assertIn('飞书', self.b._command_pi.call_args.kwargs['directImPrompt'])
        self.g.observe(self.source, {'type':'done'})
        self.assertEqual(run.state, 'failed')

    def test_im_disconnect_while_waiting_revokes_late_reply(self):
        bus, run, request = self.start_im_dispatch('qqbot')
        self.g.observe(self.source, {'type':'done'})
        bus.request('im.cancel', {'id':run.id}, 'im-bot')
        self.assertEqual(run.state, 'cancelled')
        self.g.execute('reply', {'requestId':request, 'result':'late'}, self.b._view)
        self.g.tick()
        self.assertNotIn('imTurn', self.b._command_pi.call_args.kwargs)
        self.assertFalse(bus.send_reply(self.source, {'text':'late'}, Mock())['ok'])

    def test_unrelated_dispatch_cannot_use_the_private_route(self):
        bus, run, request = self.start_im_dispatch()
        self.g.observe(self.source, {'type':'done'})
        other = self.dispatch()['requestId']
        self.g.finish(self.g.requests[other], 'completed', 'unrelated')
        self.g.tick()
        self.b._command_pi.assert_not_called()
        self.assertEqual(run.delegations, {request})
        self.g.execute('reply', {'requestId':request, 'result':'poem'}, self.b._view)
        self.g.tick()
        self.assertEqual(self.b._command_pi.call_args.kwargs['notification']['requestId'], request)

    def test_dropped_result_does_not_leave_im_waiting(self):
        bus, run, request = self.start_im_dispatch()
        self.g.observe(self.source, {'type':'done'})
        self.g.execute('reply', {'requestId':request, 'result':'poem'}, self.b._view)
        self.b._command_pi.return_value = False
        self.g.tick()
        self.assertEqual(run.state, 'failed')
        self.assertFalse(bus.owns(self.source))

    def test_linked_direct_self_change_reloads_the_same_desktop_agent(self):
        self.g.start_direct_turn = Mock()
        channel = self.g.im_channel
        channel.request('im.startDirect', dict(id='a'*32, binding='b'*32, group='微信私聊', agent=self.id,
                        sender='Owner', text='Mount ls', timestamp='now'), 'im-bot')
        caller = self.g.start_direct_turn.call_args.args[0]
        self.assertIs(caller, self.source)
        self.assertEqual(channel.channels, {})
        self.g.execute('mount', {'tools':['ls']}, caller)
        self.assertFalse(caller.stale)
        self.assertEqual(self.g.skill_config(self.source)['coordinatorTools'], ['ls'])
        self.g.observe(caller, {'type':'coordinator_reloaded', 'tools':['ls'], 'skills':[]})
        self.g.observe(caller, {'type':'done'})
        self.assertIs(self.g.ensure(self.id), caller)
        self.assertFalse(caller.stale)
        self.assertFalse(channel.is_direct(caller))

    def test_native_tools_are_per_agent_persistent_and_explicit(self):
        self.assertEqual(self.g.skill_config(self.source)['coordinatorTools'],[])
        self.g.handle('update',{'id':self.id,'tools':['read','write','read']})
        record=self.g.ensure(self.id)
        self.assertEqual(self.g.skill_config(record)['coordinatorTools'],['read','write'])
        other=self.g.handle('create',{'name':'保持默认'})['id']
        self.assertEqual(self.g.agents[other]['tools'],[])
        self.g.handle('update',{'id':self.id,'name':'保留工具'})
        self.assertEqual(next(row for row in self.g.snapshot()['agents'] if row['id']==self.id)['tools'],['read','write'])
        loaded=GlobalAgents(self.m)
        self.assertEqual(loaded.agents[self.id]['tools'],['read','write']);loaded.close()
        before=dict(self.g.agents[self.id])
        for value in (True,{},['subagent'],['send_to_user'],['read']*9,[1]):
            with self.assertRaises(ValueError):self.g.handle('update',{'id':self.id,'tools':value})
            self.assertEqual(self.g.agents[self.id],before)
        with self.assertRaises(ValueError):self.g.handle('update',{'id':self.id,'tools':['bash']},agent=True)
        record=self.g.ensure(self.id);record.phase='prompting'
        with self.assertRaises(ValueError):self.g.handle('update',{'id':self.id,'tools':[]})
        record.phase='idle'
        self.g.handle('update',{'id':self.id,'tools':[]})
        self.assertEqual(self.g.skill_config(self.g.ensure(self.id))['coordinatorTools'],[])
    def test_failed_coordinator_snapshot_preserves_request_report_with_partial_text(self):
        identifier='12345678-1234-1234-1234-123456789abc'
        self.source.messages=[{'role':'assistant','text':'partial coordinator reply','error':True,
            'stopReason':'error','errorMessage':'Provider failed [Umeko:'+identifier+']'}]
        row=self.g.snapshot(self.id)['messages'][-1]
        self.assertEqual(row['diagnosticId'],identifier)
        self.assertEqual(row['activity'][0]['text'],'partial coordinator reply')
        self.assertTrue(row['activity'][-1]['error'])
    def test_system_character_changes_widget_art_without_overwriting_agent_identity(self):
        original = dict(self.g.agents[self.id])
        self.b.characterPacks.append({'id':'system','name':'默认助手','portrait':'robot.png','replyPortrait':'robot.png'})
        self.b.characterStyle = {'id':'system'}
        snapshot = self.g.snapshot(self.id)
        self.assertTrue(all(row['portrait']=='robot.png' for row in snapshot['appearances']))
        self.assertEqual(snapshot['agents'][0]['portrait'], 'robot.png')
        self.assertEqual(snapshot['agents'][0]['replyPortrait'], 'robot.png')
        self.assertEqual(self.g.agents[self.id], original)
        self.b.characterStyle = {'id':'komari'}
        self.assertEqual(self.g.snapshot(self.id)['agents'][0]['portrait'], 'komari.png')
    def test_direct_create_list_delete_and_retry_after_restart(self):
        created = self.create_request(name='研究员', instructions='整理资料', character='kaju')
        self.assertEqual(created['status'], 'created')
        self.assertEqual(created['model'], 'test')
        self.m.openPage.assert_not_called()
        caller = self.b._view
        caller.id = 'permanent'
        self.g.observe(caller, {'type':'session'})
        self.g.save()
        loaded = GlobalAgents(self.m)
        self.addCleanup(loaded.close)
        loaded.start()
        other = SessionState(id=caller.id)
        self.assertEqual(loaded.execute('create', {'requestKey':'first'}, other), created)
        self.assertEqual({row['id'] for row in loaded.execute('list', {}, other)['targets'] if not row['isSelf']},
                         {'agent:'+self.id, created['targetId']})
        self.assertEqual(loaded.execute('delete', {'targetId':created['targetId']}, other)['status'], 'deleted')
        self.assertNotIn(created['id'], loaded.agents)
        self.assertNotEqual(loaded.execute('create', {'requestKey':'first'}, other)['id'], created['id'])

    def test_direct_creation_validates_fields_identity_and_limit(self):
        for args in ({'name':'a'*61}, {'model':'invalid'}, {'character':'invalid'}, {'requestKey':'a'*81},
                     {'role':'invalid'}, {'instructions':'a'*8001}):
            with self.assertRaises(ValueError): self.g.execute('create', args, self.b._view)
        for action, args in [('create', {}), ('delete', {'targetId':'agent:'+self.id})]:
            with self.assertRaises(ValueError): self.g.execute(action, args, self.source)
        with self.assertRaises(ValueError):
            self.g.execute('delete', {'targetId':self.g.identifier(self.b._view)}, self.b._view)
        for i in range(15):
            self.g.execute('create', {}, self.b._view)
        with self.assertRaises(ValueError): self.g.execute('create', {}, self.b._view)
        self.assertEqual(len(self.g.agents), 16)

    def test_global_can_initiate_and_continue_across_sessions(self):
        other = SessionState(id='second', title='B')
        self.b._pool.touch(other)
        targets = self.g.execute('list', {}, self.source)['targets']
        self.assertEqual({r['id'] for r in targets if r['kind']=='session'},
                         {self.g.identifier(self.b._view), 'session:second'})
        for text in ('first', 'follow-up'):
            req = self.g.execute('chat', {'targetId':'session:second', 'text':text}, self.source)
            self.g.tick()
            self.g.execute('reply', {'requestId':req['requestId'], 'result':text}, other)
        self.assertEqual([r['result'] for r in self.g.execute('requests', {}, other)['requests']], ['first','follow-up'])
        self.assertEqual(self.g.execute('requests', {}, self.b._view)['requests'], [])

    def test_private_plugin_and_read_only_history_are_not_conversations(self):
        self.b.store.data['sessionMeta'] = {'private':{'pluginSession':{'plugin':'demo'}}}
        self.b._sessions = [{'id':'private', 'title':'internal'}]
        self.b._pool.touch(SessionState(id='archive', history_only=True))
        visible = {r['id'] for r in self.g.execute('list', {}, self.source)['targets']}
        for target in ('session:private', 'session:archive'):
            self.assertNotIn(target, visible)
            with self.assertRaises(ValueError):
                self.g.execute('chat', {'targetId':target, 'text':'hello'}, self.source)

    def test_serial_queue_priority_cancellation_and_result_back_to_ordinary_sender(self):
        caller=self.b._view;destination='agent:'+self.id
        def send(text):return self.g.execute('chat',{'targetId':destination,'text':text},caller)['requestId']
        first=send('first');second=send('second');third=send('third')
        self.source.busy=True;self.g.tick();self.b._command_pi.assert_not_called()
        self.assertEqual([row['id'] for row in self.g.snapshot(self.id)['queue']],[first,second,third])
        self.g.handle('prioritizeRequest',{'id':third});self.g.handle('cancelRequest',{'id':second})
        self.source.busy=False;self.g.tick();self.assertEqual(self.g.requests[third]['status'],'sending');self.assertEqual(self.g.requests[first]['status'],'queued')
        self.assertEqual(self.b._command_pi.call_count,2) # cancellation receipt and one task
        with self.assertRaises(ValueError):self.g.execute('reply',{'requestId':first,'result':'too early'},self.source)
        self.g.execute('reply',{'requestId':third,'result':'hello'},self.source)
        self.assertTrue(any(row['target']==self.g.identifier(caller) and row['data']['result']=='hello' and row['wake'] for row in self.g.outbox.values()))
        self.g.tick();self.assertEqual(self.g.requests[first]['status'],'sending');self.assertEqual(self.g.requests[second]['status'],'cancelled')
        self.g.handle('cancelRequest', {'id':first})
        self.assertEqual(self.g.requests[first]['status'],'cancelled')
    def test_live_agents_take_messages_progress_and_results_without_interrupting(self):
        self.b._pool.write = Mock()
        for receiver in (self.source, self.b._view):
            receiver.phase, receiver.action = 'running', 'prompt'
            receiver.ready, receiver.process = True, Mock()
        requests = [self.dispatch()['requestId'] for _ in range(2)]
        self.g.tick()
        def receive(index, record, rid, wake):
            receiver, payload = self.b._pool.write.call_args_list[index].args
            self.assertIs(record, receiver)
            self.assertEqual(payload['type'], 'widget-notify')
            update = payload['notification']
            self.assertEqual(update['requestId'], rid)
            self.assertTrue(update['afterTools'])
            self.assertEqual(update['wake'], wake)
            self.g.observe(receiver, dict(type='widget_delivery', id=update['id'], status='queued'))
            item = self.g.outbox[update['id']]
            item['sent'] -= 80
            self.g.tick()
            self.assertIn(update['id'], self.g.outbox)
            self.g.observe(receiver, dict(type='widget_delivery', id=update['id'], status='delivered'))
            self.assertNotIn(update['id'], self.g.outbox)
        for n, rid in enumerate(requests):
            receive(n, self.b._view, rid, True)
            self.assertEqual(self.g.requests[rid]['status'], 'running')
        for n, status in enumerate(('progress', 'completed'), 2):
            self.g.execute('reply', dict(requestId=requests[0], result='response', status=status), self.b._view)
            self.g.tick()
            receive(n, self.source, requests[0], status == 'completed')
        reverse = self.g.execute('chat', dict(targetId='agent:'+self.id, text='check'), self.b._view)
        self.g.tick()
        receive(4, self.source, reverse['requestId'], True)
        self.assertEqual(self.b._pool.write.call_count, 5)
        self.b._command_pi.assert_not_called()
        self.assertEqual(self.g.requests[requests[0]]['replyDelivery'], 'delivered')
        for receiver in (self.source, self.b._view):
            self.assertTrue(receiver.busy)
            self.assertFalse(receiver.cancelled)
            self.assertEqual(receiver.action, 'prompt')
            receiver.process = None

    def test_unanswered_request_does_not_lock_an_idle_conversation(self):
        request = self.dispatch()['requestId']
        self.g.tick()
        record = self.b._view
        first = self.b._command_pi.call_args.kwargs['notification']
        self.g.observe(record, dict(type='widget_delivery', id=first['id'], status='delivered'))
        self.g.observe(record, dict(type='done', action='widget-notify'))
        self.assertEqual(self.g.requests[request]['status'], 'running')
        second = self.dispatch()['requestId']
        self.g.tick()
        self.assertEqual(self.b._command_pi.call_args.kwargs['notification']['requestId'], second)

    def test_results_to_busy_global_use_the_same_queue_without_changing_completed_work(self):
        request=self.dispatch()['requestId'];self.g.tick()
        self.source.busy=True;self.g.execute('reply',{'requestId':request,'result':'finished'},self.b._view)
        self.b._command_pi.reset_mock();self.g.tick();self.b._command_pi.assert_not_called()
        queued=self.g.snapshot(self.id)['queue'];self.assertEqual(len(queued),1);self.assertTrue(queued[0]['id'].startswith('message:'))
        self.assertIn('finished',queued[0]['text'])
        self.g.handle('prioritizeRequest',{'id':queued[0]['id']});self.g.handle('cancelRequest',{'id':queued[0]['id']})
        self.assertFalse(self.g.pending_queue(self.id));self.assertEqual(self.g.requests[request]['status'],'completed')
    def test_legacy_grants_do_not_restrict_or_reappear(self):
        import json
        state = json.loads(self.g.registry.read_text())
        state.update(bridges={'draft:'+self.b._view.key: []}, allowAutomaticCreation=False,
                     creationRequests=[dict(id='a'*32, status='awaiting_approval')])
        self.g.registry.write_text(json.dumps(state))
        loaded = GlobalAgents(self.m)
        loaded.start()
        try:
            self.assertFalse(loaded.creation_requests)
            self.assertEqual(loaded.execute('chat', {'targetId':'agent:'+self.id, 'text':'hello'}, self.b._view)['status'], 'accepted')
            self.assertNotIn('creationDraft', loaded.snapshot())
        finally:
            loaded.close()
        self.assertFalse({'bridges','allowAutomaticCreation'} & json.loads(self.g.registry.read_text()).keys())
    def test_appearance_defaults_existing_candidates_and_persists(self):
        self.assertEqual(self.g.agents[self.id]['character'],'komari')
        other=self.g.handle('create',{'name':'八奈见','character':'yanami'})['id'];self.assertEqual(self.g.agents[other]['character'],'yanami')
        with self.assertRaises(ValueError):self.g.handle('create',{'name':'bad','character':'missing'})
        self.g.save();loaded=GlobalAgents(self.m);self.assertEqual(loaded.agents[self.id]['character'],'komari');loaded.close()
    def test_optional_names_number_only_automatic_names_and_survive_edits(self):
        first=self.g.handle('create',{'name':'   ','character':'yanami'})['id']
        self.assertEqual(self.g.agents[first]['name'],'yanami')
        second=self.g.handle('create',{'character':'yanami'})['id']
        self.assertEqual([self.g.agents[k]['name'] for k in (first,second)],['yanami-1','yanami-2'])
        self.g.handle('update',{'id':first,'name':'','character':'yanami'})
        self.assertEqual(self.g.agents[first]['name'],'yanami-1')
        custom=self.g.handle('create',{'name':'custom','character':'yanami'})['id']
        third=self.g.handle('create',{'character':'yanami'})['id']
        self.assertEqual(self.g.agents[third]['name'],'yanami-3');self.assertEqual(self.g.agents[custom]['name'],'custom')
        self.g.save();loaded=GlobalAgents(self.m)
        self.assertTrue(loaded.agents[first]['autoName']);self.assertEqual(loaded.agents[second]['name'],'yanami-2');loaded.close()
    def test_native_caller_is_explicit_even_when_another_chat_is_visible(self):
        other=self.g.handle('create',{'name':'另一个'})['id'];second=self.g.ensure(other)
        result=self.g.execute('list',{},second)
        self.assertEqual(result['self']['id'],'agent:'+other)
        self.assertEqual(result['self']['name'],'另一个')
        self.assertEqual([row['id'] for row in result['targets'] if row['isSelf']],['agent:'+other])
        self.assertIn(self.g.identifier(self.b._view), [row['id'] for row in result['targets']])
        self.assertIn('"id": "agent:'+other+'"',self.g.prompt(second))
        self.assertIn('"name": "另一个"',self.g.prompt(second))
    def test_send_marks_the_native_echo_and_failed_start_rolls_it_back(self):
        self.g.handle('send',{'id':self.id,'text':'pending'})
        self.assertTrue(self.source.optimistic_user)
        self.source.optimistic_user=False;self.source.messages=[]
        self.b._command_pi.return_value=False
        with self.assertRaises(ValueError):self.g.handle('send',{'id':self.id,'text':'failed'})
        self.assertFalse(self.source.optimistic_user);self.assertFalse(self.source.messages)
    def test_rich_projection_keeps_tool_arguments_and_merges_assistant_steps(self):
        self.source.messages=[{'role':'user','text':'test'},{'role':'assistant','thinking':'reason','text':'','tools':[{'id':'test','name':'super_agent','state':'done','arguments':{'action':'list'},'result':'members'}]},{'role':'assistant','text':'```python\nprint(1)\n```'}]
        rows=self.g.snapshot(self.id)['messages']
        self.assertEqual(len(rows),2)
        self.assertEqual([step['kind'] for step in rows[-1]['activity']],['thinking','tools','text'])
        self.assertEqual(rows[-1]['tools'][0]['arguments']['action'],'list')
        self.g.save();loaded=GlobalAgents(self.m);self.assertEqual(loaded.snapshot(self.id)['messages'][-1]['tools'][0]['result'],'members');loaded.close()
        legacy=self.g.messages([{'role':'assistant','toolsText':'saved summary'}])
        self.assertEqual(legacy[0]['tools'][0]['result'],'saved summary')
    def test_native_identity_and_explicit_completion(self):
        reply=self.dispatch();request=reply['requestId'];self.assertEqual(reply['status'],'accepted')
        self.g.tick();self.assertTrue(self.b._command_pi.called);sent=self.b._command_pi.call_args.kwargs['notification'];self.assertIn(request,sent['message'])
        impostor=SessionState()
        with self.assertRaises(ValueError):self.g.execute('reply',{'requestId':request,'result':'forged'},impostor)
        self.g.observe(self.b._view,{'type':'widget_delivery','id':sent['id'],'status':'delivered'})
        self.assertEqual(self.g.requests[request]['status'],'running')
        self.g.execute('reply',{'requestId':request,'result':'通过'},self.b._view)
        self.assertEqual(self.g.requests[request]['status'],'completed')
        self.assertTrue(any(v['target']=='agent:'+self.id and v['wake'] for v in self.g.outbox.values()))
        with self.assertRaises(ValueError):self.g.execute('reply',{'requestId':request,'result':'again'},self.b._view)
    def test_draft_to_native_id_keeps_routing(self):
        request=self.dispatch()['requestId'];self.g.tick();self.b._view.id='native-id';self.g.observe(self.b._view,{'type':'ready'})
        self.assertEqual(self.g.requests[request]['target'],'session:native-id')
        self.g.execute('reply',{'requestId':request,'result':'done'},self.b._view)
    def test_deletion_cancels_queued_work_and_late_reply(self):
        request = self.dispatch()['requestId']
        self.g.execute('delete', {'targetId':'agent:'+self.id}, self.b._view)
        self.assertEqual(self.g.requests[request]['status'],'cancelled')
        with self.assertRaises(ValueError):self.g.execute('reply',{'requestId':request,'result':'late'},self.b._view)
    def test_restart_does_not_replay_pending_requests(self):
        request=self.dispatch()['requestId'];self.g.save();loaded=GlobalAgents(self.m)
        self.assertEqual(loaded.requests[request]['status'],'interrupted');self.assertFalse(loaded.outbox);loaded.close()
    def test_ordinary_can_wake_a_stopped_peer_and_receive_its_reply_after_stop(self):
        caller = self.b._view
        target = SessionState(id='peer', title='Peer', cancelled=True, phase='running', stop_token='old')
        self.b._pool.touch(target)
        listing = self.g.execute('list', {}, caller)
        peers = {row['id'] for row in listing['targets'] if not row['isSelf']}
        self.assertEqual(peers, {'session:peer', 'agent:'+self.id})
        with self.assertRaises(ValueError):
            self.g.execute('chat', {'targetId':listing['self']['id'], 'text':'self'}, caller)
        with self.assertRaises(ValueError):
            self.g.handle('create', {'name':'forged'}, agent=True)

        request = self.g.execute('chat', {'targetId':'session:peer', 'text':'new task'}, caller)['requestId']
        self.g.tick()
        self.b._command_pi.assert_not_called()
        target.phase, target.stop_token, target.stop_state = 'idle', '', 'stopped'
        self.g.observe(target, {'type':'done'})
        self.g.tick()
        send = self.b._command_pi.call_args
        self.assertIs(send.args[1], target)
        update = send.kwargs['notification']
        self.assertTrue(update['wake'])
        self.assertEqual(update['data']['task'], 'new task')
        target.cancelled = False
        self.g.observe(target, {'type':'widget_delivery','id':update['id'],'status':'delivered'})
        caller.cancelled, caller.stop_state = True, 'stopped'
        self.g.execute('reply', {'requestId':request, 'result':'answer'}, target)
        self.g.tick()
        reply = self.b._command_pi.call_args
        self.assertIs(reply.args[1], caller)
        self.assertTrue(reply.kwargs['notification']['wake'])
        self.assertEqual(reply.kwargs['notification']['data']['result'], 'answer')
        self.assertEqual(self.b._command_pi.call_count, 2)

    def test_saved_peer_uses_its_own_settings_and_waits_for_kernel_after_stop(self):
        row = {'id':'saved', 'title':'Saved session', 'file':'saved.jsonl'}
        self.b._sessions = [row, {'id':'history', 'backend':'dsh'}]
        self.b._saved_pi_record = Mock(return_value=SessionState(id='saved'))
        caller = self.b._view
        targets = {r['id'] for r in self.g.execute('list', {}, caller)['targets']}
        self.assertIn('session:saved', targets)
        self.assertNotIn('session:history', targets)
        self.b.kernelBusy = True
        request = self.g.execute('chat', {'targetId':'session:saved', 'text':'new task'}, caller)['requestId']
        self.b._saved_pi_record.assert_called_once_with(row, read_transcript=False)
        target = self.b._pool.find('saved')
        self.g.observe(target, {'type':'exit', 'stopped':True})
        self.g.tick()
        self.assertEqual(self.g.requests[request]['status'], 'queued')
        self.b._command_pi.assert_not_called()
        self.b.kernelBusy = False
        self.g.tick()
        self.assertIs(self.b._command_pi.call_args.args[1], target)

    def test_rapid_dispatch_waits_in_order_without_sender_or_target_quotas(self):
        requests = [self.dispatch()['requestId'] for _ in range(130)]
        self.g.tick()
        self.assertEqual(self.b._command_pi.call_count, 1)
        self.assertEqual(self.b._command_pi.call_args.kwargs['notification']['requestId'], requests[0])
        self.assertTrue(all(self.g.requests[key]['status']=='queued' for key in requests[1:]))

    def test_transcript_budget(self):
        rows=self.g.messages([{'role':'assistant','text':'x'*10000,'thinking':'y'*10000}]*100)
        self.assertLessEqual(len(rows),64);self.assertLessEqual(sum(len(v['text'])+len(v['thinking']) for v in rows),96000)
    def test_target_crash_is_reported_without_waiting_for_timeout(self):
        request=self.dispatch()['requestId']
        self.b._view.failed=True;self.g.observe(self.b._view,{'type':'exit'})
        self.assertEqual(self.g.requests[request]['status'],'failed')
        self.assertTrue(any(v['target']=='agent:'+self.id for v in self.g.outbox.values()))
    def test_confirmation_is_bound_to_the_selected_native_instance(self):
        self.source.approval={'id':'confirm-one','method':'confirm'}
        self.b._pool.write=Mock()
        with self.assertRaises(ValueError):self.g.handle('respond',{'id':self.id,'requestId':'stale','value':True})
        self.g.handle('respond',{'id':self.id,'requestId':'confirm-one','value':False})
        self.b._pool.write.assert_called_once_with(self.source,{'type':'ui_response','id':'confirm-one','value':False})
        self.assertFalse(self.source.approval)
    def test_own_context_only(self):
        other=self.g.handle('create',{'name':'other'})['id'];self.g.agents[other]['sessionFile']=str(Path(self.temp.name)/'someone-else.jsonl')
        Path(self.g.agents[other]['sessionFile']).write_text('{}')
        with self.assertRaises(ValueError):self.g.ensure(other)
    def test_delete_stops_only_owned_session(self):
        normal=self.b._view;self.g.handle('delete',{'id':self.id});self.assertNotIn(self.id,self.g.agents);self.assertIn(normal.key,self.b._pool.records)
if __name__=='__main__':unittest.main()
