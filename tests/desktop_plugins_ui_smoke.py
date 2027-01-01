"""Actual QML plugin management, lazy tree, Git diff and pane exclusion."""
import os,sys,json,tempfile,subprocess,time
from unittest.mock import patch
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
work=tempfile.TemporaryDirectory(prefix='umeko-plugins-ui-');base=Path(work.name);workspace=base/'workspace';workspace.mkdir()
(workspace/'hello.md').write_text('# Plugin preview\n');(workspace/'example.py').write_text('print("hello")\n');(workspace/'folder').mkdir();(workspace/'delete-me.txt').write_text('temporary')
image_path=workspace/'示例 图片 #1.PNG'
image_path.write_bytes((ROOT/'app/icons/yanami-installer.png').read_bytes())
subprocess.run(['git','init','-q',str(workspace)],check=True)
(workspace/'baseline.py').write_text('print("initial")\n')
subprocess.run(['git','-C',str(workspace),'add','baseline.py'],check=True)
subprocess.run(['git','-C',str(workspace),'-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-q','-m','Initial fixture'],check=True)
os.environ.update(UMEKO_DATA_DIR=str(base/'profile'),PI_CODING_AGENT_DIR=str(base/'agent'),UMEKO_LANGUAGE='zh',QT_QPA_PLATFORM='offscreen',QT_QUICK_BACKEND='software')
from PySide6.QtCore import QUrl,Qt,QObject,QCoreApplication,QEvent,QMetaObject,QPoint,QPointF
from PySide6.QtGui import QKeyEvent,QWheelEvent
from PySide6.QtTest import QTest
from main import create_application
app,engine,backend=create_application();window=engine.rootObjects()[0];warnings=[]
engine.warnings.connect(lambda values:warnings.extend(x.toString() for x in values))
def find(name):
    stack=[window.contentItem()]
    while stack:
        item=stack.pop()
        if item.objectName()==name:return item
        if item.objectName() in ('webSurfaceLoader','htmlPreviewBrowser'):continue
        stack.extend(item.childItems())
    return window.findChild(QObject,name)
def wait(check,message):
    for _ in range(400):
        QTest.qWait(20)
        if check():return
    window.grabWindow().save(str(ROOT/'build/desktop-plugins-ui/failure.png'))
    print({name: ({p:str(find(name).property(p)) for p in ('visible','opened','mode','moving','source','width','height')} if find(name) else None) for name in ('webPane','desktopPluginSurfaceLoader','desktopPluginSurface','desktopPluginPageLoader','fileTreePluginPage')},flush=True)
    raise AssertionError(message+'\n'+str(backend.desktopPlugins.page)+'\n'+'\n'.join(warnings))
def click(name,button=Qt.LeftButton):
    # A ListView model can be populated before its visible delegates are
    # materialized on the next polish. Wait for the actual click target.
    wait(lambda:find(name) is not None,'Control did not appear: '+name)
    item=find(name)
    window.grabWindow();QTest.mouseClick(window,button,Qt.NoModifier,item.mapToScene(item.boundingRect().center()).toPoint());QTest.qWait(120)
def check_launcher_boundary():
    launcher=find('desktopPluginLauncher');chat=find('chatPage');composer=find('composer')
    corner=launcher.mapToScene(launcher.boundingRect().bottomRight());edge=chat.mapToScene(chat.boundingRect().bottomRight())
    assert edge.x()-corner.x()>=11 and abs(edge.y()-corner.y()-12)<2
    assert launcher.mapToScene(launcher.boundingRect().topLeft()).y()-composer.mapToScene(composer.boundingRect().bottomRight()).y()>=9
    if not launcher.property('docking'):
        target=composer.mapToScene(composer.boundingRect().bottomRight()).x() if launcher.property('docked') else edge.x()-12
        assert abs(target-corner.x())<2
out=ROOT/'build/desktop-plugins-ui';out.mkdir(parents=True,exist_ok=True)
try:
    window.resize(1560,1000);backend.setWorkspace(QUrl.fromLocalFile(str(workspace)).toString());QTest.qWait(250)
    window.setProperty('settingsTab',7);window.setProperty('page','settings');QTest.qWait(250)
    assert find('settingsTab_7').isVisible()
    assert find('openDesktopPluginsButton') is None
    assert find('desktopPluginsPage').isVisible()
    assert {row['id'] for row in backend.desktopPlugins.rows} == {
        'file-tree', 'git-viewer', 'desktop-pet', 'terminal', 'global-agents', 'pi-manager',
        'change-review', 'skill-manager', 'widget-market', 'system-prompt',
        'scheduled-tasks', 'side-chat', 'web-browser', 'im-bot',
    }
    assert backend.desktopPlugins.enabled('scheduled-tasks')
    assert backend.desktopPlugins.enabled('terminal')
    assert not backend.desktopPlugins.enabled('widget-market')
    assert 'scheduled-tasks' in backend.desktopPlugins.workers
    assert not backend.desktopPlugins.enabled('system-prompt')
    listing = find('desktopPluginInstalledList')
    assert listing.property('count') == len(backend.desktopPlugins.rows)
    assert find('settingsTab_7').property('text') == '插件'
    page = find('desktopPluginsPage')
    details = find('desktopPluginDetails')
    assert listing.mapToScene(QPointF(listing.width(), 0)).x() < details.mapToScene(QPointF()).x()
    assert listing.height() > details.height() * 0.75
    # Resizing or collapsing the list must leave the selected detail and editor intact.
    click('desktopPluginRow_skill-manager')
    assert not find('desktopPluginConfig').isVisible()
    click('desktopPluginConfigToggle')
    assert find('desktopPluginConfig').isVisible()
    original_width = details.width()
    handle = find('desktopPluginSplitHandle')
    start = handle.mapToScene(handle.boundingRect().center()).toPoint()
    end = start + QPoint(48, 0)
    QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, start)
    QTest.mouseMove(window, end, 80)
    QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, end)
    wait(lambda: details.width() < original_width - 15, 'Plugin split did not resize')
    click('desktopPluginListToggle')
    assert not listing.isVisible() and details.width() > original_width
    assert page.property('selectedId') == 'skill-manager' and find('desktopPluginConfig').isVisible()
    click('desktopPluginListToggle')
    assert listing.isVisible()
    click('desktopPluginCapabilities')
    assert find('desktopPluginPermissionList').isVisible()
    click('desktopPluginRow_file-tree')
    assert page.property('selectedId') == 'file-tree' and not find('desktopPluginConfig').isVisible()
    assert not find('desktopPluginPermissionList').isVisible()
    click('desktopPluginMore')
    assert find('desktopPluginIconCatalogButton').isVisible() and find('exportDesktopPluginSdkButton').isVisible()
    QTest.keyClick(window, Qt.Key_Escape)
    QTest.qWait(60)
    # Exercise both ends of the virtualized list, including disabled widgets.
    pending = {row['id'] for row in backend.desktopPlugins.rows}
    top = listing.property('originY')
    for y in (top, top + max(0, listing.property('contentHeight') - listing.height())):
        listing.setProperty('contentY', y)
        QTest.qWait(100)
        for identifier in pending.copy():
            icon = find('widgetListIcon_' + identifier)
            if icon and icon.findChild(QObject, 'widgetCustomImage').isVisible():
                pending.remove(identifier)
    assert not pending, f'Missing built-in Widget artwork: {pending}'
    listing.setProperty('contentY', top)
    search = find('desktopPluginSearch')
    search.setProperty('text', 'no matching plugin here')
    QTest.qWait(60)
    assert listing.property('count') == 0 and not find('desktopPluginGlobalSwitch').isVisible()
    click('clearDesktopPluginSearch')
    assert search.property('text') == '' and search.hasActiveFocus()
    QTest.keyClick(window, Qt.Key_Down)
    QTest.qWait(60)
    assert page.property('selectedId') == backend.desktopPlugins.rows[1]['id']
    search.setProperty('text', '版本管理')
    QTest.qWait(60)
    assert listing.property('count') == 1 and page.property('selectedId') == 'git-viewer'
    backend.setLanguage('en')
    assert find('settingsTab_7').property('text') == 'Plugins'
    search.setProperty('text','Version Control')
    wait(lambda:find('desktopPluginInstalledList').property('count')==1,'English Widget search did not find Version Control')
    backend.setLanguage('zh')
    search.setProperty('text','');QTest.qWait(50);window.grabWindow().save(str(out/'manager.png'))

    # A short window and large text used to let the outer Flickable hide the toolbar.
    listing = find('desktopPluginInstalledList')
    tall_list_height = listing.height()
    window.resize(1060, 700)
    backend.setFontScale(2)
    outer = find('settingsScroll').property('contentItem')
    toolbar = find('desktopPluginSearch')
    wait(lambda: 0 < listing.height() < tall_list_height and listing.property('contentHeight') > listing.height(),
         'Widget list did not overflow the resized viewport')
    page = find('desktopPluginsPage')
    assert page.mapToItem(outer, QPointF(0, page.height())).y() <= outer.height() + 1
    switch = find('desktopPluginGlobalSwitch')
    assert switch.mapToItem(details, QPointF(switch.width(), 0)).x() <= details.width() + 1
    toolbar_y = toolbar.mapToScene(QPointF()).y()
    list_y = listing.property('contentY')

    def wheel(item, delta):
        pos = item.mapToScene(item.boundingRect().center())
        event = QWheelEvent(pos, QPointF(window.mapToGlobal(pos.toPoint())), QPoint(),
                            QPoint(0, delta), Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
        event.setTimestamp(time.monotonic_ns() // 1_000_000)
        QTest.mouseMove(window, pos.toPoint())
        QCoreApplication.sendEvent(window, event)

    wheel(search, -1200)
    assert listing.property('contentY') == list_y
    wheel(listing, -1200)
    wait(lambda: listing.property('contentY') > list_y, 'Widget list did not scroll')
    wait(lambda: not listing.property('moving'), 'Widget list did not settle')
    QMetaObject.invokeMethod(listing, 'positionViewAtEnd')
    wait(lambda: listing.property('atYEnd'), 'Widget list did not reach the end')
    bottom_y = listing.property('contentY')
    wheel(listing, -1200)
    wait(lambda: listing.property('atYEnd') and not listing.property('moving'), 'Widget list did not settle at the end')
    assert abs(outer.property('contentY')) < 1 and toolbar.mapToScene(QPointF()).y() == toolbar_y
    wheel(listing, 1200)
    wait(lambda: listing.property('contentY') < bottom_y - 1, 'Widget list did not scroll back')
    window.setProperty('settingsTab', 3); QTest.qWait(100)
    assert outer.property('interactive'), 'Regular settings must be scrollable again'
    window.resize(1560, 1000)
    backend.setFontScale(1)
    manager=backend.desktopPlugins
    window.setProperty('page','chat');QTest.qWait(100)
    launcher=find('desktopPluginLauncher');assert launcher.isVisible()
    check_launcher_boundary()
    click('desktopPluginMenuButton')
    wait(lambda:find('desktopPluginSessionMenu').property('desiredOpen') and not find('desktopPluginSessionMenu').property('animating'),'Plugin menu did not open')
    assert find('desktopPluginQuickList').property('count')==10
    assert not manager.enabled('task-records')
    window.grabWindow().save(str(out/'quick-menu.png'))
    backend.setLanguage('en')
    widget_names = {'change-review':'Turn review', 'global-agents':'Super Agent', 'pi-manager':'Tools & MCP',
                    'file-tree':'File Manager', 'git-viewer':'Version Control', 'terminal':'Terminal', 'side-chat':'Side chat',
                    'web-browser':'Web browser'}
    for widget, expected in widget_names.items():
        entry = find('openDesktopPlugin_' + widget)
        assert entry is not None and entry.property('text') == expected, widget
    window.grabWindow().save(str(out/'quick-menu-en.png'))
    backend.setLanguage('zh')
    click('desktopPluginMenuButton')
    wait(lambda:not find('desktopPluginSessionMenu').property('visible'),'Second click did not close menu')
    click('desktopPluginRecentButton',Qt.RightButton)
    wait(lambda:find('desktopPluginSessionMenu').property('desiredOpen') and not find('desktopPluginSessionMenu').property('animating'),'Right click did not open menu')
    click('desktopPluginSettingsButton')
    wait(lambda:window.property('settingsTab')==7 and find('desktopPluginsPage') is not None and find('desktopPluginsPage').isVisible(),'Menu settings did not open Widgets plugin management')
    window.setProperty('page','chat');QTest.qWait(100)
    manager.setSessionEnabled('git-viewer',False)
    click('desktopPluginMenuButton')
    wait(lambda:not find('desktopPluginSessionMenu').property('animating'),'Filtered menu did not settle')
    assert find('desktopPluginQuickList').property('count')==9
    # Reorder the same delegates while the pointer is down, then retry normally.
    first, _, third = manager.sessionPlugins[:3]
    row = find('openDesktopPlugin_' + first['id'])
    point = row.mapToScene(row.boundingRect().center()).toPoint()
    QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, point)
    with patch.dict(manager.entries[first['id']], name=third['name']), \
            patch.dict(manager.entries[third['id']], name=first['name']):
        manager.changed.emit()
        assert row.objectName() == 'openDesktopPlugin_' + third['id']
        QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, point)
        assert not manager.page and find('desktopPluginSessionMenu').property('desiredOpen')
    manager.changed.emit()
    click('openDesktopPlugin_file-tree')
    assert manager.page['id'] == 'file-tree'
    wait(lambda:find('fileTreeEntries') is not None and find('fileTreeEntries').property('count')>=3,'Tree did not load')
    assert window.property('page')=='chat';assert find('webPane').property('mode')=='plugin'
    wait(lambda:not find('webPane').property('moving'),'Pane animation did not settle');window.grabWindow().save(str(out/'file-tree.png'))
    check_launcher_boundary()
    assert launcher.mapToScene(launcher.boundingRect().bottomRight()).x()<find('webPane').mapToScene(find('webPane').boundingRect().topLeft()).x()
    click('desktopPluginRecentButton')
    assert not manager.page
    for _ in range(12):QTest.qWait(20);check_launcher_boundary()
    wait(lambda:not find('webPane').property('opened') and not find('webPane').property('moving'),'Second click did not close widget')
    click('desktopPluginRecentButton')
    for _ in range(12):QTest.qWait(20);check_launcher_boundary()
    wait(lambda:find('fileTreeEntries') is not None and find('fileTreeEntries').property('count')>=3 and not find('webPane').property('moving'),'Widget did not reopen')
    window.resize(1420,920);QTest.qWait(150);check_launcher_boundary()
    backend.setFontScale(1.5)
    wait(lambda:not launcher.property('docking'),'Launcher docking did not settle')
    assert launcher.property('docked');check_launcher_boundary()
    window.grabWindow().save(str(out/'docked-launcher.png'))
    backend.setFontScale(1.0);QTest.qWait(100)
    window.grabWindow().save(str(out/'chat-boundary-launcher.png'))
    attachments_before=len(backend._view.attachments)
    click('fileTreeRow_hello.md')
    assert len(backend._view.attachments)==attachments_before,'Single click attached a file'
    file_row=find('fileTreeRow_hello.md')
    QTest.mouseDClick(window,Qt.LeftButton,Qt.NoModifier,file_row.mapToScene(file_row.boundingRect().center()).toPoint())
    wait(lambda:any(row.get('name')=='hello.md' for row in backend._view.attachments),'Double click did not attach file')
    assert manager.page.get('id')=='file-tree' and find('webPane').property('mode')=='plugin'
    source_worker=manager.workers['file-tree'];source_page=find('fileTreePluginPage')
    assert find('fileTreeDoubleClickAction').property('currentIndex')==2
    click('fileTreeRow_folder')
    def choose_action(index,expected):
        click('fileTreeDoubleClickAction')
        QTest.keyClick(window,Qt.Key_Home)
        for _ in range(index):QTest.keyClick(window,Qt.Key_Down)
        QTest.keyClick(window,Qt.Key_Return)
        wait(lambda:manager.page.get('config',{}).get('doubleClickAction')==expected and not manager.busy,'Double-click setting did not save')
        assert find('fileTreePluginPage') is source_page and manager.workers['file-tree'] is source_worker
        assert source_page.property('expanded').toVariant()['folder']
    choose_action(1,'open')
    with patch.object(backend,'openChatboxPath') as external:
        file_row=find('fileTreeRow_hello.md')
        QTest.mouseDClick(window,Qt.LeftButton,Qt.NoModifier,file_row.mapToScene(file_row.boundingRect().center()).toPoint())
        wait(lambda:external.called,'Default-app action did not reach system file handler')
        external.assert_called_once_with(str(workspace/'hello.md'),False)
    choose_action(0,'preview')
    attachments_before=len(backend._view.attachments)
    def check_image_preview():
        wait(lambda:find('imagePreview').property('opened') and find('imagePreviewPicture').property('implicitWidth')>0,'File manager image preview did not load')
        assert Path(find('imagePreviewPicture').property('source').toLocalFile())==image_path
        assert find('webPane').property('mode')=='plugin' and len(backend._view.attachments)==attachments_before
        click('closeImagePreview')
        wait(lambda:not find('imagePreview').property('visible'),'Could not close image preview')
        assert find('fileTreePluginPage') is source_page and source_page.property('expanded').toVariant()['folder']
    image_row=find('fileTreeRow_'+image_path.name)
    QTest.mouseDClick(window,Qt.LeftButton,Qt.NoModifier,image_row.mapToScene(image_row.boundingRect().center()).toPoint())
    check_image_preview()
    click('fileTreeRow_'+image_path.name,Qt.RightButton)
    click('fileManagerPreview')
    check_image_preview()
    # A server image read into the preview cache: the viewer names the server
    # file, its menu copies the server path, and a cut copy never opens.
    from app import remote_previews
    from PySide6.QtGui import QGuiApplication
    server_image='/home/umeko-dev/proj/plot.png';server_display='dev-linux:'+server_image
    server_remote={'environment':'dev-linux','host':'dev-linux','platform':'linux','remotePath':'/home/umeko-dev/proj'}
    cache_copy=base/'profile'/'cache'/'remote-previews'/'0123456789abcdef'/'plot.png'
    cache_copy.parent.mkdir(parents=True,exist_ok=True);cache_copy.write_bytes(image_path.read_bytes())
    remote_previews.remember(cache_copy,server_remote,server_image,display=server_display,truncated=False,size=cache_copy.stat().st_size)
    backend.widgetDocumentRequested.emit(str(cache_copy),'plot.png','file','file-tree')
    wait(lambda:find('imagePreview').property('opened') and find('imagePreviewPicture').property('implicitWidth')>0,'Remote image preview did not load')
    wait(lambda:any(str(o.property('text') or '').startswith(server_display+'  ·  ') for o in window.findChildren(QObject)),'Remote image preview does not name the server file')
    click('imagePreviewPan',Qt.RightButton)
    click('copyChatbox_imagePreview')
    wait(lambda:QGuiApplication.clipboard().text()==server_image,'Copy path did not copy the server path')
    click('closeImagePreview')
    wait(lambda:not find('imagePreview').property('visible'),'Could not close remote image preview')
    remote_previews.remember(cache_copy,server_remote,server_image,display=server_display,truncated=True,size=11*1024*1024)
    backend.widgetDocumentRequested.emit(str(cache_copy),'plot.png','file','file-tree')
    wait(lambda:window.property('notification')==remote_previews.TRUNCATED_IMAGE_TEXT,'Cut remote image gave no message')
    assert not find('imagePreview').property('visible'),'A cut remote image reached the image viewer'
    # A server text file read into the preview cache, in the new WebPane (#477, b3225351):
    # the path bar names the server file, "Open full file" downloads the server file and
    # its notice stays up for the whole download, and a newer copy of the same server
    # file updates the preview, the path bar and the cut note in place.
    import threading
    from app import remote_open
    server_note='/home/umeko-dev/proj/logs/server.log';note_display='dev-linux:'+server_note
    note_copy=base/'profile'/'cache'/'remote-previews'/'fedcba9876543210'/'server.log'
    note_copy.parent.mkdir(parents=True,exist_ok=True);note_copy.write_text('first server line\n',encoding='utf-8')
    remote_previews.remember(note_copy,server_remote,server_note,display=note_display,truncated=False,size=18)
    backend.widgetDocumentRequested.emit(str(note_copy),'server.log','file','file-tree')
    wait(lambda:find('webPane').property('mode')=='document' and not backend.documentPreview.state.get('busy'),'Remote text preview did not open')
    assert find('documentPreviewPath').property('text')==note_display,find('documentPreviewPath').property('text')
    assert not find('documentPreviewTruncated').property('visible')
    first_bytes=backend.documentPreview.state.get('bytes')
    newer=note_copy.with_name('server.log.new');newer.write_text('first server line\n'+'more\n'*4000,encoding='utf-8')
    os.replace(newer,note_copy)
    remote_previews.remember(note_copy,server_remote,server_note,display=note_display,truncated=True,size=64*1024*1024)
    backend.widgetDocumentRequested.emit(str(note_copy),'server.log','file','file-tree')
    wait(lambda:backend.documentPreview.state.get('bytes')!=first_bytes and not backend.documentPreview.state.get('busy'),'Newer server copy did not update the preview in place')
    wait(lambda:find('documentPreviewTruncated').property('visible'),'Cut note did not follow the newer server copy')
    assert find('documentPreviewPath').property('text')==note_display and find('webPane').property('mode')=='document'
    toast_timer=window.findChild(QObject,'toastTimer');toast_timer.setProperty('interval',40)
    release=threading.Event();downloads=[]
    def slow_download(remote,path,*a,**k):
        downloads.append((remote['environment'],path));release.wait(20)
        return {'ok':False,'error':'link closed'} if len(downloads)>1 else {'ok':True,'localPath':str(note_copy)}
    with patch.object(backend._workspace_executor,'download_server_file',side_effect=slow_download),patch.object(remote_open.QDesktopServices,'openUrl',return_value=True) as opened:
        click('openDocumentFileButton')
        wait(lambda:downloads==[('dev-linux',server_note)],'Open full file did not download the server file')
        assert window.property('notification')==remote_open.DOWNLOADING_TEXT,window.property('notification')
        QTest.qWait(400)  # ten toast intervals
        assert window.property('notification')==remote_open.DOWNLOADING_TEXT,'Download notice vanished during the download'
        release.set()
        wait(lambda:opened.called and window.property('notification')==remote_open.COPY_NOTICE,'Downloaded copy did not open with the copy notice')
        release.clear()
        click('openDocumentFileButton')
        wait(lambda:len(downloads)==2,'Second download did not start')
        QTest.qWait(400)
        assert window.property('notification')==remote_open.DOWNLOADING_TEXT,'Download notice vanished during the second download'
        release.set()
        wait(lambda:window.property('notification').startswith(remote_open.FAILED_TEXT),'Failed download did not replace its notice')
        QTest.qWait(200)
        assert window.property('notification')=='','Failure notice did not time out'
    toast_timer.setProperty('interval',4200)
    file_row=find('fileTreeRow_hello.md')
    QTest.mouseDClick(window,Qt.LeftButton,Qt.NoModifier,file_row.mapToScene(file_row.boundingRect().center()).toPoint())
    wait(lambda:find('webPane').property('mode')=='document' and not find('webPane').property('moving'),'Double-click preview did not open')
    assert len(backend._view.attachments)==attachments_before
    click('backDocumentPreviewButton')
    wait(lambda:find('webPane').property('mode')=='plugin' and not find('webPane').property('moving'),'Could not return to file manager')
    assert find('fileTreePluginPage') is source_page
    manager.closePage();assert manager.openPage('file-tree')
    wait(lambda:find('fileTreeDoubleClickAction') is not None and find('fileTreeEntries').property('count')>=3,'File manager did not reopen after config save')
    assert find('fileTreeDoubleClickAction').property('currentIndex')==0
    source_worker=manager.workers['file-tree'];source_page=find('fileTreePluginPage')
    click('fileTreeRow_folder')
    choose_action(2,'attach')
    for language,scale in [('en',2.0),('zh',1.0)]:
        backend.setLanguage(language);backend.setFontScale(scale);QTest.qWait(150)
        assert find('webPaneTitle').property('text') == ('File Manager' if language == 'en' else '文件管理器')
        choice=find('fileTreeDoubleClickAction');page=find('fileTreePluginPage')
        assert choice.property('currentIndex')==2
        assert choice.isVisible() and choice.width()>50
        assert choice.mapToItem(page,choice.boundingRect().bottomRight()).x()<=page.width()+1
        window.grabWindow().save(str(out/('file-tree-actions-'+language+'.png')))
    click('fileTreeRow_hello.md',Qt.RightButton)
    wait(lambda:find('fileManagerContextMenu').property('visible'),'File manager menu did not open')
    window.grabWindow().save(str(out/'file-manager-context-menu.png'))
    click('fileManagerCopy')
    wait(lambda:bool(app.clipboard().mimeData().urls()) and Path(app.clipboard().mimeData().urls()[0].toLocalFile()).resolve()==(workspace/'hello.md').resolve(),'Copy did not put a file on the clipboard')
    click('fileTreeRow_hello.md',Qt.RightButton);click('fileManagerRename')
    wait(lambda:find('fileManagerRenameField') is not None and find('fileManagerRenameField').property('activeFocus'),'Inline rename did not activate')
    assert find('fileManagerRenameDialog') is None
    assert find('fileManagerRenameField').property('selectedText')=='hello'
    QTest.keyClick(window,Qt.Key_Escape)
    wait(lambda:(workspace/'hello.md').exists() and find('fileManagerRenameField') is None,'Escape did not cancel inline rename')
    click('fileTreeRow_hello.md',Qt.RightButton);click('fileManagerRename')
    wait(lambda:find('fileManagerRenameField') is not None and find('fileManagerRenameField').property('activeFocus'),'Inline rename did not reopen')
    QTest.keyClick(window,Qt.Key_A,Qt.ControlModifier);QCoreApplication.sendEvent(window,QKeyEvent(QEvent.KeyPress,0,Qt.NoModifier,'renamed.md'));QTest.keyClick(window,Qt.Key_Return)
    wait(lambda:(workspace/'renamed.md').exists() and find('fileTreeRow_renamed.md') is not None,'File was not renamed')
    click('fileTreeRow_delete-me.txt',Qt.RightButton);click('fileManagerDelete')
    wait(lambda:find('fileManagerDeleteDialog').property('visible'),'Delete confirmation did not open')
    assert (workspace/'delete-me.txt').exists()
    click('fileManagerDeleteConfirm');wait(lambda:not (workspace/'delete-me.txt').exists(),'Confirmed file was not deleted')
    source_worker=manager.workers['file-tree'];source_page=find('fileTreePluginPage')
    click('fileTreeRow_renamed.md',Qt.RightButton);click('fileManagerPreview')
    wait(lambda:find('webPane').property('mode')=='document','File did not open in document preview')
    assert manager.page.get('id')=='file-tree' and set(manager.workers)=={'desktop-pet','global-agents','scheduled-tasks','terminal','change-review','file-tree'}
    assert manager.workers['file-tree'] is source_worker
    click('backDocumentPreviewButton')
    wait(lambda:find('webPane').property('mode')=='plugin' and find('fileTreeEntries') is not None,'Preview Back did not return to its Widget')
    assert find('fileTreePluginPage') is source_page and manager.workers['file-tree'] is source_worker
    manager.setSessionEnabled('git-viewer',True)
    assert manager.openPage('git-viewer')
    wait(lambda:find('gitChangesList') is not None and find('gitChangesList').property('count')>=3,'Git changes did not load')
    wait(lambda:find('gitHistoryList') is not None and find('gitHistoryList').property('count')==1,'Real commit graph did not load')
    wait(lambda:not find('webPane').property('moving'),'Git pane animation did not settle');window.grabWindow().save(str(out/'git-viewer.png'))
    click('gitGraphToggle');QTest.qWait(100)
    assert abs(find('gitGraphSection').height()-22)<2
    assert find('gitChangesSection').height()>find('gitViewerPluginPage').height()*.8
    click('gitChangesToggle');QTest.qWait(100)
    assert abs(find('gitChangesSection').height()-22)<2 and abs(find('gitGraphSection').height()-22)<2
    assert find('gitGraphSection').y()-find('gitChangesSection').y()<28
    window.grabWindow().save(str(out/'both-sections-collapsed.png'))
    click('gitGraphToggle');QTest.qWait(100)
    assert find('gitGraphSection').height()>find('gitViewerPluginPage').height()*.8
    click('gitChangesToggle');QTest.qWait(100)
    click('gitBranchButton')
    wait(lambda:find('gitBranchPicker').property('visible') and find('gitBranchList').property('count')>=4,'Branch picker did not populate')
    pickerLeft=find('gitBranchSearch').mapToScene(find('gitBranchSearch').boundingRect().topLeft()).x()
    widgetLeft=find('gitViewerPluginPage').mapToScene(find('gitViewerPluginPage').boundingRect().topLeft()).x()
    assert pickerLeft>=widgetLeft and find('gitBranchPicker').property('width')<=find('gitViewerPluginPage').width()
    window.grabWindow().save(str(out/'branch-picker.png'))
    click('gitBranchAction_create')
    wait(lambda:find('gitCreateBranchDialog').property('visible'),'Create branch prompt did not open')
    find('gitNewBranchName').setProperty('text','ui-preview-branch');click('gitCreateBranchConfirm')
    wait(lambda:find('gitViewerPluginPage').property('branch')=='ui-preview-branch','Branch was not created and checked out')
    click('gitChange_untracked_example.py',Qt.RightButton)
    wait(lambda:find('gitFileContextMenu').property('visible'),'File context menu did not open')
    window.grabWindow().save(str(out/'git-file-context-menu.png'))
    click('gitContextAttach');wait(lambda:any(row.get('name')=='example.py' for row in backend._view.attachments),'File was not attached to chat')
    click('gitChange_untracked_example.py',Qt.RightButton);click('gitContextExplorer')
    wait(lambda:find('fileTreePluginPage') is not None and find('fileTreePluginPage').property('selectedPath')=='example.py','Explorer did not select requested file')
    assert manager.openPage('git-viewer')
    wait(lambda:find('gitChangesList') is not None and find('gitChangesList').property('count')>=3,'Git changes did not reload')
    click('gitChange_untracked_example.py')
    wait(lambda:find('gitDiffText') is not None and 'hello' in find('gitDiffText').property('text'),'Git diff did not open')
    window.grabWindow().save(str(out/'git-diff.png'))
    # One selectable document, but colors must follow the visible hunk.
    diff = find('gitDiffText')
    find('gitViewerPluginPage').setProperty('diff', '+added a line to the file\n' * 3000 + '-last line')
    doc = diff.property('textDocument').textDocument()
    wait(lambda:doc.blockCount()==3001 and doc.begin().layout().formats(), 'No colors at start of large diff')
    diff.setProperty('cursorPosition', doc.characterCount()-1)
    wait(lambda:doc.lastBlock().layout().formats(), 'No colors at end of large diff')
    assert not doc.begin().layout().formats()
    backend.setLanguage('en')
    assert find('webPaneTitle').property('text') == 'Version Control'
    assert manager.openPage('global-agents')
    wait(lambda:(heading := find('webPaneTitle')) and heading.isVisible()
         and heading.property('text') == 'Super Agent' and (tab := find('globalSubagentsTabButton')) and tab.property('text') == 'Agents','Super Agent heading did not localize')
    assert find('agentBusRequestsTabButton') is None
    wait(lambda:(button := find('groupChatTabButton')) and button.property('text') == 'Group chat',
         'Group chat tab did not localize')
    backend.setLanguage('zh')
    wait(lambda:find('webPaneTitle').property('text') == '全局智能体' and find('globalSubagentsTabButton').property('text') == '智能体',
         'Super Agent heading did not follow the language switch')
    window.setProperty('page','settings');QTest.qWait(200);assert not manager.page;assert not find('webPane').property('opened')
    window.setProperty('page','chat');assert manager.openPage('file-tree');QTest.qWait(200);backend.newSession();QTest.qWait(250);assert not manager.page and set(manager.workers)=={'desktop-pet','global-agents','scheduled-tasks','terminal','change-review'}
    manager.setSessionEnabled('file-tree',False);manager.setSessionEnabled('git-viewer',False);manager.setEnabled('global-agents',False);manager.setSessionEnabled('pi-manager',False);manager.setSessionEnabled('skill-manager',False);manager.setSessionEnabled('widget-market',False);manager.setSessionEnabled('task-records',False)
    manager.setEnabled('scheduled-tasks',False)
    manager.setEnabled('terminal',False)
    manager.setEnabled('change-review',False)
    manager.setSessionEnabled('side-chat',False)
    manager.setSessionEnabled('web-browser',False)
    click('desktopPluginMenuButton')
    wait(lambda:find('desktopPluginSessionMenu').property('desiredOpen') and not find('desktopPluginSessionMenu').property('animating'),'Empty plugin menu did not open')
    assert find('desktopPluginQuickList').property('count')==0
    click('desktopPluginSettingsButton')
    wait(lambda:find('desktopPluginsPage').isVisible(),'Empty menu lost the settings entry')
    assert not warnings,warnings
    print('DESKTOP_PLUGINS_UI_OK: Agent subpage, chat-boundary launcher, toggle, file attach/copy/rename/delete, branch picker/create, exact section collapse, Git context actions and explorer selection, session cleanup',flush=True)
finally:
    app.clipboard().clear()
    backend.close();window.hide()
    import shiboken6;shiboken6.delete(engine)
    work.cleanup()
