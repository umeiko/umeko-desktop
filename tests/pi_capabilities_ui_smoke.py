"""Scoped Pi presets/tool switches using the real Widget and embedded runtime."""
import json,os,sys,tempfile,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
temporary=tempfile.TemporaryDirectory(prefix='umeko-pi-capabilities-');base=Path(temporary.name)
os.environ.update(UMEKO_DATA_DIR=str(base/'profile'),UMEKO_LANGUAGE='zh',QT_QPA_PLATFORM='offscreen',QT_QUICK_BACKEND='software')
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest,QSignalSpy
from PySide6.QtGui import QEnterEvent
from app.storage import Store
from main import create_application
store=Store();agent=base/'agent';work=base/'work';agent.mkdir();work.mkdir()
store.data['workspace']=str(work);store.data['agent']['agentDir']=str(agent);store.data['agent']['safeMode']=False
store.data.update(providers=[{'id':'fixture','name':'Fixture','api':'openai','baseUrl':'http://127.0.0.1:1/v1','key':'fixture','models':[{'upstream':'fixture','alias':'fixture'}]}],selectedProvider='fixture',selectedModel='fixture')
extension=agent/'capability-fixture.mjs'
extension.write_text("export default pi=>{for(const name of ['fixture_one','fixture_two'])pi.registerTool({name,label:name,description:'Fixture tool '+name,parameters:{type:'object',properties:{}},execute:async()=>({content:[{type:'text',text:'fixture'}]})});};",encoding='utf-8')
(agent/'settings.json').write_text(json.dumps({'extensions':[str(extension)]}),encoding='utf-8')
store.save();app,engine,backend=create_application();window=engine.rootObjects()[0];warnings=[]
engine.warnings.connect(lambda errors:warnings.extend(e.toString() for e in errors));manager=backend.desktopPlugins
def find(name):
    stack=[window.contentItem()]
    while stack:
        item=stack.pop()
        if item.objectName()==name:return item
        stack.extend(item.childItems())
def wait(check,label):
    for _ in range(1000):
        QTest.qWait(20);time.sleep(.001)
        if check():return
    page=find('piManagerWidget')
    output=ROOT/'build/pi-capabilities-ui';output.mkdir(parents=True,exist_ok=True);window.grabWindow().save(str(output/'failure.png'))
    raise AssertionError(label+' '+repr({'notice':page.property('notice') if page else None,'working':page.property('working') if page else None,'sessionBusy':page.property('sessionBusy') if page else None,'recordId':backend._view.id,'widgetSessionKey':page.property('sessionKey') if page else None,'widgetProfile':profile(),'profile':backend._view.pi_capabilities,'phase':backend._view.phase,'approval':backend.desktopPlugins._host_services.pendingApproval})+'\n'+'\n'.join(warnings))
def click(name):
    wait(lambda:find(name) is not None and find(name).isEnabled() and ready(),name);window.grabWindow()
    # Runtime inspection can replace list delegates during this settling wait.
    QTest.qWait(120);wait(lambda:ready() and find(name) is not None and find(name).isEnabled(),name+' did not settle')
    item=find(name)
    assert item.isEnabled(),(name,'disabled',find('piManagerWidget').property('sessionBusy'))
    spy=QSignalSpy(item,item.metaObject().method(item.metaObject().indexOfSignal('clicked()')))
    point=item.mapToScene(item.boundingRect().center()).toPoint()
    app.sendEvent(window,QEnterEvent(point,point,window.mapToGlobal(point)))
    QTest.mouseMove(window,point);QTest.qWait(30)
    QTest.mouseClick(window,Qt.LeftButton,Qt.NoModifier,point);QTest.qWait(80)
    assert spy.count()==1,(name,'click was not delivered')
def ready():return find('piManagerWidget') is not None and not find('piManagerWidget').property('working') and not backend._view.busy and not backend.kernelBusy
def scheduled_tool_ready(enabled):
    switch = find('piToolSwitch_scheduled_task')
    record = backend._view
    return (ready() and not record.stale and switch is not None and switch.isVisible()
            and switch.isEnabled() and switch.property('checked') == enabled
            and ('scheduled_task' in record.resources['tools']) == enabled)
def profile():
    page=find('piManagerWidget')
    if page is None:return {}
    value=page.property('profile')
    value=value.toVariant() if hasattr(value,'toVariant') else value
    return value if isinstance(value,dict) else {}
def restored_profile_ready(identifier):
    page=find('piManagerWidget');record=backend._view
    if page is None or record.id!=identifier or not ready():return False
    session_key=json.dumps([record.key,record.workspace],ensure_ascii=False,separators=(',',':'))
    return page.property('sessionKey')==session_key and record.pi_capabilities.get('preset')=='custom' and profile().get('preset')=='custom'
def open_page():
    assert manager.openPage('pi-manager');wait(lambda:find('piManagerWidget') is not None,'Widget failed to load');wait(ready,'Widget did not settle')
    wait(lambda:find('webPane') and not find('webPane').property('moving'),'Widget pane did not settle')
# A persisted native transcript, so reopening exercises metadata restoration.
record=backend._view;record.id='pi-capabilities-fixture'
transcript=store.directory/'pi/sessions/fixture.jsonl';transcript.parent.mkdir(parents=True,exist_ok=True)
transcript.write_text(json.dumps({'type':'session','version':3,'id':record.id,'timestamp':'2026-01-01T00:00:00.000Z','cwd':str(work)})+'\n',encoding='utf-8')
record.file=str(transcript);record.title='Pi fixture';backend._index_record(record)
try:
    window.resize(1480,1000);window.show();window.requestActivate();wait(window.isActive,'Test window did not activate');window.setProperty('page','chat');open_page()
    wait(lambda:'toolCatalog' in backend._view.resources and ready(),'Native tools not loaded')
    widget_tools = next(row for row in backend.piManagement.extensions if row['path'] == 'builtin:widget-tools')
    search = find('piManagerSearch')
    search.setProperty('text', 'widget-tools')
    wait(lambda:find('piExtension_'+widget_tools['id']) is not None and ready(), 'Widget tools extension not found')
    click('piExtension_'+widget_tools['id'])
    wait(lambda:scheduled_tool_ready(True), 'Scheduled Tasks switch not shown')
    click('piToolSwitch_scheduled_task')
    wait(lambda:scheduled_tool_ready(False), 'Disabled Scheduled Tasks switch did not remain available')
    click('piToolSwitch_scheduled_task')
    wait(lambda:scheduled_tool_ready(True), 'Scheduled Tasks tool did not re-enable')
    click('piPreset_full')
    wait(lambda:ready() and profile()['preset']=='full', 'Full preset did not restore after Widget tools test')
    remote_tools = {'remote_command', 'remote_files', 'remote_network'}
    control = next(row for row in backend.piManagement.extensions if row['path'] == 'builtin:umeko-control')
    search = find('piManagerSearch')
    search.setProperty('text', 'umeko-control')
    wait(lambda:find('piExtension_'+control['id']) is not None and ready(), 'Umeko control extension not found')
    click('piExtension_'+control['id'])
    wait(lambda:find('piToolSwitch_umeko_desktop') is not None and ready(), 'Desktop tool not shown')

    def remote_tools_match(enabled):
        resources = backend._view.resources
        listed = {tool['name'] for tool in backend.piManagement.capability_tools(control['id'])['tools']}
        expected = remote_tools if enabled else set()
        return (ready()
                and backend.piManagement.inventory_current(backend._view)
                and remote_tools.intersection(resources['tools']) == expected
                and remote_tools.intersection(listed) == expected
                and all((find('piToolSwitch_'+name) is not None) == enabled for name in remote_tools))

    assert remote_tools_match(True), 'Remote tools were absent with the default setting'
    for enabled in (False, True, False):
        assert backend.saveDesktopSettings(json.dumps({'remoteWorkspaceEnabled': enabled}))
        wait(lambda:remote_tools_match(enabled), f'Remote tools did not follow the workspace switch ({enabled})')
    click('piExtension_'+control['id'])
    search.setProperty('text', '')
    wait(lambda:find('piManagerWidget').property('query') == '' and ready(), 'Search did not clear')
    assert find('piManagerWidget').property('expandedId')=='', 'A plugin expanded on first open'
    assert find('piToolSwitch_read') is None or not find('piToolSwitch_read').isVisible()
    click('piExtension_builtin:pi-tools')
    wait(lambda:find('piToolSwitch_read') is not None and find('piToolSwitch_read').isVisible() and ready(),'Native tools did not expand on click')
    QTest.qWait(500);wait(ready,'Initial inspection did not settle')
    assert profile()['preset']=='full'
    # One plugin with two tools: a child switch must not disable its sibling.
    search=find('piManagerSearch');search.setProperty('text','capability-fixture')
    wait(lambda:find('piManagerList').property('count')==1 and ready(),'Fixture plugin not found')
    row=next(r for r in backend.piManagement.extensions if r['path']==str(extension))
    assert find('piPreset_full').property('contentItem').property('text')=='默认'
    wait(lambda:find('piExtensionDetails_'+row['id']) is not None,'Details button did not render')
    for scale in (1.0,1.6,2.0):
        backend.setFontScale(scale);QTest.qWait(120)
        details=find('piExtensionDetails_'+row['id']);content=details.property('contentItem')
        icon=next(child for child in content.childItems() if child.isVisible())
        assert abs(details.width()-details.height())<1,(scale,details.width(),details.height())
        assert icon.x()>=-.5 and icon.x()+icon.width()<=content.width()+.5,(scale,icon.x(),icon.width(),content.width())
    backend.setFontScale(1.0);QTest.qWait(150)
    click('piExtension_'+row['id']);wait(lambda:find('piToolSwitch_fixture_one') is not None and ready(),'Plugin tools not expanded')
    click('piToolSwitch_fixture_one');wait(lambda:ready() and 'fixture_one' not in backend._view.resources['tools'],'Plugin tool was not excluded')
    assert 'fixture_two' in backend._view.resources['tools']
    click('piPluginSwitch_'+row['id']);wait(lambda:ready() and 'fixture_two' not in backend._view.resources['tools'],'Parent switch did not exclude the plugin')
    assert find('piToolSwitch_fixture_one') is not None,'Disabled plugin lost its cached tool catalog'
    click('piPluginSwitch_'+row['id']);wait(lambda:ready() and 'fixture_two' in backend._view.resources['tools'],'Plugin was not re-enabled')
    assert 'fixture_one' not in backend._view.resources['tools'],'Re-enabling parent erased child choices'
    search.setProperty('text','');wait(lambda:find('piManagerWidget').property('query')=='' and ready(),'Search did not settle')
    click('piPreset_full');wait(lambda:ready() and backend._view.pi_capabilities['preset']=='full','Full preset did not reset overrides')
    click('piExtension_builtin:pi-tools');wait(lambda:find('piToolSwitch_read') is not None and ready(),'Native tools did not expand')
    minimal = {'read', 'bash', 'edit', 'write'}
    standard = minimal | {'powershell', 'grep', 'find', 'ls', 'session_archive_grep', 'session_archive_expand', 'update_plan', 'symbol_outline', 'find_references'}
    for preset,expected in [('minimal',minimal),('standard',standard)]:
        click('piPreset_'+preset);wait(lambda:ready() and backend._view.pi_capabilities.get('preset')==preset,'Preset did not apply')
        tools = backend._view.resources['tools']
        assert len(tools) == len(expected) and set(tools) == expected, tools
    click('piToolSwitch_grep');wait(lambda:ready() and backend._view.pi_capabilities.get('preset')=='custom','Tool switch did not create a custom profile')
    assert 'grep' not in backend._view.resources['tools']
    assert find('piToolSwitch_grep') is not None,'Disabled tool cannot be re-enabled'
    click('piPreset_full');wait(lambda:ready() and backend._view.pi_capabilities['preset']=='full','Full preset failed')
    assert 'umeko_desktop' in backend._view.resources['tools']
    click('piPreset_custom');wait(lambda:ready() and backend._view.pi_capabilities['preset']=='custom','Custom profile was not restored')
    assert 'grep' not in backend._view.resources['tools']
    origin=backend._view;identifier=origin.id;assert identifier
    assert backend.store.data['sessionMeta'][identifier]['piCapabilities']==origin.pi_capabilities
    backend.newSession();open_page();assert profile()['preset']=='full'
    backend._pool.retire(origin);backend._pool.records.pop(origin.key,None)
    backend.openSession(identifier);wait(lambda:not backend._view.busy,'Restored chat did not settle');open_page()
    wait(lambda:restored_profile_ready(identifier),'Restored custom profile did not reach the current Widget')
    assert profile()['preset']=='custom'
    assert find('piManagerWidget').property('expandedId')=='', 'Reopening expanded a plugin automatically'
    icon=next(r for r in manager.rows if r['id']=='pi-manager');assert icon['iconGlyph']=='tools' and not icon.get('iconSource')
    output=ROOT/'build/pi-capabilities-ui';output.mkdir(parents=True,exist_ok=True);window.grabWindow().save(str(output/'capabilities.png'))
    assert not warnings,'\n'.join(warnings)
    print('PI_CAPABILITIES_UI_OK: presets, per-plugin child/parent exclusions, restored custom configuration, chat isolation, themed icon')
finally:
    backend.close()
    import shiboken6
    shiboken6.delete(engine);app.processEvents();temporary.cleanup()
