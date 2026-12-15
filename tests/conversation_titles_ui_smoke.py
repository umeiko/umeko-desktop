"""Offscreen Qt model smoke. No application window or external provider."""
import os
import sys
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ['QT_QPA_PLATFORM'] = 'offscreen'

from PySide6.QtCore import QCoreApplication, QObject, Signal
from app.pi_sessions import SessionState
from app.controller_runtime import PiControllerMixin
from app.conversation_titles import ConversationTitles, Job


class Desktop(QObject):
    chatChanged = Signal()
    _index_record = PiControllerMixin._index_record

    def _write_pi(self, payload, record):
        self.sent.append((payload, record))


def main():
    app = QCoreApplication.instance() or QCoreApplication([])
    desktop = Desktop()
    desktop._sessions = []
    desktop.sent = []
    first = SessionState(title='first words', phase='running', process=object())
    first.id = 'pending-' + first.key
    second = SessionState(title='other', id='other')
    desktop._pool = SimpleNamespace(records={r.key: r for r in (first, second)})
    desktop._view = second
    desktop.gateway = SimpleNamespace()
    desktop._pool.find = lambda session: first if first.id == session else None
    titles = ConversationTitles(desktop)
    job = titles.jobs[first.key] = Job(first)
    titles.finished.emit(job, 'Short title')
    app.processEvents()
    assert not desktop.sent and first.title == 'first words'
    first.id = 'resolved'
    titles.bind(first, 'first.jsonl')
    payload, target = desktop.sent.pop()
    assert target is first and payload['id'] == first.id and payload['file'] == 'first.jsonl'
    titles.accept(first, payload)
    assert first.busy and first.title == 'Short title' and second.title == 'other'
    assert desktop._view is second and desktop._sessions[0]['title'] == 'Short title'
    for reason in ('manual', 'timeout', 'failure'):
        job = titles.jobs[first.key] = Job(first)
        titles.bind(first, 'first.jsonl')
        if reason == 'manual':
            titles.cancel(first)
            first.title = 'manual'
        elif reason == 'timeout':
            job.cancelled.set()
        titles.finished.emit(job, '' if reason == 'failure' else 'late')
        app.processEvents()
        assert not desktop.sent and first.title == 'manual'
    from app.native_core import conversation_title
    if conversation_title("input"):
        from PySide6.QtCore import QEventLoop, QTimer
        requests = []
        desktop.gateway = SimpleNamespace(
            events=lambda *args, **kwargs: requests.append(args),
            _completion=lambda events: SimpleNamespace(text='<think>notes</think>Title: "Log review"', tool_calls=[]))
        first.provider, first.model = 'own', 'chat'
        loop = QEventLoop()
        titles.finished.connect(loop.quit)
        titles.start(first, '/var/log/app errors')
        titles.bind(first, 'first.jsonl')
        titles.dispatched.emit(first.id, 'own', 'chat')
        titles.dispatched.emit(first.id, 'own', 'chat')
        QTimer.singleShot(5000, loop, loop.quit)
        loop.exec()
        assert len(requests) == 1 and desktop.sent[0][0]['title'] == 'Log review'
    print('Title signal and sidebar state passed')


if __name__ == '__main__':
    main()
