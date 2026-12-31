"""Actual settings/navigation and browser dispatch, without opening a browser or loading WebView."""
import json
import cProfile
import os
import pstats
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
temporary=tempfile.TemporaryDirectory(prefix='umeko-desktop-settings-');base=Path(temporary.name)
os.environ.update(UMEKO_DATA_DIR=str(base/'profile'),PI_CODING_AGENT_DIR=str(base/'agent'),UMEKO_LANGUAGE='zh',QT_QPA_PLATFORM='offscreen',QT_QUICK_BACKEND='software')
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtQml import QQmlExpression
from PySide6.QtTest import QTest
from app.git_for_windows import find_git_bash
from app.storage import Store
from app import cli_path, webview
from main import create_application

store=Store();store.data['desktop']={'autoOpenSubmissions':False,'webDisplay':'external'}
store.data['sessionMeta']={f'history-{i}':{'draft':'Preserved draft '+str(i), 'viewport':{'index':i,'offset':24}} for i in range(1000)}
store.save()
launcher = base / ('Umeko-cli.exe' if sys.platform == 'win32' else 'umeko')
cli_availability = patch.object(cli_path, 'packaged_cli', return_value=launcher)
cli_availability.start()
app,engine,backend=create_application();window=engine.rootObjects()[0];window.resize(1200,900)
warnings=[];engine.warnings.connect(lambda values:warnings.extend(v.toString() for v in values))
output=ROOT/'build/desktop-settings-ui';output.mkdir(parents=True,exist_ok=True)

def find(name):
    pending=[window.contentItem()]
    while pending:
        item=pending.pop()
        if item.objectName()==name:return item
        pending.extend(item.childItems())

def wait(predicate,message):
    until=time.monotonic()+10
    while time.monotonic()<until:
        QTest.qWait(20)
        if predicate():return
    raise AssertionError(message+'\n'+'\n'.join(warnings))

def click(name):
    wait(lambda:find(name) is not None and find(name).isVisible(),name+' did not appear')
    window.grabWindow();item=find(name)
    scroll=find('settingsScroll')
    if scroll and scroll.isVisible():
        center=item.mapToItem(scroll,item.boundingRect().center()).y()
        if not 0 <= center < scroll.height():
            flick=scroll.property('contentItem')
            flick.setProperty('contentY',max(0,min(flick.property('contentHeight')-flick.height(),
                flick.property('contentY')+center-scroll.height()/2)))
            QTest.qWait(100)
    profile=cProfile.Profile()
    profile.enable()
    QTest.mouseClick(window,Qt.LeftButton,Qt.NoModifier,item.mapToScene(item.boundingRect().center()).toPoint())
    profile.disable()
    if name in ('desktopAutoOpenSubmissions','desktopChatWidthHints','desktopShowVoiceInputButton','desktopQuickWake'):
        config_reads=sum(value[1] for (file,line,function),value in pstats.Stats(profile).stats.items()
                         if Path(file).name=='controller.py' and Path(file).parent.name=='app' and function=='config')
        assert config_reads==0,('A desktop switch refreshed the whole QML configuration',name,config_reads)
    QTest.qWait(100)

def js(source):
    expression=QQmlExpression(engine.rootContext(),window,source);expression.evaluate()
    assert not expression.hasError(),expression.error().toString()

serial=0
def submit(media):
    global serial
    serial+=1
    backend._handle_pi_event(backend._view,{'type':'tool','id':'delivery-'+str(serial),'name':'submit_to_chatbox','state':'done','media':media})

try:
    assert webview.configuration().get('disabled') and not webview._libraries
    assert not backend.webviewAvailable
    window.setProperty('settingsTab',11);window.setProperty('page','settings');QTest.qWait(150)
    assert find('openLocalCapabilities').isVisible()
    with patch.object(cli_path, 'configure_path') as configure:
        button = find('configureUmekoCliPath')
        assert button.isEnabled()
        click('configureUmekoCliPath')
        configure.assert_called_once_with(launcher)
        assert window.property('notification') == '已配置 CLI 到 PATH，请关闭并重新打开终端。'
    window.grabWindow().save(str(output/'cli-path.png'))
    assert find('desktopCoworkEnabled').property('checked')
    # Settings collapses the project sidebar until the user explicitly opens it.
    window.toggleSidebar()
    wait(lambda: find('openCoworkButton').isVisible(), 'Settings sidebar did not expand')
    assert not find('desktopWorkbenchEnabled').property('checked')
    click('desktopWorkbenchEnabled')
    assert Store(store.directory).data['desktop']['workbenchEnabled'] is True
    assert find('openWorkbenchButton').isVisible()
    click('desktopWorkbenchEnabled')
    assert not find('openWorkbenchButton').isVisible()
    assert find('openCoworkButton').isVisible()
    assert find('teamCollaborationSettings') is None
    assert find('desktopRemoteWorkspaceEnabled').property('checked')
    assert find('remoteEngineStartupHint').isVisible()
    assert find('teamRole_planningModelPicker') is None
    assert find('remoteEnvironmentHostInput').isVisible()
    host = find('remoteEnvironmentHostInput')
    port = find('remoteEnvironmentPortInput')
    add = find('remoteEnvironmentAddButton')
    assert port.isVisible() and port.property('placeholderText') == '22'
    # Direct calls must also fail before auto-detection, explicit save or authenticated retry.
    rejected = {}
    def remember_result(req_id, result):
        rejected[req_id] = result
    backend.remoteAddHostFinished.connect(remember_result)
    with patch.object(backend, '_start_remote_op') as probe:
        invalid_ids = [
            backend.addRemoteEnvironment('', '127.0.0.1', ''),
            backend.addRemoteEnvironment('', '127.0.0.1:2222', 'linux'),
            backend.addRemoteEnvironmentWithAuth('', 'dev@host', '', {'mode': 'key'}),
        ]
        probe.assert_not_called()
        wait(lambda: all(key in rejected for key in invalid_ids), 'Missing SSH validation result')
        assert all(not rejected[key]['ok'] for key in invalid_ids) and not backend.remoteEnvironments
        assert 'alice@127.0.0.1' in rejected[invalid_ids[1]]['error']
    backend.remoteAddHostFinished.disconnect(remember_result)
    for invalid in ('127.0.0.1', 'dev@localhost', 'dev@127.0.0.256', 'dev@127.0.0.1:2222'):
        host.setProperty('text', invalid)
        assert not add.isEnabled() and find('remoteEnvironmentActionError').isVisible()
        assert not port.property('endpoint')
    host.setProperty('text', 'dev@127.0.0.1')
    port.setProperty('text', '65536')
    assert not add.isEnabled() and find('remoteEnvironmentActionError').isVisible()
    port.setProperty('text', '2222')
    assert add.isEnabled() and port.property('endpoint') == 'dev@127.0.0.1:2222'
    find('remoteEnvironmentPlatformInput').setProperty('currentIndex', 1)
    click('remoteEnvironmentAddButton')
    wait(lambda: bool(backend.remoteEnvironments), 'Remote environment was not added')
    saved = Store(store.directory).data['remoteEnvironments'][0]
    assert saved['host'] == 'dev@127.0.0.1:2222' and saved['platform'] == 'linux'
    assert not port.property('text') and not host.property('text')
    backend.removeRemoteEnvironment(saved['name'])
    click('desktopCoworkEnabled')
    assert not find('openCoworkButton').isVisible()
    assert Store(store.directory).data['desktop']['coworkEnabled'] is False
    click('desktopCoworkEnabled')
    assert find('openCoworkButton').isVisible()
    assert find('coworkSidebarExperimentalBadge') is None
    window.toggleSidebar()
    click('desktopRemoteWorkspaceEnabled')
    assert find('remoteEnvironmentHostInput') is None
    assert not find('remoteEngineStartupHint').isVisible()
    assert Store(store.directory).data['desktop']['remoteWorkspaceEnabled'] is False
    click('desktopRemoteWorkspaceEnabled')
    assert find('remoteEnvironmentHostInput').isVisible()
    assert find('remoteEngineStartupHint').isVisible()
    assert Store(store.directory).data['desktop']['remoteWorkspaceEnabled'] is True
    window.setProperty('settingsTab',4);QTest.qWait(150)
    assert (find('desktopGitBashSettings') is not None) == (sys.platform == 'win32')
    if sys.platform == 'win32':
        assert find('desktopGitBashSettings').isVisible()
        assert find('desktopPowerShellEnabled').property('checked')
        click('desktopPowerShellEnabled')
        assert not Store(store.directory).data['desktop']['powerShellEnabled']
        assert backend.windowsSandbox.policy()['powerShellEnabled'] is False
        click('desktopPowerShellEnabled')
        assert Store(store.directory).data['desktop']['powerShellEnabled']
        find('preferGitBash').setProperty('checked', True)
        git_path = find_git_bash()
        assert git_path, 'Install Git for Windows to run the Windows shell settings smoke'
        find('gitBashPath').setProperty('text', git_path)
        assert 'https://git-scm.com/install/windows' in find('desktopGitBashDownload').property('text')
        click('checkGitBash')
        wait(lambda:git_path in find('checkGitBashResult').property('text'), 'Git Bash check did not display its result')
        click('saveGitBashSettings')
        desktop = Store(store.directory).data['desktop']
        assert desktop['preferGitBash'] and desktop['gitBashPath'] == git_path
        assert backend.saveDesktopSettings(json.dumps({'preferGitBash': False, 'gitBashPath': ''}))
    retention = find('desktopBackgroundJobLogRetention')
    assert retention.property('displayText') == '24 小时'
    click('desktopBackgroundJobLogRetention')
    QTest.keyClick(window, Qt.Key_End); QTest.keyClick(window, Qt.Key_Return); QTest.qWait(100)
    assert retention.property('displayText') == '1 小时'
    assert Store(store.directory).data['desktop']['backgroundJobLogRetentionHours'] == 1
    window.grabWindow().save(str(output/'background-job-retention.png'))
    click('desktopBackgroundJobLogRetention')
    QTest.keyClick(window, Qt.Key_Home); QTest.keyClick(window, Qt.Key_Return); QTest.qWait(100)
    assert retention.property('displayText') == '24 小时'
    assert Store(store.directory).data['desktop']['backgroundJobLogRetentionHours'] == 24
    window.setProperty('settingsTab',10);QTest.qWait(150)
    assert not find('desktopAutoOpenSubmissions').property('checked')
    assert find('desktopChatWidthHints').property('checked')
    window.setProperty('settingsTab',12);QTest.qWait(150)
    click('voiceShortcutButton')
    hint = find('voiceShortcutHint')
    scale = backend.fontScale
    for key, modifiers, action in (
        (Qt.Key_F2, Qt.NoModifier, '重命名会话'),
        (Qt.Key_Comma, Qt.ControlModifier, '打开设置'),
        (Qt.Key_Semicolon, Qt.ControlModifier, '侧边聊天'),
        (Qt.Key_Equal, Qt.ControlModifier, '放大字体'),
    ):
        QTest.keyClick(window, key, modifiers)
        assert action in hint.property('text'), hint.property('text')
        assert backend.fontScale == scale and window.property('settingsTab') == 12
    assert Store(store.directory).data['desktop']['voiceInputShortcut'] == 'RightAlt'
    QTest.keyClick(window, Qt.Key_Slash, Qt.ControlModifier)
    wait(lambda: find('voiceShortcutButton').property('text') == 'Ctrl+/', 'Punctuation chord was not recorded')
    assert Store(store.directory).data['desktop']['voiceInputShortcut'] == 'Ctrl+/'
    click('voiceShortcutButton')
    QTest.keyClick(window, Qt.Key_F8)
    wait(lambda: find('voiceShortcutButton').property('text') == 'F8', 'Shortcut was not updated')
    assert Store(store.directory).data['desktop']['voiceInputShortcut'] == 'F8'
    click('voiceShortcutButton')
    assert find('voiceShortcutReset').isVisible()
    click('voiceShortcutReset')
    assert not find('voiceShortcutButton').property('recordingVoiceShortcut')
    assert Store(store.directory).data['desktop']['voiceInputShortcut'] == 'RightAlt'
    if sys.platform == 'win32':
        for down, up in ((Qt.Key_AltGr, Qt.Key_Alt), (Qt.Key_Alt, Qt.Key_AltGr), (Qt.Key_Alt, Qt.Key_Alt)):
            assert backend.saveDesktopSettings('{"voiceInputShortcut":"RightCtrl"}')
            click('voiceShortcutButton')
            app.sendEvent(window, QKeyEvent(QEvent.KeyPress, down, Qt.ControlModifier | Qt.AltModifier, 0xE038, 0x12, 0))
            assert find('voiceShortcutButton').property('text') == 'Right Alt'
            app.sendEvent(window, QKeyEvent(QEvent.KeyRelease, up, Qt.NoModifier, 0xE038, 0x12, 0))
            assert not find('voiceShortcutButton').property('recordingVoiceShortcut')
            assert Store(store.directory).data['desktop']['voiceInputShortcut'] == 'RightAlt'
    assert find('desktopQuickWake').property('checked')
    click('desktopQuickWake')
    assert not find('desktopQuickWake').property('checked')
    assert Store(store.directory).data['desktop']['quickWakeEnabled'] is False
    click('desktopQuickWake')
    assert Store(store.directory).data['desktop']['quickWakeEnabled'] is True
    window.setProperty('settingsTab',10);QTest.qWait(150)
    assert find('desktopWebDisplay').property('currentIndex')==1
    assert find('desktopGraphicsCompatibility') is None
    for language,scale in [('zh',1.0),('en',2.0)]:
        backend.setLanguage(language);backend.setFontScale(scale);QTest.qWait(150)
        combo=find('desktopWebDisplay');settings=find('umekoDesktopSettings')
        assert combo.property('currentIndex')==1 and combo.property('displayText')==('系统默认浏览器' if language=='zh' else 'System default browser')
        assert combo.width()>120 and combo.mapToItem(settings,combo.boundingRect().bottomRight()).x()<=settings.width()+1
        hints=find('desktopChatWidthHints')
        assert hints.isVisible() and hints.mapToItem(settings,hints.boundingRect().bottomRight()).x()<=settings.width()+1
        window.grabWindow().save(str(output/('settings-'+language+'.png')))
    backend.setLanguage('zh');backend.setFontScale(1.0);QTest.qWait(100)
    click('desktopWebDisplay');QTest.keyClick(window,Qt.Key_Home);QTest.keyClick(window,Qt.Key_Return);QTest.qWait(100)
    assert backend.config['desktop']['webDisplay']=='embedded' and find('desktopWebDisplay').property('currentIndex')==0
    assert not backend.webviewAvailable  # Re-enabling native initialization needs a restart.
    backend.saveDesktopSettings(json.dumps({'webDisplay':'external'}));QTest.qWait(50)
    assert find('desktopWebDisplay').property('currentIndex')==1
    click('desktopAutoOpenSubmissions')
    assert backend.config['desktop']['autoOpenSubmissions']
    click('desktopAutoOpenSubmissions')
    click('desktopChatWidthHints')
    assert not backend.config['desktop']['chatWidthHints']
    assert not Store(store.directory).data['desktop']['chatWidthHints']
    assert not find('chatWidthControls').property('hintsEnabled')
    click('desktopChatWidthHints')
    assert backend.config['desktop']['chatWidthHints'] and find('chatWidthControls').property('hintsEnabled')
    suggestions = find('desktopComposerSuggestions')
    assert suggestions.property('checked') and backend.desktopSettings['composerSuggestions']
    click('desktopComposerSuggestions')
    assert not suggestions.property('checked') and not Store(store.directory).data['desktop']['composerSuggestions']
    click('desktopComposerSuggestions')
    assert suggestions.property('checked') and backend.desktopSettings['composerSuggestions']
    collapse = find('desktopAutoCollapseProjectSessions')
    assert collapse.property('checked') and backend.desktopSettings['autoCollapseProjectSessions']
    click('desktopAutoCollapseProjectSessions')
    assert not collapse.property('checked') and not Store(store.directory).data['desktop']['autoCollapseProjectSessions']
    click('desktopAutoCollapseProjectSessions')
    assert collapse.property('checked') and backend.desktopSettings['autoCollapseProjectSessions']
    voice_button = find('desktopShowVoiceInputButton')
    assert voice_button.property('checked') and backend.desktopSettings['showVoiceInputButton']
    click('desktopShowVoiceInputButton')
    assert not voice_button.property('checked') and not Store(store.directory).data['desktop']['showVoiceInputButton']
    click('desktopShowVoiceInputButton')
    assert voice_button.property('checked') and backend.desktopSettings['showVoiceInputButton']
    window.setProperty('settingsTab', 0); QTest.qWait(100)
    multimodal_tab = find('settingsTab_13')
    providers_tab = find('settingsTab_0')
    local_tab = find('settingsTab_11')
    assert multimodal_tab.isVisible() and providers_tab.isVisible() and local_tab.isVisible()
    assert providers_tab.mapToScene(providers_tab.boundingRect().bottomLeft()).y() < multimodal_tab.mapToScene(multimodal_tab.boundingRect().topLeft()).y()
    assert multimodal_tab.mapToScene(multimodal_tab.boundingRect().bottomLeft()).y() < local_tab.mapToScene(local_tab.boundingRect().topLeft()).y()
    group = find('modelGroupSettingsEntry')
    assert group.isVisible()
    providers = find('commonProvidersSection')
    assert group.mapToScene(group.boundingRect().bottomLeft()).y() < providers.mapToScene(providers.boundingRect().topLeft()).y()
    window.setProperty('page','chat');QTest.qWait(100)
    pane=find('webPane');url='http://127.0.0.1:9876/preview'
    html=base/'page.html';html.write_text('<h1>Local page</h1>')
    note=base/'notes.md';note.write_text('# Notes')
    media=[{'kind':'web','url':url,'path':url,'title':'Web','presentation':'external'}, {'kind':'code','path':str(html)}, {'kind':'markdown','path':str(note)}]
    with patch('app.preferences.QDesktopServices.openUrl',return_value=True) as browser:
        submit(media);QTest.qWait(150)
        assert not pane.property('opened');browser.assert_not_called()
        js('previewChatWeb('+json.dumps({'url':url,'title':'Web'})+')')
        assert browser.call_count==1 and not pane.property('opened')
        js('previewChatDocument('+json.dumps({'path':str(html),'kind':'code'})+')')
        assert browser.call_count==2 and not pane.property('opened')
        backend.webRequested.emit(url,'Direct web delivery')
        assert browser.call_count==3 and not pane.property('opened')
        assert find('webSurfaceLoader').property('item') is None
        backend.saveDesktopSettings(json.dumps({'autoOpenSubmissions':True}))
        submit(media[:2]);QTest.qWait(100)
        assert browser.call_count==5 and not pane.property('opened')
        submit(media[2:]);wait(lambda:pane.property('opened') and pane.property('mode')=='document','Markdown did not open in native preview')
        wait(lambda:not backend.documentPreview.state.get('busy'),'Markdown did not finish loading')
        assert find('webSurfaceLoader').property('item') is None
    assert not warnings,'\n'.join(warnings)
    assert Store(store.directory).data['sessionMeta']['history-999']['draft']=='Preserved draft 999'
    print('DESKTOP_SETTINGS_UI_OK: persisted policy, Agent navigation, bilingual scaled settings, manual/automatic browser routing, local HTML and no embedded WebView')
finally:
    cli_availability.stop()
    backend.close()
    import shiboken6
    shiboken6.delete(engine);app.processEvents();temporary.cleanup()
