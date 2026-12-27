import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call
from PySide6.QtCore import QObject, Signal, QCoreApplication
from app.slash_commands import SlashCommands

APP = QCoreApplication.instance() or QCoreApplication([])


class Plugins(QObject):
    changed = Signal()
    sessionPlugins = []
    enabled = True

    def skills_enabled(self, record):
        return self.enabled


class Backend(QObject):
    busy = kernelBusy = False
    viewChanged = Signal()
    jobDone = Signal(str, object)
    appearanceChanged = Signal()
    toast = Signal(str)

    def __init__(self):
        super().__init__()
        self._closing = False
        self.language = 'zh'
        self._release = Path('.')
        self._view = SimpleNamespace(key='first', workspace='', skill_modes={}, known_skills={}, cowork='')
        self.store = SimpleNamespace(data={'agent': {}})
        self.desktopPlugins = Plugins(self)
        self.piManagement = SimpleNamespace(_context=lambda: (self._release, '.', '.', {}))
        self.jobs = []

    def _job(self, name, work):
        self.jobs.append((name, work))


class SlashCommandTests(unittest.TestCase):
    def test_batch_forwards_the_whole_composer_prompt_and_send_result(self):
        self.b._view.workspace = 'project'
        self.b.send = Mock(return_value=True)
        errors = []
        self.b.toast.connect(errors.append)
        direct = '/batch 并行审阅 README.md 和 notes.md'
        selected = next(row for row in self.commands.entries if row['id'] == 'batch')
        completed = selected['command'] + '  review one\nand two'
        self.assertTrue(self.commands.execute(direct))
        self.assertTrue(self.commands.execute(completed))
        self.assertEqual(self.b.send.call_args_list, [call(direct), call(completed)])
        self.assertFalse(errors)

    def test_batch_respects_rejected_and_busy_sends(self):
        self.b.send = Mock(return_value=False)
        self.assertFalse(self.commands.execute('/batch review'))
        self.b.busy = True
        self.assertFalse(self.commands.execute('/batch another'))
        self.b.send.assert_called_once_with('/batch review')

    def test_invalid_slash_commands_never_send_a_prompt(self):
        self.b.send = Mock()
        errors = []
        self.b.toast.connect(errors.append)
        for text in ('/definitely_not_a_cmd', '/batching review', '/batch  ', '/compact extra'):
            with self.subTest(text=text):
                self.assertFalse(self.commands.execute(text))
                self.assertIn('请选择命令、Widget 或技能', errors.pop())
        self.b.send.assert_not_called()

    def test_batch_is_a_local_command_with_a_unified_icon_and_translation(self):
        self.b._view.workspace = 'project'
        self.commands.invalidate()
        batch = next(row for row in self.commands.entries if row['id'] == 'batch')
        self.assertEqual(batch['command'], '/batch')
        self.assertEqual(batch['group'], '命令')
        app = Path(__file__).resolve().parents[1] / 'app'
        self.assertTrue((app / 'icons' / (batch['icon'] + '.svg')).is_file())
        self.b.language = 'en'
        self.b.appearanceChanged.emit()
        en = next(row for row in self.commands.entries if row['id'] == 'batch')
        translations = (app / 'qml/english.js').read_text(encoding='utf-8')
        self.assertIn(f'"{batch["description"]}": "{en["description"]}"', translations)
        self.assertIn('"本批次并发上限": "Batch concurrency limit"', translations)
        self.assertIn('"确认批量切片": "Confirm batch"', translations)
        self.b._remote_project_for_workspace = lambda _: True
        self.commands.invalidate()
        self.assertFalse(any(row['id'] == 'batch' for row in self.commands.entries))

    def setUp(self):
        self.b = Backend()
        self.commands = SlashCommands(self.b)
        self.notifications = []
        self.commands.changed.connect(lambda: self.notifications.append(True))
        self.payload = {'ok': True, 'value': {'skills': [{'id':'fixture', 'name':'fixture',
            'path':'/skills/fixture/SKILL.md', 'attached':True, 'description':'A skill', 'scope':'global'}]}}

    def test_cached_opens_and_identical_background_refresh_do_not_reset_entries(self):
        c = self.commands
        c.refresh(); c.finished('slash-skills', self.payload)
        self.notifications.clear()
        rows = c.entries
        for _ in range(5):
            c.refresh(); self.b.desktopPlugins.changed.emit()
        self.assertEqual(len(self.b.jobs), 1)
        self.assertIs(c.entries, rows)
        self.assertFalse(self.notifications)
        c._loaded_at -= c.CACHE_SECONDS + 1
        c.refresh(); self.assertEqual(len(self.b.jobs), 2)
        c.finished('slash-skills', self.payload)
        self.assertIs(c.entries, rows)
        self.assertFalse(self.notifications)

    def test_disabled_widget_and_new_chat_do_not_reuse_another_catalog(self):
        c = self.commands
        c.refresh(); c.finished('slash-skills', self.payload)
        self.b.desktopPlugins.enabled = False; self.b.desktopPlugins.changed.emit()
        self.assertFalse(any(row['group'] == '技能' for row in c.entries))
        c.refresh(); self.assertEqual(len(self.b.jobs), 1)
        self.b.desktopPlugins.enabled = True; self.b.desktopPlugins.changed.emit()
        c.refresh(); self.assertEqual(len(self.b.jobs), 2)
        self.b._view.key = 'second'; self.b.viewChanged.emit()
        c.finished('slash-skills', self.payload)
        self.assertEqual(len(self.b.jobs), 3)
        self.assertFalse(any(row['group'] == '技能' for row in c.entries))

    def test_failure_is_retryable_and_explicit_reload_invalidates_the_cache(self):
        c = self.commands
        c.refresh(); c.finished('slash-skills', {'ok':False, 'value':'fixture failure'})
        c.refresh(); self.assertEqual(len(self.b.jobs), 2)
        c.finished('slash-skills', self.payload)
        c.invalidate(); c.refresh()
        self.assertEqual(len(self.b.jobs), 3)

    def test_skill_menu_normalizes_and_limits_default_and_localized_descriptions(self):
        source = self.payload['value']['skills'][0]
        original = '  First\tline.\r\n第二行\u2028含\x00格式。  '
        source.update(description=original, descriptions={'zh': '多行\u2029简介 ' + '字' * 400})
        self.commands.refresh()
        self.commands.finished('slash-skills', self.payload)

        def displayed():
            return next(row['description'] for row in self.commands.entries if row['id'] == 'fixture')

        self.assertTrue(displayed().startswith('多行 简介 '))
        self.assertTrue(displayed().endswith('…'))
        self.assertLessEqual(len(displayed()), 240)
        self.b.language = 'en'
        self.b.appearanceChanged.emit()
        self.assertEqual(displayed(), 'First line. 第二行 含 格式。')
        self.assertEqual(source['description'], original)


if __name__ == '__main__':
    unittest.main()
