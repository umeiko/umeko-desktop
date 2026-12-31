"""English texts of remote-project messages, through the real I18n.qml."""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

TEXTS = {
    '仅用密码登录': 'Password only',
    '同时配置 SSH 密钥免密登录': 'Also set up passwordless SSH key login',
    '缺少用户名。如果你用 alice 登录，请填写 alice@%1。': 'Username missing. If you sign in as alice, enter alice@%1.',
    '请把端口号单独填在「端口」栏。': 'Enter the port number separately in the Port field.',
    '该文件不在当前远程项目中：dev-linux:/srv/other/a.txt': 'This file is not in the current remote project: dev-linux:/srv/other/a.txt',
    '附件超过 20 MiB，无法上传到服务器': 'Attachments over 20 MiB cannot be uploaded to the server',
    '图片超过 10 MiB，无法在查看器中预览': 'Images over 10 MiB cannot be previewed in the image viewer',
}


def qml_check():
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    os.environ.setdefault('QT_QUICK_BACKEND', 'software')
    from PySide6.QtCore import Property, QObject, QUrl
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQml import QQmlComponent, QQmlEngine

    class Backend(QObject):
        @Property(str, constant=True)
        def language(self):
            return 'en'

    app = QGuiApplication.instance() or QGuiApplication([])
    engine = QQmlEngine()
    backend = Backend()
    engine.rootContext().setContextProperty('backend', backend)
    source = ('import QtQuick\nimport "%s"\nQtObject { property string out: JSON.stringify(%s.map(value => I18n.t(value))) }'
              % (QUrl.fromLocalFile(str(ROOT / 'app/qml')).toString(), json.dumps(list(TEXTS))))
    component = QQmlComponent(engine)
    component.setData(source.encode('utf-8'), QUrl.fromLocalFile(str(ROOT / 'tests/remote-texts.qml')))
    item = component.create()
    if item is None:
        print(component.errorString())
        return 1
    print('RESULT ' + item.property('out'))
    del item, app
    return 0


class RemoteTextsI18nTests(unittest.TestCase):
    def test_english_ui_translates_remote_messages(self):
        from app import remote_attachments, remote_previews
        self.assertIn(remote_attachments.UPLOAD_LIMIT_TEXT, TEXTS)
        self.assertIn(remote_previews.TRUNCATED_IMAGE_TEXT, TEXTS)
        # A separate process: other tests may already own a non-GUI application.
        result = subprocess.run([sys.executable, str(Path(__file__).resolve()), '--qml-check'],
                                env=dict(os.environ, QT_QPA_PLATFORM='offscreen', QT_QUICK_BACKEND='software'),
                                capture_output=True, text=True, encoding='utf-8', timeout=60,
                                creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        line = next(line for line in result.stdout.splitlines() if line.startswith('RESULT '))
        self.assertEqual(json.loads(line[len('RESULT '):]), list(TEXTS.values()))


if __name__ == '__main__':
    if '--qml-check' in sys.argv:
        sys.exit(qml_check())
    unittest.main()
