"""Git dialog, skin repository manager, and localization contracts."""
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PET = ROOT / 'umeko-plugins/desktop-pet'
QML = ROOT / 'app/qml'


class GitDialogTests(unittest.TestCase):
    def test_pet_settings_uses_skin_store_not_single_git_import(self):
        settings = (PET / 'qml/Settings.qml').read_text(encoding='utf8')
        self.assertIn('openSkinCatalog', settings)
        self.assertIn('皮肤商店…', settings)
        self.assertNotIn('desktopPetImportGitButton', settings)
        self.assertNotIn('importAppearanceFromGit', settings)

    def test_skin_catalog_and_repo_manager_contracts(self):
        catalog_qml = (QML / 'SkinCatalogDialog.qml').read_text(encoding='utf8')
        repo_qml = (QML / 'SkinRepoManagerDialog.qml').read_text(encoding='utf8')
        for part in ('skinRepoSelector', 'manageSkinReposButton', 'skinScopePet',
                     'skinScopeCharacter', 'skinSearchField', 'skinFormat_', 'skinCollection_'):
            with self.subTest(part=part):
                self.assertIn(part, catalog_qml)
        for part in ('skinRepoNameInput', 'skinRepoUrlInput', 'skinRepoAddButton',
                     'addSkinRepository', 'selectSkinRepository', 'removeSkinRepository'):
            with self.subTest(part=part):
                self.assertIn(part, repo_qml)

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

    def test_manifest_exposes_skin_catalog(self):
        manifest = json.loads((PET / 'manifest.json').read_text(encoding='utf8'))
        methods = manifest['agent']['methods']
        self.assertIn('openSkinCatalog', methods)
        self.assertNotIn('importAppearanceFromGit', methods)

    def test_disclaimer_and_already_installed_translation(self):
        disclaimer = '可信来源的 ZIP 或 Git 仓库'
        english = (QML / 'english.js').read_text(encoding='utf8')
        self.assertIn('该插件版本已安装；请先卸载或使用新版本号', english)
        self.assertIn(disclaimer, english)
        self.assertIn(disclaimer, (QML / 'DesktopPluginsPage.qml').read_text(encoding='utf8'))
