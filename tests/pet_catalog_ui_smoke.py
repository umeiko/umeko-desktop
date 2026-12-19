"""Exercise the unified SkinCatalogDialog & SkinRepoManagerDialog with offline v2 catalog & real ZIP import."""
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from threading import Event
import shutil
import zipfile
from unittest.mock import patch

import shiboken6

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
temp = tempfile.TemporaryDirectory()
folder = Path(temp.name).resolve()
os.environ.update(UMEKO_DATA_DIR=str(folder / 'profile'), PI_CODING_AGENT_DIR=str(folder / 'agent'),
                  UMEKO_LANGUAGE='zh', QT_QPA_PLATFORM='offscreen', QT_QUICK_BACKEND='software')
from PySide6.QtCore import QObject
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QSystemTrayIcon
from tests.test_pet_catalog import fixture
from main import create_application

QSystemTrayIcon.show = lambda *args: None
app, engine, backend = create_application()
assert app.platformName() == 'offscreen'
main = engine.rootObjects()[0]
pet = backend.desktopPlugins.pet
warnings = []
engine.warnings.connect(lambda errors: warnings.extend(e.toString() for e in errors))

data, package = fixture(folder)
# Upgrade test fixture to v2 unified schema with v1/v2 pets, fine-grained categories/collections & main character
char_buf = io.BytesIO()
with zipfile.ZipFile(char_buf, 'w') as zf:
    zf.write(folder / 'idle.png', 'avatar.png')
    zf.writestr('manifest.json', json.dumps({
        'format': 'umeko-character', 'version': 1,
        'id': 'star-assistant', 'name': '星导助手',
        'assets': {'picker': 'avatar.png', 'avatarSmile': 'avatar.png'},
    }))
char_package = char_buf.getvalue()

data['version'] = 2
data['categories'] = [
    {'id': 'memes', 'name': '网络热梗', 'englishName': 'Memes'},
    {'id': 'animals', 'name': '萌宠动物', 'englishName': 'Animals'},
    {'id': 'original', 'name': '原创形象', 'englishName': 'Original'},
]
data['collections'] = [
    {'id': 'internet-memes', 'category': 'memes', 'name': '抽象热梗'},
    {'id': 'dogs', 'category': 'animals', 'name': '狗狗'},
]
data['pets'] = [
    {**data['pets'][0], 'id': 'pup', 'name': '拉布拉多', 'category': 'animals', 'collection': 'dogs',
     'skinFormat': 'v1', 'tags': ['狗狗', '萌宠']},
    {**data['pets'][0], 'id': 'hero', 'name': '圆头耄耋', 'category': 'memes', 'collection': 'internet-memes',
     'skinFormat': 'v2', 'format': 'live2d', 'tags': ['耄耋', 'Live2D', '哈气'], 'download': 'dist/hero.zip'},
]
data['mainCharacters'] = [
    {
        'id': 'star-assistant', 'kind': 'character', 'name': '星导助手', 'englishName': 'Star Assistant',
        'category': 'original', 'collection': '', 'tags': ['原创', '主角色'],
        'version': '1.0.0', 'description': '测试社区主角色包',
        'preview': 'preview/main-characters/star-assistant.png',
        'download': 'dist/main-characters/star-assistant.zip',
        'bytes': len(char_package), 'sha256': hashlib.sha256(char_package).hexdigest(),
    }
]

release = Event()
started = []


def download(root, path, dest, limit, cancel, timeout=180, **_kwargs):
    if path == 'catalog.json':
        dest.write_text(json.dumps(data), encoding='utf8')
    elif path.endswith('.png'):
        assert release.wait(15)
        dest.write_bytes((folder / 'idle.png').read_bytes())
    elif path == 'dist/hero.zip':
        started.append(path)
        if len(started) == 1:
            assert cancel.wait(20)
            raise InterruptedError()
        raise OSError()
    elif path == 'dist/main-characters/star-assistant.zip':
        dest.write_bytes(char_package)
    else:
        dest.write_bytes(package)


def find(name):
    stack = [win.contentItem() for win in app.allWindows() if hasattr(win, 'contentItem')]
    while stack:
        item = stack.pop()
        if not shiboken6.isValid(item):
            continue
        if item.objectName() == name:
            return item
        stack.extend(item.childItems())
    return main.findChild(QObject, name)


def wait(predicate, message):
    for _ in range(400):
        QTest.qWait(20)
        if predicate():
            return
    raise AssertionError(message + '\n' + '\n'.join(warnings))


def click(name):
    wait(lambda: find(name) and find(name).isVisible() and find(name).isEnabled(), name)
    find(name).clicked.emit()
    QTest.qWait(40)


try:
    main.resize(1280, 840)
    main.show()
    QTest.qWait(80)
    with patch('app.pet_catalog.fetch', download):
        main.setProperty('page', 'settings')
        wait(lambda: find('globalSettingsSearch'), 'search')
        search = find('globalSettingsSearch')
        search.forceActiveFocus()
        for query in ('recommended pets', '皮肤商店', '皮肤仓库'):
            search.setProperty('text', query)
            QTest.qWait(150)
            wait(lambda: find('settingsSearchResult_pet-companion'), query)
        click('settingsSearchResult_pet-companion')
        wait(lambda: main.property('settingsTab') == 8 and find('petCompanionSettings'), 'tab 8')
        backend.setTheme('white')

        # Open unified SkinCatalogDialog from Desktop Companion settings
        click('desktopPetRecommendedButton')
        wait(lambda: find('skinCatalogDialog') and find('skinCatalogDialog').property('visible'), 'skin catalog open')
        wait(lambda: find('skinAction_pup') and find('skinAction_hero'), 'cards rendered')
        assert find('skinCatalogGrid').property('count') == 2

        # Verify async preview image loads cleanly
        release.set()
        wait(lambda: find('skinPreview_hero') and find('skinPreview_hero').property('source').isLocalFile(), 'hero preview')
        wait(lambda: find('skinPreview_pup') and find('skinPreview_pup').property('source').isLocalFile(), 'pup preview')

        # Test v1 / v2 skin format filter
        click('skinFormat_v2')
        wait(lambda: find('skinCatalogGrid').property('count') == 1, 'v2 filter')
        assert find('skinAction_hero') is not None
        click('skinFormat_v1')
        wait(lambda: find('skinCatalogGrid').property('count') == 1, 'v1 filter')
        assert find('skinAction_pup') is not None
        click('skinFormat_all')
        wait(lambda: find('skinCatalogGrid').property('count') == 2, 'all formats')

        # Test keyword search
        field = find('skinSearchField')
        field.setProperty('text', '哈气')
        wait(lambda: find('skinCatalogGrid').property('count') == 1, 'keyword search')
        click('skinSearchClear')
        wait(lambda: find('skinCatalogGrid').property('count') == 2, 'clear search')

        # Test Level-1 category & Level-2 collection filter
        click('skinCategory_memes')
        wait(lambda: find('skinCatalogGrid').property('count') == 1 and find('skinCollection_internet-memes'), 'memes category')
        click('skinCategory_')
        wait(lambda: find('skinCatalogGrid').property('count') == 2, 'all category')

        # Install pet & verify activate button appears
        click('skinAction_pup')
        wait(lambda: find('skinActivate_pup') and find('skinActivate_pup').isVisible(), 'pup installed')
        click('skinActivate_pup')
        wait(lambda: pet.config['appearance'] == 'pup', 'pup activated')

        # Switch to Main Character tab & install main character pack
        click('skinScopeCharacter')
        wait(lambda: find('skinAction_star-assistant'), 'main character card')
        click('skinAction_star-assistant')
        wait(lambda: find('skinActivate_star-assistant') and find('skinActivate_star-assistant').isVisible(), 'character installed')

        # Switch back to Pet tab, test install cancel & dark theme
        click('skinScopePet')
        backend.setTheme('dark')
        click('skinAction_hero')
        wait(lambda: started and pet.recommendedImportId, 'download started')
        click('skinAction_hero')  # Cancel
        wait(lambda: '已取消' in (find('skinCatalogNotice').property('text') or ''), 'cancel notice')

        # Open SkinRepoManagerDialog
        click('manageSkinReposButton')
        wait(lambda: find('skinRepoManagerDialog') and find('skinRepoManagerDialog').property('visible'), 'repo manager open')
        assert find('skinRepoRow_official') is not None
        click('closeSkinRepoManager')
        click('skinCatalogRefresh')
        wait(lambda: not pet.recommendedLoading and not pet.recommendedStatus, 'refresh clear')

        assert not [w for w in warnings if any(k in w for k in ('SkinCatalog', 'SkinRepo', 'desktop-pet'))], warnings
        print('Unified SkinCatalogDialog & SkinRepoManagerDialog smoke passed in light & dark themes')
finally:
    backend.close()
    shiboken6.delete(engine)
    app.processEvents()
    temp.cleanup()
