"""Status line of the picker's remote tab: detecting a machine, connecting (which
prepares the remote component), reconnecting and failure each read differently,
and every text has an English translation."""
import json
import re
import unittest
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QObject, Property, QUrl
from PySide6.QtQml import QJSEngine, QQmlComponent, QQmlEngine

ROOT = Path(__file__).resolve().parents[1]
APP = QCoreApplication.instance() or QCoreApplication([])


def load(engine, name):
    source = (ROOT / 'app/qml' / name).read_text(encoding='utf-8').replace('.pragma library', '')
    result = engine.evaluate(source, name)
    assert not result.isError(), result.toString()


class LanguageBackend(QObject):
    @Property(str, constant=True)
    def language(self): return 'en'


def translate(text):
    engine = QQmlEngine()
    backend = LanguageBackend()
    engine.rootContext().setContextProperty('backend', backend)
    component = QQmlComponent(engine)
    component.setData(('import QtQuick\nimport "%s"\nQtObject { property string out: I18n.t(%s) }'
                       % (QUrl.fromLocalFile(str(ROOT / 'app/qml')).toString(), json.dumps(text))).encode('utf-8'),
                      QUrl.fromLocalFile(str(ROOT / 'tests/translate.qml')))
    item = component.create()
    assert item is not None, component.errorString()
    value = item.property('out')
    del item, component, engine, backend
    return value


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

    def test_download_shows_progress_and_the_cache_folder(self):
        row = {'state': 'connecting', 'download': {'asset': 'codex-exec-server-x86_64-unknown-linux-musl.tar.gz',
                                                   'cacheDir': 'C:\\cache\\rust-v0.172.0', 'received': 4520355, 'total': 30198989}}
        status = self.describe(row)
        self.assertEqual((status['busy'], status['error'], status['text']), (True, False, '正在下载远程组件…'))
        self.assertEqual(status['detail'], '已下载 4.3 MB / 28.8 MB')
        self.assertEqual(status['hint'], '也可将 codex-exec-server-x86_64-unknown-linux-musl.tar.gz 放到本机缓存目录 '
                                         'C:\\cache\\rust-v0.172.0，放好后自动继续。')
        self.assertEqual(self.describe({**row, 'download': {'asset': 'a.tar.gz', 'received': 0, 'total': 0}})['detail'], '已下载 0.0 MB')
        # Same unit as the client update download (AboutPage.qml: bytes / 1048576 + " MB"):
        # the packaged 28,807,304-byte Linux asset reads 27.5 MB.
        self.assertEqual(self.describe({**row, 'download': {'asset': 'a.tar.gz', 'received': 28807304, 'total': 28807304}})['detail'],
                         '已下载 27.5 MB / 27.5 MB')
        self.assertEqual(self.describe({**row, 'state': 'reconnecting'})['text'], '正在下载远程组件…')
        self.assertEqual(self.describe({'state': 'connected', 'download': row['download']})['text'], '')

    def test_a_discarded_cache_file_is_named_while_downloading_again(self):
        row = {'state': 'connecting', 'download': {'asset': 'a.tar.gz', 'cacheDir': 'C:\\cache\\v1', 'received': 0, 'total': 0,
                                                   'discarded': True}}
        status = self.describe(row)
        self.assertEqual(status['text'], '正在下载远程组件…')
        self.assertEqual(status['hint'], '本机缓存目录 C:\\cache\\v1 中的 a.tar.gz 校验值与发布版本不一致，已删除并重新下载。')

    def test_templated_status_texts_translate_to_english(self):
        cases = {
            '已下载 4.3 MB / 28.8 MB': 'Downloaded 4.3 MB / 28.8 MB',
            '正在连接服务器：build-linux': 'Connecting to the server: build-linux',
            '正在连接服务器：build-linux，已下载远程组件 2.1 MB / 28.8 MB':
                'Connecting to the server: build-linux. Downloaded the remote component: 2.1 MB / 28.8 MB',
            '也可将 a.tar.gz 放到本机缓存目录 C:\\cache\\v1，放好后自动继续。':
                'You can also place a.tar.gz in the local cache folder C:\\cache\\v1; connecting continues once it is there.',
            '正在下载远程组件…': 'Downloading the remote component…',
            '本机缓存目录 C:\\cache\\v1 中的 a.tar.gz 校验值与发布版本不一致，已删除并重新下载。':
                'a.tar.gz in the local cache folder C:\\cache\\v1 did not match the release checksum; it was deleted and is being downloaded again.',
            '本机缓存目录 C:\\Users\\me\\AppData\\Local\\Umeko\\remote-exec\\rust-v0.172.0 无法写入（EPERM），无法下载远程组件 a.tar.gz。请检查该目录的写入权限后重新连接。':
                'The local cache folder C:\\Users\\me\\AppData\\Local\\Umeko\\remote-exec\\rust-v0.172.0 cannot be written (EPERM), so the remote component a.tar.gz cannot be downloaded. Check write permission for that folder, then connect again.',
        }
        for source, english in cases.items():
            with self.subTest(source=source):
                self.assertEqual(translate(source), english)

    def test_connecting_progress_phases_and_upload_percent(self):
        discover = self.describe({'state': 'connecting', 'progress': {'phase': 'discover', 'percent': 12}})
        self.assertEqual(discover['text'], '正在连接并准备远程组件…')
        self.assertEqual(discover['percent'], 12)
        self.assertAlmostEqual(discover['progress'], 0.12)
        self.assertEqual(discover['phaseText'], '正在检查远程环境与架构…')
        self.assertEqual(translate(discover['phaseText']), 'Checking remote system and architecture…')

        upload = self.describe({'state': 'connecting', 'progress': {'phase': 'upload', 'percent': 54, 'sent': 15 * 1048576, 'total': 28 * 1048576}})
        self.assertEqual(upload['percent'], 54)
        self.assertEqual(upload['phaseText'], '正在上传远程引擎：15.0 MB / 28.0 MB')
        self.assertEqual(translate(upload['phaseText']), 'Uploading remote engine: 15.0 MB / 28.0 MB')

        indeterminate = self.describe({'state': 'connecting'})
        self.assertEqual(indeterminate['progress'], -1)
        self.assertEqual(indeterminate['percent'], -1)

    def test_picker_uses_the_status_texts(self):
        picker = (ROOT / 'app/qml/WorkspacePicker.qml').read_text(encoding='utf-8')
        self.assertIn('RemoteStatus.describe(selectedEnvRow, ensuringHost)', picker)
        # Connecting and reconnecting no longer share one hard-coded label.
        self.assertIsNone(re.search(r'text: I18n\.t\("正在重新连接"\)', picker))


if __name__ == '__main__':
    unittest.main()
