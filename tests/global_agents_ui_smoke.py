"""Real Widget, native Pi sessions and round-trip delegation; no paid model calls."""
import os,sys,tempfile,json,re,threading
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
work=tempfile.TemporaryDirectory(prefix='umeko-global-ui-');base=Path(work.name)
os.environ.update(UMEKO_DATA_DIR=str(base/'profile'),PI_CODING_AGENT_DIR=str(base/'agent'),UMEKO_LANGUAGE='zh',QT_QPA_PLATFORM='offscreen',QT_QUICK_BACKEND='software')
from PySide6.QtCore import QCoreApplication,QMetaObject,QObject,QPoint,QPointF,Qt,QUrl
QCoreApplication.setAttribute(Qt.AA_DontUseNativeDialogs)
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
                match=re.search(r'requestId="([a-f0-9]{32})',str(messages))
                return Completion(tool_calls=[{'id':'reply-'+match[1],'name':'super_agent','arguments':{'action':'reply','requestId':match[1],'status':'completed','result':'桥接测试完成：结果来自真实目标会话。'}}])
            return Completion('已收到工具结果。')
        if 'Agent result [completed]' in content:return Completion('汇总：目标会话已完成检查，结果已通过 super_agent 送回。\n\n```python\nprint("complete")\n```\n\n| 任务 | 状态 |\n| --- | --- |\n| 检查 | 完成 |',thinking='先核对请求 ID 和返回结果。')
        match=re.search(r'requestId="([a-f0-9]{32})',content)
        if match:return Completion(tool_calls=[{'id':'target-write','name':'write','arguments':{'path':'bridge-proof.txt','content':'approved bridge work'}}])
        if content.startswith('coordinate '):
            self.pause_started.set();self.pause.wait(20)
            return Completion(tool_calls=[{'id':'dispatch-fixture','name':'super_agent','arguments':{'action':'chat','targetId':content[11:],'text':'运行桥接验收并回传结果'}}])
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
def check_directory():
    ids = [g.handle("create", {"name": f"成员 {i:02d}", "model": "fixture-alt" if i == 15 else "fixture"})["id"]
           for i in range(16)]
    listing = find("globalAgentsList")
    bar = find("globalAgentsBar")
    wait(lambda: listing.property("count") == 16 and bar.isVisible() and bar.opacity() > .95
         and find("webPane").property("live"),
         "Missing scrollbar for a full directory")
    assert bar.width() >= 14
    old_size = window.size()
    # The rightmost 10 pixels of an unmaximized window are a resize target.
    for x in (2, bar.width() - 2):
        point = bar.mapToScene(QPointF(x, 16)).toPoint()
        QTest.mouseMove(window, point)
        QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, point)
        assert bar.property("pressed"), "Scrollbar press lost to the window or a row"
        QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, point)

    start = bar.mapToScene(QPointF(bar.width() / 2, 16)).toPoint()
    end = start + QPoint(0, int(bar.height() * 0.35))
    QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, start)
    QTest.mouseMove(window, end)
    wait(lambda: listing.property("contentY") > 50, "Dragging did not scroll")
    y = listing.property("contentY")
    g.changed(False)
    wait(lambda: evaluate(page, "state.revision")[0] == g._revision, "Widget snapshot did not update")
    QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, end)
    assert abs(listing.property("contentY") - y) < 1 and not page.property("selected")
    assert window.size() == old_size
    click("groupChatTabButton")
    click("globalSubagentsTabButton")
    assert abs(listing.property("contentY") - y) < 1

    search = find("globalAgentSearch")
    search.setProperty("text", "FIXTURE-ALT")
    wait(lambda: listing.property("count") == 1 and not bar.isVisible(), "Model search failed")
    click("globalAgentEdit_" + ids[-1])
    wait(lambda: find("createGlobalAgentDialog").property("opened"), "Missing row settings")
    assert page.property("editing") == ids[-1] and not page.property("selected")
    click("cancelGlobalCreation")
    find("globalAgentStatusFilter").setProperty("currentIndex", 1)
    wait(lambda: find("resetGlobalAgentFilters").isVisible(), "Missing no-match state")
    click("resetGlobalAgentFilters")
    wait(lambda: listing.property("count") == 16, "Reset did not restore the list")
    search.setProperty("text", "成员 07")
    wait(lambda: listing.property("count") == 1, "Name search failed")
    click("globalAgentRow_" + ids[7])
    wait(lambda: page.property("selected") == ids[7], "Wrong conversation after filtering")
    evaluate(page, 'openAgent("")')
    assert search.property("text") == "成员 07"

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
    find('globalAgentInstructions').setProperty('text','关注所有工作区任务，委派后主动汇总结果。')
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
    click('globalAgentToolsButton');wait(lambda:find('globalAgentToolsList').isVisible(),'Tool picker did not open')
    tools = find('globalAgentToolsList')
    click('globalAgentToolGroup_native')
    assert not evaluate(tools, 'model.some(row => row.id === "read")')[0]
    find('globalAgentToolSearch').setProperty('text', '读取文件')
    wait(lambda: tools.property('count') == 2 and find('globalTool_read') is not None,
         'Tool search did not expose a match in a collapsed group')
    click('selectAllGlobalAgentTools')
    assert evaluate(page, 'chosenTools.join(",")')[0] == 'read'
    click('globalAgentToolClearSearch')
    assert not evaluate(tools, 'model.some(row => row.id === "read")')[0]
    click('globalAgentToolSelectedOnly')
    assert evaluate(tools, 'model.filter(row => !row.heading).map(row => row.id).join(",")')[0] == 'read'
    click('globalAgentToolGroup_native')
    assert tools.property('count') == 1
    click('globalAgentToolSelectedOnly')
    click('globalAgentToolGroup_native')
    click('globalAgentBasicButton')
    find('globalAgentName').setProperty('text', '未保存')
    instructions = find('globalAgentInstructions')
    original_height = instructions.height()
    click('expandGlobalAgentInstructions')
    assert not find('globalAgentName').isVisible() and instructions.height() > original_height
    instructions.setProperty('text', '未保存的职责')
    click('globalAgentToolsButton')
    assert find('globalTool_read').property('checked')
    click('globalAgentBasicButton')
    assert instructions.property('text') == '未保存的职责'
    click('expandGlobalAgentInstructions')
    assert find('globalAgentName').property('text') == '未保存'
    click('cancelGlobalCreation')
    evaluate(page,'form('+json.dumps(identifier)+')');QTest.qWait(150)
    assert find('globalAgentName').property('text') != '未保存'
    assert instructions.property('text') != '未保存的职责'
    click('globalAgentToolsButton')
    assert not find('globalTool_read').property('checked') and not g.agents[identifier]['tools']

    def reveal_tool(name):
        tool_list=find('globalAgentToolsList')
        index,undefined=evaluate(tool_list,'model.findIndex(tool => tool.id === '+json.dumps(name)+')')
        assert not undefined and index>=0,name
        evaluate(tool_list,f'positionViewAtIndex({index}, ListView.Contain)')
        QTest.qWait(100)
        return find('globalTool_'+name)
    for name in ('umeko_desktop','super_agent','reply_to_groupchat','send_to_user','analyze_image','reminder'):
        automatic=reveal_tool(name)
        assert automatic.property('checked') == (name in ('umeko_desktop','super_agent','reminder')) and not automatic.isEnabled(),name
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
    click('confirmCreateGlobalAgent')
    wait(lambda:g.agents[identifier].get('tools')==['read','write'],'Tool selection not saved')
    def shown_tools():
        state=page.property('state');state=state.toVariant() if hasattr(state,'toVariant') else state
        return next((row.get('tools',[]) for row in state['agents'] if row['id']==identifier),None)
    wait(lambda:shown_tools()==['read','write'],'Tool selection snapshot stale')
    assert g.skill_config(g.ensure(identifier))['coordinatorTools']==['read','write']
    evaluate(page,'form('+json.dumps(identifier)+')');QTest.qWait(150)
    click('globalAgentToolsButton');wait(lambda:find('globalAgentToolsList').isVisible(),'Tool picker did not reopen')
    assert reveal_tool('read').property('checked')
    assert reveal_tool('write').property('checked')
    click('selectAllGlobalAgentTools')
    all_tools=['read','bash','powershell','edit','write','grep','find','ls']
    assert not find('selectAllGlobalAgentTools').isEnabled()
    click('confirmCreateGlobalAgent')
    wait(lambda:g.agents[identifier].get('tools')==all_tools,'Select all was not saved')
    wait(lambda:shown_tools()==all_tools,'Select all snapshot stale')
    assert g.skill_config(g.ensure(identifier))['coordinatorTools']==all_tools
    evaluate(page,'form('+json.dumps(identifier)+')');QTest.qWait(150)
    click('globalAgentToolsButton');wait(lambda:find('globalAgentToolsList').isVisible(),'Tool picker did not reopen after select all')
    assert not find('selectAllGlobalAgentTools').isEnabled()
    click('resetGlobalAgentTools');click('confirmCreateGlobalAgent')
    wait(lambda:g.agents[identifier].get('tools')==[],'Reset did not restore default tools')
    # The target is a genuine, separate native Pi session, initially a draft.
    target=g.identifier(b._view)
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
    wait(lambda:find('sendGlobalAgentButton').property('glyph') == 'stop', 'Running Super Agent did not reuse Send as Stop')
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
    question = next(row for row in b._view.messages if row.get('origin', {}).get('kind') == 'agent')
    assert question['text'] == '运行桥接验收并回传结果'
    assert question['origin'] == {'kind':'agent','id':g.identifier(coordinator),'name':g.agents[identifier]['name']}
    answer = next(row for row in g.snapshot(identifier)['messages'] if row.get('origin', {}).get('kind') == 'session')
    assert answer['text'] == '桥接测试完成：结果来自真实目标会话。'
    assert answer['origin']['id'] == g.identifier(b._view)
    assert all(row['id']!=coordinator.id for row in b._sessions)
    # Ordinary coordinator turns have the desktop tools and no group-only tools.
    assert any({tool.get('name', tool.get('function', {}).get('name')) for tool in tools}
               == {'umeko_desktop','super_agent', 'reminder'} for _, tools in fixture.calls)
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
    evaluate(page, 'openAgent("")');QTest.qWait(800)
    assert find('webPaneTitle').property('text')=='全局智能体'
    assert find('globalSubagentsTabButton').property('text')=='智能体'
    assert not find('globalSubagentsHeading').isVisible()
    assert find('globalSubagentsHelpButton').isVisible()
    window.grabWindow().save(str(out/'list.png'))
    assert find('agentBusTabButton') is None and find('allowAutomaticGlobalCreation') is None
    caller=b._view
    created=g.execute('create',{'requestKey':'ui-direct','name':'整理助手','character':'kaju'},caller)
    assert g.execute('create',{'requestKey':'ui-direct'},caller)['id']==created['id']
    wait(lambda:find('globalAgentsList').property('count')==len(g.agents), 'Missing new member')
    QTest.qWait(800)
    g.timer.stop();queued_target=g.ensure(created['id']);queued_target.busy=True
    requests=[g.execute('chat',{'targetId':created['targetId'],'text':text},caller)['requestId'] for text in ('先到的消息','稍后删除的消息','用户要求优先的消息')]
    evaluate(page, 'openAgent('+json.dumps(created['id'])+')');g.changed(False)
    wait(lambda:find('global_agent_steerQueued_2') is not None,'Pending queue did not appear in global chat')
    click('global_agent_steerQueued_2');wait(lambda:g.pending_queue(created['id'])[0]['id']==requests[2],'Priority button did not reorder the queue')
    click('global_agent_removeQueued_2');wait(lambda:g.requests[requests[1]]['status']=='cancelled','Queue removal did not cancel the message')
    click('global_agent_editQueued_0');wait(lambda:find('globalAgentQueuePreviewText') is not None,'Read-only queued message preview missing')
    assert '用户要求优先的消息' in find('globalAgentQueuePreviewText').property('text')
    QTest.keyClick(window,Qt.Key_Escape);QTest.mouseMove(window,window.contentItem().boundingRect().center().toPoint())
    QTest.qWait(750);window.grabWindow().save(str(out/'pending-agent-queue.png'))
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
    click('globalSkill_builtin:humanizer')

    # Drive the two menu actions and the real import worker. Supply only the
    # picker result so this test doesn't depend on a platform file browser.
    import zipfile
    def import_skill(name, archive):
        markdown = f'---\nname: {name}\ndescription: Import regression test for {name}\n---\n\nSummarize the input.\n'
        if archive:
            source = base / '本地 技能.zip'
            with zipfile.ZipFile(source, 'w') as package:
                package.writestr(name + '/SKILL.md', markdown)
        else:
            source = base / '本地 技能' / name
            source.mkdir(parents=True)
            (source / 'SKILL.md').write_text(markdown, encoding='utf-8')
        button = find('importGlobalAgentSkill')
        click('importGlobalAgentSkill')
        menu = find('globalAgentSkillImportMenu')
        wait(lambda: menu.property('opened') and not menu.property('animating'), 'Skill import menu missing')
        action = 'globalAgentImportArchive' if archive else 'globalAgentImportFolder'
        item = find(action)
        assert item.isVisible() and item.width() >= item.implicitWidth() - 1
        assert item.mapToScene(item.boundingRect().center()).y() > button.mapToScene(button.boundingRect().bottomRight()).y()
        click(action)
        picker = find('globalAgentSkillFilePicker' if archive else 'globalAgentSkillFolderPicker')
        wait(lambda: picker.property('visible'), 'Skill picker did not open')
        picker.setProperty('selectedFile' if archive else 'selectedFolder', QUrl.fromLocalFile(str(source)))
        picker.accepted.emit()
        evaluate(picker, 'close()')
        # Offscreen has no window manager to return keyboard focus after a picker.
        window.requestActivate()
        wait(lambda: app.focusWindow() == window, 'File picker retained keyboard focus')
        wait(lambda: not page.property('skillWorking'), 'Skill import did not finish', 60000)
        assert not page.property('skillError'), page.property('skillError')
        assert not find('globalAgentSkillSearch').property('text')
        assert evaluate(find('globalAgentSkillsList'), 'model[1].id')[0] == 'imported:' + name
        row = 'globalSkill_imported:' + name
        wait(lambda: find(row) is not None, 'Imported Skill missing')
        assert not find(row).property('checked'), 'Import must not silently enable a Skill'
        click(row)

    click('globalAgentSkillSelectedOnly')
    import_skill('folder-example', False)
    click('globalAgentSkillGroup_imported')
    assert evaluate(find('globalAgentSkillsList'), 'model.every(row => row.heading || row.source === "builtin")')[0]
    import_skill('archive-example', True)
    click('globalAgentSkillSelectedOnly')
    assert evaluate(find('globalAgentSkillsList'), 'model.filter(row => !row.heading).length')[0] == 3
    click('confirmCreateGlobalAgent')
    expected_skills = ['builtin:humanizer', 'imported:folder-example', 'imported:archive-example']
    wait(lambda:g.agents[kazuhiko['id']]['skills']==expected_skills,'Skill selection did not save')
    skill_record=g.ensure(kazuhiko['id']);g.handle('send',{'id':kazuhiko['id'],'text':'你好'})
    wait(lambda:not skill_record.busy,'Skill-enabled coordinator did not finish')
    assert not skill_record.failed
    for name in ('humanizer', 'folder-example', 'archive-example'):
        assert name in str(fixture.calls[-1][0]), name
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
    assert not find('globalSubagentsHelpButton').isVisible()
    assert find('switchGlobalAgentModel') is None
    click('globalAgentModelSelector')
    chooser = find('globalAgentModelPopup')
    wait(lambda: chooser.property('opened') and not chooser.property('animating'), 'The shared model chooser did not open')
    assert not find('createGlobalAgentDialog').property('opened')
    click('modelOption_internal_fixture-alt')
    wait(lambda: g.agents[kazuhiko['id']]['model'] == 'fixture-alt' and not chooser.property('visible'),
         'The chooser did not switch the selected Super Agent')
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
         and find('globalAgentMoreActions').isVisible(), 'The editable settings did not open')
    window.resize(960, 550)
    scroll = find('globalAgentFormScroll')
    wait(lambda: evaluate(scroll, 'contentHeight > contentItem.height && contentItem.atYBeginning')[0],
         'The shortened settings viewport did not settle at the top')
    save_button = find('confirmCreateGlobalAgent')
    save_position = save_button.mapToScene(save_button.boundingRect().center())
    evaluate(scroll, 'contentItem.contentY = contentItem.originY + contentItem.contentHeight - contentItem.height')
    wait(lambda: evaluate(scroll, 'contentItem.atYEnd')[0], 'Cannot reach the instructions')
    assert save_button.mapToScene(save_button.boundingRect().center()) == save_position
    click('globalAgentMoreActions')
    menu = find('globalAgentActionsMenu')
    wait(lambda: menu.property('opened') and not menu.property('animating'), 'Actions missing')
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
    evaluate(page, 'openAgent('+json.dumps(created['id'])+')')
    assert page.property('selected') == created['id']
    g.execute('delete', {'targetId':created['targetId']}, caller)
    wait(lambda:not page.property('selected'), 'Deleting an open agent left a stale conversation')
    for remaining in list(g.agents):g.handle('delete',{'id':remaining})
    wait(lambda:find('createFirstGlobalAgentButton').isVisible() and not find('globalAgentsList').isVisible(),'Deleting the final agent did not restore the empty state')
    click('createFirstGlobalAgentButton');assert find('createGlobalAgentDialog').property('opened')
    click('cancelGlobalCreation')
    check_directory()
    assert not [w for w in warnings if 'global-agents/qml' in w],warnings
    print('PASS: real Widget creation, current-character default, native cross-session dispatch/reply/wakeup, scoped tools, durable contexts and direct agent creation and queue management.')
finally:
    fixture.pause.set()
    b.close();window.close();engine.deleteLater();QTest.qWait(200);work.cleanup()
