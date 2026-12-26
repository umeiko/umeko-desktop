"""Exercise Mermaid in the real transcript, including streaming and source fallback."""
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import monotonic

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QUICK_BACKEND', 'software')
os.environ['UMEKO_LANGUAGE'] = 'zh'

from PySide6.QtCore import QObject, QPoint, QPointF, Qt
from PySide6.QtGui import QImageReader, QWheelEvent
from PySide6.QtTest import QTest
import shiboken6
from main import create_application

with TemporaryDirectory(prefix='umeko-mermaid-') as profile:
    os.environ['UMEKO_DATA_DIR'] = profile
    os.environ['PI_CODING_AGENT_DIR'] = str(Path(profile) / 'agent')
    app, engine, backend = create_application()
    window = engine.rootObjects()[0]
    window.finishProviderWelcome(False)
    window.resize(1150, 920)
    window.setProperty('page', 'chat')
    warnings = []
    engine.warnings.connect(lambda errors: warnings.extend(e.toString()[:240] for e in errors))

    def visible(name):
        stack = [window.contentItem()]
        while stack:
            item = stack.pop()
            if item.objectName() == name and item.isVisible():
                return item
            stack.extend(item.childItems())

    def wait_for(check, name):
        end = monotonic() + 12
        while monotonic() < end:
            value = check()
            if value:
                return value
            QTest.qWait(30)
        raise AssertionError((name, warnings))

    def click(name):
        item = wait_for(lambda: visible(name) or window.findChild(QObject, name), name)
        QTest.qWait(100)
        point = item.mapToScene(QPointF(item.width() / 2, item.height() / 2)).toPoint()
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)
        QTest.qWait(120)

    def message(src, closed=True, language='Mermaid'):
        text = '~~~' + language + '\n' + src + ('\n~~~' if closed else '')
        backend._view.messages = [{'role': 'user', 'text': 'Demo'}, {'role': 'assistant', 'text': text}]
        backend.chatChanged.emit()
        backend.transcriptChanged.emit()
        backend.viewChanged.emit()
        QTest.qWait(180)

    def preview():
        wait_for(lambda: visible('mermaidExpand'), 'diagram ready')
        assert not visible('codeBlock_0') and not visible('wrapCode_0')
        return visible('mermaidImage').property('source').toString()

    try:
        src = 'flowchart LR\nA[输入]-->B{处理}\nB-->|完成|C[输出]'
        message(src, closed=False)
        assert visible('codeBlock_0') and not visible('mermaidDiagram')
        message(src)
        light = preview()
        assert light.startswith('data:image/svg+xml;base64,')
        click('copyCode_0')
        assert app.clipboard().text() == src
        click('mermaidCode')
        assert visible('codeBlock_0').property('text') == src and visible('wrapCode_0')
        click('mermaidDiagram')
        assert preview() == light
        click('mermaidExpand')
        viewer = window.findChild(QObject, 'imagePreview')
        wait_for(lambda: viewer.property('opened') and visible('imagePreviewPicture').property('implicitWidth') > 0, 'viewer')
        center = QPoint(window.width() // 2, window.height() // 2)
        event = QWheelEvent(QPointF(center), QPointF(window.mapToGlobal(center)), QPoint(), QPoint(0, 120),
                            Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
        app.sendEvent(window, event)
        QTest.qWait(80)
        assert viewer.property('zoom') > 1
        QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, center)
        QTest.mouseMove(window, center + QPoint(70, 45), 30)
        QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, center + QPoint(70, 45))
        assert viewer.property('panX') > 40
        click('closeImagePreview')
        wait_for(lambda: not viewer.property('visible'), 'viewer closed')
        click('mermaidImage')
        wait_for(lambda: viewer.property('opened'), 'diagram click')
        assert not list(Path(profile).glob('attachments/mermaid*.png'))
        QTest.mouseClick(window, Qt.RightButton, Qt.NoModifier, center)
        QTest.qWait(180)
        click('attachChatbox_imagePreview')
        wait_for(lambda: backend.attachments, 'diagram attached as PNG')
        image = backend.attachments[0]
        assert image['kind'] == 'image' and QImageReader(image['path']).canRead()
        backend.removeAttachment(image['id'])
        wait_for(lambda: not viewer.property('visible'), 'attachment closed viewer')
        backend.setTheme('dark')
        QTest.qWait(180)
        assert preview() != light
        message('flowchart LR\nA -->')
        wait_for(lambda: visible('mermaidError'), 'fallback')
        assert visible('codeBlock_0').property('text') == 'flowchart LR\nA -->'
        message('print(123)', language='python')
        assert visible('codeBlock_0') and not visible('mermaidCode')
        assert not warnings, warnings
    finally:
        backend.close()
        shiboken6.delete(engine)

print('MERMAID_UI_OK: streaming, source, copy, image viewer, zoom, pan, attachment, theme, fallback')
