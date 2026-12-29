"""Offscreen QML regression for late global-agent send acknowledgements."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _render():
    from PySide6.QtCore import QObject, Property, Signal, Slot, QUrl, Q_ARG, QMetaObject
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQml import QQmlComponent, QQmlEngine
    from PySide6.QtTest import QTest

    colors = {key: '#808080' for key in (
        'accent', 'accentBg', 'bg', 'danger', 'dark', 'hover', 'ink', 'line',
        'muted', 'surface')}

    class FakeSdk(QObject):
        response = Signal(str, 'QVariantMap')
        activeChanged = Signal()

        def __init__(self):
            super().__init__()
            self.calls = []
            self._counter = 0
            self._revision = 0
            self.text = ""

        @Property('QVariantMap', constant=True)
        def colors(self): return colors

        @Property(float, constant=True)
        def scale(self): return 1.0

        @Property(str, constant=True)
        def language(self): return 'zh-CN'

        @Property(bool, notify=activeChanged)
        def active(self): return True

        @Property('QVariant', constant=True)
        def conversationComponent(self): return None

        @Property('QVariant', constant=True)
        def conversation(self): return None

        @Property(str, constant=True)
        def petAssistantSettingsTarget(self): return ''

        @Slot(str, 'QVariant', result=str)
        def call(self, method, args):
            self._counter += 1
            token = f'req-{self._counter}'
            self.calls.append((token, method, args))
            return token

        @Slot(str, result='QVariantMap')
        def globalAgentDraft(self, identifier): return {'revision': self._revision, 'text': self.text}

        @Slot(str, 'QVariant', result=bool)
        def saveGlobalAgentDraft(self, identifier, snapshot):
            self.text = snapshot.toVariant()['text'] if hasattr(snapshot, 'toVariant') else snapshot['text']
            self._revision += 1
            return True

        @Slot(result=bool)
        def flushGlobalAgentDrafts(self): return True

        @Slot(str, result=bool)
        def openConversation(self, identifier): return True

        @Slot(str, bool)
        def setPaneComposing(self, token, composing): pass

        @Slot(str)
        def copyText(self, text): pass

        @Slot(result=bool)
        def openAgentVoiceSettings(self): return True

        @Slot(result=bool)
        def openAgentProviderSettings(self): return True

        @Slot('QVariant')
        def globalAgentAttachments(self, urls): pass

    app = QGuiApplication.instance() or QGuiApplication([])
    engine = QQmlEngine()
    sdk = FakeSdk()
    component = QQmlComponent(engine, QUrl.fromLocalFile(
        str(ROOT / 'umeko-plugins/global-agents/qml/Main.qml')))
    page = component.createWithInitialProperties({'sdk': sdk, 'width': 900, 'height': 700})
    if page is None:
        raise RuntimeError(component.errorString())
    page.setProperty('state', {'agents': [{'id': 'agent', 'name': 'Fixture',
                                           'busy': False, 'state': 'idle'}],
                                         'appearances': [], 'models': [],
                                         'messages': [], 'queue': [], 'selectedId': ''})
    page.setProperty('selected', 'agent')
    app.processEvents()
    editor = page.findChild(QObject, 'globalAgentInput')
    if editor is None:
        raise AssertionError('globalAgentInput was not created')
    QMetaObject.invokeMethod(page, 'restoreDraft', Q_ARG('QVariant', 'agent'))
    app.processEvents()

    editor.setProperty('text', 'repeat')
    app.processEvents()
    if not QMetaObject.invokeMethod(page, 'send', Q_ARG('QVariant', 'repeat'),
                                    Q_ARG('QVariant', False)):
        raise AssertionError('send was not invoked')
    app.processEvents()
    request = next(token for token, method, _ in sdk.calls if method == 'send')
    # A user edit followed by typing the same text creates a new revision.
    editor.setProperty('text', '')
    editor.setProperty('text', 'repeat')
    app.processEvents()
    assert request in page.property('pendingSends').toVariant()
    sdk.response.emit(request, {'ok': True, 'result': {}})
    QTest.qWait(30)
    result = str(editor.property('text'))
    assert request not in page.property('pendingSends').toVariant()
    assert QMetaObject.invokeMethod(page, 'send', Q_ARG('QVariant', 'repeat'),
                                    Q_ARG('QVariant', False))
    second = [token for token, method, _ in sdk.calls if method == 'send'][-1]
    assert second != request
    sdk.response.emit(second, {'ok': True, 'result': {}})
    QTest.qWait(30)
    matching = editor.property('text')
    for navigate in (False, True):
        editor.setProperty('text', 'repeat')
        QMetaObject.invokeMethod(page, 'send', Q_ARG('QVariant', 'repeat'), Q_ARG('QVariant', False))
        token = [key for key, method, _ in sdk.calls if method == 'send'][-1]
        sdk._revision += 1
        sdk.text = '' if navigate else 'newer'
        if navigate:
            QMetaObject.invokeMethod(page, 'openAgentNow', Q_ARG('QVariant', ''), Q_ARG('QVariant', 'agents'))
        else:
            QMetaObject.invokeMethod(page, 'restoreDraft', Q_ARG('QVariant', 'agent'))
        sdk.response.emit(token, {'ok': True, 'result': {}})
        QTest.qWait(30)
        if navigate:
            QMetaObject.invokeMethod(page, 'openAgentNow', Q_ARG('QVariant', 'agent'), Q_ARG('QVariant', 'agents'))
        else:
            restored = editor.property('text')
    reopened = editor.property('text')

    def navigate_to(identifier):
        assert QMetaObject.invokeMethod(page, 'openAgentNow', Q_ARG('QVariant', identifier),
                                        Q_ARG('QVariant', 'agents'))
        app.processEvents()

    editor.setProperty('text', 'repeat')
    assert QMetaObject.invokeMethod(page, 'send', Q_ARG('QVariant', 'repeat'), Q_ARG('QVariant', False))
    token = [key for key, method, _ in sdk.calls if method == 'send'][-1]
    navigate_to('')
    navigate_to('agent')
    assert editor.property('text') == sdk.text == 'repeat'
    sdk._revision += 1
    sdk.text = ''
    sdk.response.emit(token, {'ok': True, 'result': {}})
    QTest.qWait(30)
    assert editor.property('text') == ''
    navigate_to('')
    assert sdk.text == ''
    return {'text': result, 'afterMatchingAck': matching, 'restored': restored,
            'reopened': reopened}


class GlobalAgentQmlRevisionTests(unittest.TestCase):
    def test_late_ack_does_not_consume_retyped_identical_draft(self):
        with tempfile.TemporaryDirectory() as directory:
            env = dict(os.environ, QT_QPA_PLATFORM='offscreen',
                       QT_QUICK_BACKEND='software', UMEKO_PET_TEST_MUTE='1',
                       UMEKO_DATA_DIR=str(Path(directory) / 'profile'))
            result = subprocess.run([sys.executable, '-c',
                                     'import json; from tests.test_global_agent_qml_revision_pr2 import _render; print(json.dumps(_render()))'],
                                    cwd=ROOT, env=env, capture_output=True,
                                    text=True, encoding='utf-8', timeout=60,
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        payload = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertEqual(payload['text'], 'repeat')
        self.assertEqual(payload['afterMatchingAck'], '')
        with self.subTest('late restore'):
            self.assertEqual(payload['restored'], 'newer')
        with self.subTest('navigate before acknowledgement'):
            self.assertEqual(payload['reopened'], '')


if __name__ == '__main__':
    _render()
