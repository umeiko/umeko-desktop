"""Status line of the picker's remote tab: detecting a machine, connecting (which
prepares the remote component), reconnecting and failure each read differently,
and every text has an English translation."""
import json
import re
import unittest
from pathlib import Path

from PySide6.QtCore import QCoreApplication
from PySide6.QtQml import QJSEngine

ROOT = Path(__file__).resolve().parents[1]
APP = QCoreApplication.instance() or QCoreApplication([])


def load(engine, name):
    source = (ROOT / 'app/qml' / name).read_text(encoding='utf-8').replace('.pragma library', '')
    result = engine.evaluate(source, name)
    assert not result.isError(), result.toString()


class RemoteConnectionStatusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = QJSEngine()
        load(cls.engine, 'remoteConnectionStatus.js')
        load(cls.engine, 'english.js')

    def describe(self, row, ensuring=False):
        value = self.engine.evaluate(f'JSON.stringify(describe({json.dumps(row)}, {json.dumps(ensuring)}))')
        self.assertFalse(value.isError(), value.toString())
        return json.loads(value.toString())

    def test_each_phase_has_its_own_text(self):
        cases = [
            (None, True, (True, False, '正在连接服务器…')),
            ({'state': 'connecting'}, False, (True, False, '正在连接并准备远程组件…')),
            ({'state': 'reconnecting', 'attempt': 2}, False, (True, False, '正在重新连接')),
            ({'state': 'error', 'message': 'boom'}, False, (False, True, '连接失败')),
            ({'state': 'connected'}, False, (False, False, '')),
            ({'state': 'disconnected'}, False, (False, False, '')),
            (None, False, (False, False, '')),
        ]
        for row, ensuring, expected in cases:
            with self.subTest(row=row, ensuring=ensuring):
                status = self.describe(row, ensuring)
                self.assertEqual((status['busy'], status['error'], status['text']), expected)

    def test_detecting_a_machine_wins_over_an_older_row_state(self):
        self.assertEqual(self.describe({'state': 'error', 'message': 'old'}, True)['text'], '正在连接服务器…')

    def test_failure_detail_is_the_connection_message(self):
        message = ('下载远程组件 codex-exec-server-x86_64-unknown-linux-musl.tar.gz 失败：下载连接超时。'
                   '可将该文件放到本机缓存目录 C:\\cache\\Umeko\\remote-exec\\rust-v0.172.0 后重新连接。')
        self.assertEqual(self.describe({'state': 'error', 'message': message})['detail'], message)
        self.assertEqual(self.describe({'state': 'error', 'sshError': 'Permission denied'})['detail'], 'Permission denied')

    def test_status_texts_are_translated(self):
        for key in ('正在连接服务器…', '正在连接并准备远程组件…', '正在重新连接', '连接失败'):
            with self.subTest(key=key):
                value = self.engine.evaluate(f'strings[{json.dumps(key)}]')
                self.assertTrue(value.isString(), key)

    def test_picker_uses_the_status_texts(self):
        picker = (ROOT / 'app/qml/WorkspacePicker.qml').read_text(encoding='utf-8')
        self.assertIn('RemoteStatus.describe(selectedEnvRow, ensuringHost)', picker)
        # Connecting and reconnecting no longer share one hard-coded label.
        self.assertIsNone(re.search(r'text: I18n\.t\("正在重新连接"\)', picker))


if __name__ == '__main__':
    unittest.main()
