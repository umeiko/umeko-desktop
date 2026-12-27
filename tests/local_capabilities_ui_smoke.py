"""Local capability navigation and scoped actions in a real QML window, without downloads."""
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch, Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
work = tempfile.TemporaryDirectory(prefix='umeko-library-')
os.environ.update(UMEKO_DATA_DIR=work.name, PI_CODING_AGENT_DIR=str(Path(work.name) / 'agent'),
                  UMEKO_LANGUAGE='zh', QT_QPA_PLATFORM='offscreen', QT_QUICK_BACKEND='software')
from PySide6.QtCore import Qt, QObject
from PySide6.QtTest import QTest
from app.local_capabilities import LocalCapabilities
from main import create_application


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
        items = [
            asset('quotemem-service', 'quotemem', 'installed'),
            asset('qwen-vector', 'quotemem-embedding'), asset('local-engine', 'quotemem-embedding'),
            asset('quick-ocr-engine', 'quick-ocr'), asset('qwen-voice', 'speech-qwen3'),
            asset('image', 'image-q8'), asset('slides', 'html-slides', 'bundled'),
            asset('html-webview', 'html-preview', 'unsupported'), asset('server', 'remote-engine'),
            asset('unlisted', 'future-package'), asset('plugin', 'provider-package')]
        manager._rows = {r['id']: r for r in items}
        manager.changed.emit()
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
        assert not [error for error in warnings if 'LocalCapabilit' in error], warnings
        print('LOCAL_CAPABILITIES_UI_OK categories, icons, global search, readiness, details, scroll and shortcut')
    finally:
        backend.close()
        window.hide()
