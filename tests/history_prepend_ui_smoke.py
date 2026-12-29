"""Measure cold history completion with the real offscreen pane and index.

Run once per process. Set UMEKO_BENCH_ROOT to compare another checkout.
On Windows install psutil for peak working set measurements.
"""
import argparse
from collections import Counter
import cProfile
import json
import os
from pathlib import Path
import pstats
import sys
import tempfile
import threading
import time

from PySide6.QtCore import Q_ARG, QEventLoop, QMetaObject, Qt, QTimer

sys.path.insert(0, os.environ.get('UMEKO_BENCH_ROOT', str(Path(__file__).resolve().parents[1])))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QUICK_BACKEND', 'software')
os.environ.setdefault('UMEKO_PET_TEST_MUTE', '1')
from app.chat_model import ChatModel
from main import create_application

clock = time.perf_counter
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('size', type=int, nargs='?', default=2400)
parser.add_argument('--profile', action='store_true')
parser.add_argument('--max-gap-ms', type=float, help='Optional budget on a controlled benchmark host')
args = parser.parse_args()
size = args.size
profile = args.profile
stats = {}
ticks = []
warnings = []
gate = threading.Event()


def wait(predicate, seconds=25):
    deadline = clock() + seconds
    while not predicate():
        app.processEvents()
        time.sleep(.001)
        assert clock() < deadline, (stats, warnings[:3])


def pause(ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def invoke(name, value):
    assert QMetaObject.invokeMethod(view, name, Qt.DirectConnection, Q_ARG('QVariant', value))


def slots():
    return {item.property('index'): item for item in view.property('contentItem').childItems()
            if item.property('messageSlot') is True}


def offset(item):
    return item.y() - view.property('contentY')


def jump(row):
    start = clock()
    invoke('jumpToMessage', row)

    def settled():
        item = slots().get(row)
        return (item and item.property('bodyReady') and not view.property('restoring')
                and (-2 <= offset(item) <= 5 or view.property('atYEnd') and 0 <= offset(item) < view.height()))

    wait(settled)
    return (clock() - start) * 1000


def measure(name):
    original = getattr(ChatModel, name)

    def timed(self, *args):
        if self is not model:
            return original(self, *args)
        if name == 'set_snapshot':
            stats['tick'] = len(ticks) - 1
        if profile and name == 'endInsertRows':
            events = []
            signals = ('indexChanged', 'modelDataChanged', 'bodyReadyChanged', 'heightChanged', 'historyChanged')
            observed = [(view, 'contentYChanged'), (view, 'countChanged')]
            observed.extend((item, signal) for item in slots().values() for signal in signals)
            for obj, signal in observed:
                getattr(obj, signal).connect(lambda *_, key=signal: events.append(key))
            profiler.enable()
        start = clock()
        result = original(self, *args)
        stats[name] = (clock() - start) * 1000
        if profile and name == 'endInsertRows':
            profiler.disable()
            print(Counter(events))
            print({k: v[0] for k, v in pstats.Stats(profiler).stats.items()
                   if k[0].endswith('chat_model.py')})
        return result

    setattr(ChatModel, name, timed)


with tempfile.TemporaryDirectory() as directory:
    os.environ['UMEKO_DATA_DIR'] = str(Path(directory) / 'profile')
    file = Path(directory) / 'chat.jsonl'
    with file.open('w', encoding='utf8') as stream:
        print(json.dumps(dict(type='session', id='fixture', cwd=directory)), file=stream)
        for i in range(size):
            body = (f'问题 {i}' if i % 2 == 0 else
                    f'## 回复 {i}\n\n**详细说明** 中文内容。\n\n| 步骤 | 数值 |\n| --- | --- |\n'
                    + ''.join(f'| {j} | 数据-{i}-{j} |\n' for j in range(30))
                    + '\n```rust\nfn main() { println!("你好"); }\n```')
            print(json.dumps(dict(type='message', id=str(i), parentId=str(i-1) if i else None,
                                  message=dict(role='assistant' if i % 2 else 'user', content=body)),
                             ensure_ascii=False), file=stream)
    app, engine, backend = create_application()
    engine.warnings.connect(lambda errors: warnings.extend(e.toString() for e in errors))
    window = engine.rootObjects()[0]
    backend._sessions = [dict(id='fixture', file=str(file), title='History', workspace=directory)]
    build = backend.transcripts.open

    def gated(path, **kwargs):
        if threading.current_thread().name.startswith('transcript-history'):
            assert gate.wait(30)
        return build(path, **kwargs)

    backend.transcripts.open = gated
    timer = QTimer()
    timer.setTimerType(Qt.PreciseTimer)
    timer.timeout.connect(lambda: ticks.append(clock()))
    try:
        backend.openSession('fixture')
        wait(lambda: backend.activeSession == 'fixture' and backend.messageModel.partialHistory)
        model = backend.messageModel
        view = window.property('conversation')
        tail = model.rowCount()
        wait(lambda: not view.property('restoring') and view.property('atYEnd')
             and model.isReady(tail - 1))
        pause(300)
        anchor = min(i for i, item in slots().items() if offset(item) + item.height() > 0)
        before = offset(slots()[anchor])
        profiler = cProfile.Profile()
        for name in ('set_snapshot', '_prepend', 'endInsertRows'):
            measure(name)
        timer.start(16)
        pause(80)
        gate.set()
        wait(lambda: not model.partialHistory)
        pause(300)
        assert model.rowCount() == size
        stats['tail'] = tail
        stats['drift'] = offset(slots()[anchor + size - tail]) - before
        start = stats.pop('tick')
        stats['gap'] = max(b-a for a, b in zip(ticks[start:], ticks[start+1:])) * 1000
        if profile:
            pstats.Stats(profiler).strip_dirs().sort_stats('cumtime').print_stats(22)
        for row in (0, size // 2, size - 2):
            stats[str(row)] = jump(row)
        pause(100)
        ticks[:] = ticks[-1:]
        for direction in (-1, 1, -1, 1):
            for _ in range(12):
                invoke('scrollBy', direction * 140)
                pause(16)
        pause(100)
        stats['scroll'] = max(b-a for a, b in zip(ticks, ticks[1:])) * 1000
        ticks[:] = ticks[-1:]
        for direction, key in ((-1, 'wheelUpPx'), (1, 'wheelDownPx')):
            start_y = view.property('contentY')
            for _ in range(12):
                invoke('scrollWheel', direction * 140)
                assert view.property('scrollDirection') == direction
                pause(16)
            # Let the frame queue drain and the directional margin expire.
            wait(lambda: not view.property('pendingWheelPixels') and not view.property('scrollDirection'))
            stats[key] = view.property('contentY') - start_y
            assert direction * stats[key] > 0, stats
        pause(100)
        stats['wheelGapMs'] = max(b-a for a, b in zip(ticks, ticks[1:])) * 1000
        if sys.platform == 'win32':
            import psutil
            stats['rss'] = psutil.Process().memory_info().peak_wset / 1048576
        stats['warnings'] = len(warnings)
        print(json.dumps(stats), flush=True)
        assert not warnings, warnings
        assert abs(stats['drift']) < .01
        if args.max_gap_ms is not None:
            assert stats['gap'] <= args.max_gap_ms, stats
    finally:
        gate.set()
        timer.stop()
        backend.close()
        import shiboken6
        shiboken6.delete(engine)
