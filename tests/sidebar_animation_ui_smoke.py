"""Sidebar motion must not repeatedly reflow long, even folded, thinking."""
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
os.environ.setdefault('QT_QUICK_BACKEND', 'software')

from PySide6.QtCore import QEventLoop, QTimer, QObject, QMetaObject, Qt, Signal
from PySide6.QtQuick import QQuickItem
from PySide6.QtQml import QQmlExpression, qmlContext
from app.storage import Store
from main import create_application


class QuietTray(QObject):
    quitRequested = Signal()
    notificationRequested = Signal(str)
    remindersRequested = Signal()

    def __init__(self, window, icon, parent):
        super().__init__(parent)
        self.tray = None

    def set_language(self, language):
        pass

    def restore(self):
        pass


class QuietNotifications(QObject):
    activated = Signal(str)
    reminderActivated = Signal(str)

    def reminders_due(self, items):
        pass

    def __init__(self, window, tray, root, parent):
        super().__init__(parent)

    def task_finished(self, *args):
        pass


with tempfile.TemporaryDirectory(prefix='umeko-sidebar-animation-') as directory:
    os.environ['UMEKO_DATA_DIR'] = directory
    store = Store()
    store.data['agent']['agentDir'] = str(Path(directory) / 'agent')
    store.save()
    with patch('app.tray.TrayController', QuietTray), patch('app.notifications.TaskNotifications', QuietNotifications):
        app, engine, backend = create_application()
    window = engine.rootObjects()[0]
    warnings = []
    engine.warnings.connect(lambda errors: warnings.extend(error.toString() for error in errors))

    def items():
        stack = [window.contentItem()]
        while stack:
            item = stack.pop()
            yield item
            stack.extend(item.childItems())

    def find(name):
        for item in items():
            if item.objectName() == name:
                return item
        raise AssertionError(name)

    def invoke(item, method):
        assert QMetaObject.invokeMethod(item, method, Qt.DirectConnection), method

    def wait_frames(check, message):
        loop = QEventLoop()
        deadline = QTimer()
        deadline.setSingleShot(True)
        deadline.timeout.connect(loop.quit)
        deadline.start(15000)
        window.afterAnimating.connect(loop.quit)
        try:
            while not check():
                if not deadline.isActive():
                    raise AssertionError(message)
                window.update()
                loop.exec()
        finally:
            window.afterAnimating.disconnect(loop.quit)

    def settle():
        wait_frames(lambda: not motion.property('moving') and not window.property('resizeLayoutHold'),
                    'Sidebar did not settle')
        window.grabWindow()  # Polish the final layout before counting reflows.

    try:
        window.resize(1060, 860)
        # Wait for the staged pane to become current before connecting to
        # its width. A delegate found during startup may still be parked.
        host = find('conversationHost')
        wait_frames(lambda: host.property('currentPane') and host.property('currentPane').isVisible()
                    and host.property('pendingGeneration') < 0 and not host.property('revealPending')
                    and not window.property('resizeLayoutHold'), 'Empty pane not active')
        motion = find('sidebarWidthMotion')
        settle()
        conversation = find('conversation')
        assert conversation.parentItem() == host.property('currentPane')
        assert conversation.property('count') == 0
        sidebar = find('sidebar')
        controls = find('chatWidthControls')
        wait_frames(lambda: window.width() == 1060 and conversation.width() < 830
                    and abs(conversation.width() - controls.property('conversationWidth')) < .1
                    and not window.property('resizeLayoutHold'), 'Initial conversation geometry not ready')
        start = sidebar.width(), conversation.width()
        empty_widths = []
        def empty_resize():
            empty_widths.append(conversation.width())
        conversation.widthChanged.connect(empty_resize)
        invoke(window, 'toggleSidebar')
        # Drive only the first three frames of the real PID at 60 Hz. A busy
        # runner can otherwise reach the conversation width cap in two ticks.
        samples = [start]
        for _ in range(3):
            assert motion.property('moving')
            motion.advance(1 / 60)
            window.grabWindow()
            samples.append((sidebar.width(), conversation.width()))
        assert all(0 < b[0] < a[0] and b[1] > a[1] for a, b in zip(samples, samples[1:])), samples
        settle()
        assert sidebar.width() < .1 and conversation.width() > samples[-1][1]
        assert len(empty_widths) > 2, 'Empty chat lost its live layout updates'
        conversation.widthChanged.disconnect(empty_resize)
        invoke(window, 'toggleSidebar')
        settle()
        assert abs(sidebar.width() - start[0]) < .1 and abs(conversation.width() - start[1]) < .1
        thinking = ('Compare the constraints and each possible result before deciding.\n' * 400)[:20000]
        backend._view.messages = [
            {'role': 'assistant', 'thinking': thinking, 'text': f'Result {i}.'}
            for i in range(8)
        ]
        backend.chatChanged.emit()
        wait_frames(lambda: conversation.property('count') == 8 and any(
            item.objectName().startswith('toggleThinking_') and item.isVisible() for item in items()),
            'Thinking delegates not ready')
        window.grabWindow()
        widths, frames = [], []
        conversation.widthChanged.connect(lambda: widths.append(conversation.width()))
        motion.valueChanged.connect(lambda: frames.append(time.perf_counter()))

        def animate(label, reverse=False):
            widths.clear()
            frames.clear()
            initial = conversation.width()
            invoke(window, 'toggleSidebar')  # Same handler as the button and Ctrl+B.
            assert motion.property('moving')
            if reverse:
                # Reverse actual motion, rather than an offscreen frame that
                # may not have started within 60 ms on a busy macOS runner.
                wait_frames(lambda: len(frames) >= 3, (label, 'Motion did not start'))
                assert motion.property('moving'), (label, 'Motion ended before reversal')
                invoke(window, 'toggleSidebar')
            settle()
            # This count is independent of rendering speed. On the old binding
            # each PID step invalidates every instantiated TextEdit's layout.
            assert len(widths) <= 2, (label, 'full conversation reflows', len(widths))
            assert len(frames) > 2, (label, 'No animated frames')
            controls = find('chatWidthControls')
            expected = find('chatPage').width() - controls.property('conversationLeft') - controls.property('conversationRight')
            assert abs(conversation.width() - expected) < .1, (label, 'Final wrap width')
            if not reverse:
                assert abs(conversation.width() - initial) > 60, (label, 'Width did not change')
            intervals = sorted((b-a)*1000 for a,b in zip(frames, frames[1:]))
            print(json.dumps({'case': label, 'conversation_reflows': len(widths),
                              'frames': len(frames), 'p95_ms': round(intervals[int(len(intervals)*.95)], 2)}), flush=True)

        animate('folded collapse')
        animate('folded expand')
        # Reveal a real long thinking block through its existing click signal.
        toggle = max((item for item in items()
                      if item.objectName().startswith('toggleThinking_') and item.isVisible()),
                     key=lambda item: tuple(map(int, item.objectName().split('_')[1:])))
        suffix = toggle.objectName().removeprefix('toggleThinking_')
        click = QQmlExpression(qmlContext(toggle), toggle, 'clicked(null)')
        click.evaluate()
        assert not click.hasError(), click.error().toString()
        wait_frames(lambda: any(item.objectName() == f'thinkingText_{suffix}' and item.isVisible()
                                and len(item.property('text')) == len(thinking) for item in items()),
                    'Expanded thinking not ready')
        window.grabWindow()
        text = find(f'thinkingText_{suffix}')
        assert text.isVisible() and len(text.property('text')) == len(thinking), (suffix, text.isVisible(), len(text.property('text')))
        changes = []
        text.widthChanged.connect(lambda: changes.append(text.width()))
        animate('expanded collapse')
        animate('expanded expand')
        animate('rapid reversal', reverse=True)
        assert len(changes) <= 6, ('Expanded thinking repeatedly reflowed', len(changes))
        assert len(text.property('text')) == len(thinking)
        assert text.property('contentHeight') > 100
        # A real window resize outside the animation must still update wrapping.
        previous = conversation.width()
        window.resize(1120, 860)
        wait_frames(lambda: conversation.width() > previous + 40, "Resize did not reflow")
        settle()
        assert conversation.width() > previous + 40
        assert not warnings, '\n'.join(warnings)
        print('SIDEBAR_ANIMATION_UI_OK', flush=True)
    finally:
        backend.close()
        import shiboken6
        shiboken6.delete(engine)
