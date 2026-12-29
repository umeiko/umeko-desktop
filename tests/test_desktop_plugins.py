"""Desktop plugin ZIP, worker, session boundary and bounded demo regressions."""
import copy, importlib.util, json, os, shutil, stat, subprocess, sys, tempfile, time, unittest, zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'plugin-runtime'))
from umeko_plugin_sdk import Context, PluginError
from umeko_plugin_sdk.packages import install, validate
from PySide6.QtCore import QObject, Signal, QCoreApplication, QTimer, QUrl
from PySide6.QtTest import QTest
from app.desktop_plugins import DesktopPlugins

class Pool(QObject):
    event=Signal(object,object)
    def __init__(self,record):super().__init__();self.records={record.key:record};self.writes=[]
    def write(self,record,event):self.writes.append((record.key,event))
    def find(self,identifier):return next((row for row in self.records.values() if row.id==identifier),None)

class Host(QObject):
    attachmentsChanged=Signal()
    viewChanged=Signal();chatChanged=Signal();toast=Signal(str);documentRequested=Signal(str,str,str);widgetDocumentRequested=Signal(str,str,str,str);editorText=Signal(str)
    def __init__(self,directory):
        super().__init__();self.root=ROOT;self.store=SimpleNamespace(directory=directory/'profile', data={'selectedModel':'fixture-model'})
        self.characterStyle={'id':'yanami'}
        self._view=SimpleNamespace(attachments=[],key='token-one',id='session-one',workspace=str(directory/'workspace'),title='Fixture',busy=False,global_agent='',failed=False,cancelled=False,messages=[{'role':'user','text':'fixture context'}])
        self._pool=Pool(self._view)
        Path(self._view.workspace).mkdir();self.sent=[];self.attached=[];self.revealed=[];self.skill_changes=[]
    def _skills_widget_changed(self,record=None):self.skill_changes.append(record)
    def send(self,text):self.sent.append((self._view.id,text,False))
    def steer(self,text):self.sent.append((self._view.id,text,True))
    def attachChatboxFile(self,path):self.attached.append(path)
    def setDraft(self,text):self._view.draft=text
    def openChatboxPath(self,path,reveal):self.revealed.append((path,reveal))

class WidgetManifestTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / 'widget'
        shutil.copytree(ROOT / 'umeko-plugins/file-tree', self.folder)
        self.path = self.folder / 'manifest.json'
        self.manifest = json.loads(self.path.read_text(encoding='utf-8'))

    def test_many_widget_tools_can_share_one_method(self):
        for count in (16, 17, 32, 65):
            with self.subTest(count=count):
                tools = {f'widget_{i}': {'method': 'list', 'scope': 'session'} for i in range(1, count + 1)}
                self.manifest['agent']['tools'] = tools
                self.path.write_text(json.dumps(self.manifest), encoding='utf-8')
                self.assertEqual(validate(self.folder)[0]['agent']['tools'], tools)

    def test_widget_tool_validation_and_manifest_limits(self):
        agent = self.manifest['agent']
        spec = agent['methods']['list']
        for change, error in (
            ({'methods': {f'rpc{i}': spec for i in range(65)}}, '公开方法清单无效'),
            ({'tools': []}, '工具清单无效'),
            ({'tools': {'widget_lookup': {'method': 'list', 'scope': 'unknown'}}}, '引用公开方法'),
            ({'tools': {'send_to_user': {'method': 'list', 'scope': 'session'}}}, '引用公开方法'),
        ):
            with self.subTest(change=change):
                self.path.write_text(json.dumps({**self.manifest, 'agent': {**agent, **change}}), encoding='utf-8')
                with self.assertRaisesRegex(PluginError, error):
                    validate(self.folder)
        self.path.write_bytes(json.dumps(self.manifest).encode('utf-8').ljust(65537))
        with self.assertRaisesRegex(PluginError, '插件清单过大'):
            validate(self.folder)


class DesktopPluginTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QCoreApplication.instance() or QCoreApplication([])
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.path=Path(self.temp.name).resolve()
        self.host=Host(self.path);self.manager=DesktopPlugins(self.host);self.addCleanup(self.manager.close)
        self.responses={};self.manager.response.connect(lambda key,value:self.responses.__setitem__(key,value))
    def wait(self,predicate):
        deadline=time.monotonic()+8
        while time.monotonic()<deadline:
            self.app.processEvents()
            if predicate():return
            time.sleep(.01)
        self.fail('Plugin operation timed out: '+self.manager.status+' '+str(self.manager.page))
    def call(self,method,args=None):
        key=self.manager.call(method,json.dumps(args or {}));self.assertTrue(key)
        self.wait(lambda:key in self.responses);return self.responses[key]

    def test_scheduled_tasks_defaults_on_and_respects_explicit_opt_out(self):
        self.assertTrue(self.manager.enabled('scheduled-tasks'))
        self.assertTrue(self.manager.session_enabled('scheduled-tasks'))
        stopped = []
        self.manager.workers['scheduled-tasks']['process'].finished.connect(lambda *_: stopped.append(True))
        self.manager.setEnabled('scheduled-tasks', False)
        self.wait(lambda: bool(stopped))
        self.manager.synchronize()
        self.assertFalse(self.manager.enabled('scheduled-tasks'))
        self.assertNotIn('scheduled-tasks', self.manager.workers)
        self.assertFalse(json.loads(self.manager.registry.read_text())['enabled']['scheduled-tasks'])
        self.manager.close()
        restored = DesktopPlugins(self.host)
        try:
            self.assertFalse(restored.enabled('scheduled-tasks'))
            self.assertNotIn('scheduled-tasks', restored.workers)
        finally:restored.close()

    def test_prompt_page_gets_native_revision_without_access_to_chat_messages(self):
        self.manager._page = 'system-prompt'
        self.host._view.search_leaf = 'native-revision-one'
        self.manager.synchronize()
        self.assertEqual(self.manager.session['leafId'], 'native-revision-one')
        self.assertNotIn('messages', self.manager.session)
        revisions = []
        self.manager.sessionChanged.connect(lambda: revisions.append(self.manager.session['leafId']))
        self.host._view.search_leaf = 'native-revision-two'
        self.manager.synchronize()
        self.manager.synchronize()
        self.assertEqual(revisions, ['native-revision-two'])

    def test_application_close_releases_default_scheduler_lock_before_returning(self):
        from PySide6.QtCore import QLockFile
        self.wait(lambda:self.manager.workers['scheduled-tasks']['ready'])
        lock = QLockFile(str(self.manager.root / 'state/scheduled-tasks/application/scheduler.lock'))
        lock.setStaleLockTime(0)
        self.assertFalse(lock.tryLock(0))
        self.manager.close()
        self.assertTrue(lock.tryLock(0), 'Worker tree must release its lock before profile cleanup/restart')
        lock.unlock()

    def test_optional_agent_prompt_is_literal_bounded_and_backward_compatible(self):
        with tempfile.TemporaryDirectory() as name:
            folder=Path(name)/'widget';shutil.copytree(ROOT/'umeko-plugins/file-tree',folder)
            file=folder/'manifest.json';original=json.loads(file.read_text(encoding='utf-8'))
            self.assertNotIn('prompt',validate(folder)[0]['agent'])
            for prompt in ('', '  \n', 'Use widgets.docs before calling this Widget.', '中'*2730):
                manifest={**original,'agent':{**original['agent'],'prompt':prompt}}
                file.write_text(json.dumps(manifest),encoding='utf-8')
                self.assertEqual(validate(folder)[0]['agent']['prompt'],prompt)
            for prompt in (None, False, 1, [], {}, '中'*2731, 'x'*8193):
                file.write_text(json.dumps({**original,'agent':{**original['agent'],'prompt':prompt}}),encoding='utf-8')
                with self.subTest(prompt_type=type(prompt).__name__),self.assertRaisesRegex(PluginError,'agent.prompt'):
                    validate(folder)

    def test_prompt_sources_follow_callers_and_do_not_start_workers(self):
        manager=self.manager
        owner=self.host._view
        manager.entries.update({
            'prompt-a':{'id':'prompt-a','name':'A','builtin':False,'agent':{'prompt':'A instructions'}},
            'prompt-b':{'id':'prompt-b','name':'B','builtin':False,'agent':{'prompt':'B instructions'}},
            'prompt-service':{'id':'prompt-service','name':'Service','lifecycle':'application','agent':{'prompt':'Service instructions'}},
            'empty':{'id':'empty','builtin':True,'agent':{'prompt':'  '}},
        })
        other=SimpleNamespace(id='other',key='other-key',global_agent='')
        manager.settings={'sessions':{owner.id:['prompt-a'],other.id:['prompt-b']},'enabled':{'prompt-service':True,'scheduled-tasks':False}}
        with patch.object(manager,'start',side_effect=AssertionError('Prompt discovery must not start a worker')):
            self.assertEqual([s['id'] for s in manager.prompt_sources(owner)],['prompt-a','prompt-service'])
            self.assertEqual([s['id'] for s in manager.prompt_sources(other)],['prompt-b','prompt-service'])
            owner._plugin_policy = {'allowedTools': ['read']}
            manager.entries['prompt-service']['agent']['prompt'] = 'Use umeko_desktop to call widgets.docs'
            self.assertEqual([s['id'] for s in manager.prompt_sources(owner)], ['prompt-a'])
            owner._plugin_policy = {'allowedTools': ['umeko_desktop']}
            manager.settings['enabled']['prompt-a']=False
            self.assertEqual([s['id'] for s in manager.prompt_sources(owner)],['prompt-service'])
            manager.settings['enabled']['prompt-service']=False
            self.assertEqual(manager.prompt_sources(owner),[])
            manager.settings['enabled']['prompt-a']=True
            manager.settings['sessions'][owner.id]=[]
            self.assertEqual(manager.prompt_sources(owner),[])
            del manager.settings['sessions'][owner.id]
            manager.settings['sessions']['draft:'+owner.key]=['prompt-a']
            self.assertEqual(manager.prompt_sources(owner)[0]['text'],'A instructions')
            owner.global_agent='global-agent'
            self.assertEqual(manager.prompt_sources(owner),[])

    def test_scheduled_task_has_no_standalone_widget_prompt(self):
        manager = self.manager
        record = self.host._view
        self.assertNotIn('scheduled-tasks', {row['id'] for row in manager.prompt_sources(record)})
        self.assertEqual(manager.bridge.direct_tools(record)['scheduled-tasks'], ['scheduled_task'])
        record.pi_capabilities = {'preset':'minimal'}
        self.assertNotIn('scheduled-tasks', manager.bridge.direct_tools(record))
        record.pi_capabilities = {}
        manager.settings.setdefault('enabled', {})['scheduled-tasks'] = False
        self.assertNotIn('scheduled-tasks', manager.bridge.direct_tools(record))

    def test_withheld_task_records_stay_hidden_with_saved_opt_in_and_preserve_data(self):
        self.manager.close()
        registry = self.manager.registry
        registry.parent.mkdir(parents=True, exist_ok=True)
        preferences = {'enabled': {'task-records': True}, 'sessions': {'session-one': ['task-records']}}
        registry.write_text(json.dumps(preferences), encoding='utf-8')
        history = self.host.store.directory / 'task-records' / 'records.db'
        history.parent.mkdir(parents=True, exist_ok=True)
        history.write_bytes(b'Existing user records, do not migrate or delete')
        original = history.read_bytes()
        restored = DesktopPlugins(self.host)
        try:
            self.assertNotIn('task-records', restored.entries)
            self.assertNotIn('task-records', {row['id'] for row in restored.rows})
            self.assertFalse(restored.enabled('task-records'))
            self.assertFalse(restored.openPage('task-records'))
            restored.setEnabled('task-records', True)
            self.assertNotIn('task-records', restored.workers)
            self.assertNotIn('task-records', {row['id'] for row in restored.sessionPlugins})
            self.assertEqual(json.loads(registry.read_text(encoding='utf-8')), preferences)
            self.assertEqual(history.read_bytes(), original)
        finally:
            restored.close()

    def test_system_prompt_requires_opt_in_and_preserves_explicit_choices(self):
        manager = self.manager
        self.assertFalse(manager.enabled('system-prompt'))
        manager.setEnabled('system-prompt', True)
        self.assertIn('system-prompt', {row['id'] for row in manager.sessionPlugins})
        manager.close()
        restored = DesktopPlugins(self.host)
        try:
            self.assertTrue(restored.enabled('system-prompt'))
            restored.setEnabled('system-prompt', False)
        finally:
            restored.close()
        restored = DesktopPlugins(self.host)
        try:
            self.assertFalse(restored.enabled('system-prompt'))
        finally:
            restored.close()

    def test_disabling_task_records_clears_preparation_without_stopping_live_work(self):
        # Retained source can still be exercised explicitly; product discovery
        # must not register this withheld Widget.
        self.manager.entries['task-records'] = {**json.loads((ROOT/'umeko-plugins/task-records/manifest.json').read_text(encoding='utf-8')), 'builtin': True}
        from unittest.mock import Mock
        owner = self.host._view
        owner.prepared_task = 'goal-one'
        other = SimpleNamespace(prepared_task='goal-two', task_attempt=42)
        self.host._pool.records['other'] = other
        ledger = Mock()
        ledger.clear.side_effect = lambda record: setattr(record, 'prepared_task', '')
        self.host._task_records = ledger
        self.manager.setEnabled('task-records', True)
        self.manager.setSessionEnabled('task-records', False)
        self.assertEqual(owner.prepared_task, '')
        self.assertEqual(other.prepared_task, 'goal-two')
        self.manager.setEnabled('task-records', False)
        self.assertEqual(other.prepared_task, '')
        self.assertEqual(other.task_attempt, 42)
    def fixture(self,identifier='session-demo',version='1.0.0',config=None,lifecycle='session'):
        folder=self.path/(identifier+'-'+version);shutil.copytree(ROOT/'umeko-plugins/file-tree',folder)
        manifest=json.loads((folder/'manifest.json').read_text());manifest.update(id=identifier,version=version,builtin=True,permissions=['workspace.read','session.read','session.write'])
        manifest.pop('liveConfig',None)
        manifest['agent']['methods']={'rpc':{'description':'Return supplied data and publish progress','parameters':{'type':'object','properties':{'value':{'type':'string','maxLength':8}},'required':['value'],'additionalProperties':False}}}
        manifest['lifecycle']=lifecycle
        if lifecycle=='application':
            manifest.pop('page',None)
            for name in ('capture','notifySaved','delayed'):
                manifest['agent']['methods'][name]={'description':name,'parameters':{'type':'object','properties':{},'additionalProperties':False}}
        (folder/'manifest.json').write_text(json.dumps(manifest))
        marker=self.path/'activated'
        (folder/'scripts/plugin.py').write_text('from pathlib import Path\nfrom umeko_plugin_sdk import Plugin\nimport time\n'+f'Path({str(marker)!r}).write_text("activated")\n'+'''class Fixture(Plugin):
    def handle(self,method,args):
        if method=='rpc':
            message=self.context.notify_agent('inspection progress',data={'value':args['value']})
            self.context.publish('inspection',{'value':args['value']})
            return {'request':self.context.request_id,'source':self.context.call_source,'value':args['value'],'messageId':message,'stateDir':str(self.context.state_dir),'workspace':str(self.context.workspace)}
        if method=='capture':
            self.saved=self.context.capture_session()
            return self.saved
        if method=='notifySaved':
            self.context.notify_agent('saved target update',session=self.saved,request_id='')
            return {'sent':True}
        if method=='delayed':
            self.context.notify_agent('delayed begin')
            time.sleep(.7)
            self.context.notify_agent('delayed complete',data={'workspace':str(self.context.workspace)})
            return {'workspace':str(self.context.workspace)}
        if method=='late':time.sleep(.7)
        self.context.send_message('from-plugin',True)
        return {'session':self.context.session['id'],'messages':len(self.context.session.get('messages',[]))}
def create_plugin(context):return Fixture(context)
''')
        if config is not None:(folder/'config.schema.json').write_text(json.dumps(config))
        archive=self.path/(identifier+'-'+version+'.zip')
        with zipfile.ZipFile(archive,'w') as stream:
            for p in folder.rglob('*'):
                if p.is_file():stream.write(p,p.relative_to(folder).as_posix())
        return archive,marker
    def test_loop_review_default_captures_before_tools_and_respects_disable(self):
        self.assertTrue(self.manager.enabled('change-review'))
        self.manager.setEnabled('change-review',False)
        self.assertFalse(self.manager.enabled('change-review'))
        self.assertNotIn('change-review',self.manager.workers)
        record=self.host._view
        begin={'type':'loop_review','id':'begin-1','phase':'begin','loopId':'one'}
        self.host._pool.event.emit(record,begin)
        self.assertEqual(self.host._pool.writes[-1][1]['id'],'begin-1')
        self.assertNotIn('change-review',self.manager.workers)
        self.manager.setEnabled('change-review',True)
        file=Path(record.workspace)/'proof.txt';file.write_text('before\n')
        self.host._pool.event.emit(record,{**begin,'id':'begin-2','loopId':'two'})
        self.wait(lambda:any(event['id']=='begin-2' for _,event in self.host._pool.writes))
        file.write_text('after\n')
        record.messages.append({'role':'assistant','timestamp':123,'text':'done'})
        self.host._pool.event.emit(record,{'type':'loop_review','id':'end-2','phase':'finish','loopId':'two','reason':'cancelled'})
        self.wait(lambda:'123' in self.manager.reviewCards)
        self.assertEqual(self.manager.page,{})
        self.manager.openReview('two','proof.txt')
        self.assertEqual(self.manager.page['id'],'change-review')
        self.assertEqual(json.loads(self.manager.page['selection'])['loopId'],'two')
        value=self.call('status')['result'];self.assertEqual(value['reason'],'cancelled');self.assertEqual(value['total'],1)
        self.manager.closePage();self.assertIn('change-review',self.manager.workers)
        self.assertIn('-before',self.call_for_review('diff',{'path':'proof.txt'})['result']['text'])
        self.manager.setEnabled('change-review',False);self.assertNotIn('change-review',self.manager.workers)
    def test_review_process_exit_retains_background_chat_without_stealing_panel(self):
        self.manager.setEnabled('change-review',True);record=self.host._view
        file=Path(record.workspace)/'proof.txt';file.write_text('before\n')
        self.host._pool.event.emit(record,{'type':'loop_review','id':'start-exit','phase':'begin','loopId':'exit-loop'})
        self.wait(lambda:any(event['id']=='start-exit' for _,event in self.host._pool.writes))
        file.write_text('after\n')
        self.host._view=copy.copy(record);self.host._view.key='foreground';self.host._view.id='foreground'
        self.host._pool.records['foreground']=self.host._view;self.host.viewChanged.emit()
        self.host._pool.event.emit(record,{'type':'exit'})
        snapshot=self.manager.bridge.snapshot(record)
        request=self.manager.call_for('change-review','status','{}',session=snapshot)
        self.wait(lambda:request in self.responses)
        self.assertEqual(self.responses[request]['result']['reason'],'exited')
        self.assertEqual(self.responses[request]['result']['total'],1)
        self.assertEqual(self.manager.page,{})

    def call_for_review(self,method,args):
        request=self.manager.call_for('change-review',method,json.dumps(args))
        self.wait(lambda:request in self.responses);return self.responses[request]

    def test_review_ignores_legacy_auto_open_and_preserves_active_baseline(self):
        manager=self.manager;manager.setEnabled('change-review',True)
        managed={};manager.managed.connect(lambda key,value:managed.__setitem__(key,value))
        file=Path(self.host._view.workspace)/'proof.txt';file.write_text('before\n')
        self.assertTrue(self.call_for_review('begin',{'loopId':'manual'})['result']['captured'])
        worker=manager.workers['change-review']
        def save(config):
            key=manager.saveConfig('change-review',json.dumps(config));self.assertTrue(key)
            self.wait(lambda:key in managed);return managed[key]
        self.assertTrue(save({'autoOpen':False})['ok'])
        self.assertIs(manager.workers['change-review'],worker)
        self.assertFalse(json.loads(manager.registry.read_text())['config']['change-review']['autoOpen'])
        file.write_text('after\n')
        result=self.call_for_review('finish',{'loopId':'manual'})
        self.assertEqual(result['result']['files'],1);self.assertEqual(manager.page,{})
        self.assertTrue(manager.openPage('change-review'))
        self.assertIn('-before',self.call_for_review('diff',{'path':'proof.txt'})['result']['text'])
        self.assertFalse(save({'autoOpen':'invalid'})['ok'])
        self.assertFalse(manager.settings['config']['change-review']['autoOpen'])
        self.assertTrue(save({'autoOpen':True})['ok'])
        self.assertIs(manager.workers['change-review'],worker)
        self.assertIn('+after',self.call_for_review('diff',{'path':'proof.txt'})['result']['text'])
        manager.closePage()
        self.call_for_review('begin',{'loopId':'automatic'})
        file.write_text('automatic\n')
        finished=self.call_for_review('finish',{'loopId':'automatic'})
        self.assertTrue(finished['result']['checkpointId'])
        self.assertEqual(manager.page, {}, 'Legacy autoOpen must not take over the sidebar')

    def test_open_page_synchronizes_a_chat_switch_before_the_debounce_timer(self):
        self.assertTrue(self.manager.openPage('file-tree'))
        previous = self.manager.workers['file-tree']
        workspace = self.path/'new-workspace'
        workspace.mkdir()
        (workspace/'new-context.txt').write_text('new chat')
        view = self.host._view
        view.key, view.id, view.workspace = 'new-token', 'new-session', str(workspace)
        self.host.chatChanged.emit()
        # Open immediately, without waiting for the 200 ms context refresh.
        self.assertTrue(self.manager.openPage('file-tree'))
        self.assertEqual(self.manager._session['token'], view.key)
        self.assertEqual(self.manager._session['workspace'], str(workspace))
        self.assertIsNot(self.manager.workers['file-tree'], previous)
        result = self.call('list', {'path':'.'})
        self.assertTrue(result['ok'])
        self.assertIn('new-context.txt', str(result))
        self.assertEqual(self.manager.page['id'], 'file-tree')

    def test_official_tree_is_lazy_bounded_and_closes_worker(self):
        directory=Path(self.host._view.workspace);(directory/'a.py').write_text('print(1)');(directory/'nested').mkdir();(directory/'nested/x.txt').write_text('hello')
        self.assertEqual({row['id'] for row in self.manager.sessionPlugins},{'file-tree','git-viewer','global-agents','pi-manager','scheduled-tasks','skill-manager','terminal','change-review','web-browser'})
        self.assertFalse(self.manager.openPage('widget-market'))
        self.assertNotIn('pi-manager',self.manager.workers)
        self.assertTrue(self.manager.openPage('file-tree'));result=self.call('list',{'path':'.'})
        self.assertTrue(result['ok']);entries=result['result']['entries'];self.assertEqual(entries[0]['name'],'nested')
        self.assertNotIn('x.txt',str(entries))
        self.assertNotIn('messages',self.manager.session)
        self.assertFalse(self.call('list',{'path':'..'})['ok'])
        self.manager.closePage();self.assertEqual(set(self.manager.workers),{'desktop-pet','global-agents','scheduled-tasks','terminal','change-review'});self.app.processEvents()

    def test_widget_icons_have_a_shared_catalog_and_validate_custom_assets(self):
        rows={row['id']:row for row in self.manager.rows}
        self.assertEqual(rows['terminal']['iconGlyph'],'terminal')
        self.assertEqual(rows['file-tree']['iconGlyph'],'folder')
        self.assertEqual(rows['git-viewer']['iconGlyph'],'branch')
        self.assertEqual(rows['desktop-pet']['iconGlyph'],'pet')
        self.assertEqual(rows['pi-manager']['iconGlyph'],'tools')
        self.assertEqual(rows['pi-manager']['iconSource'],'')
        self.assertEqual(rows['scheduled-tasks']['iconGlyph'],'clock')
        self.assertIn({'id': 'tools', 'label': '工具', 'glyph': 'tools'}, self.manager.iconCatalog)
        for icon in self.manager.iconCatalog:self.assertTrue((ROOT/'app/icons'/(icon['glyph']+'.svg')).is_file())
        self.fixture();folder=self.path/'session-demo-1.0.0';manifest=json.loads((folder/'manifest.json').read_text())
        manifest['icon']='does-not-exist';(folder/'manifest.json').write_text(json.dumps(manifest))
        with self.assertRaisesRegex(PluginError,'未知内置'):validate(folder)
        (folder/'assets/custom.svg').write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20"><path d="M2 2h16v16H2z"/></svg>')
        manifest['icon']={'path':'assets/custom.svg'};(folder/'manifest.json').write_text(json.dumps(manifest))
        self.assertEqual(validate(folder)[0]['icon'],manifest['icon'])
        manifest['icon']={'path':'../outside.svg'};(folder/'manifest.json').write_text(json.dumps(manifest))
        with self.assertRaises(PluginError):validate(folder)

    def test_terminal_chip_is_bound_to_the_originating_worker_session_and_workspace(self):
        view = self.host._view
        event = {'event':'session.attach', 'arguments':{'kind':'terminal','terminalId':'terminal-ID-0123456789ab',
                 'name':'Safe', 'session':{'token':view.key, 'workspace':view.workspace}}}
        self.manager.host_event('file-tree', event)
        self.assertFalse(view.attachments)
        view.workspace += '-new'
        self.manager.host_event('terminal', event)
        self.assertFalse(view.attachments)

    def test_terminal_worker_grants_the_composer_chat_and_executes_in_the_visible_pty(self):
        pet_worker=self.manager.workers['desktop-pet']
        self.manager.pet.configure({'visible':True})
        config=json.loads((ROOT/'umeko-plugins/terminal/config.json').read_text());config['useShellProfile']=False
        self.manager.settings.setdefault('config',{})['terminal']=config
        self.manager.setEnabled('terminal',True);self.assertTrue(self.manager.openPage('terminal'))
        listed=self.call('list',{'ensure':True});self.assertTrue(listed['ok'],listed)
        terminal=listed['result']['terminals'][0];identifier=terminal['id'];pid=terminal['pid']
        self.host._view.draft='existing';updates=[];self.host.editorText.connect(updates.append)
        self.assertTrue(self.call('attach',{'terminalId':identifier})['ok'])
        self.assertEqual(updates, [])
        self.assertEqual(self.host._view.draft, 'existing')
        item, = self.host._view.attachments
        self.assertEqual((item['kind'], item['path'], item['name'], item['initialFolder']),
                         ('terminal', identifier, terminal['name'], 'workspace'))
        self.assertTrue(self.call('rename', {'terminalId':identifier, 'name':'Build'})['ok'])
        self.assertTrue(self.call('attach', {'terminalId':identifier})['ok'])
        self.assertEqual(len(self.host._view.attachments), 1)
        self.assertEqual(self.host._view.attachments[0]['name'], 'Build')
        self.assertFalse(self.host.sent)
        command="Write-Output ('HOST_'+'SHARED_PTY')" if os.name=='nt' else "printf 'HOST_%s\\n' SHARED_PTY"
        request=self.manager.call_for('terminal','run',json.dumps({'terminalId':identifier,'command':command}),agent=True)
        self.wait(lambda:request in self.responses);self.assertTrue(self.responses[request]['ok'],self.responses[request])
        output={}
        def has_output():
            nonlocal output
            output=self.call('read',{'terminalId':identifier})['result']
            return 'HOST_SHARED_PTY' in output.get('text','')
        self.wait(has_output);self.assertEqual(output['pid'],pid)
        self.manager.closePage();self.assertIn('terminal',self.manager.workers)
        self.host._view.key='another-chat';self.host._view.id='session-after-switch';self.host.viewChanged.emit()
        self.assertIs(self.manager.workers['desktop-pet'],pet_worker);self.assertTrue(self.manager.pet.visible)
        self.assertIn('terminal',self.manager.workers)
        stopped=[];self.manager.workers['terminal']['process'].finished.connect(lambda *_:stopped.append(True))
        self.manager.setEnabled('terminal',False);self.assertNotIn('terminal',self.manager.workers)
        self.wait(lambda:bool(stopped))
        self.assertIs(self.manager.workers['desktop-pet'],pet_worker);self.assertTrue(self.manager.pet.running)

    def desktop_control(self):
        from app.umeko_control import UmekoControl
        control=UmekoControl.__new__(UmekoControl);QObject.__init__(control)
        control.b=self.host;control.jobs={}
        control.operations=json.loads((ROOT/'runtime/umeko-operations.json').read_text(encoding='utf-8'))['operations']
        self.host.desktopPlugins=self.manager
        return control

    def test_widget_call_reply_matches_result_on_success_and_failure(self):
        archive, _ = self.fixture()
        self.manager.importZip(QUrl.fromLocalFile(str(archive)).toString())
        self.wait(lambda: not self.manager.busy)
        control = self.desktop_control()
        control.execute({'operation': 'widgets.activate', 'arguments': {'id': 'session-demo', 'enabled': True}})
        self.manager.openPage('session-demo')

        for value, status in [('yes', 'completed'), ('too-long-input', 'failed')]:
            with self.subTest(status=status):
                replies = []
                request = {'operation': 'widgets.call', 'arguments': {
                    'id': 'session-demo', 'method': 'rpc', 'arguments': {'value': value}}}
                self.assertIsNone(control.execute(request, self.host._view, reply=replies.append))
                self.assertEqual(replies, [])
                self.wait(lambda: bool(replies))
                self.assertEqual(len(replies), 1)
                actual = replies[0]
                self.assertEqual(actual['status'], status)
                self.assertEqual(bool(actual['updates']), status == 'completed')
                polled = control.execute({'operation': 'widgets.result', 'arguments': {
                    'requestId': actual['requestId']}})
                self.assertEqual({**actual, 'operation': 'widgets.result'}, polled)

    def test_widget_call_reply_event_order_and_batch(self):
        control = self.desktop_control()
        channel = self.manager.bridge
        replies = []
        call = {'operation': 'widgets.call', 'arguments': {
            'id': 'file-tree', 'method': 'list', 'arguments': {'path': '.'}, 'timeoutMs': 1000}}
        successful = {'ok': True, 'result': {'entries': []}}
        with patch.object(self.manager, 'call_for', side_effect=['response-first', 'timer-first', 'batch']):
            for token, timer_first in [('response-first', False), ('timer-first', True)]:
                with self.subTest(token=token):
                    timers = set(channel.findChildren(QTimer))
                    self.assertIsNone(control.execute(call, self.host._view, reply=replies.append))
                    timer, = set(channel.findChildren(QTimer)) - timers
                    self.assertEqual(timer.interval(), 1000)
                    if timer_first:
                        timer.timeout.emit()
                    else:
                        # Let the cap pass without dispatching the timer event yet.
                        QTest.qSleep(1020)
                    self.manager.response.emit(token, successful)
                    timer.timeout.emit()
                    actual, = replies
                    replies.clear()
                    result = control.execute({'operation': 'widgets.result',
                                              'arguments': {'requestId': token}}, self.host._view)
                    self.assertEqual(result['status'], 'completed')
                    if timer_first:
                        self.assertEqual(actual, {'ok': True, 'operation': 'widgets.call', 'status': 'accepted',
                                                  'requestId': token, 'jobId': result['jobId'],
                                                  'resultOperation': 'widgets.result'})
                    else:
                        self.assertEqual({**actual, 'operation': 'widgets.result'}, result)

            timers = set(channel.findChildren(QTimer))
            batch = control.execute({'operation': 'batch', 'arguments': {'operations': [call]}},
                                    self.host._view, reply=replies.append)
            self.assertEqual(batch['results'][0]['status'], 'accepted')
            self.assertEqual(batch['results'][0]['requestId'], 'batch')
            self.assertEqual(channel.call_replies, {})
            self.assertEqual(replies, [])
            self.assertEqual(set(channel.findChildren(QTimer)), timers)

    def test_widget_call_preserves_background_reply_when_another_session_exits(self):
        control = self.desktop_control()
        channel = self.manager.bridge
        first = self.host._view
        second = copy.copy(first)
        second.key, second.id = 'token-two', 'session-two'
        self.host._pool.records[second.key] = second
        replies = []
        call = {'operation': 'widgets.call', 'arguments': {'id': 'scheduled-tasks', 'method': 'list'}}
        with patch.object(self.manager, 'call_for', side_effect=['background', 'exited']):
            self.assertIsNone(control.execute(call, first, reply=replies.append))
            self.assertEqual(channel.call_replies['background'][3].interval(), 10000)
            self.host._view = second
            self.host.viewChanged.emit()
            self.assertIsNone(control.execute(call, second, reply=replies.append))
            self.host._pool.event.emit(second, {'type': 'exit'})
            self.manager.response.emit('background', {'ok': True})
            self.manager.response.emit('exited', {'ok': False, 'error': 'late'})
            self.assertEqual([(result['requestId'], result['status']) for result in replies],
                             [('background', 'completed')])
            self.assertEqual(channel.call_replies, {})

    def test_widget_call_reports_session_worker_stop_to_original_caller(self):
        control = self.desktop_control()
        first = self.host._view
        replies = []
        call = {'operation': 'widgets.call', 'arguments': {
            'id': 'file-tree', 'method': 'list', 'arguments': {'path': '.'}}}
        self.assertIsNone(control.execute(call, first, reply=replies.append))
        second = copy.copy(first)
        second.key, second.id = 'token-two', 'session-two'
        self.host._view = second
        self.host.viewChanged.emit()
        self.assertEqual(len(replies), 1)
        result = replies[0]
        self.assertEqual(result['status'], 'failed')
        self.assertFalse(result['result']['ok'])
        request = {'operation': 'widgets.result', 'arguments': {'requestId': result['requestId']}}
        self.assertEqual(control.execute(request, first), {**result, 'operation': 'widgets.result'})
        self.assertFalse(control.execute(request, second)['ok'])

    def test_widget_agent_rpc_discovery_schema_progress_result_and_session_scope(self):
        archive,_=self.fixture();self.manager.importZip(QUrl.fromLocalFile(str(archive)).toString());self.wait(lambda:not self.manager.busy)
        control=self.desktop_control()
        self.assertFalse(control.execute({'operation':'widgets.call','arguments':{'id':'session-demo','method':'rpc','arguments':{'value':'yes'}}})['ok'])
        control.execute({'operation':'widgets.activate','arguments':{'id':'session-demo','enabled':True}})
        self.manager.openPage('session-demo')
        docs=control.execute({'operation':'widgets.docs','arguments':{'id':'session-demo'}})
        self.assertTrue(docs['ok']);self.assertIn('rpc',docs['methods']);self.assertTrue(Path(docs['document']['path']).is_file())
        published=[];self.manager.event.connect(lambda name,data:published.append((name,data)))
        rejected=control.execute({'operation':'widgets.call','arguments':{'id':'session-demo','method':'private','arguments':{}}})
        self.assertFalse(rejected['ok'])
        invalid=control.execute({'operation':'widgets.call','arguments':{'id':'session-demo','method':'rpc','arguments':{'value':'too-long-input'}}})
        self.wait(lambda:self.manager.bridge.calls[invalid['requestId']]['status']!='running')
        self.assertFalse(self.manager.bridge.calls[invalid['requestId']]['result']['ok'])
        accepted=control.execute({'operation':'widgets.call','arguments':{'id':'session-demo','method':'rpc','arguments':{'value':'yes'}}})
        self.assertEqual(accepted['status'],'accepted');request=accepted['requestId']
        self.wait(lambda:self.manager.bridge.calls[request]['status']=='completed')
        value=control.execute({'operation':'widgets.result','arguments':{'requestId':request}})
        self.assertEqual(value['result']['result']['request'],request);self.assertEqual(value['result']['result']['source'],'agent')
        self.assertEqual(value['updates'][0]['data'],{'value':'yes'});self.assertEqual(value['updates'][0]['requestId'],request)
        self.assertIn(('inspection',{'value':'yes'}),published)
        self.assertEqual(control.jobs[accepted['jobId']]['status'],'done')
        updates=control.execute({'operation':'widgets.messages','arguments':{'id':'session-demo','after':0,'limit':1}})
        self.assertEqual(updates['updates'][0]['message'],'inspection progress')
        self.assertEqual(control.execute({'operation':'widgets.messages','arguments':{'after':updates['nextCursor']}})['updates'],[])
        self.assertFalse(control.execute({'operation':'widgets.list','arguments':{'activeOnly':'true'}})['ok'])
        other=copy.copy(self.host._view)
        self.assertFalse(control.execute({'operation':'widgets.docs','arguments':{'id':'session-demo'}},other)['ok'])
        self.host._view.key='token-two';self.host._view.id='session-two';self.host.viewChanged.emit()
        self.assertFalse(control.execute({'operation':'widgets.result','arguments':{'requestId':request}})['ok'])
        self.assertFalse(control.execute({'operation':'jobs.get','arguments':{'id':accepted['jobId']}})['ok'])
        self.assertEqual(control.execute({'operation':'widgets.messages'})['updates'],[])

    def test_widget_management_uses_observable_jobs_and_preserves_failed_config(self):
        archive,_=self.fixture();control=self.desktop_control()
        accepted=control.execute({'operation':'widgets.import','arguments':{'path':str(archive)}})
        self.assertEqual(accepted['status'],'accepted')
        self.wait(lambda:control.jobs[accepted['jobId']]['status']!='running')
        self.assertEqual(control.jobs[accepted['jobId']]['status'],'done')
        self.assertIn('session-demo',self.manager.entries)
        failed=control.execute({'operation':'widgets.config','arguments':{'id':'session-demo','config':{'showHidden':'bad'}}})
        self.wait(lambda:control.jobs[failed['jobId']]['status']!='running')
        self.assertEqual(control.jobs[failed['jobId']]['status'],'failed')
        self.assertNotEqual(self.manager.settings['config']['session-demo'].get('showHidden'),'bad')
        saved=control.execute({'operation':'widgets.config','arguments':{'id':'session-demo','config':{'showHidden':True,'directoryLimit':200}}})
        self.wait(lambda:control.jobs[saved['jobId']]['status']!='running')
        self.assertEqual(control.jobs[saved['jobId']]['status'],'done')
        self.assertIs(self.manager.settings['config']['session-demo']['showHidden'],True)
        self.assertTrue(control.execute({'operation':'widgets.uninstall','arguments':{'id':'session-demo'}})['ok'])
        self.assertNotIn('session-demo',self.manager.entries)

    def test_widget_start_failure_settles_once_across_flushes(self):
        record, channel = self.host._view, self.manager.bridge
        self.host._write_pi = lambda frame, rec: None
        attempts = []
        def start(action, rec, notification):
            attempts.append(notification['id'])
            if len(attempts) == 1:
                raise IsADirectoryError('history is a directory')
            return True
        self.host._command_pi = start
        self.manager.openPage('file-tree')
        self.wait(lambda:self.manager.workers['file-tree']['ready'])
        for key in ('a'*32, 'b'*32):
            channel.notify('file-tree', {'id':key, 'message':'incoming', 'wake':True})
        channel.pi_event(record, {'type':'widget_delivery', 'id':'b'*32, 'status':'failed', 'error':'EISDIR'})
        channel.pi_event(record, {'type':'done', 'action':'widget-notify'})
        channel.flush()
        self.assertEqual(attempts, ['a'*32, 'b'*32])
        self.assertEqual([row['delivery'] for row in channel.messages], ['failed', 'failed'])
        self.assertEqual(channel.messages[-1]['error'], 'EISDIR')

    def test_widget_wake_and_silent_delivery_wait_for_stop(self):
        record, channel = self.host._view, self.manager.bridge
        frames = []
        self.host._write_pi = lambda frame, rec: frames.append(frame['notification'])
        self.host._command_pi = lambda action, rec, notification: frames.append(notification) or True
        self.manager.openPage('file-tree')
        self.wait(lambda:self.manager.workers['file-tree']['ready'])
        for warm in (True, False):
            for wake in (True, False):
                record.ready, record.busy, record.cancelled, record.phase = warm, True, True, 'running'
                key = str(len(channel.messages))*32
                channel.notify('file-tree', {'id':key,'message':'incoming','wake':wake})
                self.assertFalse(frames)
                record.busy, record.phase = False, 'idle'
                channel.pi_event(record, {'type':'done'})
                self.wait(lambda:bool(frames))
                self.assertEqual((frames[0]['id'],frames.pop()['wake']), (key,wake))
                channel.pi_event(record, {'type':'widget_delivery','id':key,'status':'delivered'})
                self.assertEqual(channel.messages[-1]['delivery'], 'delivered')

    def test_widget_notification_push_is_separate_from_editor_and_has_delivery_receipts(self):
        self.host._view.ready=True;self.host._view.phase='running';self.host._view.busy=True
        self.host._view.draft='keep this draft';self.host._view.attachments=['keep attachment'];frames=[]
        self.host._write_pi=lambda frame,record:frames.append((record.key,frame))
        self.manager.openPage('file-tree');self.wait(lambda:self.manager.workers['file-tree']['ready'])
        update={'id':'a'*32,'message':'new result','data':{'count':2},'requestId':'','wake':True}
        self.manager.host_event('file-tree',{'event':'agent.notify','arguments':update})
        self.assertEqual(len(frames),1);self.assertEqual(frames[0][1]['type'],'widget-notify')
        self.assertEqual(self.host._view.draft,'keep this draft');self.assertEqual(self.host._view.attachments,['keep attachment']);self.assertFalse(self.host.sent)
        self.manager.bridge.pi_event(self.host._view,{'type':'widget_delivery','id':'a'*32,'status':'delivered'})
        self.assertEqual(self.manager.bridge.messages[0]['delivery'],'delivered')
        self.manager.host_event('file-tree',{'event':'agent.notify','arguments':update});self.assertEqual(len(frames),1)
        old=copy.copy(self.host._view);self.host._view.key='other-token';self.host._view.id='other-session';self.host.viewChanged.emit()
        self.manager.bridge.pi_event(old,{'type':'widget_delivery','id':'a'*32,'status':'failed'})
        self.assertEqual(self.manager.bridge.messages,[])
        self.host._view.key=old.key;self.host._view.id=old.id;self.host.viewChanged.emit()
        self.assertEqual(self.manager.bridge.messages[0]['delivery'],'delivered')

    def test_widget_zip_requires_short_summary_complete_docs_and_valid_public_schema(self):
        self.fixture();folder=self.path/'session-demo-1.0.0';manifest_path=folder/'manifest.json'
        original=json.loads(manifest_path.read_text())
        for patch_value in ({'summary':''},{'summary':'x'*21},{'agent':{}},{'agent':{'document':'../outside.md'}},{'agent':{'document':'AGENT.md','methods':{'bad':{'description':'bad','parameters':{'type':'object','pattern':'unsupported'}}}}}):
            with self.subTest(value=patch_value):
                manifest_path.write_text(json.dumps({**original,**patch_value}))
                with self.assertRaises((PluginError,ValueError)):validate(folder)
        manifest_path.write_text(json.dumps(original));(folder/'AGENT.md').write_text('')
        with self.assertRaisesRegex(PluginError,'Markdown'):validate(folder)

    def test_application_service_is_inert_until_enabled_survives_navigation_and_restarts_with_app(self):
        archive,marker=self.fixture(lifecycle='application');self.manager.importZip(QUrl.fromLocalFile(str(archive)).toString());self.wait(lambda:not self.manager.busy)
        self.assertFalse(marker.exists());self.assertFalse(self.manager.enabled('session-demo'));self.assertNotIn('session-demo',self.manager.workers)
        control=self.desktop_control();control.execute({'operation':'widgets.enable','arguments':{'id':'session-demo','enabled':True}})
        self.wait(lambda:self.manager.workers['session-demo']['ready'])
        worker=self.manager.workers['session-demo'];pid=worker['process'].processId()
        self.assertEqual(worker['token'],self.manager.application_token);self.assertTrue(marker.exists())
        second=copy.copy(self.host._view);second.key='second-token';second.id='second-session';second.workspace=str(self.path/'second');Path(second.workspace).mkdir()
        self.host._pool.records[second.key]=second;self.host._view=second;self.host.viewChanged.emit()
        self.assertIs(self.manager.workers['session-demo'],worker);self.assertEqual(worker['process'].processId(),pid)
        self.manager.openPage('file-tree');self.manager.closePage();self.assertIs(self.manager.workers['session-demo'],worker)
        rows=control.execute({'operation':'widgets.list','arguments':{'activeOnly':True}})['widgets']
        service=next(row for row in rows if row['id']=='session-demo');self.assertEqual(service['lifecycle'],'application');self.assertTrue(service['active'])
        self.assertNotIn('session-demo',[row['id'] for row in self.manager.sessionPlugins])
        self.manager.close();restarted=DesktopPlugins(self.host);self.addCleanup(restarted.close)
        self.wait(lambda:restarted.workers.get('session-demo',{}).get('ready'))
        self.assertNotEqual(restarted.workers['session-demo']['process'].processId(),pid)
        restarted.setEnabled('session-demo',False);self.assertNotIn('session-demo',restarted.workers)

    def test_application_rpc_and_background_push_remain_bound_to_original_chat(self):
        archive,_=self.fixture(lifecycle='application');self.manager.importZip(QUrl.fromLocalFile(str(archive)).toString());self.wait(lambda:not self.manager.busy)
        control=self.desktop_control();control.execute({'operation':'widgets.enable','arguments':{'id':'session-demo','enabled':True}})
        self.wait(lambda:self.manager.workers['session-demo']['ready'])
        first=self.host._view;first.ready=True;first.busy=True;first.phase='running'
        frames=[];self.host._write_pi=lambda frame,record:frames.append((record.key,frame))
        capture=control.execute({'operation':'widgets.call','arguments':{'id':'session-demo','method':'capture'}})
        self.wait(lambda:self.manager.bridge.calls[capture['requestId']]['status']=='completed')
        delayed=control.execute({'operation':'widgets.call','arguments':{'id':'session-demo','method':'delayed'}})
        self.wait(lambda:any(row['message']=='delayed begin' for row in self.manager.bridge.messages))
        worker=self.manager.workers['session-demo']
        second=SimpleNamespace(key='second-token',id='second-session',workspace=str(self.path/'second'),title='Second',busy=True,phase='running',ready=True,messages=[],draft='untouched',attachments=['untouched'])
        Path(second.workspace).mkdir();self.host._pool.records[second.key]=second;self.host._view=second;self.host.viewChanged.emit()
        self.assertIs(self.manager.workers['session-demo'],worker)
        self.wait(lambda:self.manager.bridge.calls[delayed['requestId']]['status']=='completed')
        result=control.execute({'operation':'widgets.result','arguments':{'requestId':delayed['requestId']}},first)
        self.assertTrue(result['ok']);self.assertEqual(result['result']['result']['workspace'],first.workspace)
        self.assertEqual([row['message'] for row in result['updates']],['delayed begin','delayed complete'])
        self.assertFalse(control.execute({'operation':'widgets.result','arguments':{'requestId':delayed['requestId']}},second)['ok'])
        rpc=control.execute({'operation':'widgets.call','arguments':{'id':'session-demo','method':'rpc','arguments':{'value':'first'}}},first)
        self.wait(lambda:self.manager.bridge.calls[rpc['requestId']]['status']=='completed')
        info=self.manager.bridge.calls[rpc['requestId']]['result']['result']
        self.assertEqual(info['workspace'],first.workspace);self.assertEqual(Path(info['stateDir']).name,'application')
        saved=control.execute({'operation':'widgets.call','arguments':{'id':'session-demo','method':'notifySaved'}},second)
        self.wait(lambda:self.manager.bridge.calls[saved['requestId']]['status']=='completed')
        self.assertTrue(frames);self.assertEqual({token for token,_ in frames},{first.key})
        self.assertEqual(control.execute({'operation':'widgets.messages'},second)['updates'],[])
        self.assertEqual(second.draft,'untouched');self.assertEqual(second.attachments,['untouched'])
        event_id=frames[-1][1]['notification']['id']
        self.host._pool.event.emit(first,{'type':'widget_delivery','id':event_id,'status':'delivered'})
        updates=control.execute({'operation':'widgets.messages'},first)['updates']
        self.assertEqual(updates[-1]['delivery'],'delivered')
        self.assertTrue(control.execute({'operation':'jobs.get','arguments':{'id':delayed['jobId']}},first)['ok'])
        # A service keeps its original target even after that chat leaves the pool.
        self.host._pool.records.pop(first.key)
        count=len(frames)
        self.manager.bridge.notify('session-demo',{'id':'f'*32,'message':'waiting for original chat','data':{},'requestId':'','wake':True,'session':{'token':first.key,'id':first.id,'workspace':first.workspace}})
        self.assertEqual(len(frames),count)
        reopened=copy.copy(first);reopened.key='reopened-token';self.host._pool.records[reopened.key]=reopened;self.host._view=reopened;self.host.viewChanged.emit()
        self.wait(lambda:len(frames)>count)
        self.assertEqual(frames[-1][0],reopened.key);self.assertEqual(frames[-1][1]['notification']['id'],'f'*32)
        self.assertTrue(control.execute({'operation':'widgets.result','arguments':{'requestId':delayed['requestId']}},reopened)['ok'])
        self.assertTrue(control.execute({'operation':'jobs.get','arguments':{'id':delayed['jobId']}},reopened)['ok'])
        self.host._view=second;self.host.viewChanged.emit();self.host._pool.records.pop(reopened.key)
        self.manager.bridge.notify('session-demo',{'id':'e'*32,'message':'cancel before delivery','data':{},'requestId':'','wake':True,'session':{'token':first.key,'id':first.id,'workspace':first.workspace}})
        self.manager.setEnabled('session-demo',False)
        self.assertEqual(self.manager.bridge.states[first.key]['messages'][-1]['delivery'],'cancelled')

    def test_application_sdk_requires_captured_background_target_and_request_context_is_thread_local(self):
        import threading
        first={'token':'first','id':'first-id','workspace':self.host._view.workspace};second={'token':'second','id':'second-id','workspace':str(self.path/'second')};Path(second['workspace']).mkdir()
        events=[];context=Context(self.path,self.path,{},first,['workspace.read','session.write'],emit=events.append,lifecycle='application')
        captured=context.capture_session();context.session=second
        with self.assertRaises(PluginError):context.notify_agent('implicit target')
        with self.assertRaises(PluginError):context.resolve_workspace('.')
        context.request_id='main-request';context.request_session=first;seen=[]
        def send():
            seen.append(context.request_id)
            context.notify_agent('background result',session=captured)
            seen.append(str(context.resolve_workspace('.',session=captured)))
        thread=threading.Thread(target=send);thread.start();thread.join()
        self.assertEqual(seen,['',first['workspace']]);self.assertEqual(events[0]['arguments']['session'],captured)
        self.assertEqual(events[0]['arguments']['requestId'],'')
        self.fixture();folder=self.path/'session-demo-1.0.0';manifest=json.loads((folder/'manifest.json').read_text());manifest['lifecycle']='application';(folder/'manifest.json').write_text(json.dumps(manifest))
        self.assertEqual(validate(folder)[0]['lifecycle'],'application')

    def test_application_page_can_close_without_stopping_worker_and_append_only_to_bound_composer(self):
        self.fixture(lifecycle='application');folder=self.path/'session-demo-1.0.0';manifest=json.loads((folder/'manifest.json').read_text());manifest['page']='qml/Main.qml';(folder/'manifest.json').write_text(json.dumps(manifest))
        archive=self.path/'app-page.zip'
        with zipfile.ZipFile(archive,'w') as stream:
            for path in folder.rglob('*'):
                if path.is_file():stream.write(path,path.relative_to(folder).as_posix())
        self.manager.importZip(QUrl.fromLocalFile(str(archive)).toString());self.wait(lambda:not self.manager.busy)
        self.manager.setEnabled('session-demo',True);self.assertTrue(self.manager.openPage('session-demo'))
        self.wait(lambda:self.manager.workers['session-demo']['ready']);worker=self.manager.workers['session-demo']
        self.host._view.draft='existing draft';updates=[];self.host.editorText.connect(updates.append)
        self.manager.host_event('session-demo',{'event':'session.draft','arguments':{'text':'terminal reference','session':{'token':self.host._view.key}}})
        self.assertEqual(updates[-1],'existing draft\nterminal reference');self.assertFalse(self.host.sent)
        self.manager.host_event('session-demo',{'event':'session.draft','arguments':{'text':'wrong chat','session':{'token':'other-chat'}}})
        self.assertEqual(updates[-1],'existing draft\nterminal reference')
        events=[];self.manager.event.connect(lambda topic,data:events.append((topic,data)))
        target={'token':self.host._view.key,'workspace':self.host._view.workspace}
        self.manager.host_event('session-demo',{'event':'widget.event','arguments':{'topic':'select','data':{'id':'ours'},'session':target}})
        self.manager.host_event('session-demo',{'event':'widget.event','arguments':{'topic':'select','data':{'id':'other'},'session':{**target,'token':'other-chat'}}})
        self.assertEqual(events,[('select',{'id':'ours'})])
        self.manager.closePage();self.assertIs(self.manager.workers['session-demo'],worker)

    def test_application_service_startup_failure_does_not_restart_on_chat_updates(self):
        archive,_=self.fixture(lifecycle='application');folder=self.path/'session-demo-1.0.0';counter=self.path/'startup-count'
        (folder/'scripts/plugin.py').write_text('from pathlib import Path\nfrom umeko_plugin_sdk import PluginError\n'+f'counter=Path({str(counter)!r})\ncounter.write_text(str(int(counter.read_text())+1 if counter.exists() else 1))\n'+'def create_plugin(context):raise PluginError("fixture startup failure")\n')
        with zipfile.ZipFile(archive,'w') as stream:
            for path in folder.rglob('*'):
                if path.is_file():stream.write(path,path.relative_to(folder).as_posix())
        self.manager.importZip(QUrl.fromLocalFile(str(archive)).toString());self.wait(lambda:not self.manager.busy)
        self.manager.setEnabled('session-demo',True)
        self.wait(lambda:'session-demo' in self.manager._failed_services and 'session-demo' not in self.manager.workers)
        self.host._view.messages.append({'role':'user','text':'chat update'});self.host.viewChanged.emit()
        self.assertEqual(counter.read_text(),'1');self.assertNotIn('session-demo',self.manager.workers)
        self.manager.setEnabled('session-demo',True)
        self.wait(lambda:counter.read_text()=='2' and 'session-demo' not in self.manager.workers)

    def test_application_executable_uses_service_state_directory_without_a_chat(self):
        context=Context(self.path,self.path,{}, {},['process.execute'],executables={'python':{'system':sys.executable}},lifecycle='application')
        result=context.run_executable('python',['-c','import os;print(os.getcwd())'])
        self.assertEqual(result['code'],0);self.assertEqual(Path(result['text'].strip()),self.path)
    def test_zip_import_is_inert_and_message_is_bound_to_current_session(self):
        archive,marker=self.fixture();self.manager.importZip(QUrl.fromLocalFile(str(archive)).toString());self.wait(lambda:not self.manager.busy)
        self.assertIn('session-demo',self.manager.entries);self.assertFalse(self.manager.entries['session-demo'].get('builtin'));self.assertFalse(marker.exists());self.assertFalse(self.manager.openPage('session-demo'))
        self.manager.setSessionEnabled('session-demo',True);self.assertTrue(self.manager.openPage('session-demo'))
        result=self.call('ping');self.assertTrue(result['ok']);self.assertEqual(result['result'],{'session':'session-one','messages':1})
        self.assertEqual(self.host.sent,[('session-one','from-plugin',True)])
        self.assertTrue(marker.exists())
        self.manager.call('late','{}');self.host._view.key='token-two';self.host._view.id='session-two';self.host.viewChanged.emit()
        self.assertFalse(self.manager.page);self.assertEqual(set(self.manager.workers),{'desktop-pet','global-agents','scheduled-tasks','terminal','change-review'})
        deadline=time.monotonic()+1
        while time.monotonic()<deadline:self.app.processEvents();time.sleep(.01)
        self.assertEqual(len(self.host.sent),1)
    def test_session_toggle_uses_native_identity_before_the_debounced_ui_sync(self):
        current = self.host._view
        previous = current.id
        self.manager.settings.setdefault('sessions', {})[previous] = ['skill-manager', 'git-viewer']
        current.id = 'native-saved-session'
        with patch.object(self.manager, 'start'), patch.object(self.manager, 'send'), patch.object(self.manager, 'stop'):
            self.manager.setSessionEnabled('skill-manager', False)
        self.assertFalse(self.manager.skills_enabled(current))
        self.assertEqual(self.manager.storage_key, current.id)
        self.assertEqual(self.manager.settings['sessions'][current.id], ['git-viewer'])
        self.assertNotIn(previous, self.manager.settings['sessions'])

    def test_skill_widget_default_and_runtime_gate_follow_the_calling_chat(self):
        current=self.host._view
        other=SimpleNamespace(id='session-two',key='token-two',global_agent='')
        self.assertTrue(self.manager.enabled('skill-manager'))
        self.assertTrue(self.manager.skills_enabled(current))
        self.assertTrue(self.manager.skills_enabled(other))
        # This regression tests preferences, not a worker's host handshake.
        with patch.object(self.manager,'start'), patch.object(self.manager,'send'), patch.object(self.manager,'stop'):
            self.assertTrue(self.manager.openPage('skill-manager'))
            self.manager.closePage()
        self.assertTrue(self.manager.skills_enabled(current),'closing the page preserves discovery')
        self.assertEqual(self.host.skill_changes,[])
        self.manager.setSessionEnabled('skill-manager',False)
        self.assertFalse(self.manager.skills_enabled(current))
        self.assertTrue(self.manager.skills_enabled(other),'background chat does not use the foreground switch')
        self.assertEqual(self.host.skill_changes,[current])
        self.manager.setEnabled('skill-manager',False)
        self.assertFalse(self.manager.skills_enabled(other))
        self.assertIsNone(self.host.skill_changes[-1])
        self.manager.setEnabled('skill-manager',True)
        self.assertFalse(self.manager.skills_enabled(current),'global enable preserves the per-chat opt-out')
        self.assertTrue(self.manager.skills_enabled(other))
        self.manager.setSessionEnabled('skill-manager',True)
        self.assertTrue(self.manager.skills_enabled(current))
        self.manager.settings['sessions']['draft:draft-token']=[]
        draft=SimpleNamespace(id='newly-saved-id',key='draft-token',global_agent='')
        self.assertFalse(self.manager.skills_enabled(draft),'ID promotion cannot briefly re-enable a draft')
        self.assertFalse(self.manager.skills_enabled(SimpleNamespace(id='global',key='global',global_agent='fixture')))
        restored=json.loads(self.manager.registry.read_text())
        self.assertIn('skill-manager',restored['sessions'][current.id])

    def test_trusted_channel_changes_invalidate_warm_agents(self):
        manager = self.manager
        record = SimpleNamespace(stale=False)
        trusted = self.host.store.data['trustedDirectImWidgets'] = ['sample']
        manifest = dict(id='sample', name='Sample', version='1.0.0', lifecycle='application',
                        permissions=['sessions.manage'], agent={
                            'methods': {'send': {'description': 'Send', 'parameters': {'type': 'object'}}},
                            'tools': {'widget_send': {'method': 'send', 'scope': 'channel'}}})
        with patch.dict(manager.global_agents.records, {'agent': record}):
            manager._apply_import_result({'ok': True, 'result': {'manifest': manifest, 'config': {}}})
            self.assertTrue(record.stale)
            self.assertEqual(manager.widget_tools.declarations('sample')[0]['scope'], 'channel')
            record.stale = False
            with patch.object(manager, 'start'):
                manager.setEnabled('sample', True)
            self.assertTrue(record.stale)
            self.assertEqual(trusted, ['sample'])
            record.stale = False
            self.assertTrue(manager.uninstall('sample'))
            self.assertTrue(record.stale)
            self.assertEqual(trusted, [])

    def test_enable_scope_config_and_uninstall_persist(self):
        archive,_=self.fixture();self.manager.importZip(QUrl.fromLocalFile(str(archive)).toString());self.wait(lambda:not self.manager.busy)
        self.manager.setSessionEnabled('session-demo',True);self.manager.setEnabled('session-demo',False)
        self.assertFalse(self.manager.openPage('session-demo'));self.assertTrue(self.manager.openPage('file-tree'));self.manager.closePage()
        self.manager.saveConfig('session-demo','{"showHidden":true,"directoryLimit":200}')
        self.wait(lambda:not self.manager.busy);self.assertTrue(self.manager.settings['config']['session-demo']['showHidden'])
        self.manager.saveConfig('session-demo','{"directoryLimit":1000000}')
        self.wait(lambda:not self.manager.busy);self.assertEqual(self.manager.settings['config']['session-demo']['directoryLimit'],200)
        self.assertFalse(self.manager.uninstall('file-tree'));self.assertTrue(self.manager.uninstall('session-demo'));self.assertNotIn('session-demo',self.manager.entries)
    def test_worker_unknown_method_reports_error_without_stopping_host(self):
        self.manager.openPage('file-tree');value=self.call('not-advertised');self.assertFalse(value['ok']);self.assertTrue(self.manager.page)
    def test_file_manager_rename_delete_clipboard_and_scope(self):
        workspace=Path(self.host._view.workspace);target=workspace/'original.txt';target.write_text('keep')
        self.manager.openPage('file-tree')
        self.assertTrue(self.call('rename',{'path':'original.txt','name':'renamed.txt'})['ok'])
        self.assertFalse(target.exists());self.assertEqual((workspace/'renamed.txt').read_text(),'keep')
        with patch('app.plugin_file_actions.copy_files') as clipboard:
            self.assertTrue(self.call('copy',{'path':'renamed.txt'})['ok'])
            self.assertEqual(clipboard.call_args.args,([workspace/'renamed.txt'],False))
            self.assertTrue(self.call('cut',{'path':'renamed.txt'})['ok'])
            self.assertEqual(clipboard.call_args.args,([workspace/'renamed.txt'],True))
        with patch('app.plugin_file_actions.open_with') as chooser:
            self.assertTrue(self.call('openWith',{'path':'renamed.txt'})['ok']);chooser.assert_called_once_with(workspace/'renamed.txt')
        self.assertTrue(self.call('openDefault',{'path':'renamed.txt'})['ok'])
        self.assertEqual(self.host.revealed,[(str(workspace/'renamed.txt'),False)])
        outside=self.path/'outside.txt';outside.write_text('outside')
        self.assertFalse(self.call('openDefault',{'path':'../outside.txt'})['ok'])
        self.manager.host_event('file-tree',{'event':'file.open','arguments':{'path':str(outside)}})
        self.manager.host_event('file-tree',{'event':'file.open','arguments':{'path':str(workspace)}})
        self.assertEqual(len(self.host.revealed),1)
        (workspace/'existing.txt').write_text('existing')
        self.assertFalse(self.call('rename',{'path':'renamed.txt','name':'existing.txt'})['ok'])
        self.assertFalse(self.call('delete',{'path':'..'})['ok']);self.assertTrue(workspace.exists())
        self.assertFalse(self.call('delete',{'path':'.'})['ok']);self.assertTrue(workspace.exists())
        (workspace/'nested').mkdir();(workspace/'nested/child.txt').write_text('fixture')
        self.assertTrue(self.call('delete',{'path':'nested'})['ok']);self.assertFalse((workspace/'nested').exists())
        self.assertTrue(self.call('delete',{'path':'renamed.txt'})['ok']);self.assertFalse((workspace/'renamed.txt').exists())
    def test_download_actions_stay_in_the_active_plugin_and_worker_scope(self):
        manager = self.manager
        widget = 'fixture-downloads'
        manager.entries[widget] = {'permissions': ['process.execute']}
        manager._page = widget
        root = manager.worker_state(widget) / 'downloads'
        root.mkdir(parents=True)
        path = root / 'read me.txt'
        path.write_text('example')
        previews = []
        self.host.widgetDocumentRequested.connect(lambda *args: previews.append(args))
        self.assertEqual(manager.downloadAction('preview', str(path)), '')
        self.assertEqual(previews, [(str(path), path.name, 'file', widget)])
        for action in ('open', 'reveal'):
            self.assertEqual(manager.downloadAction(action, str(path)), '')
        self.assertEqual(self.host.revealed, [(str(path), False), (str(path), True)])
        outside = root.parent / 'private.txt'
        outside.write_text('other')
        unsafe = root / 'test.cmd'
        unsafe.touch()
        self.assertTrue(manager.downloadAction('open', str(unsafe)))
        self.assertTrue(manager.downloadAction('open', str(root)))
        self.assertTrue(manager.downloadAction('preview', str(outside)))
        self.assertTrue(manager.downloadAction('reveal', str(root / '..' / outside.name)))
        self.assertTrue(manager.downloadAction('preview', 'relative.txt'))
        self.assertTrue(manager.downloadAction('unknown', str(path)))
        manager.storage_key = 'another-session'
        self.assertTrue(manager.downloadAction('preview', str(path)))
        manager._page = ''
        self.assertTrue(manager.downloadAction('open', str(path)))
        self.assertEqual(len(previews), 1)
        self.assertEqual(len(self.host.revealed), 2)

    def test_file_reveal_events_are_scoped_and_explorer_selects_requested_file(self):
        target=Path(self.host._view.workspace)/'nested/file.txt';target.parent.mkdir();target.write_text('fixture')
        self.manager.host_event('git-viewer',{'event':'file.reveal','arguments':{'path':str(target)}})
        self.assertEqual(self.host.revealed,[(str(target),True)])
        self.manager.host_event('git-viewer',{'event':'file.reveal','arguments':{'path':str(self.path/'outside')}})
        self.assertEqual(len(self.host.revealed),1)
        self.manager.host_event('git-viewer',{'event':'explorer.reveal','arguments':{'path':str(target)}})
        self.assertEqual(self.manager.page['id'],'file-tree');self.assertEqual(self.manager.page['selection'],'nested/file.txt')
    def test_file_manager_action_config_updates_without_restarting_page_and_accepts_legacy_config(self):
        self.manager.settings.setdefault('config',{})['file-tree']={'showHidden':False,'directoryLimit':200}
        self.assertTrue(self.manager.openPage('file-tree'))
        self.wait(lambda:self.manager.workers['file-tree']['ready'])
        worker=self.manager.workers['file-tree']
        config={**self.manager.page['config'],'doubleClickAction':'open'}
        self.assertTrue(self.manager.saveConfig('file-tree',json.dumps(config)))
        self.wait(lambda:not self.manager.busy)
        self.assertIs(self.manager.workers['file-tree'],worker)
        self.assertEqual(self.manager.page['config'],config)
        self.assertEqual(json.loads(self.manager.registry.read_text())['config']['file-tree'],config)
        self.assertTrue(self.call('list',{'path':'.'})['ok'])
        self.assertTrue(self.manager.saveConfig('file-tree',json.dumps({**config,'doubleClickAction':'unknown'})))
        self.wait(lambda:not self.manager.busy)
        self.assertEqual(self.manager.page['config'],config)
        self.assertIs(self.manager.workers['file-tree'],worker)
    def test_browser_is_a_native_page_with_session_lifetime(self):
        self.assertTrue(self.manager.openPage('web-browser'))
        self.assertEqual(self.manager.page['id'], 'web-browser')
        self.assertFalse(self.manager.page['loading'])
        self.assertNotIn('web-browser', self.manager.workers)
        self.assertEqual(self.manager.recentPlugin['id'], 'web-browser')
        self.manager.setSessionEnabled('web-browser', False)
        self.assertFalse(self.manager.page)
        self.assertFalse(self.manager.openPage('web-browser'))
        self.manager.setSessionEnabled('web-browser', True)
        self.assertTrue(self.manager.openPage('web-browser'))
        self.host._view.key = 'another-session'
        self.host.viewChanged.emit()
        self.assertFalse(self.manager.page)

    def test_recent_widget_is_remembered_per_workspace_and_only_uses_enabled_pages(self):
        self.manager.setSessionEnabled('widget-market',False)
        first_workspace=self.host._view.workspace
        self.assertTrue(self.manager.openPage('file-tree'));self.manager.closePage()
        self.assertEqual(self.manager.recentPlugin['id'],'file-tree')
        second=self.path/'other-workspace';second.mkdir()
        self.host._view.workspace=str(second);self.host.viewChanged.emit()
        self.assertTrue(self.manager.openPage('git-viewer'));self.manager.closePage()
        self.assertEqual(self.manager.recentPlugin['id'],'git-viewer')
        self.host._view.workspace=first_workspace;self.host.viewChanged.emit()
        self.assertEqual(self.manager.recentPlugin['id'],'file-tree')
        self.manager.setSessionEnabled('file-tree',False)
        self.assertEqual(self.manager.recentPlugin['id'],'skill-manager')
        self.manager.setSessionEnabled('skill-manager',False)
        self.assertEqual(self.manager.recentPlugin['id'],'pi-manager')
        self.manager.setSessionEnabled('pi-manager',False)
        self.assertEqual(self.manager.recentPlugin['id'],'git-viewer')
        self.manager.setEnabled('git-viewer',False)
        self.assertEqual(self.manager.recentPlugin['id'], 'web-browser')
        self.manager.setSessionEnabled('web-browser',False)
        self.assertEqual(self.manager.recentPlugin['id'],'global-agents')
        self.manager.setEnabled('global-agents',False)
        self.assertEqual(self.manager.recentPlugin['id'],'scheduled-tasks')
        self.manager.setEnabled('scheduled-tasks',False)
        self.assertEqual(self.manager.recentPlugin['id'],'change-review')
        self.manager.setEnabled('change-review',False)
        self.assertEqual(self.manager.recentPlugin['id'],'terminal')
        self.manager.setEnabled('terminal',False)
        self.assertEqual(self.manager.recentPlugin,{})
        self.manager.setSessionEnabled('file-tree',True)
        self.manager.setEnabled('widget-market',True)
        persisted=DesktopPlugins(self.host)
        try:
            self.assertEqual(persisted.recentPlugin['id'],'file-tree')
            self.assertFalse(persisted.enabled('terminal'))
            self.assertTrue(persisted.enabled('widget-market'))
        finally:persisted.close()
    def test_import_refuses_builtin_override_and_unsafe_zip_paths(self):
        for name in ('../outside.txt','/absolute.txt','C:/drive.txt','scripts\\bad.py','A.txt'):
            archive=self.path/'unsafe.zip'
            with zipfile.ZipFile(archive,'w') as stream:
                stream.writestr(name,'bad')
                if name=='A.txt':stream.writestr('a.txt','collision')
            with self.subTest(path=name),self.assertRaises(PluginError):install(archive,self.path/'packages')
        archive,_=self.fixture('file-tree')
        with self.assertRaises(PluginError):install(archive,self.path/'packages',['file-tree'])
    def test_upgrade_rejects_incompatible_saved_config_before_install(self):
        archive,_=self.fixture(version='2.0.0')
        with self.assertRaises(PluginError):install(archive,self.path/'packages',current_configs={'session-demo':{'showHidden':'wrong','directoryLimit':1000}})
        self.assertFalse((self.path/'packages/session-demo/2.0.0').exists())
    def test_provider_import_rejects_desktop_plugin_kind(self):
        from umeko_provider_sdk.packages import validate_folder
        from umeko_provider_sdk import ProviderError
        with self.assertRaisesRegex(ProviderError,'Umeko 插件管理'):
            validate_folder(ROOT/'umeko-plugins/file-tree')

    def test_sdk_denies_traversal_symlinks_and_undeclared_actions(self):
        context=Context(self.path,self.path,{},self.manager.session,['workspace.read'])
        with self.assertRaises(PluginError):context.resolve_workspace('../outside')
        with self.assertRaises(PluginError):context.send_message('not allowed')
        with self.assertRaises(PluginError):context.notify_agent('not allowed')
        if os.name!='nt':
            (Path(self.host._view.workspace)/'link').symlink_to(self.path,target_is_directory=True)
            with self.assertRaises(PluginError):context.resolve_workspace('link')

    def test_tree_directory_limit_and_large_diff_do_not_return_unbounded_payloads(self):
        directory=Path(self.host._view.workspace)
        for index in range(210): (directory/f'file-{index}.txt').write_text('x')
        self.manager.settings.setdefault('config',{})['file-tree']={'showHidden':False,'directoryLimit':200}
        self.manager.openPage('file-tree');value=self.call('list',{'path':'.'})
        self.assertTrue(value['ok']);self.assertEqual(len(value['result']['entries']),200);self.assertTrue(value['result']['truncated'])
        spec=importlib.util.spec_from_file_location('git_preview_limit',ROOT/'umeko-plugins/git-viewer/scripts/plugin.py');module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        value=module.preview('x'*200000)
        self.assertTrue(value['truncated']);self.assertLessEqual(len(value['text']),2000)

    def test_declared_process_output_and_timeout_are_bounded(self):
        context=Context(self.path,self.path,{},self.manager.session,['workspace.read','process.execute'],{'python':{'system':sys.executable}})
        value=context.run_executable('python',['-c','import sys;sys.stdout.write("x"*2000000)'],limit=4096)
        self.assertTrue(value['truncated']);self.assertLessEqual(len(value['text']),4096)
        with self.assertRaises(PluginError):context.run_executable('python',['-c','import time;time.sleep(30)'],timeout=.1)
        self.assertFalse(context._processes);context.close()


class GitDemoTests(unittest.TestCase):
    def test_git_status_diff_stage_unstage_and_history_on_disposable_repository(self):
        with tempfile.TemporaryDirectory() as name:
            def run_git(args, **kwargs):
                return subprocess.run(args, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), **kwargs)

            root=Path(name);run_git(['git','init','-q',str(root)],check=True)
            spec=importlib.util.spec_from_file_location('git_demo',ROOT/'umeko-plugins/git-viewer/scripts/plugin.py');module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
            m,config,_=validate(ROOT/'umeko-plugins/git-viewer')
            context=Context(ROOT/'umeko-plugins/git-viewer',root,config,{'workspace':str(root)},m['permissions'],m['executables'])
            plugin=module.create_plugin(context);path=root/'space file.txt';path.write_text('first\n')
            status=plugin.handle('status',{});self.assertEqual(status['entries'][0]['group'],'untracked')
            self.assertIn('first',plugin.handle('diff',{'path':path.name,'group':'untracked'})['text'])
            plugin.handle('stage',{'path':path.name});self.assertEqual(plugin.handle('status',{})['entries'][0]['group'],'staged')
            plugin.handle('unstage',{'path':path.name});self.assertTrue(path.exists())
            self.assertEqual(plugin.handle('history',{})['entries'],[])
            run_git(['git','-C',str(root),'config','user.email','fixture@example.invalid'],check=True);run_git(['git','-C',str(root),'config','user.name','Fixture'],check=True)
            plugin.handle('stage',{'path':path.name});plugin.handle('commit',{'message':'Fixture commit'})
            path.write_text('second\n');self.assertIn('+second',plugin.handle('diff',{'path':path.name,'group':'changes'})['text'])
            self.assertEqual(plugin.handle('history',{})['entries'][0]['subject'],'Fixture commit')
            history=plugin.handle('history',{})['entries']
            self.assertEqual(history[0]['author'],'Fixture');self.assertEqual(history[0]['parents'],[])
            self.assertEqual(history[0]['graph']['column'],0)
            self.assertIn('first',plugin.handle('commitDiff',{'hash':history[0]['id']})['text'])
            with self.assertRaises(PluginError):plugin.handle('commitDiff',{'hash':'HEAD; invalid'})
            path.write_text('first\n')
            original=subprocess.check_output(['git','-C',str(root),'symbolic-ref','--short','HEAD'],text=True,creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).strip()
            run_git(['git','-C',str(root),'checkout','-q','-b','fixture-side'],check=True)
            (root/'side.txt').write_text('side\n');plugin.handle('stage',{'path':'side.txt'});plugin.handle('commit',{'message':'Side commit'})
            run_git(['git','-C',str(root),'checkout','-q',original],check=True)
            (root/'main.txt').write_text('main\n');plugin.handle('stage',{'path':'main.txt'});plugin.handle('commit',{'message':'Main commit'})
            run_git(['git','-C',str(root),'-c','core.hooksPath=NUL' if os.name=='nt' else 'core.hooksPath=/dev/null','-c','commit.gpgSign=false','merge','-q','--no-ff','fixture-side','-m','Merge fixture'],check=True)
            graph=plugin.handle('history',{})['entries']
            self.assertEqual(len(graph[0]['parents']),2)
            self.assertEqual(len(graph[0]['graph']['edges']),2)
            self.assertTrue(any(entry['graph']['columns']>1 for entry in graph))
            self.assertEqual({entry['subject'] for entry in graph},{'Fixture commit','Side commit','Main commit','Merge fixture'})
            self.assertIn(original,[entry['name'] for entry in plugin.handle('branches',{})['entries']])
            plugin.handle('createBranch',{'name':'ui-branch','ref':'refs/heads/'+original})
            self.assertEqual(plugin.handle('status',{})['branch'],'ui-branch')
            plugin.handle('checkout',{'ref':'refs/heads/'+original})
            plugin.handle('checkout',{'ref':graph[0]['id'],'detached':True})
            self.assertEqual(plugin.handle('status',{})['branch'],graph[0]['hash'])
            plugin.handle('checkout',{'ref':'refs/heads/'+original})
            with self.assertRaises(PluginError):plugin.handle('createBranch',{'name':'--bad','ref':'HEAD'})
            run_git(['git','-C',str(root),'remote','add','origin','.'],check=True)
            run_git(['git','-C',str(root),'update-ref','refs/remotes/origin/remote-fixture',graph[0]['id']],check=True)
            run_git(['git','-C',str(root),'tag','fixture-tag',graph[0]['id']],check=True)
            self.assertEqual({row['kind'] for row in plugin.handle('branches',{})['entries']},{'branch','remote','tag'})
            plugin.handle('checkout',{'ref':'refs/remotes/origin/remote-fixture'})
            self.assertEqual(plugin.handle('status',{})['branch'],'remote-fixture')
            plugin.handle('checkout',{'ref':'refs/remotes/origin/remote-fixture'})
            plugin.handle('checkout',{'ref':'refs/tags/fixture-tag'})
            self.assertEqual(plugin.handle('status',{})['branch'],graph[0]['hash'])
            plugin.handle('checkout',{'ref':'refs/heads/'+original})
            self.assertEqual(plugin.handle('headFile',{'path':'main.txt'})['text'],'main\n')
            (root/'main.txt').write_text('changed\n');plugin.handle('discard',{'path':'main.txt','group':'changes'})
            self.assertEqual((root/'main.txt').read_text(),'main\n')
            self.assertTrue(any(p.read_text()=='changed\n' for p in (root/'discarded').glob('*/main.txt')))
            (root/'scratch.txt').write_text('recover me');plugin.handle('discard',{'path':'scratch.txt','group':'untracked'})
            self.assertFalse((root/'scratch.txt').exists());self.assertTrue(any(p.read_text()=='recover me' for p in (root/'discarded').glob('*/scratch.txt')))
            (root/'ignore me[1].txt').write_text('ignore');plugin.handle('ignore',{'path':'ignore me[1].txt'})
            self.assertEqual(run_git(['git','-C',str(root),'check-ignore','-q','--','ignore me[1].txt']).returncode,0)
            context.close()
