"""Exercise the main composer's Up shortcut against an isolated transcript."""
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QUICK_BACKEND', 'software')
os.environ['QML_DISABLE_DISK_CACHE'] = '1'
os.environ['UMEKO_LANGUAGE'] = 'zh'

from PySide6.QtCore import QCoreApplication, QObject, Qt
from PySide6.QtGui import QInputMethodEvent
from PySide6.QtQml import QQmlExpression
from PySide6.QtTest import QTest
import shiboken6

from app.message_attachments import attachment_prompt
from app.storage import Store
from main import create_application


def wait(test):
    for _ in range(200):
        if test():
            return
        QTest.qWait(20)
    raise AssertionError('Expected composer state did not arrive')


def main():
    with tempfile.TemporaryDirectory(prefix='umeko-recall-') as directory:
        base = Path(directory)
        for name in ('agent', 'workspace', 'home', 'cache', 'roaming', 'local'):
            (base / name).mkdir()
        os.environ.update(UMEKO_DATA_DIR=str(base / 'profile'), HOME=str(base / 'home'),
                          USERPROFILE=str(base / 'home'), PI_CODING_AGENT_DIR=str(base / 'agent'),
                          APPDATA=str(base / 'roaming'), LOCALAPPDATA=str(base / 'local'),
                          XDG_CACHE_HOME=str(base / 'cache'))
        store = Store()
        store.data['workspace'] = str(base / 'workspace')
        store.data['agent']['agentDir'] = str(base / 'agent')
        store.save()
        app, engine, backend = create_application()
        window = engine.rootObjects()[0]
        window.resize(1280, 900)
        errors = []
        engine.warnings.connect(lambda warnings: errors.extend(w.toString() for w in warnings))
        prompt = window.findChild(QObject, 'promptInput')
        menu = window.findChild(QObject, 'compactCommandMenu')
        composer = window.findChild(QObject, 'composer')
        prompt.forceActiveFocus()
        wait(lambda: prompt.hasActiveFocus() and prompt.isEnabled())

        def up(modifiers=Qt.NoModifier):
            QTest.keyClick(window, Qt.Key_Up, modifiers)

        def write(text):
            prompt.setProperty('text', text)
            prompt.forceActiveFocus()

        expected = '第一行  \n第二行：保留中文和换行'
        attachment = {'kind': 'file', 'path': str(base / 'synthetic.txt')}
        record = backend._view
        record.messages = [
            {'role': 'user', 'text': '较早的提示词'},
            {'role': 'user', 'text': attachment_prompt(expected, [attachment])},
            {'role': 'assistant', 'text': '不应回填模型回复'},
            {'role': 'user', 'text': attachment_prompt('', [attachment])},
        ]
        record.body_dirty = True
        backend.transcriptChanged.emit()
        platform = app.platformName()
        try:
            with patch.object(backend, '_send', return_value=False) as send:
                up(Qt.ControlModifier)
                assert prompt.property('text') == ''
                up()
                assert prompt.property('text') == expected
                assert prompt.property('cursorPosition') == len(expected)
                assert record.draft == expected and not backend.attachments
                output = os.environ.get('UMEKO_RECALL_SCREENSHOT')
                if output:
                    assert window.grabWindow().save(output)
                QTest.keyClick(window, Qt.Key_End)
                QTest.keyClick(window, Qt.Key_Space)
                assert prompt.property('text') == expected + ' '
                write('已有草稿\n不应覆盖')
                up()
                assert prompt.property('text') == '已有草稿\n不应覆盖'

                write('')
                QCoreApplication.sendEvent(window, QInputMethodEvent('zhong', []))
                assert prompt.property('inputMethodComposing')
                up()
                assert prompt.property('text') == ''
                commit = QInputMethodEvent()
                commit.setCommitString('中')
                QCoreApplication.sendEvent(window, commit)
                assert prompt.property('text') == '中'

                write('/')
                wait(menu.isVisible)
                expression = QQmlExpression(engine.rootContext(), menu, 'selectedIndex')
                QTest.keyClick(window, Qt.Key_Down)
                after_down = expression.evaluate()[0]
                up()
                assert expression.evaluate()[0] != after_down and prompt.property('text') == '/'

                write('')
                composer.setProperty('launchMode', True)
                up()
                assert prompt.property('text') == ''
                composer.setProperty('launchMode', False)

                backend.newSession()
                wait(lambda: backend._view is not record)
                write('')
                up()
                assert prompt.property('text') == ''
                send.assert_not_called()

                # Reopened long Pi sessions may hold no in-memory user rows.
                file = base / 'conversation.jsonl'
                entries = [
                    {'type': 'session', 'id': 'recall-test', 'cwd': str(base / 'workspace')},
                    {'type': 'message', 'id': 'one', 'parentId': None,
                     'message': {'role': 'user', 'content': attachment_prompt(expected, [attachment])}},
                ]
                file.write_text(''.join(json.dumps(entry, ensure_ascii=False) + '\n'
                                        for entry in entries), encoding='utf-8')
                backend._view.transcript = backend.transcripts.open(file)
                up()
                wait(lambda: prompt.property('text') == expected)
                assert not backend.attachments

                write('')
                with patch.object(backend, '_job') as job:
                    up()
                    name, recall = job.call_args.args
                    write('新草稿')
                    write('')
                    backend._on_job_done(name, {'ok': True, 'value': recall()})
                    assert prompt.property('text') == ''
                with patch.object(backend, '_job') as job:
                    up()
                    name, recall = job.call_args.args
                    backend.newSession()
                    backend._on_job_done(name, {'ok': True, 'value': recall()})
                    assert prompt.property('text') == ''
                send.assert_not_called()
            assert not [error for error in errors if 'Composer.qml' in error], errors
        finally:
            del expression
            shiboken6.delete(engine)
            backend.close()
            app.processEvents()
        print(f'PROMPT_RECALL_UI_OK ({platform}): multiline edit, no auto-send, draft/IME/slash/launch guards, session and indexed history')


if __name__ == '__main__':
    main()
