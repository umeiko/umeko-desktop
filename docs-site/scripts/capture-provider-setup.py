"""Capture the actual first-run forms without credentials or network requests."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--language', choices=('zh', 'en'), required=True)
language = parser.parse_args().language
output = ROOT / 'docs-site/public/images'
captures = []

with TemporaryDirectory(prefix='umeko-docs-providers-') as profile:
    os.environ.update(UMEKO_DATA_DIR=profile, UMEKO_LANGUAGE=language,
                      PI_CODING_AGENT_DIR=str(Path(profile) / 'agent'),
                      QT_QPA_PLATFORM='offscreen', QT_QUICK_BACKEND='software', QT_SCALE_FACTOR='2')

    from PySide6.QtCore import QPoint, Qt, QUrl
    from PySide6.QtQml import QQmlComponent
    from PySide6.QtTest import QTest
    from app.project_info import VERSION
    from app.storage import Store
    from app.themes import read_theme
    from main import create_application

    store = Store()
    theme = read_theme(ROOT / 'docs-site/public/examples/pure-white.umeko-theme.json')
    store.data.update(theme='custom:' + theme['id'], themes=[theme])
    store.data['ui'].update(language=language, fontScale=1.1)
    store.save()
    app, engine, backend = create_application()
    app.setQuitOnLastWindowClosed(False)
    window = engine.rootObjects()[0]
    window.resize(1440, 1040)
    # Paint the area outside rounded corners on the same white surface.
    surface = QQmlComponent(engine)
    surface.setData(b'import QtQuick; Rectangle { color: "white"; z: -1 }', QUrl())

    def find(name):
        stack = [window.contentItem()]
        while stack:
            item = stack.pop()
            if item.objectName() == name and item.isVisible():
                return item
            stack.extend(item.childItems())
        raise RuntimeError('Missing item: ' + name)

    def click(name):
        item = find(name)
        assert item.isEnabled(), name
        point = item.mapToScene(item.boundingRect().center()).toPoint()
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)
        QTest.qWait(350)

    def capture(scene, target='providerWelcome', hover=None):
        cursor = QPoint(4, 4)
        if hover:
            button = find(hover)
            cursor = button.mapToScene(button.boundingRect().center()).toPoint()
        QTest.mouseMove(window, cursor)
        QTest.qWait(550)
        item = find(target)
        paper = surface.create()
        paper.setParentItem(item)
        paper.setSize(item.size())
        result = item.grabToImage()
        for _ in range(100):
            QTest.qWait(20)
            if not result.image().isNull():
                break
        path = output / f'setup-{scene}-{language}.png'
        image = result.image()
        paper.setParentItem(None)
        paper.deleteLater()
        if not image.save(str(path)):
            raise RuntimeError('Capture failed: ' + scene)
        captures.append(dict(file=path.name, viewport=[image.width(), image.height()],
                             sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
        print('CAPTURED', path.name, image.size(), flush=True)

    try:
        QTest.qWait(1000)
        capture('welcome')
        click('welcomeCommonProvider')
        capture('presets', hover='commonProvider_deepseek')
        click('commonProvider_deepseek')
        assert find('commonProviderKeyLink').property('targetUrl') == 'https://platform.deepseek.com/api_keys'
        find('commonProviderKey').setProperty('text', 'documentation-only')
        assert find('confirmCommonProvider').isEnabled()
        capture('deepseek')
        click('welcomeBack')
        click('welcomeBack')
        click('welcomeCustomProvider')
        find('providerName').setProperty('text', '阿里云百炼' if language == 'zh' else 'Model Studio')
        find('providerUrl').setProperty('text', 'https://dashscope.aliyuncs.com/compatible-mode/v1')
        find('providerKey').setProperty('text', 'documentation-only')
        find('providerModelId_0').setProperty('text', 'qwen-plus')
        capture('api')

        # Keep the dummy key in memory and prevent capability discovery.
        with patch('app.storage.protect', return_value='fixture'), \
                patch.object(backend._reasoning_discovery, 'refresh'), \
                patch.object(backend._reasoning_discovery, 'ensure'):
            click('welcomeSaveProvider')
            click('welcomeProjectNext')
            click('welcomeStartChat')
            assert find('modelSelector').property('modelName') == 'qwen-plus'
            find('promptInput').setProperty('text', '请只回复「连接成功」' if language == 'zh' else 'Reply with just the word ready.')
            capture('test', 'composer')
    finally:
        backend.close()
        import shiboken6
        shiboken6.delete(engine)
        app.processEvents()

manifest = dict(sourceCommit=subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
                applicationVersion=VERSION, edition='Python / Qt', language=language, theme='docs-white',
                capturedAt=datetime.now(timezone.utc).isoformat(), captures=captures)
(output / f'capture-setup-{language}.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
