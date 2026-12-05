"""Real Widget, native Pi sessions and round-trip delegation; no paid model calls."""
import os,sys,tempfile,json,re,threading
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
work=tempfile.TemporaryDirectory(prefix='umeko-global-ui-');base=Path(work.name)
os.environ.update(UMEKO_DATA_DIR=str(base/'profile'),PI_CODING_AGENT_DIR=str(base/'agent'),UMEKO_LANGUAGE='zh',QT_QPA_PLATFORM='offscreen',QT_QUICK_BACKEND='software')
from PySide6.QtCore import QMetaObject,QObject,Qt
from PySide6.QtTest import QTest
from chat_input_keys import check_newline_and_ime
from app.storage import Store
from app.integration import Completion
from app.pi_runtime import verify_runtime, RELEASE_NAME
verify_runtime(ROOT/"runtime/releases"/RELEASE_NAME, ROOT/"runtime/bridge.mjs")
store=Store(base/'profile');store.data.update(selectedProvider='internal',selectedModel='fixture',providers=[{'id':'internal','name':'Local fixture','api':'internal','baseUrl':'','key':'','models':[{'upstream':'fixture','alias':'fixture'},{'upstream':'fixture-alt','alias':'fixture-alt','reasoningLevels':['low','high'],'reasoningLevelsAuto':False,'reasoningFormat':'openai','reasoningFormatAuto':False}]}]);store.data['agent']['agentDir']=str(base/'agent');store.save()
# Keep the agent list empty until the user creates the first agent.
settings = base / 'profile/desktop-plugins/settings.json'
settings.parent.mkdir(parents=True, exist_ok=True)
settings.write_text(json.dumps({'config': {'desktop-pet': {'visible': False}}}), encoding='utf-8')
from main import create_application
app,engine,b=create_application();window=engine.rootObjects()[0];warnings=[]
engine.warnings.connect(lambda values:warnings.extend(x.toString() for x in values))
class Fixture:
    ready=True
    calls=[]
    pause=threading.Event()
    pause_started=threading.Event()
    def complete(self,model,messages,tools,max_tokens):
        self.calls.append((messages,tools));last=messages[-1];content=last.get('content','');content=content if isinstance(content,str) else '\n'.join(block.get('text','') for block in content if block.get('type')=='text')
        if last['role']=='tool':
            if last.get('tool_call_id')=='target-write':
                match=re.search(r'requestId=([a-f0-9]{32})',str(messages))
                return Completion(tool_calls=[{'id':'reply-'+match[1],'name':'umeko_desktop','arguments':{'operation':'agent_bus.reply','arguments':{'requestId':match[1],'status':'completed','result':'桥接测试完成：结果来自真实目标会话。'}}}])
            return Completion('已收到工具结果。')
        if 'Agent Bus result [completed]' in content:return Completion('汇总：目标会话已完成检查，结果已通过智能体总线送回。\n\n```python\nprint("complete")\n```\n\n| 任务 | 状态 |\n| --- | --- |\n| 检查 | 完成 |',thinking='先核对请求 ID 和返回结果。')
        match=re.search(r'requestId=([a-f0-9]{32})',content)
        if match:return Completion(tool_calls=[{'id':'target-write','name':'write','arguments':{'path':'bridge-proof.txt','content':'approved bridge work'}}])
        if content.startswith('coordinate '):
            self.pause_started.set();self.pause.wait(20)
            return Completion(tool_calls=[{'id':'dispatch-fixture','name':'umeko_desktop','arguments':{'operation':'agent_bus.dispatch','arguments':{'targetId':content[11:],'text':'运行桥接验收并回传结果'}}}])
        return Completion('你好，我可以帮你协调任务。')
fixture=Fixture();b.adapter=fixture;b.gateway.adapter=fixture

def find(name):
    stack=[window.contentItem()]
    while stack:
        item=stack.pop()
        if item.objectName()==name:return item
        if item.objectName() in ('webSurfaceLoader','htmlPreviewBrowser'):continue
        stack.extend(item.childItems())
    return window.findChild(QObject,name)
def wait(check,message,ms=20000):
    for _ in range(ms//25):
        QTest.qWait(25)
        if check():return
    raise AssertionError(message+'\n'+str(g.requests)+'\n'+str([(r.phase,r.messages) for r in g.records.values()])+'\n'+str(fixture.calls[-2:])[:8000]+'\n'+'\n'.join(warnings))
def click(name):
    wait(lambda:find(name) is not None,'Missing '+name);item=find(name)
    QTest.mouseClick(window,Qt.LeftButton,Qt.NoModifier,item.mapToScene(item.boundingRect().center()).toPoint());QTest.qWait(80)
out=ROOT/'build/global-agents-ui';out.mkdir(parents=True,exist_ok=True)
try:
    window.resize(1580,1000);b.selectCharacter('komari');b.changed.emit();g=b.desktopPlugins.global_agents
    assert b.desktopPlugins.openPage('global-agents')
    wait(lambda:find('globalAgentsPage') is not None,'Widget did not load')
    page=find('globalAgentsPage');wait(lambda:(page.property('state').toVariant() if hasattr(page.property('state'),'toVariant') else page.property('state')).get('defaultCharacter'),'Snapshot missing')
    QTest.qWait(1000);click('createFirstGlobalAgentButton')
    assert find('createGlobalAgentDialog').property('opened'),'Empty-state create button did not open the dialog'
    assert not find('globalAgentsList').isVisible()
    click('cancelGlobalCreation');wait(lambda:not find('createGlobalAgentDialog').property('opened'),'Creation dialog did not close')
    click('newGlobalAgentButton');assert find('createGlobalAgentDialog').property('opened')
    assert page.property('chosenCharacter')==b.characterStyle['id']
    assert not find('globalAgentName').property('text')
    find('globalAgentInstructions').setProperty('text','关注所有已开启智能体总线的工作区任务，委派后主动汇总结果。')
    window.grabWindow().save(str(out/'create.png'));click('confirmCreateGlobalAgent')
    wait(lambda:len(g.agents)==1,'Creation failed');identifier=next(iter(g.agents));assert g.agents[identifier]['character']==b.characterStyle['id']
    assert g.agents[identifier]['name']==next(row['name'] for row in b.characterPacks if row['id']==b.characterStyle['id'])
    wait(lambda:page.property('selected')==identifier,'Context not opened')
    # Native tools are optional, scoped to this agent and saved by the form.
    from PySide6.QtQml import QQmlExpression, QQmlEngine
    def evaluate(object,script):
        expression=QQmlExpression(QQmlEngine.contextForObject(object),object,script)
        result=expression.evaluate()
        assert not expression.hasError(),expression.error().toString()
        return result
    assert g.agents[identifier]['tools']==[]
    evaluate(page,'form('+json.dumps(identifier)+')');QTest.qWait(150)
    evaluate(find('globalAgentFormScroll'),'contentItem.contentY = Math.max(0,contentItem.contentHeight-contentItem.height)')
    click('globalAgentToolsButton');wait(lambda:find('globalAgentToolsDialog').property('opened'),'Tool picker did not open')
    def reveal_tool(name):
        tool_list=find('globalAgentToolsList')
        index,undefined=evaluate(tool_list,'model.findIndex(tool => tool.id === '+json.dumps(name)+')')
        assert not undefined and index>=0,name
        evaluate(tool_list,f'positionViewAtIndex({index}, ListView.Contain)')
        QTest.qWait(100)
        return find('globalTool_'+name)
    for name in ('umeko_desktop','reply_to_groupchat','send_to_user','reminder'):
        automatic=reveal_tool(name)
        assert automatic.property('checked') == (name in ('umeko_desktop','reminder')) and not automatic.isEnabled(),name
    window.grabWindow().save(str(out/'automatic-tools.png'))
    record=g.ensure(identifier)
    group_tool=reveal_tool('reply_to_groupchat')
    target='agent:'+identifier
    g.group_chat.delivered(record, {'target':target,'data':{'sequence':1,'files':[]},
                                  'groupChat':{'chain':{'invited':{target},'forwarded':False}}})
    wait(lambda:group_tool.property('checked'),'Delivered group turn did not enable its read-only tool')
    assert not group_tool.isEnabled()
    g.group_chat.active.pop(record.key)
    wait(lambda:not group_tool.property('checked'),'Leaving the group turn did not clear its check')
    reveal_tool('read');click('globalTool_read')
    reveal_tool('write')
    click('globalTool_write')
    window.grabWindow().save(str(out/'native-tools.png'))
    click('doneGlobalAgentTools');click('confirmCreateGlobalAgent')
    wait(lambda:g.agents[identifier].get('tools')==['read','write'],'Tool selection not saved')
    def shown_tools():
        state=page.property('state');state=state.toVariant() if hasattr(state,'toVariant') else state
        return next((row.get('tools',[]) for row in state['agents'] if row['id']==identifier),None)
    wait(lambda:shown_tools()==['read','write'],'Tool selection snapshot stale')
    assert g.skill_config(g.ensure(identifier))['coordinatorTools']==['read','write']
    evaluate(page,'form('+json.dumps(identifier)+')');QTest.qWait(150)
    evaluate(find('globalAgentFormScroll'),'contentItem.contentY = Math.max(0,contentItem.contentHeight-contentItem.height)')
    click('globalAgentToolsButton');wait(lambda:find('globalAgentToolsDialog').property('opened'),'Tool picker did not reopen')
    assert reveal_tool('read').property('checked')
    assert reveal_tool('write').property('checked')
    click('selectAllGlobalAgentTools')
    all_tools=['read','bash','powershell','edit','write','grep','find','ls']
    assert not find('selectAllGlobalAgentTools').isEnabled()
    click('doneGlobalAgentTools');click('confirmCreateGlobalAgent')
    wait(lambda:g.agents[identifier].get('tools')==all_tools,'Select all was not saved')
    wait(lambda:shown_tools()==all_tools,'Select all snapshot stale')
    assert g.skill_config(g.ensure(identifier))['coordinatorTools']==all_tools
    evaluate(page,'form('+json.dumps(identifier)+')');QTest.qWait(150)
    evaluate(find('globalAgentFormScroll'),'contentItem.contentY = Math.max(0,contentItem.contentHeight-contentItem.height)')
    click('globalAgentToolsButton');wait(lambda:find('globalAgentToolsDialog').property('opened'),'Tool picker did not reopen after select all')
    assert not find('selectAllGlobalAgentTools').isEnabled()
    click('resetGlobalAgentTools');click('doneGlobalAgentTools');click('confirmCreateGlobalAgent')
    wait(lambda:g.agents[identifier].get('tools')==[],'Reset did not restore default tools')
    # The target is a genuine, separate native Pi session, initially a draft.
    target=g.identifier(b._view);g.handle('setBridge',{'id':target,'agentId':identifier,'enabled':True})
    # Exercise the Widget's own host-dialog binding, then the real target gate.
    coordinator=g.ensure(identifier)
    b._pool.event.emit(coordinator,{'type':'ui_request','id':'fixture-confirm','method':'confirm','title':'确认测试','detail':'这是一个宿主 UI 对话框绑定测试。'})
    wait(lambda:find('confirmGlobalAgentApproval') and find('confirmGlobalAgentApproval').isVisible(),'Widget confirmation missing')
    click('confirmGlobalAgentApproval')
    assert not coordinator.approval
    b.setToolPermissionMode('ask')
    input_field=find('globalAgentInput')
    call_count=len(fixture.calls)
    check_newline_and_ime(window,input_field)
    assert len(fixture.calls)==call_count
    input_field.setProperty('text','coordinate '+target);QTest.keyClick(window,Qt.Key_Return)
    wait(lambda:fixture.pause_started.is_set(),'Native model did not reach pending interval')
    wait(lambda:find('sendGlobalAgentButton').property('glyph') == 'stop', 'Running global agent did not reuse Send as Stop')
    assert sum(row['role']=='user' and row['text']=='coordinate '+target for row in coordinator.messages)==1,'Native echo duplicated the user message before reply'
    wait(lambda:sum(row['role']=='user' for row in [g.presentation.displayMessage(i) for i in range(g.presentation.messageCount)])==1,'Pending user message missing from Widget')
    QTest.qWait(750)
    assert sum(row['role']=='user' for row in [g.presentation.displayMessage(i) for i in range(g.presentation.messageCount)])==1,'Pending user message displayed twice'
    window.grabWindow().save(str(out/'pending-single-message.png'));fixture.pause.set()
    wait(lambda:b.pendingApproval,'Target permission prompt was bypassed')
    b.respondApproval(True)
    wait(lambda:any(row['status']=='completed' for row in g.requests.values()),'Bridge did not round trip',40000)
    wait(lambda:'汇总：' in str(g.snapshot(identifier)['messages']),'Coordinator did not wake for final result',30000)
    assert (Path(b._view.workspace)/'bridge-proof.txt').read_text()=='approved bridge work'
    coordinator=g.records[identifier];assert coordinator.file and b._view.file and coordinator.file!=b._view.file
    assert all(row['id']!=coordinator.id for row in b._sessions)
    # Ordinary coordinator turns have the desktop tools and no group-only tools.
    assert any({tool.get('name', tool.get('function', {}).get('name')) for tool in tools}
               == {'umeko_desktop', 'reminder'} for _, tools in fixture.calls)
    wait(lambda:len([g.presentation.displayMessage(i) for i in range(g.presentation.messageCount)])>0,'Transcript not visible')
    QTest.qWait(500);window.grabWindow().save(str(out/'conversation.png'))
    projected=g.snapshot(identifier)['messages'];last_index=len(projected)-1
    wait(lambda:find('widgetAssistantAvatar_'+str(last_index)) is not None,'Shared renderer avatar missing')
    assert find('widgetAssistantAvatar_'+str(last_index)).property('artwork').toString()==g.snapshot(identifier)['agents'][0]['portrait']
    assert find('widgetCopyMessage_'+str(last_index)) is not None
    stack=[find('widgetChatMessage_'+str(last_index))];code=None
    while stack:
        item=stack.pop()
        if item.objectName().startswith('codeBlock_') and 'print("complete")' in (item.property('text') or ''):code=item
        stack.extend(item.childItems())
    assert code is not None,'Shared code renderer missing'
    assert any(step['kind']=='tools' for row in projected for step in row.get('activity',[])),'Structured tool history lost'
    click('widgetCopyMessage_'+str(last_index))
    from PySide6.QtGui import QGuiApplication
    assert 'print("complete")' in QGuiApplication.clipboard().text(),'Widget message copy lost code'
    b.setTheme('dark')
    wait(lambda:code.property('syntaxColors').property('dark'),'Shared syntax theme did not update')
    window.grabWindow().save(str(out/'conversation-dark.png'))
    b.setTheme('light')
    # Context and appearance survive stopping and rebuilding this service.
    g.save();assert json.loads(g.registry.read_text())['agents'][0]['sessionFile']==coordinator.file
    # Projects with identical folder names retain their user-assigned names.
    first=base/'client'/'workspace';second=base/'server'/'workspace'
    project_key=first.as_posix().lower() if os.name=='nt' else first.as_posix()
    first.mkdir(parents=True);second.mkdir(parents=True)
    b.store.data['projects']=[{'id':'project-client','name':'客户端','path':str(first)},{'id':'project-server','name':'服务端','path':str(second)}]
    for sid,title,workspace in [('tree-client-one','修复输入框',first),('tree-client-two','调整布局',first),('tree-server','部署服务',second)]:
        b._sessions.append({'id':sid,'title':title,'workspace':str(workspace),'model':'fixture','provider':'internal','file':''})
    b.changed.emit();page.setProperty('selected','');QTest.qWait(800)
    assert find('globalSubagentsHeading').property('text')=='全局子智能体'
    window.grabWindow().save(str(out/'list.png'))
    click('agentBusTabButton')
    wait(lambda:find('agentBusProject_'+project_key) is not None,'Project grouping missing')
    wait(lambda:find('agentBusConversation_session:tree-client-one') is not None,'Conversation row missing')
    click('agentBusConversation_session:tree-client-one')
    wait(lambda:find('agentBusCheckbox_session:tree-client-one_'+identifier) is not None,'Pair checkbox missing from secondary page')
    click('agentBusCheckbox_session:tree-client-one_'+identifier)
    wait(lambda:identifier in g.bridges.get('tree-client-one',[]),'Checkbox granted the wrong conversation')
    window.grabWindow().save(str(out/'bus-connections.png'));click('agentBusBackButton')
    assert not g.bridges.get('tree-client-two') and not g.bridges.get('tree-server')
    click('agentBusProject_'+project_key)
    wait(lambda:find('agentBusConversation_session:tree-client-one') is None,'Project did not collapse')
    assert find('agentBusConversation_session:tree-server') is not None
    find('agentBusSearch').setProperty('text','修复输入框')
    wait(lambda:find('agentBusProjectTree').property('count')==2,'Conversation search did not expand its project')
    assert find('agentBusConversation_session:tree-client-one') is not None
    find('agentBusSearch').setProperty('text','')
    wait(lambda:find('agentBusConversation_session:tree-client-one') is None,'Search changed the saved collapse state')
    click('agentBusProject_'+project_key);QTest.qWait(150)
    window.grabWindow().save(str(out/'agent-bus-projects.png'))
    click('globalSubagentsHelpButton')
    wait(lambda:find('globalSubagentsHelpPopup').property('opened'),'Help did not open')
    assert find('globalSubagentsHelpTitle').property('text')=='Agent Bus（智能体总线）'
    assert '勾选' in find('globalSubagentsHelpText').property('text')
    QTest.keyClick(window,Qt.Key_Escape);QTest.qWait(150)
    assert find('agentBusRequestsTabButton') is None
    click('groupChatTabButton')
    wait(lambda:find('groupChat').isVisible(),'Group chat did not open')
    assert find('groupChatPicker') is None
    assert identifier in g.bridges.get('tree-client-one',[])
    # A project near the end of a long, virtualized tree must not jump back to
    # the top when it is collapsed or a background snapshot updates.
    for index in range(60):
        b._sessions.append({'id':f'long-tree-{index}','title':'后台对话','workspace':str(base/f'aaa-{index:02}'),'model':'fixture','provider':'internal','file':''})
    b.changed.emit();click('agentBusTabButton')
    wait(lambda:find('agentBusProjectTree').property('count')>120,'Long tree snapshot missing')
    tree = find('agentBusProjectTree')
    evaluate(tree, """{
        for (let index = 0; index < count; ++index) {
            const row = model.get(index).rowData
            if (row.kind === "project" && row.key === %s) {
                positionViewAtIndex(index, ListView.Center)
                break
            }
        }
    }""" % json.dumps(project_key))
    wait(lambda:find('agentBusProject_'+project_key) is not None,'Could not scroll to the project')
    QTest.qWait(200);click('agentBusProject_'+project_key)
    wait(lambda:find('agentBusConversation_session:tree-client-one') is None,'Long project did not collapse')
    QTest.qWait(800)
    assert find('agentBusProject_'+project_key) is not None,'Collapsing or polling jumped away from the project'
    click('agentBusProject_'+project_key)
    wait(lambda:find('agentBusConversation_session:tree-client-one') is not None,'Long project did not reopen')
    # Ordinary native sessions propose a fully filled creation form, never an
    # actual definition until the user confirms it in the Widget.
    page.setProperty('selected','');QTest.qWait(750);click('globalSubagentsTabButton');b.desktopPlugins.closePage();QTest.qWait(200)
    before=len(g.agents);caller=b._view
    proposal=g.execute('agent_bus.create',{'requestKey':'ui-proposal','name':'待用户确认','character':'kaju','instructions':'只协调已授权任务'},caller)
    wait(lambda:find('globalAgentName') and find('globalAgentName').isVisible(),'Model proposal did not open its final form')
    page=find('globalAgentsPage')
    wait(lambda:page.property('proposalId')==proposal['requestId'],'Proposal was not bound to its form')
    assert len(g.agents)==before and proposal['status']=='awaiting_approval'
    assert find('globalAgentName').property('text')=='待用户确认'
    assert find('globalAgentInstructions').property('text')=='只协调已授权任务'
    assert page.property('chosenCharacter')=='kaju'
    assert find('globalAgentModel').property('modelName') == 'fixture'
    QTest.qWait(1200)
    button=find('confirmCreateGlobalAgent');point=button.mapToScene(button.boundingRect().center())
    assert 0<point.x()<window.width() and 0<point.y()<window.height(),'Confirmation form outside window'
    window.grabWindow().save(str(out/'creation-proposal.png'))
    find('globalAgentName').setProperty('text','用户确认的佳树');click('confirmCreateGlobalAgent')
    wait(lambda:len(g.agents)==before+1,'Confirm did not create a global subagent')
    created=g.execute('agent_bus.creation_status',{'requestId':proposal['requestId']},caller)
    assert created['status']=='created' and created['name']=='用户确认的佳树'
    assert g.execute('agent_bus.create',{'requestKey':'ui-proposal'},caller)['id']==created['id']
    # The next request can be cancelled; closing a form does not create it.
    page.setProperty('selected','');QTest.qWait(750)
    cancelled=g.execute('agent_bus.create',{'requestKey':'ui-cancel'},caller)
    wait(lambda:page.property('proposalId')==cancelled['requestId'],'Cancel proposal not shown')
    click('cancelGlobalCreation')
    wait(lambda:g.creation_requests[cancelled['requestId']]['status']=='cancelled','Close did not cancel model creation')
    assert len(g.agents)==before+1
    # Only a real user checkbox action enables direct creation.
    click('allowAutomaticGlobalCreation');wait(lambda:g.allow_automatic_creation,'User checkbox did not enable auto creation')
    automatic=g.execute('agent_bus.create',{'requestKey':'ui-direct'},caller)
    assert automatic['status']=='created' and automatic['character'] in {row['id'] for row in b.subagentCharacterPacks}
    assert len(g.agents)==before+2
    QTest.qWait(800);assert not page.property('proposalId')
    window.grabWindow().save(str(out/'automatic-creation.png'))
    click('allowAutomaticGlobalCreation');wait(lambda:not g.allow_automatic_creation,'Auto creation preference did not turn off')
    # The conversation-specific page lists every global, with an independent
    # checkbox; pending incoming messages remain outside the active transcript.
    page.setProperty('busSessionId',g.identifier(caller));click('agentBusTabButton')
    wait(lambda:find('agentBusCheckbox_'+g.identifier(caller)+'_'+created['id']) is not None,'Secondary connection page missing')
    assert find('agentBusCheckbox_'+g.identifier(caller)+'_'+created['id']).property('checked')
    window.grabWindow().save(str(out/'source-connections.png'));click('agentBusBackButton')
    g.timer.stop();queued_target=g.ensure(created['id']);queued_target.busy=True
    requests=[g.execute('agent_bus.dispatch',{'targetId':created['targetId'],'text':text},caller)['requestId'] for text in ('先到的消息','稍后删除的消息','用户要求优先的消息')]
    page.setProperty('selected',created['id']);g.changed(False)
    wait(lambda:find('global_bus_steerQueued_2') is not None,'Pending queue did not appear in global chat')
    click('global_bus_steerQueued_2');wait(lambda:g.pending_queue(created['id'])[0]['id']==requests[2],'Priority button did not reorder the queue')
    click('global_bus_removeQueued_2');wait(lambda:g.requests[requests[1]]['status']=='cancelled','Queue removal did not cancel the message')
    click('global_bus_editQueued_0');wait(lambda:find('globalBusQueuePreviewText') is not None,'Read-only queued message preview missing')
    assert '用户要求优先的消息' in find('globalBusQueuePreviewText').property('text')
    QTest.keyClick(window,Qt.Key_Escape);QTest.mouseMove(window,window.contentItem().boundingRect().center().toPoint())
    QTest.qWait(750);window.grabWindow().save(str(out/'pending-bus-queue.png'))
    for request in (requests[0],requests[2]):g.handle('cancelRequest',{'id':request})
    queued_target.busy=False;g.outbox.clear();g.timer.start()
    # The shared Widget message renderer exposes the host's request inspector.
    failure=b.gateway.diagnostics.failure({'name':'Fixture'}, {'messages':['widget request']},
        {'status':400,'body':'raw coordinator server failure'}, 'fixture error')
    queued_target.messages=[{'role':'assistant','text':'Partial coordinator reply','error':True,
        'errorMessage':str(failure),'stopReason':'error'}]
    g.changed(False)
    wait(lambda:find('widgetRequestDetails_0') is not None and find('widgetRequestDetails_0').isVisible(),'Widget request-details action missing')
    click('widgetRequestDetails_0')
    inspector=window.findChild(QObject,'requestDetailsDialog')
    wait(lambda:inspector.property('opened'),'Widget did not open the shared request inspector')
    click('requestDetailsResponseTab')
    assert 'raw coordinator server failure' in find('requestDetailsText').property('text')
    inspector.close()
    kazuhiko=g.handle('create',{'character':'kazuhiko'})
    kazuhiko_row=g.agents[kazuhiko['id']]
    # Automatic creation above may already have picked this character.
    assert kazuhiko_row['character']=='kazuhiko' and re.fullmatch(r'温水和彦(?:-[1-9]\d*)?',kazuhiko_row['name'])
    # The global settings run an independent asynchronous catalog job. Choices
    # remain default-empty until the user saves, then reach the real Pi prompt.
    from PySide6.QtCore import Q_ARG
    assert not kazuhiko_row['skills']
    assert QMetaObject.invokeMethod(page,'form',Q_ARG('QVariant',kazuhiko['id']))
    wait(lambda:find('globalAgentSkillsButton').isVisible(),'Skill settings missing')
    click('globalAgentSkillsButton')
    wait(lambda:not page.property('skillWorking'),'Skill catalog did not finish')
    assert not page.property('skillError'),page.property('skillError')
    find('globalAgentSkillSearch').setProperty('text','humanizer')
    wait(lambda:find('globalSkill_builtin:humanizer') is not None,'Bundled Skill missing')
    click('globalSkill_builtin:humanizer');click('doneGlobalAgentSkills');click('confirmCreateGlobalAgent')
    wait(lambda:g.agents[kazuhiko['id']]['skills']==['builtin:humanizer'],'Skill selection did not save')
    skill_record=g.ensure(kazuhiko['id']);g.handle('send',{'id':kazuhiko['id'],'text':'你好'})
    wait(lambda:not skill_record.busy,'Skill-enabled coordinator did not finish')
    assert not skill_record.failed
    assert 'humanizer' in str(fixture.calls[-1][0])
    assert 'read' in {tool.get('name',tool.get('function',{}).get('name')) for tool in fixture.calls[-1][1]}
    assert not g.agents[identifier]['skills'],'One global changed another global’s Skills'
    wait(lambda: not find('createGlobalAgentDialog').property('opened'), 'First settings dialog did not close')
    wait(lambda: evaluate(page, 'state.agents.some(agent => agent.id === '
         + json.dumps(kazuhiko['id']) + ' && !agent.busy)')[0], 'The Widget still showed a busy coordinator')
    previous_process = skill_record.process
    history = Path(skill_record.file)
    marker = 'GLOBAL_PERSONA_REFRESH_FIXTURE'
    assert QMetaObject.invokeMethod(page, 'form', Q_ARG('QVariant', kazuhiko['id']))
    wait(lambda: find('createGlobalAgentDialog').property('opened'), 'Identity configuration dialog did not open')
    assert not page.property('switchOnly')
    find('globalAgentInstructions').setProperty('text', marker)
    page.setProperty('chosenTools', ['grep'])
    QTest.qWait(150)
    click('confirmCreateGlobalAgent')
    assert page.property('formSubmitting') or g.agents[kazuhiko['id']]['instructions'] == marker
    wait(lambda: g.agents[kazuhiko['id']]['instructions'] == marker and not skill_record.busy
         and skill_record.process is not None and skill_record.process is not previous_process,
         'Saving the identity did not reload the Pi node')
    assert Path(skill_record.file) == history and history.is_file()
    g.handle('send', {'id': kazuhiko['id'], 'text': '核对新配置'})
    wait(lambda: not skill_record.busy, 'Updated coordinator did not finish')
    assert marker in str(fixture.calls[-1][0])
    assert 'grep' in {tool.get('name', tool.get('function', {}).get('name')) for tool in fixture.calls[-1][1]}
    wait(lambda: not find('createGlobalAgentDialog').property('opened'), 'Identity settings did not close after save')
    wait(lambda: evaluate(page, 'state.agents.some(agent => agent.id === '
         + json.dumps(kazuhiko['id']) + ' && !agent.busy)')[0], 'The Widget still showed the updated coordinator as busy')
    assert QMetaObject.invokeMethod(page, 'openAgent', Q_ARG('QVariant', kazuhiko['id']), Q_ARG('QVariant', 'agents'))
    wait(lambda: g.presentation.messageCount > 0, 'The selected history was not loaded')
    other_history = Path(coordinator.file)
    assert other_history.is_file()
    assert find('switchGlobalAgentModel') is None
    click('globalAgentModelSelector')
    chooser = find('globalAgentModelPopup')
    wait(lambda: chooser.property('opened') and not chooser.property('animating'), 'The shared model chooser did not open')
    assert not find('createGlobalAgentDialog').property('opened')
    click('modelOption_internal_fixture-alt')
    wait(lambda: g.agents[kazuhiko['id']]['model'] == 'fixture-alt' and not chooser.property('visible'),
         'The chooser did not switch the selected global agent')
    assert b.config['selectedModel'] == 'fixture'
    click('globalAgentModelSelector')
    wait(lambda: chooser.property('opened') and not chooser.property('animating'), 'The composer model chooser did not open')
    slider = find('reasoningEffortSlider')
    assert slider.isEnabled()
    slider.forceActiveFocus()
    QTest.keyClick(window, Qt.Key_End)
    wait(lambda: g.agents[kazuhiko['id']]['reasoningEffort'] == 'high', 'The chooser did not set thinking effort')
    chooser.close()
    wait(lambda: not chooser.property('visible'), 'The chooser did not close')
    click('openGlobalAgentSettings')
    wait(lambda: find('createGlobalAgentDialog').property('opened'), 'The settings did not open')
    click('globalAgentModel')
    settings_chooser = find('globalAgentSettingsModelPopup')
    wait(lambda: settings_chooser.property('opened') and not settings_chooser.property('animating'),
         'Settings did not reuse the model chooser')
    click('modelOption_internal_fixture')
    wait(lambda: page.property('formModelAlias') == 'fixture' and not settings_chooser.property('visible'),
         'The settings model selection did not update the form')
    assert g.agents[kazuhiko['id']]['model'] == 'fixture-alt'
    click('confirmCreateGlobalAgent')
    wait(lambda: g.agents[kazuhiko['id']]['model'] == 'fixture' and not skill_record.busy
         and not find('createGlobalAgentDialog').property('opened'), 'The selected model did not save with the settings')
    window.resize(1580, 680)
    wait(lambda: evaluate(page, 'state.agents.some(agent => agent.id === ' + json.dumps(kazuhiko['id'])
         + ' && agent.model === "fixture" && !agent.busy)')[0], 'Settings did not refresh after the node reload')
    wait(lambda: find('openGlobalAgentSettings').isVisible(), 'The settings action did not become available')
    click('openGlobalAgentSettings')
    wait(lambda: find('createGlobalAgentDialog').property('opened')
         and find('clearGlobalAgentHistory').isVisible(), 'The editable clear-history settings did not open')
    scroll = find('globalAgentFormScroll')
    clear_button = find('clearGlobalAgentHistory')
    wait(lambda: evaluate(scroll, 'contentHeight > contentItem.height && contentItem.atYBeginning')[0],
         'The shortened settings viewport did not settle at the top')

    def clear_in_view():
        center = clear_button.mapToItem(scroll, clear_button.boundingRect().center())
        return scroll.boundingRect().contains(center)

    assert not clear_in_view(), 'The clear button should scroll with the form'
    evaluate(scroll, 'contentItem.contentY = contentItem.originY + contentItem.contentHeight - contentItem.height')
    wait(clear_in_view, 'Scrolling did not reveal the clear button')
    click('clearGlobalAgentHistory')
    wait(lambda: find('clearGlobalAgentHistoryDialog').property('opened'), 'Missing clear-history confirmation')
    click('confirmClearGlobalAgentHistory')
    wait(lambda: not find('clearGlobalAgentHistoryDialog').property('opened'), 'Clear history did not finish')
    cleared = g.agents[kazuhiko['id']]
    assert not cleared['sessionFile'] and not cleared['messages'] and not history.exists()
    assert cleared['instructions'] == marker and cleared['tools'] == ['grep']
    assert cleared['model'] == 'fixture' and cleared['reasoningEffort'] == 'off'
    assert other_history.is_file() and g.presentation.messageCount == 0
    click('cancelGlobalCreation')
    g.handle('send', {'id': kazuhiko['id'], 'text': '新对话'})
    wait(lambda: not g.ensure(kazuhiko['id']).busy, 'The cleared coordinator did not start a new conversation')
    assert g.ensure(kazuhiko['id']).file != str(history)
    assert '核对新配置' not in str(fixture.calls[-1][0])
    assert marker in str(fixture.calls[-1][0])
    for remaining in list(g.agents):g.handle('delete',{'id':remaining})
    page.setProperty('selected','');page.setProperty('section','agents')
    wait(lambda:find('createFirstGlobalAgentButton').isVisible() and not find('globalAgentsList').isVisible(),'Deleting the final agent did not restore the empty state')
    click('createFirstGlobalAgentButton');assert find('createGlobalAgentDialog').property('opened')
    click('cancelGlobalCreation')
    assert not [w for w in warnings if 'global-agents/qml' in w],warnings
    print('PASS: real Widget creation, current-character default, native cross-session dispatch/reply/wakeup, scoped tools, durable contexts and searchable project-tree bus authorizations.')
finally:
    fixture.pause.set()
    b.close();window.close();engine.deleteLater();QTest.qWait(200);work.cleanup()
