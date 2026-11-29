"""Persistence and external-edit behavior for the Feishu notification settings."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from app.storage import Store

WEBHOOK = 'https://open.feishu.cn/open-apis/bot/v2/hook/AbCdEfGhIjKlMnOpQrStUvWx'


def plain(value, decrypt=False, account=''):
    """Stand-in for the system credential store in tests."""
    return value


class FeishuSettingsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='umeko-feishu-settings-')
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.patch = patch('app.storage.protect', side_effect=plain)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def disk(self):
        return json.loads((self.directory / 'settings.json').read_text(encoding='utf-8'))

    def test_defaults_and_round_trip(self):
        store = Store(self.directory)
        self.assertEqual(store.data['feishu'],
                         {'webhook': '', 'secret': '', 'notifyFinished': False})
        store.data['feishu'].update(webhook=WEBHOOK, secret='sekret', notifyFinished=False)
        store.save()
        self.assertEqual(self.disk()['feishu'],
                         {'webhook': WEBHOOK, 'secret': 'sekret', 'notifyFinished': False})
        again = Store(self.directory)
        self.assertEqual(again.data['feishu'],
                         {'webhook': WEBHOOK, 'secret': 'sekret', 'notifyFinished': False})

    def test_invalid_saved_values_are_dropped(self):
        (self.directory / 'settings.json').write_text(json.dumps({
            'feishu': {'webhook': 'http://example.com/hook', 'secret': 'x' * 200,
                       'notifyFinished': True}}), encoding='utf-8')
        store = Store(self.directory)
        self.assertEqual(store.data['feishu'],
                         {'webhook': '', 'secret': '', 'notifyFinished': True})

    def test_an_external_edit_is_merged(self):
        store = Store(self.directory)
        store.save()
        data = self.disk()
        data['feishu'] = {'webhook': WEBHOOK, 'secret': 'changed', 'notifyFinished': False}
        (self.directory / 'settings.json').write_text(json.dumps(data, indent=2), encoding='utf-8')
        notices = []
        store.external_change = lambda keys, invalid: notices.append((keys, invalid))
        store.save()
        self.assertEqual(store.data['feishu'],
                         {'webhook': WEBHOOK, 'secret': 'changed', 'notifyFinished': False})
        self.assertEqual(self.disk()['feishu'],
                         {'webhook': WEBHOOK, 'secret': 'changed', 'notifyFinished': False})
        self.assertEqual(notices, [(['feishu'], False)])

    def test_an_invalid_external_edit_is_ignored(self):
        store = Store(self.directory)
        store.data['feishu'].update(webhook=WEBHOOK)
        store.save()
        data = self.disk()
        data['feishu'] = {'webhook': 'bad', 'secret': '', 'notifyFinished': True}
        (self.directory / 'settings.json').write_text(json.dumps(data, indent=2), encoding='utf-8')
        notices = []
        store.external_change = lambda keys, invalid: notices.append((keys, invalid))
        store.save()
        self.assertEqual(store.data['feishu']['webhook'], WEBHOOK)
        self.assertEqual(notices, [])
        # A later real change rewrites the ignored value with the retained one.
        store.data['ui']['sidebarWidth'] = 310
        store.save()
        self.assertEqual(self.disk()['feishu']['webhook'], WEBHOOK)


if __name__ == '__main__':
    unittest.main()
