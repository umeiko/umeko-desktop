"""Exercise the desktop launch used by ACP and the CLI with real QML."""
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.update(QT_QPA_PLATFORM='offscreen', QT_QUICK_BACKEND='software')


def main():
    with tempfile.TemporaryDirectory(prefix='umeko-cli-launch-') as profile, patch.dict(os.environ, {
            'UMEKO_DATA_DIR': profile, 'PI_CODING_AGENT_DIR': str(Path(profile) / 'agent')}), \
            patch.object(sys, 'argv', [sys.argv[0], '--cli-host']):
        from tests.login_startup_launch_smoke import TrayFixture, NotificationFixture
        from main import create_application
        from PySide6.QtGui import QWindow

        # Do not let a late hide mask a visible frame during engine.load().
        with patch('app.tray.TrayController', TrayFixture), \
                patch('app.notifications.TaskNotifications', NotificationFixture):
            app, engine, backend = create_application()
            try:
                window = engine.rootObjects()[0]
                pet = backend.desktopPlugins.pet
                assert not window.isVisible()
                app.processEvents()
                assert not window.isVisible() and not backend.serverRunning
                assert pet.config['visible'] and not pet.visible
                assert not any(w.isVisible() for w in app.topLevelWindows())

                # Tray-less desktops can expose a minimized taskbar entry.
                window.showMinimized()
                app.processEvents()
                assert window.visibility() == QWindow.Minimized and not pet.visible
                window.showNormal()
                app.processEvents()
                assert window.visibility() == QWindow.Windowed and pet.visible
                window.hide()
                assert pet.visible, 'Normal tray behavior must resume after the first explicit open'
                print('CLI_HOST_LAUNCH_OK')
            finally:
                backend.close()
                import shiboken6
                shiboken6.delete(engine)
                app.processEvents()


if __name__ == '__main__':
    main()
