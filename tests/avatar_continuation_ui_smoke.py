"""Replay a long tool turn and inspect the avatars in the live chat window."""
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import monotonic

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QUICK_BACKEND', 'software')

from PySide6.QtTest import QTest
from main import create_application


def avatars(window):
    result = {}
    pending = [window.contentItem()]
    while pending:
        item = pending.pop()
        name = item.objectName()
        if name.startswith('assistantAvatar_'):
            result[name] = item.isVisible()
        pending.extend(item.childItems())
    return result


with TemporaryDirectory(prefix='umeko-avatar-turn-') as profile:
    os.environ['UMEKO_DATA_DIR'] = profile
    os.environ['PI_CODING_AGENT_DIR'] = str(Path(profile) / 'agent')
    app, engine, backend = create_application()
    window = engine.rootObjects()[0]
    window.resize(1120, 860)
    window.setProperty('page', 'chat')
    checks = 0

    def expect_one_avatar(label, ready=None):
        global checks
        expected = {f'assistantAvatar_{index}' for index in range(backend.messageModel.rowCount())}
        deadline = monotonic() + 3
        while monotonic() < deadline:
            QTest.qWait(20)
            rendered = avatars(window)
            visible = [name for name, shown in rendered.items() if shown]
            assert len(visible) <= 1, (label, rendered)
            if (rendered.keys() == expected and visible == ['assistantAvatar_1']
                    and (ready is None or ready())):
                checks += 1
                return
        raise AssertionError((label, expected, avatars(window)))

    try:
        QTest.qWait(150)
        assert window.isVisible() and window.isExposed()
        backend.newSession()
        record = backend._view
        record.phase = 'running'
        record.messages = [{'role': 'user', 'text': 'Inspect the fixture.'}]
        backend.chatChanged.emit()

        def event(kind, **values):
            backend._handle_pi_event(record, {'type': kind, **values})

        for step in range(24):
            event('assistant_start')
            expect_one_avatar(f'assistant start {step + 1}')
            event('tool', id=f'call-{step}', name='read', state='running')
            expect_one_avatar(f'tool start {step + 1}')
            event('tool', id=f'call-{step}', name='read', state='done', result='fixture')
            expect_one_avatar(f'tool result {step + 1}')

        assert backend.messageModel.rowCount() > 2, 'Fixture must cross the grouping boundary'
        event('tool', id='call-0', name='read', state='done', result='late fixture result')
        expect_one_avatar('earlier dirty update')
        event('assistant_start')
        event('delta', text='Final answer')
        expect_one_avatar(
            'tail delta after rewind',
            ready=lambda: backend.messageModel.rows[-1].get('text') == 'Final answer',
        )
        event('message', role='assistant', text='Final answer', stopReason='stop')
        event('done')
        expect_one_avatar('turn completion')
        assert not record.busy and record.messages[-1]['text'] == 'Final answer'
        print(f'AVATAR_CONTINUATION_UI_OK: platform={app.platformName()} window={int(window.winId())} '
              f'tool_steps=24 checks={checks}', flush=True)
    finally:
        backend.close()
        import shiboken6
        shiboken6.delete(engine)
