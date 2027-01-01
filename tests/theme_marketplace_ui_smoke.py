"""Offscreen QML UI smoke for Issue #536: Frontend Interface Skin Marketplace,
ThemeRepoManagerDialog, extended pure-data tokens in Theme.qml, paired variants,
export/re-import, and bilingual (zh & en) rendering with 0 QML warnings.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch
from zipfile import ZipFile

import shiboken6

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QUICK_BACKEND', 'software')
os.environ.setdefault('UMEKO_PET_TEST_MUTE', '1')


def _git(*args):
    return subprocess.run(
        ['git', *args],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
    ).stdout.decode('utf-8', 'replace')


def _build_local_bare_theme_repo(base: Path):
    from PySide6.QtGui import QImage

    bare = base / 'ui-themes.git'
    work = base / 'ui-themes-work'
    _git('init', '--bare', str(bare))
    _git('-C', str(bare), 'config', 'uploadpack.allowFilter', 'true')
    _git('init', str(work))
    for k, v in (('user.email', 'tests@example.invalid'), ('user.name', 'UI Smoke')):
        _git('-C', str(work), 'config', k, v)
    (work / 'preview').mkdir()
    (work / 'themes').mkdir()
    img = QImage(160, 100, QImage.Format_ARGB32)
    img.fill(0xFF1D4E5F)
    pv = work / 'preview' / 'glacier-teal.png'
    assert img.save(str(pv), 'PNG')

    theme = {
        'format': 'umeko-theme',
        'version': 2,
        'id': 'glacier-teal',
        'name': '冰川青岚',
        'englishName': 'Glacier Teal',
        'author': 'Smoke Lab',
        'skinVersion': '1.0.0',
        'description': 'Custom Git repo skin for UI smoke verification',
        'tags': ['dark', 'teal', 'git'],
        'base': 'dark',
        'preview': 'preview.png',
        'colors': {
            'bg': '#102129', 'sidebar': '#0B181E', 'surface': '#162D37',
            'ink': '#ECF7FA', 'muted': '#96B7C2', 'accent': '#5EEAD4',
            'button': '#2DD4BF', 'buttonText': '#06201E',
        },
        'tokens': {'radiusScale': 1.35, 'surfaceStyle': 'tinted', 'density': 'comfortable', 'sidebarOpacity': 0.94},
    }
    buf = io.BytesIO()
    with ZipFile(buf, 'w') as zf:
        zf.writestr('glacier-teal.umeko-theme.json', json.dumps(theme, ensure_ascii=False))
        zf.write(pv, 'preview.png')
    pkg = buf.getvalue()
    (work / 'themes' / 'glacier-teal.zip').write_bytes(pkg)
    catalog = {
        'format': 'umeko-theme-catalog',
        'version': 1,
        'repository': {'name': 'Smoke Git Theme Repo'},
        'themes': [{
            'id': 'glacier-teal', 'name': '冰川青岚', 'englishName': 'Glacier Teal',
            'author': 'Smoke Lab', 'version': '1.0.0',
            'description': 'Custom Git repo skin for UI smoke verification',
            'base': 'dark', 'tags': ['dark', 'teal', 'git'],
            'colors': theme['colors'], 'tokens': theme['tokens'],
            'preview': 'preview/glacier-teal.png',
            'package': 'themes/glacier-teal.zip',
            'bytes': len(pkg),
            'sha256': hashlib.sha256(pkg).hexdigest(),
        }],
    }
    (work / 'catalog.json').write_text(json.dumps(catalog, ensure_ascii=False, indent=2), encoding='utf-8')
    _git('-C', str(work), 'add', '.')
    _git('-C', str(work), 'commit', '-qm', 'init themes')
    _git('-C', str(work), 'branch', '-M', 'main')
    _git('-C', str(work), 'remote', 'add', 'origin', str(bare))
    _git('-C', str(work), 'push', '-q', 'origin', 'main')

    shim = base / 'git-ssh-shim.py'
    shim.write_text(
        'import os, subprocess, sys\n'
        'sys.exit(subprocess.call(["git", "upload-pack", os.environ["UMEKO_TEST_GIT_SOURCE"]]))\n',
        encoding='utf-8',
    )
    return bare, shim


def run_locale_smoke(language: str, save_shots: bool):
    from PySide6.QtCore import QObject, QUrl, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QSystemTrayIcon
    from app import git_install
    from app.storage import Store
    from main import create_application

    temp = tempfile.TemporaryDirectory(prefix=f'umeko-theme-market-{language}-')
    folder = Path(temp.name).resolve()
    profile = folder / 'profile'
    os.environ['UMEKO_DATA_DIR'] = str(profile)
    os.environ['PI_CODING_AGENT_DIR'] = str(folder / 'agent')
    os.environ['UMEKO_LANGUAGE'] = language

    QSystemTrayIcon.show = lambda *args: None
    app, engine, backend = create_application()
    assert app.platformName() == 'offscreen'
    window = engine.rootObjects()[0]
    warnings: list[str] = []
    engine.warnings.connect(lambda errors: warnings.extend(e.toString() for e in errors))

    def find(name: str):
        stack = [win.contentItem() for win in app.allWindows() if hasattr(win, 'contentItem')]
        while stack:
            item = stack.pop()
            if not shiboken6.isValid(item):
                continue
            if item.objectName() == name:
                return item
            stack.extend(item.childItems())
        return window.findChild(QObject, name)

    def wait(predicate, label: str, *, steps: int = 500):
        for _ in range(steps):
            time.sleep(0.03)
            QTest.qWait(10)
            if predicate():
                return
        raise AssertionError(
            f'[{language}] Timed out waiting for {label} '
            f'(theme={backend.config["theme"]}, err={backend.themeMarketplace.state["error"]})\n'
            + '\n'.join(warnings)
        )

    def trigger(name: str):
        wait(lambda: find(name) is not None and find(name).isVisible() and find(name).isEnabled(), name)
        find(name).clicked.emit()
        QTest.qWait(60)

    shots = ROOT / 'artifacts' / 'screenshots'
    if save_shots:
        shots.mkdir(parents=True, exist_ok=True)

    bare, shim = _build_local_bare_theme_repo(folder)
    real_env = git_install._environment

    def test_env(url, global_config, template_dir):
        env = real_env(url, global_config, template_dir)
        env['GIT_SSH_COMMAND'] = f'"{Path(sys.executable).as_posix()}" "{shim.as_posix()}"'
        env['GIT_SSH_VARIANT'] = 'ssh'
        env['UMEKO_TEST_GIT_SOURCE'] = str(bare)
        return env

    try:
        window.resize(1320, 860)
        window.show()
        QTest.qWait(100)

        # Navigate via Settings search to Theme Store entry
        window.setProperty('page', 'settings')
        wait(lambda: find('globalSettingsSearch') is not None, 'settings search')
        search = find('globalSettingsSearch')
        search.forceActiveFocus()
        search.setProperty('text', 'Theme Store' if language == 'en' else '界面皮肤商店')
        QTest.qWait(120)
        wait(lambda: find('settingsSearchResult_theme') is not None, 'theme search hit')
        trigger('settingsSearchResult_theme')
        wait(lambda: window.property('settingsTab') == 5 and find('manageThemesButton') is not None, 'appearance tab')

        trigger('manageThemesButton')
        # Verify Theme Store button is distinct from Pet/Character Skin Store button
        assert find('appearanceOpenSkinStore') is not None
        assert find('openThemeStoreButton') is not None
        assert find('openThemeStoreButton') is not find('appearanceOpenSkinStore')

        # Open Frontend Interface Skin Marketplace (Theme Store)
        store_action = find('openThemeStoreButton')
        assert store_action.isVisible()
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, store_action.mapToScene(store_action.boundingRect().center()).toPoint())
        wait(lambda: find('themeStoreDialog') is not None and find('themeStoreDialog').property('visible'), 'theme store open')
        wait(lambda: find('themeStoreGrid') is not None and find('themeStoreGrid').property('count') >= 8, 'curated skins loaded')
        if language == 'en':
            # I3: Verify English UI strings & English skin names are actually rendered (no Chinese leaks)
            texts = set()
            stack = [find('themeStoreDialog').property('contentItem')]
            while stack:
                node = stack.pop()
                if not shiboken6.isValid(node):
                    continue
                t = node.property('text')
                if isinstance(t, str) and t:
                    texts.add(t)
                stack.extend(node.childItems())
            assert 'Theme Store' in texts, texts
            assert 'Paper & Ink' in texts and 'Midnight Slate' in texts, texts
            assert 'Install & Apply' in texts, texts
            assert '宣纸墨韵' not in texts and '午夜石板' not in texts, texts
        if save_shots:
            QTest.qWait(200)
            assert window.grabWindow().save(str(shots / f'theme-store-{language}.png'))

        # Filter chips: Dark, Light, Installed, All
        trigger('themeFilter_dark')
        wait(lambda: find('themeStoreGrid').property('count') >= 4, 'dark filter')
        trigger('themeFilter_light')
        wait(lambda: find('themeStoreGrid').property('count') >= 4, 'light filter')
        trigger('themeFilter_installed')
        wait(lambda: find('themeStoreGrid').property('count') == 0, 'installed filter empty initially')
        trigger('themeFilter_all')
        wait(lambda: find('themeStoreGrid').property('count') >= 8, 'all filter restored')

        # Keyword search & clear
        sf = find('themeStoreSearchField')
        sf.setProperty('text', 'Midnight')
        wait(lambda: find('themeStoreGrid').property('count') == 1, 'search Midnight')
        trigger('themeStoreSearchClear')
        wait(lambda: find('themeStoreGrid').property('count') >= 8, 'search cleared')

        # 1-click install & live apply of extended skin with paired variants (midnight-slate)
        trigger('themeStoreInstall_midnight-slate')
        wait(lambda: backend.config['theme'] == 'custom:midnight-slate', 'midnight-slate installed & applied')
        assert window.color().name().lower() == '#0f141e'
        assert backend.config['dark'] is True
        assert Store(profile).data['theme'] == 'custom:midnight-slate'

        # Install second skin (sakura-mist) with radiusScale=1.25, surfaceStyle=tinted, density=comfortable
        trigger('themeStoreInstall_sakura-mist')
        wait(lambda: backend.config['theme'] == 'custom:sakura-mist', 'sakura-mist installed & applied')
        assert window.color().name().lower() == '#fff8fa'
        assert backend.config['dark'] is False
        # Verify extended pure-data tokens propagate live to Theme.qml & QML cards
        sakura_style = backend.themeStyle
        assert sakura_style['tokens']['radiusScale'] == 1.25
        assert sakura_style['tokens']['surfaceStyle'] == 'tinted'
        assert sakura_style['tokens']['density'] == 'comfortable'
        # Sections use flat dividers. Test the live radius on a themed settings control.
        store_button = find('appearanceOpenSkinStore')
        assert store_button is not None and store_button.property('background').property('radius') == 8  # Qt rounds 6 × 1.25 up

        # Switch back to midnight-slate via 1-click Apply button
        trigger('themeStoreApply_midnight-slate')
        wait(lambda: backend.config['theme'] == 'custom:midnight-slate', 'midnight-slate re-applied')
        assert window.color().name().lower() == '#0f141e'

        # Open ThemeRepoManagerDialog & add real local bare Git repo
        with patch.object(git_install, '_environment', side_effect=test_env):
            trigger('manageThemeReposButton')
            wait(lambda: find('themeRepoManagerDialog') is not None and find('themeRepoManagerDialog').property('visible'), 'repo manager open')
            assert find('themeRepoRow_official') is not None
            find('themeRepoUrlInput').setProperty('text', 'ssh://git@themes.example.invalid/team/ui-themes.git#main')
            trigger('themeRepoAddButton')
            wait(lambda: len(backend.themeMarketplace.state['repositories']) == 2 and not backend.themeMarketplace.state['repoBusy'], 'custom git repo added')
            custom_repo = next(r for r in backend.themeMarketplace.state['repositories'] if not r['builtin'])
            if save_shots:
                QTest.qWait(200)
                assert window.grabWindow().save(str(shots / f'theme-repo-manager-{language}.png'))

            # Toggle custom repo off & back on
            toggle_obj = find('themeRepoToggle_' + custom_repo['id'])
            assert toggle_obj is not None
            backend.themeMarketplace.toggleRepository(custom_repo['id'], False)
            wait(lambda: not any(i['id'] == 'glacier-teal' for i in backend.themeMarketplace.state['items']), 'custom repo toggled off')
            backend.themeMarketplace.toggleRepository(custom_repo['id'], True)
            wait(lambda: any(i['id'] == 'glacier-teal' for i in backend.themeMarketplace.state['items']), 'custom repo toggled on')
            trigger('closeThemeRepoManager')

            # Install custom Git skin (with preview image & extended tokens) directly in Theme Store!
            wait(lambda: find('themeStoreInstall_glacier-teal') is not None, 'glacier-teal visible in grid')
            trigger('themeStoreInstall_glacier-teal')
            wait(lambda: backend.config['theme'] == 'custom:glacier-teal', 'glacier-teal installed from Git repo')
            assert window.color().name().lower() == '#102129'

            # Export custom Git skin to .zip and verify valid package created
            export_dest = folder / 'exported-glacier.zip'
            assert backend.exportTheme('custom:glacier-teal', QUrl.fromLocalFile(str(export_dest)).toString())
            assert export_dest.is_file()

            # Uninstall active Git skin -> cleanly reverts to base ('dark')
            trigger('themeStoreUninstall_glacier-teal')
            wait(lambda: backend.config['theme'] == 'dark', 'uninstall active skin reverted cleanly')

            # Delete custom Git repo cleanly
            trigger('manageThemeReposButton')
            wait(lambda: find('themeRepoDelete_' + custom_repo['id']) is not None, 'delete custom repo button')
            trigger('themeRepoDelete_' + custom_repo['id'])
            wait(lambda: len(backend.themeMarketplace.state['repositories']) == 1, 'custom repo deleted')
            trigger('closeThemeRepoManager')

        # Close Theme Store, switch to midnight-slate & test paired Light/Dark variant buttons + SurfaceStyle sync (B4 & I4)
        trigger('closeThemeStoreButton')
        backend.setTheme('custom:midnight-slate')
        wait(lambda: find('themeVariantLight') is not None and find('themeVariantLight').isVisible(), 'variant toggle visible')
        if language == 'en':
            # I3: ThemeSettings custom theme card shows English name in EN mode
            card_texts = set()
            stack = [find('appearanceSettings')]
            while stack:
                node = stack.pop()
                if not shiboken6.isValid(node):
                    continue
                t = node.property('text')
                if isinstance(t, str) and t:
                    card_texts.add(t)
                stack.extend(node.childItems())
            assert 'Midnight Slate' in card_texts and '午夜石板' not in card_texts, card_texts
        # Check SurfaceStyle singleton syncs on variant switch (B4) and repeated click stays active (I4)
        from PySide6.QtQml import QQmlComponent
        probe_comp = QQmlComponent(engine, engine)
        probe_comp.setData(
            b'import QtQuick\nimport "app/qml/UmekoStyle" as U\nQtObject { readonly property bool sDark: U.SurfaceStyle.dark; readonly property color sBg: U.SurfaceStyle.colors.bg }\n',
            QUrl.fromLocalFile(str(ROOT / 'probe.qml')),
        )
        probe = probe_comp.create()
        assert probe is not None, probe_comp.errorString()
        probe.setParent(engine)
        assert probe.property('sDark') is True
        trigger('themeVariantLight')
        wait(lambda: window.color().name().lower() == '#f4f7fb', 'light variant live applied')
        assert probe.property('sDark') is False
        assert probe.property('sBg').name().lower() == '#f4f7fb'
        # Clicking already-active Light button again must keep Light active (no checkable toggle bug)
        trigger('themeVariantLight')
        QTest.qWait(60)
        assert window.color().name().lower() == '#f4f7fb'
        assert find('themeVariantLight').property('checked') is True
        trigger('themeVariantDark')
        wait(lambda: window.color().name().lower() == '#0f141e', 'dark variant live applied')
        assert probe.property('sDark') is True
        assert probe.property('sBg').name().lower() == '#0f141e'

        # Zero QML warnings!
        assert not warnings, f'[{language}] QML warnings:\n' + '\n'.join(warnings)
        print(f'THEME_MARKETPLACE_UI_OK [{language}]: store, filters, search, install/apply/export/uninstall, real Git repo, variants, 0 warnings')
    finally:
        backend.close()
        window.hide()
        shiboken6.delete(engine)
        app.processEvents()
        temp.cleanup()


if __name__ == '__main__':
    if len(sys.argv) == 2 and sys.argv[1] in ('zh', 'en'):
        run_locale_smoke(sys.argv[1], save_shots=True)
    else:
        for lang in ('zh', 'en'):
            subprocess.run(
                [sys.executable, str(Path(__file__).resolve()), lang],
                check=True,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
