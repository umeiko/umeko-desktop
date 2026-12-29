"""Exercise the Windows preview's new-chat transition without a native WebView."""
import os
from pathlib import Path
import sys
import tempfile

os.environ.update(QT_QPA_PLATFORM='offscreen', QT_QUICK_BACKEND='software', UMEKO_PET_TEST_MUTE='1')
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QObject
from PySide6.QtQml import QQmlEngine, QQmlExpression
from PySide6.QtTest import QTest
import shiboken6

from main import create_application


def smoke():
    app, engine, controller = create_application()
    warnings = []
    engine.warnings.connect(lambda errors: warnings.extend(str(e) for e in errors))
    try:
        controller.dismissProviderWelcome()
        pane = engine.rootObjects()[0].findChild(QObject, 'webPane')
        original = controller._view
        assert not original.id and not original.draft and not original.attachments
        assert controller.desktopPlugins.openPage('web-browser')
        browser = pane.property('browser')

        # Drive the real tab model synchronously, before the native loader timer fires.
        def run(script):
            expr = QQmlExpression(QQmlEngine.contextForObject(browser), browser, script)
            expr.evaluate()
            assert not expr.hasError(), expr.error().toString()

        run('current.draft = "www"')
        for _ in range(5):
            run('addTab()')
        run('step(1)')
        assert browser.property('currentIndex') == 0
        run('current.draft = null')
        run('submit("http://127.0.0.1/preview", "Preview", null)')
        assert pane.property('opened') and browser.property('count') == 6
        tab = browser.property('current')
        controller.newSession()
        QTest.qWait(250)
        assert not pane.property('opened'), (original.key, controller._view.key)
        assert pane.property('browser') is None and not controller.desktopPlugins.page
        assert not browser.property('presented') and not browser.isVisible()
        blank = controller._view
        assert controller._pool.records.get(original.key) is original
        controller.newSession()
        assert controller._view is blank
        controller._activate(original)
        assert pane.property('opened') and pane.property('browser') is browser
        assert browser.property('presented') and browser.property('count') == 6
        assert browser.property('current') is tab
        assert not warnings, warnings
        print('PASS browser isolation, empty workspace reuse and six-tab restoration')
    finally:
        controller.close()
        shiboken6.delete(engine)


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as base:
        os.environ.update(UMEKO_DATA_DIR=base, PI_CODING_AGENT_DIR=str(Path(base) / 'agent'))
        smoke()
