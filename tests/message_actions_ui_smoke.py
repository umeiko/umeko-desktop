"""Hover controls stay hidden at rest, copy the displayed message and show its time."""
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
os.environ.setdefault('UMEKO_LANGUAGE','zh')
os.environ['UMEKO_DATA_DIR']=tempfile.mkdtemp(prefix='umeko-message-actions-')
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
os.environ.setdefault('QT_QUICK_BACKEND','software')
from PySide6.QtCore import Qt,QPointF,QMetaObject,QObject
from PySide6.QtTest import QTest
from main import create_application

app,engine,backend=create_application();window=engine.rootObjects()[0]
warnings=[];engine.warnings.connect(lambda errors:warnings.extend(e.toString() for e in errors))
def find(name):
    stack=[window.contentItem()]
    while stack:
        item=stack.pop()
        if item.objectName()==name:return item
        stack.extend(item.childItems())
    raise AssertionError(name)
try:
    backend._view.messages=[
        {'role':'user','entryId':'question-1','text':'Hover and copy this message','timestamp':1792559520000,'error':False},
        {'role':'assistant','entryId':'answer-1','text':'A historical reply','timestamp':1792559580000,'error':False},
        {'role':'assistant','text':'No native entry yet','error':False},
    ]
    backend.chatChanged.emit();backend.transcriptChanged.emit();QTest.qWait(350)
    QTest.mouseMove(window,QPointF(50,40).toPoint());QTest.qWait(100)
    assert find('messageActions_0').property('opacity')==0
    bubble=find('messageBubble_0');QTest.mouseMove(window,bubble.mapToScene(bubble.boundingRect().center()).toPoint());QTest.qWait(100)
    assert find('messageActions_0').property('opacity')==1,'Hover did not expose actions'
    assert ':' in find('messageTime_0').property('text')
    button=find('copyMessage_0');QTest.mouseMove(window,button.mapToScene(button.boundingRect().center()).toPoint());QTest.qWait(50)
    QTest.mouseClick(window,Qt.LeftButton,Qt.NoModifier,button.mapToScene(button.boundingRect().center()).toPoint());QTest.qWait(50)
    assert app.clipboard().text()=='Hover and copy this message'
    output=ROOT/'artifacts/screenshots/61-message-hover.png';output.parent.mkdir(parents=True,exist_ok=True);assert window.grabWindow().save(str(output))
    fork=find('forkMessage_0')
    assert fork.isVisible() and fork.isEnabled()
    assert not find('forkMessage_2').isVisible()
    assert fork.x()>button.x() and fork.property('glyph')=='chat-fork'
    backend._view.id='source'
    with patch.object(backend,'_fork_session') as branch:
        point=fork.mapToScene(fork.boundingRect().center()).toPoint()
        QTest.mouseMove(window,point);QTest.qWait(50)
        QTest.mouseClick(window,Qt.LeftButton,Qt.NoModifier,point);QTest.qWait(50)
        branch.assert_called_once_with('source','question-1')
    bubble=find('messageBubble_1')
    QTest.mouseMove(window,bubble.mapToScene(bubble.boundingRect().center()).toPoint());QTest.qWait(100)
    assert find('messageActions_1').property('opacity')==1
    fork=find('forkMessage_1')
    assert fork.isVisible() and fork.isEnabled()
    assert fork.x()>find('copyMessage_1').x() and fork.property('glyph')=='chat-fork'
    with patch.object(backend,'_fork_session') as branch:
        point=fork.mapToScene(fork.boundingRect().center()).toPoint()
        QTest.mouseMove(window,point);QTest.qWait(50)
        QTest.mouseClick(window,Qt.LeftButton,Qt.NoModifier,point);QTest.qWait(50)
        branch.assert_called_once_with('source','answer-1')
    # Live streaming turn: message-level fork stays enabled on persisted messages.
    backend._view.phase='running'
    backend.chatChanged.emit();QTest.qWait(100)
    assert backend.busy is True
    bubble=find('messageBubble_0')
    QTest.mouseMove(window,bubble.mapToScene(bubble.boundingRect().center()).toPoint());QTest.qWait(100)
    assert find('messageActions_0').property('opacity')==1
    fork=find('forkMessage_0')
    assert fork.isVisible() and fork.isEnabled(),'forkMessage_0 must stay enabled while streaming'
    assert not find('forkMessage_2').isVisible()
    with patch.object(backend,'_fork_session') as branch:
        point=fork.mapToScene(fork.boundingRect().center()).toPoint()
        QTest.mouseMove(window,point);QTest.qWait(50)
        QTest.mouseClick(window,Qt.LeftButton,Qt.NoModifier,point);QTest.qWait(50)
        branch.assert_called_once_with('source','question-1')
    bubble=find('messageBubble_1')
    QTest.mouseMove(window,bubble.mapToScene(bubble.boundingRect().center()).toPoint());QTest.qWait(100)
    assert find('messageActions_1').property('opacity')==1
    fork=find('forkMessage_1')
    assert fork.isVisible() and fork.isEnabled(),'forkMessage_1 must stay enabled while streaming'
    with patch.object(backend,'_fork_session') as branch:
        point=fork.mapToScene(fork.boundingRect().center()).toPoint()
        QTest.mouseMove(window,point);QTest.qWait(50)
        QTest.mouseClick(window,Qt.LeftButton,Qt.NoModifier,point);QTest.qWait(50)
        branch.assert_called_once_with('source','answer-1')
    backend._view.phase='idle'
    backend.chatChanged.emit();QTest.qWait(50)
    # SidebarMenus contextFork respects canFork independently of busy while export/delete stay gated on !busy.
    menus=window.findChild(QObject,'sidebarMenus')
    session_menu=window.findChild(QObject,'sessionContextMenu')
    context_fork=session_menu.findChild(QObject,'contextFork')
    context_export=session_menu.findChild(QObject,'contextExportSession')
    context_delete=session_menu.findChild(QObject,'contextDeleteSession')
    menus.setProperty('target',{'kind':'session','id':'live-1','title':'Live','historyOnly':False,'busy':True,'canFork':True})
    QTest.qWait(50)
    assert context_fork.property('enabled') is True,'contextFork must be enabled when running with canFork=true'
    assert context_export.property('enabled') is False,'contextExportSession must stay disabled when busy'
    assert context_delete.property('enabled') is False,'contextDeleteSession must stay disabled when busy'
    menus.setProperty('target',{'kind':'session','id':'pending-1','title':'Pending','historyOnly':False,'busy':True,'canFork':False})
    QTest.qWait(50)
    assert context_fork.property('enabled') is False,'contextFork must be disabled when canFork=false'
    QTest.mouseMove(window,QPointF(50,40).toPoint());QTest.qWait(100)
    assert find('messageActions_0').property('opacity')==0
    assert find('messageActions_1').property('opacity')==0
    assert not warnings,'\n'.join(warnings)
    print('MESSAGE_ACTIONS_UI_OK: hover time, copy, fork from user or assistant (idle & running) and hide on exit')
finally:
    backend.close()
    import shiboken6
    shiboken6.delete(engine)
