"""Render and use the default review Widget against real temporary snapshots."""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
temporary=tempfile.TemporaryDirectory(prefix='umeko-review-ui-')
base=Path(temporary.name);workspace=base/'workspace';(workspace/'src').mkdir(parents=True)
file=workspace/'src'/'example.py';file.write_text('before = 1\n',encoding='utf-8')
os.environ.update(UMEKO_DATA_DIR=str(base/'profile'),PI_CODING_AGENT_DIR=str(base/'agent'),UMEKO_LANGUAGE='zh',QT_QPA_PLATFORM='offscreen',QT_QUICK_BACKEND='software')
from PySide6.QtCore import QObject,QUrl,Qt
from PySide6.QtTest import QTest
from main import create_application

app,engine,backend=create_application();window=engine.rootObjects()[0]
warnings=[]
engine.warnings.connect(lambda values:warnings.extend(v.toString() for v in values))
manager=backend.desktopPlugins;responses={}
manager.response.connect(lambda request,value:responses.__setitem__(request,value))
out=ROOT/'build/change-review-ui';out.mkdir(parents=True,exist_ok=True)

def find(name):
    stack=[window.contentItem()]
    while stack:
        item=stack.pop()
        if item.objectName()==name:return item
        stack.extend(item.childItems())
    return window.findChild(QObject,name)

def wait(predicate,label):
    for _ in range(500):
        QTest.qWait(20)
        if predicate():return
    window.grabWindow().save(str(out/'failure.png'))
    raise AssertionError(label+'\n'+'\n'.join(warnings))

def call(method,arguments):
    request=manager.call_for('change-review',method,json.dumps(arguments),session=manager.bridge.snapshot(backend._view))
    assert request,method
    wait(lambda:request in responses,method+' did not finish')
    assert responses[request]['ok'],responses[request]
    return responses[request]['result']

def click(name,button=Qt.LeftButton):
    wait(lambda:find(name) is not None,'Missing control '+name)
    window.grabWindow();item=find(name)
    QTest.mouseClick(window,button,Qt.NoModifier,item.mapToScene(item.boundingRect().center()).toPoint())
    QTest.qWait(80)

try:
    assert backend.dismissProviderWelcome()
    window.resize(1440,960);backend.setWorkspace(QUrl.fromLocalFile(str(workspace)).toString());QTest.qWait(100)
    assert manager.enabled('change-review')
    assert call('begin',{'loopId':'fixture'})['captured']
    file.write_text('after = 2\n',encoding='utf-8');(workspace/'added.txt').write_text('new file\n',encoding='utf-8')
    backend._view.messages.extend([
        {'role': 'user', 'text': '修改示例'},
        {'role': 'assistant', 'text': '已修改示例。', 'timestamp': 1701234567000}])
    backend._update_chat_model()
    backend.chatChanged.emit()
    result=call('finish',{'loopId':'fixture','reason':'cancelled','messageTime':1701234567000})
    assert result['files']==2 and not result['error']
    assert not manager.page
    wait(lambda:find('turnChanges_fixture') is not None,'Turn card did not appear')
    def review_geometry():
        card=find('turnChanges_fixture')
        actions=find('messageActions_1')
        return card.width(),card.height(),actions.y()-card.parentItem().y(),find('chatMessage_1').height()
    wait(lambda:find('messageActions_1').y()>0,'Message actions did not settle')
    assert not find('turnChanges_fixture').property('expanded')
    initial=review_geometry()
    click('expandChanges_fixture')
    wait(lambda:find('reviewFile_src/example.py') is not None,'Inline file list is missing')
    assert find('reviewFileIcon_src/example.py').property('artwork')=='file-python'
    assert find('reviewFileIcon_added.txt').property('artwork')=='file-text'
    assert backend.iconStyle == 'color'
    for style, asset in [('color', 'color/review.svg'), ('line', 'review.svg'), ('color', 'color/review.svg')]:
        backend.setIconStyle(style)
        review_icon=find('reviewIcon_fixture')
        wait(lambda: review_icon.property('source').path().endswith('/change-review/assets/' + asset)
             and review_icon.property('progress') == 1 and review_icon.implicitWidth() > 0,
             f'Review icon did not load in {style} mode')
        assert review_icon.property('color').alpha() == (0 if style == 'color' else 255)
    window.grabWindow().save(str(out/'inline.png'))
    expanded=review_geometry()
    assert expanded[1]>initial[1]
    for _ in range(3):
        click('expandChanges_fixture')
        assert not find('turnChanges_fixture').property('expanded')
        wait(lambda: review_geometry()==initial, 'Collapsed card left a gap above the message actions')
        assert find('reviewFile_src/example.py') is None
        click('expandChanges_fixture')
        wait(lambda: review_geometry()==expanded, 'Reopening the file list changed its size')
    click('reviewFile_src/example.py')
    wait(lambda:find('changeReviewWidget') is not None and '+after = 2' in find('changeReviewWidget').property('diff'),'File did not open directly')
    wait(lambda:not find('webPane').property('moving'),'Direct review pane did not settle')
    click('reviewChanges_fixture')
    wait(lambda:find('changeReviewFiles').isVisible(),'Review did not open the file tree')
    click('changeReviewHistory')
    row='changeReviewTimelineRow_'+result['checkpointId']
    assert result['checkpointId'], 'Review not saved automatically'
    wait(lambda:find(row) is not None,'Review timeline did not populate')
    wait(lambda:not find('webPane').property('moving'),'Review pane did not settle')
    window.grabWindow().save(str(out/'timeline.png'))
    origin=next(item for item in call('timeline',{})['entries'] if item['kind']=='origin')
    click('changeReviewTimelineRow_'+origin['checkpointId'])
    empty=find('changeReviewFilesEmpty')
    files=find('changeReviewFiles')
    wait(empty.isVisible,'Initial state did not show its placeholder')
    assert not files.isVisible()
    empty_flashes=[]
    def record_empty():
        if empty.isVisible():
            empty_flashes.append(True)
    empty.visibleChanged.connect(record_empty)
    click(row)
    wait(lambda:find('changeReviewRow_src') is not None,'Review tree did not populate')
    assert files.isVisible() and not empty.isVisible() and not empty_flashes
    window.grabWindow().save(str(out/'tree.png'))
    before=find('changeReviewTimeline').property('height')
    handle=find('changeReviewSplitHandle');assert handle is not None
    start=handle.mapToScene(handle.boundingRect().center()).toPoint();QTest.mousePress(window,Qt.LeftButton,Qt.NoModifier,start)
    end=handle.mapToScene(handle.boundingRect().center()).toPoint();end.setY(end.y()+60);QTest.mouseMove(window,end);QTest.mouseRelease(window,Qt.LeftButton,Qt.NoModifier,end)
    QTest.qWait(100)
    assert find('changeReviewTimeline').property('height')>before+30,(before,find('changeReviewTimeline').property('height'))
    click('changeReviewRow_src')
    wait(lambda:find('changeReviewRow_src/example.py') is not None,'Folder did not expand')
    assert find('changeReviewFileIcon_src/example.py').property('artwork')=='file-python'
    assert find('changeReviewFileIcon_src').property('artwork')=='sidebar-folder'
    version=find('changeReviewWidget').property('epoch')
    target=find(row)
    point=target.mapToScene(target.boundingRect().center()).toPoint()
    QTest.mouseDClick(window,Qt.LeftButton,Qt.NoModifier,point)
    QTest.mouseClick(window,Qt.LeftButton,Qt.NoModifier,point)
    QTest.qWait(200)
    assert find('changeReviewWidget').property('epoch')==version,'Repeated clicks reloaded the same turn'
    assert not empty_flashes and not empty.isVisible(),'Empty state flashed over a populated tree'
    assert files.isVisible() and files.property('count')==3 and find('changeReviewRow_src/example.py') is not None
    empty.visibleChanged.disconnect(record_empty)
    pane=find('webPane')
    previous=pane.property('preferredWidth')
    backend.setTheme('dark')
    backend.setFontScale(1.25)
    pane.setProperty('preferredWidth',340)
    QTest.qWait(450)
    window.grabWindow().save(str(out/'dark-narrow.png'))
    assert files.isVisible() and not empty.isVisible()
    pane.setProperty('preferredWidth',previous)
    backend.setTheme('white')
    backend.setFontScale(1.0)
    QTest.qWait(450)
    click('changeReviewRow_src/example.py')
    wait(lambda:'+after = 2' in find('changeReviewWidget').property('diff'),'Diff did not show updated content')
    assert '-before = 1' in find('changeReviewWidget').property('diff')
    assert find('changeReviewDiff').isVisible()
    window.grabWindow().save(str(out/'diff.png'))
    click('changeReviewCopy');assert '+after = 2' in app.clipboard().text()
    click('changeReviewBack')
    assert find('changeReviewFiles').isVisible()
    click('changeReviewRow_src/example.py',Qt.RightButton)
    menu=find('gitFileContextMenu')
    wait(lambda:menu.property('visible'),'Read-only menu did not open')
    assert menu.property('readOnly') and not find('gitContextDiscard').isVisible() and not find('gitContextIgnore').isVisible()
    menu.close()
    worker=manager.workers['change-review']
    assert find('changeReviewMore') is None and find('changeReviewPageAutoOpen') is None
    assert find('changeReviewPageCheckpoints') is None
    manager.closePage()
    assert 'change-review' in manager.workers,'Closing the page stopped the application service'
    window.setProperty('settingsTab',3);window.setProperty('page','settings');QTest.qWait(100)
    page=find('desktopPluginsPage');page.setProperty('selectedId','change-review')
    page.parentItem().parentItem().setProperty('pluginsOpen',True)
    wait(lambda:find('changeReviewSettings') is not None,'Review details did not load')
    assert not find('changeReviewSettings').property('temporary')
    assert find('changeReviewAutoOpenSwitch') is None and find('changeReviewCheckpointsSwitch') is None
    assert manager.workers['change-review'] is worker
    window.grabWindow().save(str(out/'settings.png'))
    window.setProperty('page','chat');QTest.qWait(150)
    call('begin',{'loopId':'manual-open'});file.write_text('manual = 4\n',encoding='utf-8')
    latest=call('finish',{'loopId':'manual-open'})
    assert not manager.page,'Review took over the sidebar'
    assert manager.openPage('change-review')
    latest_row='changeReviewTimelineRow_'+latest['checkpointId']
    wait(lambda:find(latest_row) is not None and find(row) is not None,'History lost an earlier review')
    wait(lambda:not find('webPane').property('moving'),'Manual pane did not settle')
    click(latest_row)
    wait(lambda:find('changeReviewRow_src') is not None,'Manual review did not populate')
    manager.closePage()
    manager.setEnabled('change-review',False)
    wait(lambda:find('turnChanges_fixture') is None,'Disabling reviews left a stale chat card')
    wait(lambda:not any((manager.root/'state'/'change-review').rglob('review-*')),'Stopping retained temporary snapshots')
    assert file.read_text(encoding='utf-8')=='manual = 4\n'
    assert not (workspace/'.git').exists(),'Review created a repository in the project'
    assert not warnings,'\n'.join(warnings)
    print('CHANGE_REVIEW_UI_OK: expand/collapse, double click, empty state, narrow dark pane, automatic checkpoints, retained snapshot, tree/diff/back/copy, read-only menu and cleanup')
finally:
    app.clipboard().clear();backend.close()
    import shiboken6
    shiboken6.delete(engine)
    app.processEvents();temporary.cleanup()
