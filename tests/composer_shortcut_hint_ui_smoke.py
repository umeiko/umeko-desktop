"""Actual main Qt composer: permanent shortcut hint, layout, and input events."""
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from PySide6.QtCore import QCoreApplication, QObject, QPoint, QPointF, Qt
from PySide6.QtGui import QInputMethodEvent
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QSystemTrayIcon
from shiboken6 import delete
from tests.chat_input_keys import check_newline_and_ime

phase = sys.argv[1] if len(sys.argv) > 1 else 'after'
assert phase in ('before', 'after')
with tempfile.TemporaryDirectory(prefix='umeko-composer-195-') as folder:
    os.environ.update(UMEKO_DATA_DIR=folder + '/profile', PI_CODING_AGENT_DIR=folder + '/agent',
                      QT_QPA_PLATFORM='offscreen', QT_QUICK_BACKEND='software', UMEKO_LANGUAGE='zh')
    QSystemTrayIcon.show = lambda *args: None
    from main import create_application
    app, engine, backend = create_application()
    window = engine.rootObjects()[0]

    def find(name):
        pending = [window.contentItem()]
        while pending:
            item = pending.pop()
            if item.objectName() == name:
                return item
            pending.extend(item.childItems())
        raise AssertionError(name)

    try:
        window.show()
        window.requestActivate()
        out = ROOT / 'build/issue195'
        out.mkdir(parents=True, exist_ok=True)
        for size, width in (('wide', 1450), ('narrow', 860)):
            window.resize(width, 800)
            QTest.qWait(300)
            composer = find('composer')
            field = find('promptInput')
            field.setProperty('text', '验证主聊天输入栏布局')
            field.forceActiveFocus()
            send = find('sendButton')
            microphone = find('voiceInputButton')
            status = find('composerStatus')
            row = find('composerSendControls')
            QTest.qWait(180)
            assert send.isVisible()
            if phase == 'after':
                assert not status.isVisible()
                assert microphone.isVisible() and not microphone.property('available')
                expected_width = send.width() + microphone.width() + row.property('spacing')
                assert abs(row.width() - expected_width) <= 0.5, (row.width(), expected_width)
            elif size == 'wide':
                assert status.isVisible() and 'Alt+Enter' in status.property('text')
                assert row.width() > send.width()
            bounds = composer.mapRectToScene(composer.boundingRect()).toAlignedRect().adjusted(-12, -8, 12, 12)
            capture = window.grabWindow()
            assert capture.copy(bounds).save(str(out / f'{phase}-{size}.png'))
            print(f'{phase} {size}: window={window.width()} composer={composer.width():.1f} '
                  f'trailing={row.width():.1f} send={send.width():.1f} '
                  f'status={status.property("text")!r} visible={status.isVisible()}')

        field.forceActiveFocus()
        check_newline_and_ime(window, field)
        submitted = QSignalSpy(field.submitted)
        field.setProperty('text', '发送键验收')
        QTest.keyClick(window, Qt.Key_Return)
        assert submitted.count() == 1, 'Enter did not reach the main composer submit handler'
        print('PASS actual ChatInput: Enter submit signal, Ctrl/Alt/Shift Enter newline, synthetic Chinese preedit guard and commit')

        if phase == 'after':
            window.setProperty('page', 'chat')
            permission = find('composerPermissionStatus')
            menu = permission.findChild(QObject, 'composerPermissionMenu')
            lock_position = permission.mapToScene(permission.boundingRect().center()).toPoint()
            for dismiss in ('lock', 'escape', 'outside'):
                QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, lock_position)
                QTest.qWait(100)
                assert menu.property('opened'), dismiss
                if dismiss == 'lock':
                    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, lock_position)
                elif dismiss == 'escape':
                    QTest.keyClick(window, Qt.Key_Escape)
                else:
                    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, QPoint(window.width() - 50, 150))
                QTest.qWait(100)
                assert not menu.property('visible'), f'permission menu did not close via {dismiss}'
            print('COMPOSER_PERMISSION_MENU_OK: lock toggle, Escape and outside click')

            backend._view.provider, backend._view.model = 'fixture', 'fixture'
            questions = ['第一个问题', '第二个问题']
            backend._view.messages = [{'role': 'user', 'text': question} for question in questions]
            backend.chatChanged.emit()
            field.setProperty('text', '')
            question = '能否帮我检查这份文档中的链接 https://example.com/' + 'longfilename' * 8 + ' 并列出问题？'
            with patch('app.composer_assist.follow_up', return_value=question), \
                    patch.object(backend, '_send', return_value=True) as send:
                for _ in range(120):
                    if composer.property('suggestedQuestion'):
                        break
                    QTest.qWait(25)
                recommendation = composer.property('suggestedQuestion')
                assert recommendation == question
                assert field.property('text') == ''
                scroll, hint = find('promptScroll'), find('promptSuggestion')
                for width in (1420, 860):
                    window.resize(width, 800)
                    QTest.qWait(300)
                    assert hint.isVisible() and hint.property('lineCount') > 1
                    assert hint.width() <= field.width() and hint.property('paintedWidth') <= hint.width() + 1
                    assert scroll.property('contentWidth') <= scroll.property('availableWidth') + 0.5
                    assert abs(field.parentItem().parentItem().property('contentX')) < 0.5
                def focus_at(x, y):
                    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, field.mapToScene(QPointF(x, y)).toPoint())
                    QTest.qWait(40)
                    assert field.hasActiveFocus() and field.property('cursorVisible'), (x, y)
                    assert app.inputMethod().cursorRectangle().isValid()
                # Bottom of the editor used to hit a horizontal scrollbar.
                for point in ((120, 15), (140, 73), (-6, 15), (12, -6), (22, 89)):
                    composer.forceActiveFocus()
                    focus_at(*point)
                field.setProperty('cursorVisible', False)
                focus_at(20, 10)
                QCoreApplication.sendEvent(window, QInputMethodEvent('zhongwen', []))
                assert field.property('inputMethodComposing') and not hint.isVisible()
                commit = QInputMethodEvent()
                commit.setCommitString('中文')
                QCoreApplication.sendEvent(window, commit)
                assert field.property('text') == '中文' and not field.property('inputMethodComposing')
                field.setProperty('text', '')
                for _ in range(120):
                    if composer.property('suggestedQuestion'):
                        break
                    QTest.qWait(25)
                QTest.keyClick(window, Qt.Key_Tab)
                assert field.property('text') == recommendation
                assert not hint.isVisible()
                send.assert_not_called()
                field.setProperty('text', '')
                for _ in range(120):
                    if composer.property('suggestedQuestion'):
                        break
                    QTest.qWait(25)
                QTest.keyClick(window, Qt.Key_Return)
                send.assert_called_once_with(recommendation)
                field.setProperty('text', '当前草稿')
                QTest.keyClick(window, Qt.Key_Up)
                assert field.property('text') == questions[1]
                QTest.keyClick(window, Qt.Key_Up)
                assert field.property('text') == questions[0]
                QTest.keyClick(window, Qt.Key_Down)
                QTest.keyClick(window, Qt.Key_Down)
                assert field.property('text') == '当前草稿'
            print('COMPOSER_SUGGESTIONS_OK: placeholder, Tab, Enter and draft recovery')
    finally:
        backend.close()
        delete(engine)
        app.processEvents()
