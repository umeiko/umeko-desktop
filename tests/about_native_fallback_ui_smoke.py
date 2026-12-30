"""UI smoke test for About page native Rust module fallback warning and diagnostics."""
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault('UMEKO_LANGUAGE', 'zh')
os.environ['UMEKO_DATA_DIR'] = tempfile.mkdtemp(prefix='umeko-about-native-ui-')
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QUICK_BACKEND', 'software')

from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest
from app import native_diagnostics
from app.storage import Store
from main import create_application

store = Store()
store.data['agent']['agentDir'] = str(store.directory / 'agent')
store.save()
app, engine, backend = create_application()
window = engine.rootObjects()[0]
warnings = []
engine.warnings.connect(lambda errors: warnings.extend(e.toString() for e in errors))


def find(name):
    stack = [window.contentItem()]
    while stack:
        item = stack.pop()
        if item.objectName() == name:
            return item
        stack.extend(item.childItems())
    raise AssertionError(name)


def click(name):
    QTest.qWait(60)
    if name == 'settingsTab_6':
        nav = find('settingsNavScroll')
        nav.setProperty('contentY', max(0, nav.property('contentHeight') - nav.height()))
    item = find(name)
    assert item.isVisible() and item.isEnabled(), name
    flick = find('settingsScroll').property('contentItem')
    ancestor = item.parentItem()
    while ancestor is not None and ancestor != flick:
        ancestor = ancestor.parentItem()
    if ancestor is not None:
        y = item.mapToItem(flick, QPointF(0, 0)).y()
        if y < 0 or y + item.height() > flick.height():
            flick.setProperty('contentY', max(0, min(flick.property('contentY') + y - flick.height() / 2, flick.property('contentHeight') - flick.height())))
    QTest.qWait(30)
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, item.mapToScene(item.boundingRect().center()).toPoint())
    QTest.qWait(30)


def wait_for(predicate):
    for _ in range(300):
        QTest.qWait(10)
        time.sleep(0.01)
        if predicate():
            return
    raise AssertionError('Timed out waiting for About fallback UI')


def capture(name):
    out = ROOT / 'artifacts/screenshots'
    out.mkdir(parents=True, exist_ok=True)
    QTest.qWait(100)
    assert window.grabWindow().save(str(out / (name + '.png')))


try:
    window.resize(1100, 760)
    window.setProperty('page', 'settings')
    click('settingsTab_6')
    assert find('aboutPage').isVisible()

    # 1. Healthy state: all Rust modules built in worktree -> warning card hidden.
    assert not find('aboutNativeFallbackCard').isVisible(), 'Expected fallback card hidden when all Rust modules exist'

    # 2. Simulate runtime / spawn failures -> ⚠️ warning card appears live.
    native_diagnostics.record_fallback(
        'umeko-core',
        stage='runtime',
        path=str(ROOT / 'build/umeko-core/umeko_core.dll'),
        reason='scan_links: Rust FFI call returned false',
        detail='text_len=12',
    )
    native_diagnostics.record_fallback(
        'transcript-worker',
        stage='spawn',
        path=str(ROOT / 'build/transcript-worker/umeko-transcript-worker.exe'),
        reason='OSError: [WinError 5] Access is denied',
        detail='consecutive_failures=1',
    )
    wait_for(lambda: find('aboutNativeFallbackCard').isVisible())
    assert find('aboutNativeFallbackIcon').isVisible()
    title_text = find('aboutNativeFallbackTitle').property('text')
    assert '原生模块已回退' in title_text and '(2)' in title_text, title_text
    diag_text = find('aboutNativeDiagnosticsText').property('text')
    assert 'umeko-core' in diag_text and 'transcript-worker' in diag_text and 'scan_links' in diag_text, diag_text

    click('copyNativeDiagnosticsButton')
    copied = app.clipboard().text()
    assert '=== Umeko Native Rust Module Diagnostics ===' in copied
    assert 'umeko-core' in copied and 'transcript-worker' in copied

    flick = find('settingsScroll').property('contentItem')
    flick.setProperty('contentY', max(0, flick.property('contentHeight') - flick.height()))
    QTest.qWait(80)
    capture('about-native-fallback-light')

    backend.setTheme('dark')
    QTest.qWait(80)
    flick.setProperty('contentY', max(0, flick.property('contentHeight') - flick.height()))
    QTest.qWait(80)
    capture('about-native-fallback-dark')

    # 3. Verify toggle button hides/shows diagnostics text cleanly.
    click('toggleNativeDiagnosticsButton')
    assert not find('aboutNativeDiagnosticsText').isVisible()
    click('toggleNativeDiagnosticsButton')
    assert find('aboutNativeDiagnosticsText').isVisible()

    assert not warnings, '\n'.join(warnings)
    print('ABOUT_NATIVE_FALLBACK_UI_OK')
finally:
    native_diagnostics.reset()
    backend.close()
    import shiboken6
    shiboken6.delete(engine)
