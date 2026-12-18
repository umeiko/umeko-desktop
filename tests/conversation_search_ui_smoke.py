"""Search retention, read-only jumps into paged history, and running sessions."""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
os.environ['UMEKO_DATA_DIR']=tempfile.mkdtemp(prefix='umeko-conversation-search-')
os.environ['PI_CODING_AGENT_DIR']=str(Path(os.environ['UMEKO_DATA_DIR'])/'pi')
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
os.environ.setdefault('QT_QUICK_BACKEND','software')
os.environ.setdefault('UMEKO_LANGUAGE','zh')
from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtTest import QTest
from main import create_application

app,engine,backend=create_application()
window=engine.rootObjects()[0]
warnings=[]
engine.warnings.connect(lambda errors:warnings.extend(str(e) for e in errors))
def find(name):
    pending=[window.contentItem()]
    while pending:
        item=pending.pop()
        if item.objectName()==name:return item
        pending.extend(item.childItems())
    raise AssertionError(name)
def click(name):
    QTest.qWait(60);item=find(name)
    QTest.mouseClick(window,Qt.LeftButton,Qt.NoModifier,item.mapToScene(item.boundingRect().center()).toPoint())
def wait(predicate,label):
    for _ in range(1000):
        QTest.qWait(10)
        time.sleep(0.002)  # Let Python history-reader workers run under QTest.
        if predicate():return
    raise AssertionError(label)
try:
    QTest.qWait(700)
    profile=Path(os.environ['UMEKO_DATA_DIR']);workspace=profile/'workspace';workspace.mkdir()
    history=profile/'history.jsonl'
    with history.open('w',encoding='utf-8') as handle:
        handle.write(json.dumps({'type':'session','id':'search-history','cwd':str(workspace)})+'\n')
        for i in range(1800):
            text='marker original question' if i==6 else 'marker code answer' if i==7 else 'ordinary text '+('sample code text '*90)
            handle.write(json.dumps({'type':'message','id':f'entry-{i}','parentId':f'entry-{i-1}' if i else None,
                'message':{'role':'assistant' if i%2 else 'user','content':text,'timestamp':1700000000000+i}},ensure_ascii=False)+'\n')
    backend._sessions=[{'id':'search-history','title':'Search fixture','file':str(history),'workspace':str(workspace)}]
    other=profile/'other';other.mkdir()
    second=profile/'other.jsonl'
    second.write_text('\n'.join(json.dumps(entry) for entry in [
        {'type':'session','id':'other-session','cwd':str(other)},
        {'type':'message','id':'other-entry','parentId':None,
         'message':{'role':'user','content':('long prefix '*8)+'marker in another project','timestamp':1700000000000}}
    ])+'\n',encoding='utf-8')
    backend._sessions.extend([
        {'id':'other-session','title':'Search fixture','file':str(second),'workspace':str(other)},
        {'id':'cowork-session','title':'Hidden','file':str(second),'workspace':str(other),'cowork':'test-instance'},
    ])
    running=backend._new_view(str(workspace));running.id='running-fixture';running.phase='working'
    running.draft='keep my draft';running.attachments=[{'id':'fixture','path':str(history),'name':'fixture','kind':'file'}]
    backend._activate(running)
    click('searchChatsButton');wait(lambda:window.property('searchVisible'),'search visible')
    pane=find('conversationSearch');field=find('conversationSearchInput')
    scope=find('searchScope')
    def row_for(session_id,kind):
        return next(i for i in range(backend.chatSearch.rowCount())
                    if backend.chatSearch.item(i)['kind']==kind and backend.chatSearch.item(i)['sessionId']==session_id)
    def headers():
        return {row['sessionId']:row for row in map(backend.chatSearch.item,range(backend.chatSearch.rowCount())) if row['kind']=='session'}
    def jump_to(session_id):
        index=row_for(session_id,'match')
        generation=backend.messageModel.openGeneration
        click(f'searchResult_{index}')
        wait(lambda:backend.activeSession==session_id,'open '+session_id)
        assert backend.messageModel.openGeneration==generation+1,'jump should activate its destination once'
    assert scope.property('currentIndex')==0 and scope.property('count')==3
    assert pane.property('scopeId')=='global'
    field.setProperty('text','marker');pane.execute()
    wait(lambda:not backend.chatSearch.busy,'search finished');assert backend.chatSearch.count==3,backend.chatSearch.error
    assert {key:row['projectName'] for key,row in headers().items()}=={'search-history':'workspace','other-session':'other'}
    # A long prefix must not push the highlighted text out of a narrow sidebar.
    window.setProperty('sidebarPreferredWidth',200)
    wait(lambda:pane.width()<=201 and pane.isEnabled(),'narrow sidebar ready')
    match=find('searchResult_'+str(row_for('other-session','match')))
    mark=match.findChild(QObject,'searchHitHighlight')
    assert mark is not None and mark.isVisible() and mark.width()>0
    assert 0<=mark.x() and mark.x()+mark.width()<=mark.parentItem().width()+0.1
    click('searchResult_'+str(row_for('other-session','session')))
    assert headers()['other-session']['collapsed']
    click('searchResult_'+str(row_for('other-session','session')))
    assert not headers()['other-session']['collapsed']
    click('searchScope')
    QTest.keyClick(window,Qt.Key_Down);QTest.keyClick(window,Qt.Key_Return)
    wait(lambda:not backend.chatSearch.busy and backend.chatSearch.count==2,'current project search')
    assert pane.property('scopeId')=='project' and backend.chatSearch.count==2
    assert list(headers())==['search-history']
    # A broad query must yield to the UI while thousands of streamed rows arrive.
    ticks=[]; heartbeat=QTimer();heartbeat.setInterval(10);heartbeat.timeout.connect(lambda:ticks.append(time.monotonic()));heartbeat.start()
    field.setProperty('text','sample');pane.execute();wait(lambda:not backend.chatSearch.busy,'large result batch finished')
    heartbeat.stop();assert backend.chatSearch.count==20000 and backend.chatSearch.limitHit
    assert len(ticks)>=4,'search starved the UI event loop'
    max_gap=max((b-a for a,b in zip(ticks,ticks[1:])),default=0)
    assert max_gap<1.0,f'UI stalled for {max_gap:.2f}s'
    print(f'20,000 search hits: {len(ticks)} UI heartbeats; maximum interval {max_gap*1000:.1f} ms')
    field.setProperty('text','marker');pane.execute();wait(lambda:not backend.chatSearch.busy,'restore precise query')
    QTest.keyClick(window,Qt.Key_Escape);wait(lambda:not window.property('searchVisible'),'Esc closes')
    QTest.keyClick(window,Qt.Key_K,Qt.ControlModifier);wait(lambda:window.property('searchVisible'),'shortcut opens')
    assert field.property('text')=='marker' and backend.chatSearch.count==2
    click('searchBackButton');wait(lambda:not window.property('searchVisible'),'back closes')
    assert field.property('text')=='' and backend.chatSearch.count==0
    click('searchChatsButton');field.setProperty('text','marker');pane.execute()
    wait(lambda:not backend.chatSearch.busy,'second search finished')
    assert pane.property('scopeId')=='global' and backend.chatSearch.count==3,backend.chatSearch.error
    jump_to('search-history')
    assert not window.property('searchVisible')
    assert backend._chat_model.paged,'large history keeps its paged presentation'
    wait(lambda:window.property('searchHighlightRow')>=0,'message highlighted')
    row=window.property('searchHighlightRow')
    wait(lambda:backend._chat_model.isReady(row),'target page loaded')
    assert 'marker original question' in backend._chat_model.message(row)['text']
    assert running.phase=='working' and running.draft=='keep my draft' and len(running.attachments)==1
    QTest.qWait(500)
    assert not backend._pi_warmup.isActive(), 'read-only jump must not schedule a kernel warm-up'
    assert backend._view.process is None,'search does not inspect/start Pi'
    assert backend.chatSearch.query=='marker'
    click('searchChatsButton')
    scope.setProperty('currentIndex',2);pane.execute()
    wait(lambda:not backend.chatSearch.busy,'current session search')
    assert pane.property('scopeId')=='session' and backend.chatSearch.count==2
    scope.setProperty('currentIndex',0);pane.execute()
    wait(lambda:not backend.chatSearch.busy,'global search again')
    jump_to('other-session')
    wait(lambda:window.property('searchHighlightRow')==0,'highlight match in other project')
    assert Path(backend.workspacePath)==other.resolve()
    assert 'marker in another project' in backend._chat_model.message(0)['text']
    assert backend._view.process is None and running.draft=='keep my draft'
    click('searchChatsButton')
    assert pane.property('scopeId')=='global' and backend.chatSearch.count==3
    scope.setProperty('currentIndex',1);pane.execute()
    wait(lambda:not backend.chatSearch.busy,'new current project search')
    assert list(headers())==['other-session']
    assert not warnings,warnings
    print('conversation_search_ui_smoke: PASS (global, project, session, cross-project jump, retention, clear, paged jump, draft/attachments/running session preserved)')
finally:
    backend.close()
    from shiboken6 import delete
    delete(window);delete(engine);app.processEvents()
