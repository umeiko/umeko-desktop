"""The real composer caret stays one pixel clear of the TextArea clip edge.

QQuickTextArea clips its content at leftPadding, and the caret at position 0
normally sits exactly on that edge. At 125%/150% scaling the edge can round
over the one-pixel caret. ChatInput keeps one logical pixel of document margin
so the caret is inside the clip, and paints a cursor delegate above the
placeholder so an empty focused input still shows it.
"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from PySide6.QtCore import QCoreApplication
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QSystemTrayIcon
from shiboken6 import delete

with tempfile.TemporaryDirectory(prefix='umeko-caret-') as folder:
    os.environ.update(UMEKO_DATA_DIR=folder + '/profile', PI_CODING_AGENT_DIR=folder + '/agent',
                      QT_QPA_PLATFORM='offscreen', QT_QUICK_BACKEND='software', UMEKO_LANGUAGE='zh')
    QSystemTrayIcon.show = lambda *args: None
    from main import create_application

    app, engine, backend = create_application()
    window = engine.rootObjects()[0]

    def walk(item):
        yield item
        for child in item.childItems():
            yield from walk(child)

    def find(name):
        return next(item for item in walk(window.contentItem()) if item.objectName() == name)

    def settle():
        for _ in range(5):
            QCoreApplication.sendPostedEvents()
            app.processEvents()

    try:
        window.show()
        window.requestActivate()
        prompt = find('promptInput')
        prompt.forceActiveFocus()
        settle()

        for label, text in (('empty', ''), ('text', 'abc')):
            prompt.setProperty('text', text)
            prompt.setProperty('cursorPosition', 0)
            prompt.forceActiveFocus()
            settle()

            left = prompt.property('leftPadding')
            cursor = prompt.property('cursorRectangle')
            assert cursor.left() >= left + 1, (
                f'{label}: caret sits on the TextArea clip edge: x={cursor.left()} leftPadding={left}')

            caret = next((item for item in walk(prompt)
                          if item.property('z') is not None and item.property('z') >= 10), None)
            assert caret is not None, f'{label}: custom caret delegate was not created'
            assert abs(caret.property('x') - cursor.x()) <= 0.01, (label, caret.property('x'), cursor.x())
            assert abs(caret.property('y') - cursor.y()) <= 0.01, (label, caret.property('y'), cursor.y())
            assert abs(caret.property('width') - 1) <= 0.01, (label, caret.property('width'))
            assert abs(caret.property('height') - cursor.height()) <= 0.01, (label, caret.property('height'))
            assert caret.property('visible'), f'{label}: caret is not visible while focused'

            # The delegate blinks with the platform flash time; at least one
            # sample must show it, including the empty input over the placeholder.
            visible = False
            for _ in range(8):
                if caret.property('opacity') > 0:
                    visible = True
                    break
                QTest.qWait(100)
            assert visible, f'{label}: caret delegate never became visible'

            if label == 'empty':
                placeholder = prompt.property('placeholderText')
                item = next((child for child in walk(prompt)
                             if child is not prompt and child.property('text') == placeholder), None)
                if item is not None:
                    assert caret.property('z') > item.property('z'), (
                        'caret must paint above the placeholder text', caret.property('z'), item.property('z'))
                print(f'{label}: leftPadding={left} caret={cursor.left(), cursor.y(), cursor.width(), cursor.height()} '
                      f'delegate z={caret.property("z")}')
            else:
                print(f'{label}: leftPadding={left} caret={cursor.left(), cursor.y(), cursor.width(), cursor.height()}')

        print('COMPOSER_CARET_UI_OK: caret clears the TextArea clip edge and stays visible over the placeholder')
    finally:
        backend.close()
        delete(engine)
        app.processEvents()
