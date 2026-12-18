"""Git dialog and localization contracts, paired with git_install_ui_smoke.py."""
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PET = ROOT / 'umeko-plugins/desktop-pet'
QML = ROOT / 'app/qml'


class GitDialogTests(unittest.TestCase):
    def test_pet_response_identity_and_cleanup(self):
        settings = (PET / 'qml/Settings.qml').read_text(encoding='utf8')
        for part in ('id!==root.gitImportCallId', 'root.gitImportCallId!==id',
                     'completed.importId!==root.gitImportToken', 'Component.onDestruction',
                     'desktopPetGitCancelStatusButton', 'root.sdk.t(root.snapshot.state.importStatus)',
                     'enabled:!root.gitImportToken', 'placeholderTextColor:root.sdk.colors.muted',
                     'onAccepted:gitImportDialog.startImport()'):
            with self.subTest(part=part):
                self.assertIn(part, settings)

    def test_filename_error_prefixes(self):
        source = (QML / 'I18n.qml').read_text(encoding='utf8')
        english = (QML / 'english.js').read_text(encoding='utf8')
        pattern = source.split('const packError = text.match(/')[1].split('/)')[0]
        for prefix in '无法读取形象文件|形象目录包含非目录特殊文件|形象目录包含非普通文件|插件缺少文件或使用了符号链接'.split('|'):
            with self.subTest(prefix=prefix):
                match = re.fullmatch(pattern, prefix + '：cat.png')
                self.assertEqual(match.groups(), (prefix, 'cat.png'))
                self.assertIn('"' + prefix + '："', english)
        self.assertIn('English.strings[prefix] + packError[2]', source)

    def test_plugin_dialog_reset_and_contrast(self):
        dialog = (QML / 'GitInstallDialog.qml').read_text(encoding='utf8')
        for part in ('if (confirming) return', '!manager.busy', 'root.inspecting || root.confirming',
                     'placeholderTextColor: Theme.muted', 'onAccepted: root.begin()'):
            with self.subTest(part=part):
                self.assertIn(part, dialog)

    def test_manifest_describes_explicit_selection(self):
        manifest = json.loads((PET / 'manifest.json').read_text(encoding='utf8'))
        method = manifest['agent']['methods']['importAppearanceFromGit']
        self.assertIn('selectAppearance', method['description'])
        self.assertIn('不会自动切换', method['description'])

    def test_disclaimer_and_already_installed_translation(self):
        disclaimer = '可信来源的 ZIP 或 Git 仓库'
        english = (QML / 'english.js').read_text(encoding='utf8')
        self.assertIn('该插件版本已安装；请先卸载或使用新版本号', english)
        self.assertIn(disclaimer, english)
        self.assertIn(disclaimer, (QML / 'DesktopPluginsPage.qml').read_text(encoding='utf8'))
