"""Unload the global agent page and re-open its composer through the real WebPane."""
import os
from pathlib import Path
import sys
import tempfile
import uuid
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.update(QT_QPA_PLATFORM='offscreen', QT_QUICK_BACKEND='software',
                  UMEKO_PET_TEST_MUTE='1', PI_OFFLINE='1')
import shiboken6
from PySide6.QtCore import Q_ARG, QMetaObject
from PySide6.QtTest import QTest
from main import create_application
from tests.test_global_agent_restart_pr2 import GlobalAgentRestartTests


def find(window, name):
    for _ in range(100):
        QTest.qWait(25)
        stack = [window.contentItem()]
        while stack:
            item = stack.pop()
            if item.objectName() == name:
                return item
            stack.extend(item.childItems())
    raise AssertionError(name)


def exercise(window, controller, identifier):
    def open_editor():
        assert controller.desktopPlugins.openPage('global-agents')
        page = find(window, 'globalAgentsPage')
        QTest.qWait(120)
        assert QMetaObject.invokeMethod(page, 'openAgent', Q_ARG('QVariant', identifier),
                                        Q_ARG('QVariant', 'agents'))
        return find(window, 'globalAgentInput')

    editor = open_editor()
    editor.setProperty('text', '甲🙂乙𠮷')
    editor.select(6, 1)
    QTest.qWait(50)
    pane = find(window, 'webPane')
    assert QMetaObject.invokeMethod(pane, 'dismiss')
    QTest.qWait(150)
    assert not pane.property('opened')
    editor = open_editor()
    assert editor.property('text') == '甲🙂乙𠮷'
    assert (editor.property('cursorPosition'), editor.property('selectionEnd')) == (1, 6)
    page = find(window, 'globalAgentsPage')
    agents = controller.desktopPlugins.global_agents
    # The file picker bridge accepts requests only after the pane settles.
    for _ in range(100):
        if pane.property('live'):
            break
        QTest.qWait(25)
    assert pane.property('live')
    for deleted in (True, False):
        path = Path(controller.store.directory) / 'example.txt'
        path.write_bytes(b'original')
        editor.setProperty('text', 'old')
        assert QMetaObject.invokeMethod(page, 'acceptChatFiles', Q_ARG('QVariant', [path.as_uri()]))
        for _ in range(100):
            displayed = page.property('currentAttachments').toVariant()
            if displayed and displayed[0].get('sha256'):
                break
            QTest.qWait(20)
        assert len(displayed) == 1 and len(displayed[0]['sha256']) == 64
        assert agents.draft_snapshot(identifier)['attachments'][0]['sha256'] == displayed[0]['sha256']
        if deleted:
            path.unlink()
        else:
            path.write_bytes(b'modified content')
        editor.insert(3, 'X')
        QTest.qWait(40)
        saved = agents.draft_snapshot(identifier)
        assert editor.property('text') == saved['text'] == 'oldX', saved
        displayed = page.property('currentAttachments').toVariant()
        if deleted:
            assert saved['attachments'] == displayed == []
        else:
            assert saved['attachments'][0]['unavailable'] and displayed[0]['unavailable']
    assert QMetaObject.invokeMethod(page, 'setAttachments', Q_ARG('QVariant', identifier),
                                    Q_ARG('QVariant', []))
    record = agents.ensure(identifier)
    for newer in ('', 'next edit'):
        record.stop_token = 'stopping'
        editor.setProperty('text', 'repeat')
        assert QMetaObject.invokeMethod(page, 'send', Q_ARG('QVariant', 'repeat'),
                                        Q_ARG('QVariant', False))
        if newer:
            editor.setProperty('text', newer)
        assert QMetaObject.invokeMethod(page, 'openAgentNow', Q_ARG('QVariant', ''),
                                        Q_ARG('QVariant', 'agents'))
        QTest.qWait(100)
        assert agents.after_stop[identifier][0]['text'] == 'repeat'
        record.stop_token = ''
        with patch.object(controller, '_command_pi', return_value=True) as dispatch:
            agents.tick()
            dispatch.assert_called_once_with('prompt', record, text='repeat')
        assert identifier not in agents.after_stop
        assert QMetaObject.invokeMethod(page, 'openAgentNow', Q_ARG('QVariant', identifier),
                                        Q_ARG('QVariant', 'agents'))
        assert editor.property('text') == newer
    record.stop_token = 'stopping'
    editor.setProperty('text', 'repeat')
    assert QMetaObject.invokeMethod(page, 'send', Q_ARG('QVariant', 'repeat'),
                                    Q_ARG('QVariant', False))
    QTest.qWait(100)
    editor.setProperty('text', 'newer')
    record.stop_token = ''
    with patch.object(controller, '_command_pi', return_value=False):
        agents.tick()
    assert editor.property('text') == 'newer\n\nrepeat'
    assert QMetaObject.invokeMethod(page, 'openAgentNow', Q_ARG('QVariant', ''),
                                    Q_ARG('QVariant', 'agents'))
    assert agents.draft_snapshot(identifier)['text'] == 'newer\n\nrepeat'
    # Defer the backend restore until the input method commits.
    from PySide6.QtCore import QCoreApplication
    from PySide6.QtGui import QInputMethodEvent
    assert QMetaObject.invokeMethod(page, 'openAgentNow', Q_ARG('QVariant', identifier),
                                    Q_ARG('QVariant', 'agents'))
    record.stop_token = 'stopping'
    editor.setProperty('text', 'queued')
    assert QMetaObject.invokeMethod(page, 'send', Q_ARG('QVariant', 'queued'),
                                    Q_ARG('QVariant', False))
    QTest.qWait(100)
    editor.setProperty('text', 'next')
    editor.setProperty('cursorPosition', 4)
    QCoreApplication.sendEvent(editor, QInputMethodEvent('zhong', []))
    record.stop_token = ''
    with patch.object(controller, '_command_pi', side_effect=RuntimeError('failed')):
        agents.tick()
    assert editor.property('preeditText') == 'zhong'
    commit = QInputMethodEvent()
    commit.setCommitString('中')
    QCoreApplication.sendEvent(editor, commit)
    QTest.qWait(50)
    assert editor.property('text') == agents.draft_snapshot(identifier)['text'] == 'next中\n\nqueued'
    # Even without a notification, passive capture must not overwrite a newer revision.
    agents.save_draft(identifier, {'text': 'restored'})
    assert QMetaObject.invokeMethod(page, 'openAgentNow', Q_ARG('QVariant', ''),
                                    Q_ARG('QVariant', 'agents'))
    assert agents.draft_snapshot(identifier)['text'] == 'restored'
    print('GLOBAL_DRAFT_UI_OK')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
        'UMEKO_DATA_DIR': directory, 'PI_CODING_AGENT_DIR': str(Path(directory) / 'agent')
    }), patch('app.provider_plugins.BundledProviders.sync', return_value=[]):
        agent = uuid.uuid4().hex
        GlobalAgentRestartTests()._write_agent_state(Path(directory), agent)
        app, engine, controller = create_application()
        warnings = []
        engine.warnings.connect(lambda errors: warnings.extend(error.toString() for error in errors))
        try:
            exercise(engine.rootObjects()[0], controller, agent)
            assert not warnings, warnings
        finally:
            controller.close()
            shiboken6.delete(engine)
