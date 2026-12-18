"""Exercise the real settings loader with an offline catalog and real ZIP import."""
import json
import os
from pathlib import Path
import sys
import tempfile
from threading import Event
import shutil
from unittest.mock import patch

import shiboken6

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
temp = tempfile.TemporaryDirectory()
folder = Path(temp.name)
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
data['pets'].append(dict(data['pets'][0], id='hero', category='characters', download='dist/hero.zip'))
data['categories'] = [dict(id=k, name=n) for k,n in
                      [('animals','动物'), ('characters','人物'), ('fantasy','Fantasy')]]
data['pets'].extend(dict(data['pets'][0], id=f'dragon-{i}', category='fantasy') for i in range(10))
release = Event()
started = []


def download(root, path, dest, limit, cancel, timeout=180):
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
    wait(lambda: find(name) and find(name).isEnabled(), name)
    find(name).clicked.emit()


def shows(name, text):
    wait(lambda: find(name) and text in find(name).property('text'), name + ' ' + text)


try:
    with patch('app.pet_catalog.fetch', download):
        main.setProperty('page', 'settings')
        wait(lambda: find('globalSettingsSearch'), 'search')
        search = find('globalSettingsSearch')
        search.forceActiveFocus()
        for query in ('recommended pets', 'install pet', '推荐形象'):
            search.setProperty('text', query)
            QTest.qWait(150)
            wait(lambda: find('settingsSearchResult_pet-companion'), query)
        click('settingsSearchResult_pet-companion')
        wait(lambda: main.property('settingsTab') == 8 and find('petCompanionSettings'), 'tab 8')
        assert not pet.recommendedCatalog
        backend.setTheme('white')
        manager = backend.desktopPlugins
        with patch.object(manager, 'call_for', wraps=manager.call_for) as rpc:
            click('desktopPetRecommendedButton')
            shows('petAction_pup', '安装')
            assert 1 <= rpc.call_count <= 2, rpc.call_args_list
        cards = find('petCards')
        assert cards.property('count') == 12
        cards.setProperty('contentY', 70)
        QTest.qWait(50)
        offset = cards.property('contentY')
        image = find('petPreview_hero')
        action = find('petAction_hero')
        assert offset > 0 and image.property('source').isEmpty()
        release.set()
        wait(lambda: shiboken6.isValid(image) and image.property('source').isLocalFile(), 'preview')
        assert find('petAction_hero') is action and cards.property('contentY') == offset
        shows('petSize_hero', ' KB')
        shows('petCategory_fantasy', 'Fantasy')
        click('petCategory_fantasy')
        assert cards.property('count') == 10 and find('petAction_dragon-0')
        is_link = Path.is_symlink
        blocked = pet.pack_directory / 'dragon-0'
        with patch.object(Path, 'is_symlink', lambda path: path == blocked or is_link(path)):
            click('petAction_dragon-0')
            shows('petNotice', '已安装')
            QTest.qWait(1100)
            assert '已安装' in find('petNotice').property('text') and not pet.importing
        click('petCategory_animals')
        assert not find('petAction_hero')
        original = shutil.rmtree
        locked = []

        def cleanup(path, *args, **kwargs):
            if Path(path).parent == pet.catalog.staging and (pet.pack_directory / 'pup').exists() and not locked:
                locked.append(path)
                raise PermissionError()
            return original(path, *args, **kwargs)

        with patch('shutil.rmtree', cleanup), patch.object(pet, 'load_packs', wraps=pet.load_packs) as reload:
            click('petAction_pup')
            shows('petAction_pup', '已安装')
            assert locked and reload.called
        click('petCategory_characters')
        click('petAction_hero')
        wait(lambda: started and pet.recommendedImportId, 'download')
        token = pet.recommendedImportId
        main.setProperty('settingsTab', 0)
        wait(lambda: not find('petCompanionSettings'), 'unload')
        backend.setTheme('dark')
        main.setProperty('settingsTab', 8)
        click('desktopPetRecommendedButton')
        shows('petAction_hero', '取消')
        assert pet.recommendedImportId == token
        click('petAction_hero')
        shows('petNotice', '已取消')
        click('petAction_hero')
        shows('petNotice', '下载或校验失败')
        click('petRefresh')
        wait(lambda: not pet.recommendedStatus and not pet.recommendedLoading, 'clear status')
        assert not list(pet.catalog.staging.iterdir())
        assert not [w for w in warnings if 'desktop-pet' in w], warnings
        print('Pet catalog UI passed')
finally:
    release.set()
    backend.close()
    shiboken6.delete(engine)
    app.processEvents()
    temp.cleanup()
