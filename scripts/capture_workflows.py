"""Additional real QML views with isolated, bilingual tutorial fixtures."""
import json
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QObject, QPointF, Qt
from PySide6.QtQml import QQmlProperty
from PySide6.QtTest import QTest


def capture_workflows(backend, window, workspace, local, capture, find, wait_for, settings, chat):
    def visible(name):
        item = find(name, True)
        return item is not None and item.isVisible()

    # Restore the example thread even when the main capture has visited a subagent.
    record = backend._view
    record.messages = [
        {'role': 'user', 'text': local(
            '把网页版和移动版的发布说明放在两个标签页里，帮我对照这次更新。',
            'Open the web and mobile release notes in separate tabs and compare the changes.')},
        {'role': 'assistant', 'stopReason': 'stop', 'text': local(
            '两个版本都增加了离线草稿。网页端还支持批量导出，移动端新增了扫码导入。\n\n'
            '| 功能 | 网页端 | 移动端 |\n| --- | --- | --- |\n| 离线草稿 | 支持 | 支持 |\n'
            '| 批量导出 | 支持 | 暂无 |\n| 扫码导入 | 暂无 | 支持 |\n\n'
            '两份说明都没提到旧草稿能否自动迁移。上线前建议先用测试账号验证。',
            'Both versions add offline drafts. The web app also adds batch export and the mobile app adds QR import.\n\n'
            '| Feature | Web | Mobile |\n| --- | --- | --- |\n| Offline drafts | Yes | Yes |\n'
            '| Batch export | Yes | No |\n| QR import | No | Yes |\n\n'
            'Neither page says whether older drafts migrate automatically. Try a test account before rollout.')}]
    record.title = local('对比两个版本', 'Compare release notes')
    backend._sessions[0]['title'] = record.title
    backend.chatChanged.emit()
    backend.viewChanged.emit()
    pane, browser = find('webPane'), find('webBrowser')
    pane.openBrowser()
    # The two sample tabs stay in the background. Only the new tab is selected,
    # so no WebView requests a URL and no private browser profile is needed.
    browser.addTab('https://example.org/web', local('网页端更新', 'Web release notes'), None)
    browser.addTab('https://example.org/mobile', local('移动端更新', 'Mobile release notes'), None)
    browser.addTab('', '', None)
    QTest.qWait(550)
    # Render the standard popup in the same offscreen surface as the window.
    menu = window.findChild(QObject, 'webTabMenu')
    if not QQmlProperty.write(menu, 'popupType', 0):
        raise RuntimeError('Unable to capture the tab menu')
    tab = find('webTab_1')
    pos = tab.mapToScene(QPointF(tab.width() / 2, tab.height() / 2)).toPoint()
    QTest.mouseClick(window, Qt.RightButton, Qt.NoModifier, pos)
    capture('browser')
    menu.close()
    chat()

    settings(16)
    capture('computer-use')
    settings(14)
    capture('memory')
    settings(13)
    capture('media')
    chat()
    # Show an unsubmitted documentation address, without discovering local aliases.
    from app.remote_network_screenshots import open_remote_picker
    with patch.object(backend, '_start_remote_op', return_value=''):
        picker = open_remote_picker(window)
        picker.openAddHostView()
        find('remotePickerAddHostInput').setProperty('text', 'alice@192.0.2.10')
        picker.setProperty('addAuthRequired', True)
        capture('remote')
        picker.close()
    settings(11)
    manager = backend.localCapabilities
    window.openLocalCapabilities('')
    wait_for(lambda: window.property('localCapabilitiesVisible') and manager.displayAssets,
             'The native capability catalog did not load')
    QTest.qWait(500)
    # Keep a temporary UUID out of the image. Only change the displayed path
    # while the dialog is idle. No downloads or migration operations are run.
    wait_for(lambda: not manager.busy, 'Waiting for the catalog to finish')
    with patch.object(manager, '_root', Path('D:/Umeko/Library')):
        manager.changed.emit()
        capture('capabilities')
    manager.changed.emit()
    window.findChild(QObject, 'localCapabilitiesDialog').close()
    wait_for(lambda: not window.property('localCapabilitiesVisible'), 'Close the capability catalog')
    chat()

    window.openCowork()
    wait_for(lambda: visible('coworkHome'), 'CoWork workbench')
    capture('cowork')
    def instance(key, name):
        error = backend.cowork.saveInstance('', key, name, str(workspace))
        if error:
            raise RuntimeError(error)
        wait_for(lambda: visible('coworkStarters') and pane.property('opened') and not pane.property('moving'),
                 'Open the ' + key + ' workspace')
        QTest.qWait(650)

    instance('briefing', local('产品与技术早报', 'Product and tech digest'))
    capture('briefing')

    # Match the native Database smoke test's offline catalog format. No installation,
    # model call, database process or analysis of the user's files takes place.
    paths = manager.paths
    def demo_paths(key, **kwargs):
        if key.startswith('data-qa-'):
            return {'engine': 'fixture', 'weights': 'fixture'}
        return paths(key, **kwargs)

    with patch.object(manager, 'paths', side_effect=demo_paths):
        manager.assetsChanged.emit()
        backend.database.changed.emit()
        instance('data', local('春季销售分析', 'Spring sales review'))
        wait_for(lambda: visible('databasePaneSessionSwitch'), 'Database Widget')
        db = backend.database
        def sheet(key, title):
            return dict(source_id=key, name=title, state='ready',
                        tables=[dict(name='Orders', row_count=120, columns=[dict(name='total', type='REAL')])])

        sessions = {
            db._key(backend._view, create=True): [sheet('sales', local('春季订单.xlsx', 'Spring orders.xlsx'))],
        }
        scopes = {
            db.workspaceScopeId: [sheet('stores', local('门店清单.csv', 'Stores.csv'))],
            'global': [sheet('catalog', local('商品目录.xlsx', 'Product catalog.xlsx'))],
        }
        db.daemon.home.mkdir(parents=True, exist_ok=True)
        (db.daemon.home / 'bridge.json').write_text(json.dumps({'scopes': scopes, 'sessions': sessions}), encoding='utf-8')
        db.changed.emit()
        db.sourcesChanged.emit()
        with patch.dict(db._disk, capabilities=['documents_v1']):
            db.changed.emit()
            capture('database')


def capture_channels(backend, window, local, capture, find, wait_for, settings, chat, catalog_dir):
    from app.pet_catalog import parse_catalog_v2

    chat()
    manager = backend.desktopPlugins
    manager.global_agents.handle('create', {'name': local('我的工作助手', 'My work assistant')})
    manager.setEnabled('im-bot', True)
    settings(9)
    wait_for(lambda: find('imBotPage', True) and find('imBotPage').property('selected') == 0,
             'Load the isolated IMBot panel')
    bot = find('imBotPage')
    # Do not start connections, generate pairing codes, or enter credentials.
    for channel in ('weixin', 'feishu', 'qqbot', 'custom'):
        bot.setProperty('channel', channel)
        wait_for(lambda: bot.property('channel') == channel, 'Select IM channel ' + channel)
        capture('im-' + channel)
    chat()
    manager.setEnabled('im-bot', False)
    settings(8)
    wait_for(lambda: find('petCompanionSettings', True), 'Load pet settings')
    capture('companion')
    catalog = parse_catalog_v2(catalog_dir / 'catalog.json')
    pet = manager.pet
    pet.recommendedCategories = catalog['categories']
    pet.recommendedCollections = catalog['collections']
    pet.recommendedCatalog = catalog['pets']
    pet.recommendedCharacters = catalog['mainCharacters']
    for row in catalog['pets']:
        preview = (catalog_dir / row['preview']).resolve(strict=True)
        pet.recommendedPreviews['pet:' + row['id']] = preview.as_uri()
    pet.skinCatalogChanged.emit()
    pet.openSkinCatalog('pet')
    wait_for(lambda: find('skinCatalogGrid', True) and find('skinCatalogGrid').property('count') > 0,
             'Display skin store entries')
    capture('skin-store')
    window.findChild(QObject, 'skinCatalogDialog').close()
    chat()
