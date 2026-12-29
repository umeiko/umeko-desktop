"""Popup PID behavior and independent render-thread sidebar selection."""
import os
import sys
import tempfile
from time import monotonic_ns
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
os.environ.setdefault('UMEKO_LANGUAGE','zh')
os.environ['UMEKO_DATA_DIR']=tempfile.mkdtemp(prefix='umeko-motion-ui-')
os.environ.setdefault('QT_QPA_PLATFORM','offscreen');os.environ.setdefault('QT_QUICK_BACKEND','software')
from PySide6.QtCore import QEventLoop,QTimer,Qt,QPoint,QObject
from PySide6.QtQml import QQmlEngine, QQmlExpression
from PySide6.QtTest import QSignalSpy,QTest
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
def click(item):QTest.mouseClick(window,Qt.LeftButton,Qt.NoModifier,item.mapToScene(item.boundingRect().center()).toPoint())
def wait_until(signal, check, message, timeout=4000):
    loop=QEventLoop()
    deadline=QTimer()
    deadline.setTimerType(Qt.PreciseTimer)
    deadline.setSingleShot(True)
    deadline.timeout.connect(loop.quit)
    deadline.start(timeout)
    signal.connect(loop.quit)
    try:
        while not check():
            if not deadline.isActive():
                raise AssertionError(message)
            loop.exec()
    finally:
        signal.disconnect(loop.quit)

def close_popup(popup, trigger):
    limit_ms=950
    started=monotonic_ns()
    trigger()
    message=f'Popup did not close within {limit_ms} ms'
    remaining=limit_ms-(monotonic_ns()-started)//1_000_000
    wait_until(popup.visibleChanged,lambda:not popup.property('visible'),message,max(0,remaining))
    if monotonic_ns()-started>limit_ms*1_000_000:
        raise AssertionError(message)

def settled(popup):
    wait_until(popup.animatingChanged,lambda:not popup.property('animating'),'PID failed to settle')

def next_frame():
    frame=QSignalSpy(window.afterAnimating)
    window.update()
    assert frame.wait(4000),'No layout frame'

def selection_settled():
    # Selection snaps without starting the animator, after the row is polished.
    next_frame()
    window.grabWindow()
    wait_until(animator.runningChanged,lambda:not animator.property('running'),'Sidebar PID failed to settle',6000)

def evaluate(item, expression):
    query=QQmlExpression(QQmlEngine.contextForObject(item), item, expression)
    value=query.evaluate()[0]
    assert not query.hasError(),query.error().toString()
    return value.toVariant() if hasattr(value,'toVariant') else value
try:
    backend.store.data.update(selectedProvider='fixture',selectedModel='fixture',providers=[{'id':'fixture','name':'Fixture','api':'openai','baseUrl':'http://127.0.0.1:1/v1','models':[{'upstream':'fixture','alias':'fixture'}]}]);backend.changed.emit();QTest.qWait(150)
    button=find('modelSelector');popup=window.findChild(QObject,'modelPopup');click(button)
    halfway=(button.width()+365)/2
    wait_until(popup.widthChanged,lambda:popup.property('width')>=halfway,'Popup did not reach mid-transition')
    assert popup.property('desiredOpen') and popup.property('animating')
    assert button.width()<popup.property('width')<365,'Popup did not grow from its button'
    peak=popup.property('width')
    click(button)
    wait_until(popup.widthChanged,lambda:popup.property('width')<peak,'Popup did not shrink')
    assert not popup.property('desiredOpen'),'Second click reopened popup'
    before=popup.property('width')
    assert popup.property('animating') and button.width()<before<365
    # QTest can deliver animation frames inside mouseClick itself.
    samples=[]
    def sample():
        samples.append(popup.property('width'))
    popup.widthChanged.connect(sample)
    click(button)
    wait_until(popup.widthChanged,lambda:bool(samples),'Retarget stalled')
    popup.widthChanged.disconnect(sample)
    assert all(width>button.width() and abs(width-before)<80 for width in samples),(button.width(),before,samples)
    assert popup.property('desiredOpen') and abs(popup.property('width')-before)<80,'Rapid retarget reset the animation'
    settled(popup);assert popup.property('visible') and abs(popup.property('width')-365)<.2
    close_popup(popup,lambda:click(button))
    click(button)
    wait_until(popup.widthChanged,lambda:popup.property('width')>=halfway,'Popup failed to reopen')
    close_popup(popup,lambda:QTest.mouseClick(window,Qt.LeftButton,Qt.NoModifier,QPoint(400,90)))
    backend._sessions=[{'id':str(i),'title':f'Fixture {i}','workspace':''} for i in range(5)]
    backend._view.id='0';backend.chatChanged.emit();QTest.qWait(1500)
    highlight=find('sidebarHighlight')
    motion=find('sidebarPidMotion')
    animator=window.findChild(QObject,'sidebarSelectionAnimator')
    assert [motion.property(key) for key in ('kp','ki','kd')]==[280,60,20]
    backend._view.id='4';backend.chatChanged.emit();QTest.qWait(90)
    assert not animator.property('running'), 'Session switch animation should remain disabled'
    assert abs(find('sidebarHighlight').mapToScene(find('sidebarHighlight').boundingRect().topLeft()).y()-find('sidebarRow_4').mapToScene(find('sidebarRow_4').boundingRect().topLeft()).y())<.2
    backend._view.id='2';backend.chatChanged.emit()
    assert evaluate(find('projectList'),'sidebarRows[selectedRow].id')=='2','Selection did not bind to row 2'
    QTest.qWait(50)
    assert abs(find('sidebarHighlight').mapToScene(find('sidebarHighlight').boundingRect().topLeft()).y()-find('sidebarRow_2').mapToScene(find('sidebarRow_2').boundingRect().topLeft()).y())<.2
    backend._view.id='4';backend.chatChanged.emit();selection_settled()
    assert abs(find('sidebarHighlight').mapToScene(find('sidebarHighlight').boundingRect().topLeft()).y()-find('sidebarRow_4').mapToScene(find('sidebarRow_4').boundingRect().topLeft()).y())<.2
    backend._view.id='2';backend.chatChanged.emit();selection_settled()
    assert abs(find('sidebarHighlight').mapToScene(find('sidebarHighlight').boundingRect().topLeft()).y()-find('sidebarRow_2').mapToScene(find('sidebarRow_2').boundingRect().topLeft()).y())<.2
    # Latest click wins and highlights snap directly without running a switch animation.
    from unittest.mock import patch
    calls=[]
    def loaded(session_id):
        calls.append((session_id,animator.property('running')))
        backend._view.id=session_id;backend.chatChanged.emit()
    with patch.object(backend,'openSession',side_effect=loaded):
        click(find('sidebarRow_4'))
        wait_until(backend.chatChanged,lambda:bool(calls),'Session click was not delivered',500)
        assert calls and calls[0][0]=='4' and not calls[0][1],calls
        calls.clear()
        click(find('sidebarRow_1'))
        click(find('sidebarRow_0'))
        wait_until(backend.chatChanged,lambda:bool(calls),'Session click was not delivered',500)
        assert [row[0] for row in calls]==['0'],calls
        selection_settled()
        assert abs(find('sidebarHighlight').mapToScene(find('sidebarHighlight').boundingRect().topLeft()).y()-find('sidebarRow_0').mapToScene(find('sidebarRow_0').boundingRect().topLeft()).y())<.2
    assert not warnings,'\n'.join(warnings)
    print('MOTION_UI_OK: popup PID gains preserved, direct sidebar snap without switch animation, stable selection and latest-click wins')
finally:
    backend.close()
    import shiboken6
    shiboken6.delete(engine)
