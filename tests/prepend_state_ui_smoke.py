"""Exercise history completion races and stable rich editors in a real Qt pane."""
import os
from pathlib import Path
import sys
import tempfile
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QUICK_BACKEND', 'software')
os.environ.setdefault('UMEKO_PET_TEST_MUTE', '1')
from PySide6.QtCore import Q_ARG, QMetaObject, Qt, QTimer
import shiboken6
from main import create_application
from test_recent_history import Conversation


def wait(predicate):
    deadline = time.monotonic() + 30
    while not predicate():
        app.processEvents()
        time.sleep(.002)
        assert time.monotonic() < deadline, (backend.activeSession, warnings)


def editor_at(index):
    pending = [view]
    while pending:
        item = pending.pop()
        if (item.objectName().startswith(f'selectText_{index}_')
                and 'Answer' in str(item.property('text'))):
            return item
        pending.extend(item.childItems())


with tempfile.TemporaryDirectory() as directory:
    os.environ['UMEKO_DATA_DIR'] = str(Path(directory) / 'profile')
    app, engine, backend = create_application()
    warnings = []
    engine.warnings.connect(lambda errors: warnings.extend(e.toString() for e in errors))
    window = engine.rootObjects()[0]
    sessions = []
    entered = {}
    release = {}
    for name in ('first', 'second'):
        chat = Conversation(Path(directory) / (name + '.jsonl'))
        chat.entries[0]['id'] = name
        chat.turns(500, branch=True)
        chat.write()
        sessions.append(dict(id=name, file=str(chat.path), title=name, workspace=directory))
        entered[name] = threading.Event()
        release[name] = threading.Event()
    backend._sessions = sessions
    build = backend.transcripts.open

    def gated(path, **kwargs):
        if threading.current_thread().name.startswith('transcript-history'):
            name = Path(path).stem
            entered[name].set()
            assert release[name].wait(30)
        return build(path, **kwargs)

    backend.transcripts.open = gated
    try:
        backend.openSession('first')
        wait(entered['first'].is_set)
        backend.openSession('second')
        wait(lambda: backend.activeSession == 'second' and backend.messageModel.partialHistory)
        release['first'].set()
        wait(entered['second'].is_set)
        model = backend.messageModel
        view = window.property('conversation')
        last = model.rowCount() - 1
        wait(lambda: not view.property('restoring') and editor_at(last))
        editor = editor_at(last)
        selection = editor.property('selectionController')
        start = dict(row=last, block=editor.property('blockIndex'), offset=0)
        selection.setProperty('anchor', start)
        selection.setProperty('cursor', dict(start, offset=4))
        QMetaObject.invokeMethod(selection, 'refresh')
        selected = editor.property('selectedText')
        assert selected
        shifts = []
        record = backend._view

        def stream():
            backend._handle_pi_event(record, dict(type='user_start', text='Live question'))
            backend._handle_pi_event(record, dict(type='delta', text='Streaming reply'))

        def inserting(count):
            shifts.append(count)
            # An event arriving inside the synchronous model transaction
            # must see the full row numbering on the next event-loop turn.
            QTimer.singleShot(0, jump_top if '--immediate-jump' in sys.argv else stream)

        def jump_top():
            QMetaObject.invokeMethod(view, 'jumpToMessage', Qt.DirectConnection, Q_ARG('QVariant', 0))

        model.historyAboutToPrepend.connect(inserting)
        release['second'].set()
        if '--immediate-jump' in sys.argv:
            wait(lambda: shifts and not view.property('restoring') and model.isReady(0)
                 and view.property('atYBeginning'))
            assert model.message(0)['entryId'] == 'u1' and not warnings, warnings
            print('IMMEDIATE_JUMP_OK')
            sys.exit(0)
        wait(lambda: not model.partialHistory and model.rowCount() == model.base_count + 2)
        assert backend.activeSession == 'second' and Path(model.snapshot.source).stem == 'second'
        assert len(shifts) == 1
        row = last + shifts[0]
        assert editor_at(row) is editor and editor.property('selectedText') == selected
        assert selection.property('anchor').toVariant()['row'] == row
        assert model.row_for_entry('f500') == row and model.row_for_entry('alt500') == -1
        wait(lambda: model.message(row + 2)['text'] == 'Streaming reply')
        backend._handle_pi_event(record, dict(type='delta', text=' continues'))
        wait(lambda: model.message(row + 2)['text'].endswith(' continues'))
        jump_top()
        wait(lambda: not view.property('restoring') and model.isReady(0) and view.property('atYBeginning'))
        assert model.question(0)['row'] == 0 and not warnings, warnings
        print('PREPEND_STATE_OK')
    finally:
        for event in release.values():
            event.set()
        backend.close()
        shiboken6.delete(engine)
