"""Local capability navigation and scoped actions in a real QML window, without downloads."""
import os
import json
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch, Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
work = tempfile.TemporaryDirectory(prefix='umeko-library-')
os.environ.update(UMEKO_DATA_DIR=work.name, PI_CODING_AGENT_DIR=str(Path(work.name) / 'agent'),
                  UMEKO_LANGUAGE='zh', UMEKO_PET_TEST_MUTE='1', QT_QPA_PLATFORM='offscreen', QT_QUICK_BACKEND='software')
from PySide6.QtCore import Qt, QObject, QMetaObject
from PySide6.QtTest import QTest
from app.local_capabilities import LocalCapabilities
from main import create_application
from app.quotemem_service import SERVICE, ENGINE


COPY = {
    "Database 正在构建数据，完成后可删除。": "Database is building data. You can remove it once finished.",
    "Database 正在被相关对话使用，请先结束对应任务。": "Database is in use by an active conversation. Finish or stop that task first.",
    "长期记忆服务正在运行，请先在设置中关闭后再操作。": "Long-term memory is running. Turn it off in Settings first.",
    "长期记忆管理控制台正在打开，请稍后再操作。": "Long-term memory console is starting. Try again in a moment.",
    "正在使用语音输入，请先结束录音或识别。": "Voice input is active. Finish recording or transcription first.",
    "正在生成语音，完成后可操作。": "Speech generation is in progress. Try again once finished.",
    "正在克隆音色，完成后可操作。": "Voice cloning is in progress. Try again once finished.",
    "正在生成图片，完成后可操作。": "Image generation is in progress. Try again once finished.",
    "供应商正在登录或刷新，请稍后操作。": "The provider is signing in or refreshing. Try again shortly.",
    "正在释放本地能力，请稍后操作。": "Releasing local capability resources. Try again shortly.",
    "此能力正在使用，请等待调用结束或点击「停止能力占用」。": "This capability is in use. Wait for it to finish or click Stop.",
    "正在生成演示视频，完成后可删除。": "Presentation video is rendering. You can remove it once finished.",
    "正在识别文档，完成后可删除。": "Document OCR is running. You can remove it once finished.",
    "正在翻译 PDF，完成后可删除。": "PDF translation is running. You can remove it once finished.",
    "正在向远程主机上传引擎，完成后可删除。": "Uploading remote engine to the host. You can remove it once finished.",
    "内嵌网页预览组件已在当前运行中加载，删除后需重启应用生效。": "The embedded web preview component is loaded in this run. Restart the app after removing it.",
    "文件正在被当前任务使用，结束后可删除。": "Files are currently in use by an active task. Try deleting again once finished.",
    "组件已移除，部分被占用的旧文件将在稍后自动清理。": "Component removed. Some locked files will be cleaned up automatically later.",
    "配置已保存，运行中的任务结束后将使用新设置。": "Settings saved. Running tasks will keep their current setup; new settings apply on the next task.",
    "当前任务使用的本地能力或供应商已移除，请重新安装或在下一次任务中使用新配置。": "The local capability or provider used by this task has been removed. Reinstall it or run a new task with the updated settings.",
    "排队的删除目标版本或状态已变化，已取消旧删除请求。": "The queued removal target changed version or state, so the stale removal was cancelled.",
    "正在管理 Database 组件，请稍后再构建数据。": "Database components are currently being updated or removed. Try building data once finished."
}


def asset(name, capability, state='missing'):
    return dict(id=name, capability=capability, names=[name, name], state=state, version='1.0',
                kind='engines', source={'bytes': 1000}, paths={}, removable=False)


def find(name):
    stack = [window.contentItem()]
    while stack:
        item = stack.pop()
        if item.objectName() == name:
            return item
        stack.extend(item.childItems())
    raise AssertionError(name)


def click(name):
    item = find(name)
    assert item.isVisible() and item.isEnabled(), name
    pos = item.mapToScene(item.boundingRect().center()).toPoint()
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, pos)
    QTest.qWait(120)


with patch.object(LocalCapabilities, 'refresh', lambda self: None):
    app, engine, backend = create_application()
    window = engine.rootObjects()[0]
    manager = backend.localCapabilities
    warnings = []
    engine.warnings.connect(lambda items: warnings.extend(i.toString() for i in items))
    try:
        window.resize(1060, 700)
        assert not manager.rows
        window.openLocalCapabilities('speech-irodori-service')
        QTest.qWait(650)
        cold = window.findChild(QObject, 'localCapabilitiesDialog')
        assert cold.property('packageId') == 'speech-irodori-service'
        manager._rows['irodori-sakiko'] = dict(asset('irodori-sakiko', 'speech-irodori'), kind='weights')
        manager.changed.emit()
        manager.assetsChanged.emit()
        QTest.qWait(100)
        assert cold.property('packageId') == 'speech-irodori'
        assert cold.property('currentPackage').toVariant()['id'] == 'speech-irodori'
        cold.close()
        QTest.qWait(450)

        items = [
            asset('quotemem-service', 'quotemem', 'installed'),
            asset('qwen-vector', 'quotemem-embedding'), asset('local-engine', 'quotemem-embedding'),
            asset('quick-ocr-engine', 'quick-ocr'), asset('qwen-voice', 'speech-qwen3'),
            asset('image', 'image-q8'), asset('slides', 'html-slides', 'bundled'),
            asset('html-webview', 'html-preview', 'unsupported'), asset('server', 'remote-engine'),
            asset('unlisted', 'future-package'), asset('plugin', 'provider-package')]
        manager._rows = {r['id']: r for r in items}
        manager.changed.emit()
        manager.assetsChanged.emit()
        window.openLocalCapabilities('speech-input')
        QTest.qWait(650)
        pending = window.findChild(QObject, 'localCapabilitiesDialog')
        assert pending.property('packageId') == 'speech-input'
        manager._rows['input'] = asset('input', 'speech-input')
        manager.changed.emit()
        manager.assetsChanged.emit()
        QTest.qWait(100)
        assert pending.property('packageId') == 'speech-input'
        pending.close()
        QTest.qWait(450)
        del manager._rows['input']
        manager.changed.emit()
        manager.assetsChanged.emit()
        window.openLocalCapabilities('')
        QTest.qWait(650)
        dialog = window.findChild(QObject, 'localCapabilitiesDialog')
        browser = find('localCapabilityBrowser')
        results = find('localCapabilityPackages')
        search = find('localCapabilitySearch')
        assert dialog.property('opened') and results.property('count') == 8
        for key in ['all', 'ready', 'memory', 'documents', 'speech', 'image', 'presentation', 'tools', 'other']:
            icon = find('localCapabilityIcon_' + key)
            assert icon.property('lineStyle') and not icon.property('useColor'), key
        click('localCapabilityCategory_other')
        assert results.property('count') == 1 and find('localCapabilityPackage_future-package').isVisible()
        click('localCapabilityCategory_ready')
        assert results.property('count') == 2
        click('localCapabilitySearch')
        for key in [Qt.Key_Q, Qt.Key_W, Qt.Key_E, Qt.Key_N]:
            QTest.keyClick(window, key)
        QTest.qWait(150)
        assert browser.property('category') == 'all' and results.property('count') == 2
        click('localCapabilityCategory_memory')
        assert results.property('count') == 1
        click('localCapabilityPackage_quotemem-embedding')
        assert dialog.property('packageId') == 'quotemem-embedding'
        assert find('downloadLocalCapabilityPackage').isVisible()
        click('backLocalCapabilityPackages')
        assert search.property('text') == 'qwen' and browser.property('category') == 'memory'
        click('clearLocalCapabilitySearch')
        assert results.property('count') == 2
        click('localCapabilityCategory_all')
        results.setProperty('contentY', 180.0)
        QTest.qWait(160)
        offset = results.property('contentY')
        click('localCapabilityPackage_speech-qwen3')
        assert dialog.property('packageId') == 'speech-qwen3'
        click('backLocalCapabilityPackages')
        assert offset > 0 and abs(results.property('contentY') - offset) < 1
        for key, engine in [('irodori-sakiko', 'speech-irodori'), ('qwen3-tts-bangdream', 'speech-qwen3')]:
            manager._rows[key] = dict(asset(key, engine), kind='weights')
        manager.changed.emit()
        search.setProperty('text', '丰川祥子')
        QTest.qWait(160)
        assert results.property('count') == 2
        click('localCapabilityPackage_speech-irodori')
        assert find('downloadAsset_irodori-sakiko').isVisible()
        click('backLocalCapabilityPackages')
        search.setProperty('text', 'mujica_sakiko_tsuki')
        QTest.qWait(160)
        assert results.property('count') == 1
        click('localCapabilityPackage_speech-qwen3')
        assert find('downloadAsset_qwen3-tts-bangdream').isVisible()
        QTest.keyClick(window, Qt.Key_Escape)
        QTest.qWait(450)
        window.openLocalCapabilities('quotemem')
        QTest.qWait(560)
        assert dialog.property('packageId') == 'quotemem'
        click('backLocalCapabilityPackages')
        assert browser.property('category') == 'memory' and not search.property('text')
        assert find('moveLocalCapabilitiesRoot').isVisible()
        click('localCapabilityCategory_all')
        manager._rows['quick-ocr-engine']['state'] = 'installed'
        manager._rows['quick-ocr-engine']['version'] = '0.1.0'
        manager._request = Mock(side_effect=lambda root, op, **kw:
            {'latest': '0.6.5', 'updates': {}} if op == 'check-quotemem' else
            {'updates': {'quick-ocr-engine': {
                'version': '0.2.0', 'bytes': 2345, 'url': 'https://github.com/'}}})
        manager._catalog_snapshot = lambda root: None
        with patch('app.local_capabilities.system_proxy', return_value=''), \
                patch('app.quotemem_updates.system_proxy', return_value=''):
            click('checkLocalCapabilityUpdates')
            for _ in range(60):
                if not manager.busy:
                    break
                QTest.qWait(50)
        assert manager.updatesChecked and manager._rows['quick-ocr-engine']['version'] == '0.1.0'
        assert manager.quoteMemUpdate['latest'] == '0.6.5'
        click('localCapabilityCategory_updates')
        assert results.property('count') == 1
        click('localCapabilityPackage_quick-ocr')
        assert find('updateLocalCapabilityPackage').isVisible()
        assert not find('downloadLocalCapabilityPackage').isVisible()
        with patch.object(manager, 'enqueue') as enqueue:
            click('updateLocalCapabilityPackage')
            enqueue.assert_called_once_with('update', 'quick-ocr', '')
        with patch.object(manager, 'enqueue') as enqueue:
            click('updateLocalAsset_quick-ocr-engine')
            enqueue.assert_called_once_with('update', 'quick-ocr-engine', '')
        with patch.dict(manager.runtime_occupancy, {'quick-ocr': lambda _: 'ocr_running'}):
            manager.activityChanged.emit()
            for name in ('updateLocalCapabilityPackage', 'updateLocalAsset_quick-ocr-engine'):
                assert not find(name).isEnabled() and find(name).property('hint') == '正在识别文档，完成后可删除。'
        manager.activityChanged.emit()
        manager._download_active = 'quick-ocr-engine'
        manager.downloadsChanged.emit()
        QTest.qWait(100)
        assert not find('updateLocalCapabilityPackage').isEnabled()
        assert not find('updateLocalAsset_quick-ocr-engine').isEnabled()
        manager._download_active = ''
        manager.downloadsChanged.emit()
        # Newer desktop catalog, old local installation. The actions must coexist.
        manager._online = {}
        manager._rows['quick-ocr-engine'].update(
            state='missing', version='0.2.0', previousPaths={'0.1.0': {'engine': 'old'}},
            previousInstalls={'0.1.0': dict(directory=work.name, state='installed', bytes=1024)})
        manager.changed.emit()
        manager.assetsChanged.emit()
        QTest.qWait(250)
        for name in ('updateLocalAsset', 'openAssetDirectory', 'verifyLocalAsset', 'deleteLocalAsset'):
            button = find(name + '_quick-ocr-engine')
            assert button.isVisible() and button.isEnabled(), name
        assert find('updateLocalCapabilityPackage').isVisible()
        with patch.object(manager, 'enqueue') as enqueue:
            click('deleteLocalAsset_quick-ocr-engine')
            QTest.qWait(200)
            click('confirmDeleteLocalAsset')
            enqueue.assert_called_once_with('remove', 'quick-ocr-engine', '')
        QTest.qWait(250)

        def activate(name):
            button = find(name)
            assert button.isVisible() and button.isEnabled(), name
            assert QMetaObject.invokeMethod(button, 'clicked'), name
            QTest.qWait(250)

        def show_package(key):
            dialog.setProperty('packageId', key)
            QTest.qWait(160)

        def action(name, message='', enabled=False):
            button = find(name)
            assert button.isVisible() and button.isEnabled() == enabled, (name, button.isVisible(), button.property('hint'))
            assert button.property('hint') == message, (name, button.property('hint'), message)

        def installed(key, group):
            return dict(asset(key, group, 'installed'), removable=True, directory=work.name)

        data = ('data-qa-engine', 'data-qa-embedding')
        remote = ('remote-engine-linux-x64', 'remote-engine-linux-arm64')
        rows = [installed(key, 'data-qa') for key in data] + [installed(key, 'remote-engine') for key in remote]
        rows += [installed(SERVICE, 'quotemem'), installed(ENGINE, 'quotemem-embedding'),
                 installed('html-webview', 'html-preview'), installed('complex-engine', 'complex-ocr'),
                 dict(installed('sovits-clone', 'speech-output'), kind='weights', legacyPaths={'model': 'old'})]
        manager._rows.update({r['id']: r for r in rows})
        manager.assetsChanged.emit()
        manager.changed.emit()
        backend._view.busy = True
        backend.chatChanged.emit()
        backend.changed.emit()
        assert backend.busy
        # Level, progress and chat notifications do not invalidate the full
        # activity map while resource ownership stays unchanged.
        signals = [backend.database.changed, backend.quoteMem.changed, backend.voiceCloning.changed,
                   backend.cowork.study.changed, backend.voiceInput.stateChanged,
                   backend.providerPlugins.packageActivityChanged]
        events = []
        manager.activityChanged.connect(lambda: events.append(True))
        for signal in signals:
            signal.emit()
        events.clear()
        for _ in range(20):
            for signal in signals:
                signal.emit()
        assert not events, events
        show_package('data-qa')
        for key in data:
            action('deleteLocalAsset_' + key, enabled=True)
            activate('deleteLocalAsset_' + key)
            action('confirmDeleteLocalAsset', enabled=True)
            if key == data[0]:
                QMetaObject.invokeMethod(window.findChild(QObject, 'confirmLocalAssetRemoval'), 'close')
                QTest.qWait(240)
        db = backend.database
        db._writes += 1
        db.changed.emit()
        building = 'Database 正在构建数据，完成后可删除。'
        for key in data:
            action('deleteLocalAsset_' + key, building)
        action('confirmDeleteLocalAsset', building)
        assert find('confirmDeleteReason').property('text') == building
        manager._download_queue[data[1]] = 'remove'
        manager.downloadsChanged.emit()
        action('confirmDeleteLocalAsset', '删除或卸载已排队，当前下载结束后执行。')
        manager._rows[data[1]]['version'] = '2.0'
        manager.changed.emit()
        action('confirmDeleteLocalAsset', '本地组件已变化，请重新选择要删除的版本')
        manager._rows[data[1]]['version'] = '1.0'
        manager.changed.emit()
        manager._download_queue.pop(data[1])
        manager.downloadsChanged.emit()
        db._writes -= 1
        db.changed.emit()
        for key in data:
            action('deleteLocalAsset_' + key, enabled=True)
        action('confirmDeleteLocalAsset', enabled=True)
        QMetaObject.invokeMethod(window.findChild(QObject, 'confirmLocalAssetRemoval'), 'close')
        QTest.qWait(240)
        record = backend._view
        occupied = 'Database 正在被相关对话使用，请先结束对应任务。'
        button = 'deleteLocalAsset_' + data[0]
        record.data_lease = (None, 'fixture', None)
        try:
            db.changed.emit()
            action(button, occupied)
            record.busy = False
            for active in (False, True, False):
                record.side_running = active
                backend._side_chat.changed.emit()
                action(button, occupied if active else '', enabled=not active)
            for active in (True, False):
                job = {'id': 'job', 'command': 'echo fixture', 'cwd': str(Path.cwd()), 'stopping': False}
                backend._handle_pi_event(record, dict(type='background_jobs', jobs=[job] if active else []))
                action(button, occupied if active else '', enabled=not active)
            for status in ('running', 'completed'):
                backend._handle_pi_event(record, dict(type='subagents', agents=[dict(id='child', status=status)]))
                action(button, occupied if status == 'running' else '', enabled=status != 'running')
        finally:
            record.data_lease = None
            record.side_running = False
            record.busy = True
            db.changed.emit()
        memory = backend.quoteMem
        with patch.object(memory, '_thread', Mock()), patch.object(memory, '_uses_engine', False):
            memory.changed.emit()
            show_package('quotemem')
            action('deleteLocalAsset_' + SERVICE, '长期记忆服务正在运行，请先在设置中关闭后再操作。')
            show_package('quotemem-embedding')
            action('deleteLocalAsset_' + ENGINE, enabled=True)
        memory.changed.emit()
        with patch.dict(manager.runtime_occupancy, {
                'html-preview': lambda _: 'webview_loaded',
                'remote-engine': lambda key: 'remote_uploading' if key == remote[0] else '',
                'quick-ocr': lambda _: 'ocr_running'}):
            manager.activityChanged.emit()
            show_package('html-preview')
            advisory = '内嵌网页预览组件已在当前运行中加载，删除后需重启应用生效。'
            action('deleteLocalAsset_html-webview', advisory, True)
            activate('deleteLocalAsset_html-webview')
            action('confirmDeleteLocalAsset', advisory, True)
            QMetaObject.invokeMethod(window.findChild(QObject, 'confirmLocalAssetRemoval'), 'close')
            QTest.qWait(240)
            show_package('remote-engine')
            action('deleteLocalAsset_' + remote[0], '正在向远程主机上传引擎，完成后可删除。')
            action('deleteLocalAsset_' + remote[1], enabled=True)
            show_package('complex-ocr')
            action('deleteLocalAsset_complex-engine', enabled=True)
        manager.activityChanged.emit()
        speech = dict(id='speech-output', providerId='tts', available=True, removable=True,
                      state='installed', version='1.0', names=['TTS', 'TTS'], downloadBytes=0)
        with patch.object(manager._deployment, 'provider_rows', return_value=[speech]):
            manager.changed.emit()
            show_package('speech-output')
            controls = ('installLocalCapabilityProvider', 'uninstallLocalCapabilityProvider',
                        'deployLocalWeight_sovits-clone', 'deleteLegacyAsset_sovits-clone',
                        'deleteLocalAsset_sovits-clone')
            for name in controls:
                action(name, enabled=True)
            with patch.dict(manager._rows, {'sovits-clone': dict(manager._rows['sovits-clone'], state='missing')}):
                manager.assetsChanged.emit()
                manager.changed.emit()
                QTest.qWait(100)
                action('migrateLocalAsset_sovits-clone', '复制并校验旧版文件到当前资产库，完成后自动清理旧版文件', True)
                with patch.dict(manager.runtime_occupancy, {'speech-output': lambda _: 'speech_running'}):
                    manager.activityChanged.emit()
                    action('migrateLocalAsset_sovits-clone', '正在生成语音，完成后可操作。')
            manager.assetsChanged.emit()
            manager.changed.emit()
            manager.activityChanged.emit()
            QTest.qWait(100)
            activate('deleteLegacyAsset_sovits-clone')
            action('confirmDeleteLocalAsset', enabled=True)
            QMetaObject.invokeMethod(window.findChild(QObject, 'confirmLocalAssetRemoval'), 'close')
            QTest.qWait(240)
            activate('uninstallLocalCapabilityProvider')
            with patch.object(manager, '_affected', side_effect=lambda cap, *args, **kw:
                              ('tts',) if cap == 'speech-output' else ()), patch.dict(backend.providerPlugins.leases, {'tts': 1}):
                backend.providerPlugins.packageActivityChanged.emit()
                assert find('stopLocalCapability').isVisible()
                for name in (*controls, 'confirmLocalProviderButton'):
                    action(name, '正在生成语音，完成后可操作。')
                assert find('confirmProviderReason').property('text') == '正在生成语音，完成后可操作。'
                speech['version'] = '2.0'
                manager.changed.emit()
                action('confirmLocalProviderButton', '供应商已变更，请重新选择')
                speech['version'] = '1.0'
                manager.changed.emit()
            backend.providerPlugins.packageActivityChanged.emit()
            action('confirmLocalProviderButton', enabled=True)
            QMetaObject.invokeMethod(window.findChild(QObject, 'confirmLocalProviderAction'), 'close')
            QMetaObject.invokeMethod(dialog, 'close')
            QTest.qWait(300)

            assert backend.saveCustomMultimodalProvider('speech', json.dumps(dict(
                name='Test speech', baseUrl='https://provider.invalid/v1', model='test-voice', key='fixture')))
            window.setProperty('page', 'settings')
            window.setProperty('settingsTab', 13)
            QTest.qWait(500)
            activate('multimodalCategory_speech')
            picker = find('speechGenerationModel')
            assert backend.busy and picker.isEnabled() and picker.property('count') > 1
            picker.activated.emit(0)
            assert not backend.store.data['multimodal']['speech']['providerId']
            assert backend._view in backend._pool.records.values()
            notices = []
            backend.toast.connect(notices.append)
            deferred = '配置已保存，运行中的任务结束后将使用新设置。'
            picker.activated.emit(1)
            QTest.qWait(150)
            assert backend.store.data['multimodal']['speech']['model'] == 'test-voice', notices
            # Provider selection changes the snapshot even before a voice enables the tool.
            assert notices.count(deferred) == 1, notices
            notices.clear()
            assert backend.saveMultimodalSettings('{"speech":{"voice":"studio"}}')
            assert notices.count(deferred) == 1, notices
            picker.activated.emit(1)
            assert notices.count(deferred) == 1
            backend._view.busy = False
            backend.chatChanged.emit()
            picker.activated.emit(0)
            assert notices.count(deferred) == 1 and not backend.store.data['multimodal']['speech']['providerId']
            backend._view.busy = True
            backend.chatChanged.emit()
            speech.update(state='missing', removable=False, providerId='')
            manager.changed.emit()
            assert find('toggleExternalIrodoriService').isVisible()
            activate('toggleSpeechPluginEngines')
            engines = find('speechLocalEngine')
            assert engines.property('currentIndex') == 0
            assert engines.property('currentText') == 'Haidass Irodori-TTS v5'
            engines.setProperty('currentIndex', 1)
            action('speechLocalEngineAction', enabled=True)
            activate('openPluginVoiceClone')
            action('voiceCloneInstall', enabled=True)
            speech.update(state='installed', removable=True, providerId='tts')
            manager.changed.emit()
            with patch.dict(manager._rows, {'sovits-clone': dict(manager._rows['sovits-clone'], state='missing')}), \
                    patch.dict(manager.runtime_occupancy, {'speech-output': lambda _: 'speech_running'}):
                manager.assetsChanged.emit()
                manager.changed.emit()
                manager.activityChanged.emit()
                QTest.qWait(100)
                action('voiceCloneInstall', enabled=True)
            manager.assetsChanged.emit()
            manager.changed.emit()
            manager.activityChanged.emit()
            backend.voiceCloning._source = 'fixture.wav'
            backend.voiceCloning.changed.emit()
            action('voiceCloneNext', enabled=True)
            with patch.dict(manager.runtime_occupancy, {'speech-output': lambda _: 'speech_running'}):
                manager.activityChanged.emit()
                for name in ('speechLocalEngineAction', 'voiceCloneNext'):
                    action(name, '正在生成语音，完成后可操作。')
            manager.activityChanged.emit()
            backend._view.busy = False
            backend.chatChanged.emit()

        # Exercise the actual toast binding in both languages.
        def visible_text(item, expected):
            return item.isVisible() and (item.property('text') == expected or
                                         any(visible_text(child, expected) for child in item.childItems()))

        for language in ('zh', 'en'):
            backend.setLanguage(language)
            for zh, en in COPY.items():
                backend.toast.emit(zh)
                app.processEvents()
                assert visible_text(window.contentItem(), en if language == 'en' else zh), (language, zh)
        assert not warnings, warnings
        print('LOCAL_CAPABILITIES_UI_OK navigation, scoped actions, live confirmations, settings, clone, 22 bilingual pairs')
    finally:
        backend.close()
        window.hide()
