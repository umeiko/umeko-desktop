"""Actual proxy gear, language, 30–200% fonts and copyable request details."""
import json
import os
from pathlib import Path
import re
import sys
import tempfile
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
os.environ['UMEKO_DATA_DIR']=tempfile.mkdtemp(prefix='umeko-preferences-ui-')
os.environ['UMEKO_LANGUAGE']='zh'
os.environ.setdefault('QT_QPA_PLATFORM','offscreen');os.environ.setdefault('QT_QUICK_BACKEND','software')
from PySide6.QtCore import QObject,Qt,QPointF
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
def reveal(item):
    scroll=find('settingsScroll').property('contentItem')
    ancestor=item.parentItem()
    while ancestor is not None and ancestor!=scroll:ancestor=ancestor.parentItem()
    if ancestor is None:return
    y=item.mapToItem(scroll,QPointF(0,0)).y()
    target=scroll.property('contentY')+y-scroll.height()/2
    scroll.setProperty('contentY',max(0,min(target,scroll.property('contentHeight')-scroll.height())))
    QTest.qWait(100)
def click(name):
    item=find(name);reveal(item);QTest.qWait(100)
    QTest.mouseClick(window,Qt.LeftButton,Qt.NoModifier,item.mapToScene(item.boundingRect().center()).toPoint());QTest.qWait(150)
try:
    # The offline fixture cannot advertise reasoning levels via discovery.
    model = {'upstream': 'fixture', 'alias': 'fixture',
             'reasoningLevelsAuto': False, 'reasoningLevels': ['low', 'high', 'max'],
             'reasoningFormatAuto': False, 'reasoningFormat': 'openai'}
    assert backend.saveProvider('','Fixture','openai','http://127.0.0.1:1/v1','fixture-key',json.dumps([model]))
    identifier=backend.store.data['providers'][0]['id']
    window.setProperty('page','settings');window.setProperty('settingsTab',0);QTest.qWait(200)
    click('editProvider_'+identifier)
    assert find('settingsPage').property('editingProvider')
    assert find('editProvider_'+identifier).property('glyph')=='edit'
    click('closeProviderEditorButton');QTest.qWait(350)
    assert not find('settingsPage').property('editingProvider')
    assert find('editProvider_'+identifier).property('glyph')=='edit'
    click('providerProxy_'+identifier)
    assert find('providerNetworkTitle').property('text')=='网络设置'
    out=ROOT/'artifacts/screenshots';out.mkdir(parents=True,exist_ok=True)
    window.grabWindow().save(str(out/'network-settings-v033.png'))
    mode=find('providerProxyMode');mode.setProperty('currentIndex',2)
    find('providerProxyAddress').setProperty('text','http://127.0.0.1:7890')
    assert find('providerStreamIdleTimeout').property('text')=='300'
    assert find('providerStreamMaxRetries').property('text')=='5'
    assert find('providerRequestMaxRetries').property('text')=='2'
    find('providerStreamIdleTimeout').setProperty('text','600')
    find('providerStreamMaxRetries').setProperty('text','8')
    find('providerRequestMaxRetries').setProperty('text','4')
    click('saveProviderProxy')
    assert backend.store.data['providers'][0]['proxy']['mode']=='custom'
    assert backend.store.data['providers'][0]['streamIdleTimeoutMs']==600000
    assert backend.store.data['providers'][0]['streamMaxRetries']==8
    assert backend.store.data['providers'][0]['requestMaxRetries']==4
    window.setProperty('page','chat')
    click('modelSelector');QTest.qWait(700)
    slider=find('reasoningEffortSlider');slider.forceActiveFocus();QTest.keyClick(window,Qt.Key_End);QTest.qWait(100)
    assert backend.reasoningEffort=='max'
    assert find('reasoningEffortBadge').property('text')=='· Max'
    assert find('reasoningEffortBadge').isVisible()
    slider.forceActiveFocus();QTest.keyClick(window,Qt.Key_Home);QTest.qWait(100)
    assert backend.reasoningEffort=='off'
    assert not find('reasoningEffortBadge').isVisible()
    slider.forceActiveFocus();QTest.keyClick(window,Qt.Key_Right);QTest.keyClick(window,Qt.Key_Right);QTest.qWait(100)
    assert window.findChild(QObject,'reasoningEffortHint') is None
    QTest.mouseMove(window,find('modelSearch').mapToScene(QPointF(10,10)).toPoint());QTest.qWait(200)
    window.grabWindow().save(str(out/'reasoning-effort-v034.png'))
    row=find('reasoningControls')
    for scale in (.5,1,2):
        backend.setFontScale(scale);QTest.qWait(120)
        assert slider.x() < 1 and slider.x()+slider.width() <= row.width()+1
        assert slider.width() >= row.width()*.8
    backend.setFontScale(1);QTest.qWait(120)
    effort_before_hover=backend.reasoningEffort
    QTest.mouseMove(window,row.mapToScene(row.boundingRect().center()).toPoint());QTest.qWait(700)
    assert window.findChild(QObject,'reasoningEffortHint') is None
    assert backend.reasoningEffort==effort_before_hover
    window.grabWindow().save(str(out/'reasoning-effort-no-hover.png'))
    QTest.mouseMove(window,find('modelSearch').mapToScene(QPointF(10,10)).toPoint());QTest.qWait(200)
    QTest.keyClick(window,Qt.Key_Escape);QTest.qWait(850)
    assert backend.setReasoningEffort('off')
    window.setProperty('page','settings')
    window.setProperty('settingsTab',5);QTest.qWait(200)
    language=find('interfaceLanguage');reveal(language)
    language.forceActiveFocus();QTest.keyClick(window,Qt.Key_End);QTest.qWait(200)
    assert backend.language=='en','Language control did not apply English'
    assert find('addProviderButton').property('hint')=='Add provider'
    click('interfaceFontFamily')
    search = find('interfaceFontSearch')
    assert search.hasActiveFocus()
    for key in (Qt.Key_S, Qt.Key_E, Qt.Key_R, Qt.Key_I, Qt.Key_F):
        QTest.keyClick(window, key)
    QTest.qWait(80)
    matches = find('interfaceFontResults')
    assert matches.property('count') >= 2 and matches.property('currentIndex') == 0
    QTest.keyClick(window, Qt.Key_Down)
    assert matches.property('currentIndex') == 1 and not backend.config['fontFamily']
    QTest.keyClick(window, Qt.Key_Escape)
    QTest.qWait(100)
    assert not search.isVisible() and not backend.config['fontFamily']
    # Reflowing the theme grid must leave the new size in view and reachable by keyboard.
    click('fontPreset_150')
    preset = find('fontPreset_150')
    viewport = find('settingsScroll').property('contentItem')
    top = preset.mapToItem(viewport, QPointF(0, 0)).y()
    assert backend.fontScale == 1.5 and preset.property('checked')
    assert 0 <= top <= viewport.height() - preset.height()
    preset.forceActiveFocus()
    for size in (125, 100):
        QTest.keyClick(window, Qt.Key_Left)
        QTest.qWait(160)
        assert find('fontPreset_' + str(size)).property('checked') and backend.fontScale == size / 100
    click('fontScaleDetails')
    slider=find('fontScaleSlider');reveal(slider)
    assert slider.isVisible()
    def drag_slider(x):
        QTest.mousePress(window,Qt.LeftButton,Qt.NoModifier,slider.mapToScene(QPointF(slider.width()/2,slider.height()/2)).toPoint())
        QTest.mouseMove(window,slider.mapToScene(QPointF(x,slider.height()/2)).toPoint(),50)
        QTest.mouseRelease(window,Qt.LeftButton,Qt.NoModifier,slider.mapToScene(QPointF(x,slider.height()/2)).toPoint())
        QTest.qWait(400)
    drag_slider(slider.width()-1)
    assert backend.fontScale==2.,'Slider did not apply 200%'
    window.setProperty('page','chat');QTest.qWait(150)
    assert find('promptInput').property('font').pixelSize()==26
    assert find('sendGlyph').width()==34
    assert find('attachFilesButton').width()==62
    window.setProperty('page','settings');QTest.qWait(150)
    reveal(slider)  # The 200% layout can move the slider below the viewport.
    drag_slider(0)
    window.setProperty('page','chat');QTest.qWait(150)
    assert backend.fontScale==.3 and find('promptInput').property('font').pixelSize()==4
    assert find('sendGlyph').width()==5 and find('attachFilesButton').width()==31
    backend.setFontScale(2);QTest.qWait(300)
    out=ROOT/'artifacts/screenshots';out.mkdir(parents=True,exist_ok=True)
    window.grabWindow().save(str(out/'appearance-english-200.png'))
    failure=backend.gateway.diagnostics.failure({'name':'Fixture','key':'fixture-key'}, {'model':'fixture','messages':[{'role':'user','content':'complete request'}]}, {'status':429,'body':'long diagnostic response'}, 'fixture failure')
    backend._view.messages=[{'role':'assistant','text':str(failure),'error':True}];backend.chatChanged.emit()
    window.setProperty('page','chat');QTest.qWait(350)
    click('requestDetails_0');assert find('requestDetailsText').isVisible()
    click('copyRequestDetails')
    report=json.loads(app.clipboard().text());assert report['response']['status']==429 and report['request']['messages'][0]['content']=='complete request'
    assert 'fixture-key' not in app.clipboard().text()
    assert not warnings,'\n'.join(warnings)
    saved=json.loads(backend.store.path.read_text(encoding='utf-8'))
    assert saved['ui']['fontScale']==2 and saved['ui']['language']=='en'
    print('PREFERENCES_UI_OK: editor toggle, network settings, reasoning without hover popup, fonts/language, error details and persistence')
finally:
    backend.close()
    import shiboken6
    shiboken6.delete(engine)
