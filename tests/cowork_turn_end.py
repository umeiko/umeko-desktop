"""Replay three indexed Cowork replies with a real offscreen StudyBuddyPane.

Run from the checkout root, including when benchmarking a different revision.
Use --check for the small deterministic UI regression (no latency threshold).
"""
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from unittest.mock import patch


def turn(i, lines):
    call = f'tool{i}'
    messages = [
        dict(role='user', content=f'Summarize financial trends in report {i}'),
        dict(role='assistant', content=[dict(type='toolCall', id=call, name='read',
                                             arguments={'path': f'report{i}.csv'})], stopReason='toolUse'),
        dict(role='toolResult', toolName='read', toolCallId=call, isError=False,
             content=[dict(type='text', text='2025,Q4,Sales,1000,899,410\n' * lines)]),
        dict(role='assistant', content=[dict(type='text', text=f'Report {i}\n' + 'Sales increased by 5%. ' * 60)],
             stopReason='stop')]
    for n, message in enumerate(messages, 4 * i):
        message['timestamp'] = 1700000000000 + n * 1000
        yield dict(type='message', id=str(n), parentId=str(n - 1) if n else None, message=message)


def load_pane(controller, files):
    from PySide6.QtCore import QUrl
    from PySide6.QtQml import QQmlApplicationEngine

    study = controller.cowork.study
    study._on_instance()
    workspace = Path(study.workspacePath)
    data = {'sources': [], 'artifacts': []}
    for folder, group in [('reference', 'sources'), ('output', 'artifacts')]:
        for n in range(files):
            name = f'{folder}/report{n}.csv'
            (workspace / name).write_text('quarter,sales\nQ4,1000\n', encoding='utf-8')
            data[group].append(dict(id=folder + str(n), title=f'Report {n}', path=name, kind='file', selected=True))
    assert study._save(workspace, data)
    engine = QQmlApplicationEngine()
    qml = controller.root / 'app/qml'
    engine.addImportPath(str(qml))
    engine.rootContext().setContextProperty('backend', controller)
    engine.load(QUrl.fromLocalFile(str(qml / 'StudyBuddyPane.qml')))
    pane = engine.rootObjects()[0]
    pane.setProperty('width', 380)
    pane.setProperty('height', 820)
    assert pane.property('selectedCount') == files
    return engine


def replay(app, controller, root, check):
    from PySide6.QtCore import QEventLoop, QTimer
    from app.transcripts import present

    controller._startup_scheduler.close()
    controller.store.data['desktop'].update(coworkEnabled=True, taskCompletionSoundEnabled=False)
    record = controller._view
    record.cowork = 'custom-' + 'a' * 32
    record.id = '00000000-0000-4000-8000-000000000001'
    record.workspace = str(root)
    record.title = 'Financial reports'
    cowork = controller.cowork
    cowork.profiles[record.cowork] = cowork._instance(record.cowork, 'office', ('Office', 'Office'), record.workspace)
    path = cowork.session_directory(record.cowork) / (record.id + '.jsonl')
    path.parent.mkdir(parents=True, exist_ok=True)
    record.file = str(path)
    session = dict(id=record.id, workspace=record.workspace, title=record.title, file=record.file)
    controller._index_record(record)
    files, lines = (4, 10) if check else (2000, 8000)
    tail = []
    with path.open('w', encoding='utf-8', newline='\n') as out:
        print(json.dumps(dict(type='session', version=3, id=record.id, cwd=record.workspace)), file=out)
        for i in range(200):
            entries = list(turn(i, lines))
            for entry in entries:
                print(json.dumps(entry), file=out)
            tail.extend(present(entries, record.workspace)[0])
    record.transcript = controller.transcripts.open(record.file)
    controller.chatChanged.emit()
    engine = load_pane(controller, files)
    print(f'{path.stat().st_size} bytes, {len(tail)} messages, {files} references + {files} outputs')
    resets = []
    controller.messageModel.modelReset.connect(lambda: resets.append(True))
    study = cowork.study
    if check:
        workspace = Path(study.workspacePath)
        reads = []
        pane = engine.rootObjects()[0]
        busy = []
        pane.filesBusyChanged.connect(lambda: busy.append(pane.property('filesBusy')))

        def audit(event, args):
            if (app.measuring and event in ('open', 'os.scandir') and isinstance(args[0], str)
                    and threading.current_thread() is threading.main_thread()):
                target = Path(args[0])
                if target == path or target == workspace / 'index.json' or target.parent == workspace:
                    reads.append((event, target.name))

        sys.addaudithook(audit)
    for i in range(200, 201 if check else 203):
        entries = list(turn(i, lines))
        with path.open('a', encoding='utf-8', newline='\n') as out:
            for entry in entries:
                print(json.dumps(entry), file=out)
        record.messages = present(entries, record.workspace)[0]
        tail.extend(record.messages)
        record.phase, record.action, record.ready = 'running', 'prompt', True
        record.prompt_started = time.monotonic() - 20
        controller.chatChanged.emit()
        leaf = entries[-1]['id']
        state = dict(type='state', session=session, resources={}, messages=tail[-128:], tree=[],
                     leafId=leaf, sessions=[], indexedHistory=dict(leafId=leaf, totalMessages=len(tail)))
        events = [json.dumps(event).encode() for event in (state, dict(type='done', action='prompt'))]
        loop = QEventLoop()
        QTimer.singleShot(250, loop.quit)
        loop.exec()
        app.times = []
        resets.clear()
        with patch.object(study, '_rows', wraps=study._rows) as rows:
            QTimer.singleShot(0, lambda: controller._pool._dispatch(record, None, events[:1]))
            QTimer.singleShot(15, lambda: controller._pool._dispatch(record, None, events[1:]))
            QTimer.singleShot(2200, loop.quit)
            start = time.thread_time()
            app.measuring = True
            loop.exec()
            app.measuring = False
            cpu = (time.thread_time() - start) * 1000
        stalls = [round(t, 3) for t in app.times if t > 50]
        print(f'{i + 1}: stalls={stalls} max={max(app.times):.3f} wall={sum(app.times):.3f} '
              f'cpu={cpu:.3f} ms lists={rows.call_count} resets={len(resets)}', flush=True)
        assert not record.busy and not record.index_running and not record.messages
        assert record.transcript.leaf == leaf and controller.messageModel.questionCount == i + 1
        assert not study.refreshing and not engine.rootObjects()[0].property('filesBusy')
        assert not study._refreshes and not study.images._jobs
        if check:
            rows.assert_not_called()
            assert not resets
            assert not reads, reads
            assert busy == [True, False], busy

    if check:
        (workspace / 'reference' / 'report0.csv').unlink()
        study.refreshFiles('reference')
        QTimer.singleShot(2000, loop.quit)
        controller.jobDone.connect(lambda name, result: loop.quit() if name.startswith('study-images:') else None)
        loop.exec()
        assert pane.property('selectedCount') == files - 1
        assert not pane.property('filesBusy') and not study.images._jobs


def main():
    os.environ.update(QT_QPA_PLATFORM='offscreen', QT_QUICK_BACKEND='software', QT_QUICK_CONTROLS_STYLE='Basic',
                      UMEKO_PET_TEST_MUTE='1', PI_OFFLINE='1')
    root = Path.cwd()
    sys.path.insert(0, str(root))

    from PySide6.QtGui import QFontDatabase
    from PySide6.QtWidgets import QApplication
    from app.controller import Controller
    from app.syntax_highlight import register_text_types

    class Meter(QApplication):
        """Time outermost GUI event dispatches, excluding time asleep in Qt."""
        measuring = inside = False

        def notify(self, receiver, event):
            if not self.measuring or self.inside or threading.current_thread() is not threading.main_thread():
                return super().notify(receiver, event)
            self.inside = True
            start = time.perf_counter()
            try:
                return super().notify(receiver, event)
            finally:
                self.inside = False
                self.times.append((time.perf_counter() - start) * 1000)

    app = Meter([])
    if not QFontDatabase.families() and os.name == 'nt':
        QFontDatabase.addApplicationFont(str(Path(os.environ['WINDIR']) / 'Fonts/msyh.ttc'))
    register_text_types()
    with tempfile.TemporaryDirectory() as tmp:
        os.environ['UMEKO_DATA_DIR'] = str(Path(tmp) / 'profile')
        backend = Controller(root)
        try:
            replay(app, backend, Path(tmp).resolve(), '--check' in sys.argv)
        finally:
            backend.close()


if __name__ == '__main__':
    main()
