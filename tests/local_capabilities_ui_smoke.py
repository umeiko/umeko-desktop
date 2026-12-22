"""Local capability navigation and scoped actions in a real QML window, without downloads."""
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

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
        QTest.keyClick(window, Qt.Key_Escape)
        QTest.qWait(450)
        window.openLocalCapabilities('quotemem')
        QTest.qWait(560)
        assert dialog.property('packageId') == 'quotemem'
        click('backLocalCapabilityPackages')
        assert browser.property('category') == 'memory' and not search.property('text')
        assert find('moveLocalCapabilitiesRoot').isVisible()
        assert not [error for error in warnings if 'LocalCapabilit' in error], warnings
        print('LOCAL_CAPABILITIES_UI_OK categories, icons, global search, readiness, details, scroll and shortcut')
    finally:
        backend.close()
        window.hide()
