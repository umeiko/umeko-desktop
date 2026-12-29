"""Default white palette, retained grass palette, API selection and custom inheritance."""
import json
import os
from pathlib import Path
import sys
import tempfile
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
profile = tempfile.TemporaryDirectory(prefix='umeko-white-theme-', ignore_cleanup_errors=True)
os.environ.update(UMEKO_DATA_DIR=profile.name, UMEKO_LANGUAGE='zh', PI_CODING_AGENT_DIR=str(Path(profile.name)/'agent'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QUICK_BACKEND', 'software')
from PySide6.QtCore import Qt, QUrl
from PySide6.QtTest import QTest
from app.storage import Store
from main import create_application

app, engine, backend = create_application()
window = engine.rootObjects()[0]
warnings = []
engine.warnings.connect(lambda errors: warnings.extend(error.toString() for error in errors))
shots = ROOT/'artifacts/screenshots'
shots.mkdir(parents=True, exist_ok=True)


def descendants(root):
    yield root
    for child in root.childItems():
        yield from descendants(child)


def find(name):
    return next(item for item in descendants(window.contentItem()) if item.objectName() == name)


def click(name):
    item = find(name)
    point = item.mapToScene(item.boundingRect().center())
    if point.y() < 0 or point.y() >= window.height():
        flick = find('settingsScroll').property('contentItem')
        target_y = item.mapToItem(flick, item.boundingRect().center()).y()
        flick.setProperty('contentY', max(0, min(target_y - flick.height() / 2, flick.property('contentHeight') - flick.height())))
        QTest.qWait(80)
        point = item.mapToScene(item.boundingRect().center())
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point.toPoint())
    QTest.qWait(160)


def check_wallpaper(name, source, strength):
    layer = find(name)
    for _ in range(80):
        if layer.property('ready'):
            break
        QTest.qWait(25)
    assert layer.property('ready')
    assert Path(layer.property('source').toLocalFile()) == source
    assert layer.property('strength') == strength


def call(operation, arguments=None):
    response = backend._umeko_control.execute({'operation': operation, 'arguments': arguments or {}})
    if response.get('status') != 'accepted':
        return response
    for _ in range(100):
        current = backend._umeko_control.execute({
            'operation': 'jobs.get', 'arguments': {'id': response['jobId']},
        })['jobs'][0]
        if current['status'] in ('done', 'failed'):
            return current['result']
        QTest.qWait(20)
    raise AssertionError(response)


try:
    QTest.qWait(250)
    assert backend.config['theme'] == 'white' and not backend.config['dark']
    assert window.color().name() == '#ffffff'
    assert not app.windowIcon().isNull() and not backend._system_tray.tray.icon().isNull()
    assert backend.setCharacterEnabled(False)
    window.setProperty('page', 'settings')
    window.setProperty('settingsTab', 5)
    QTest.qWait(200)
    for name in ('white', 'light', 'dark', 'yanami', 'lemon-yellow'):
        assert find('theme_'+name).isVisible()
    labels = {item.property('text') for item in descendants(window.contentItem()) if item.isVisible() and isinstance(item.property('text'), str)}
    assert {'纯白', '草绿', '深色', '海盐蓝', '柠檬黄'} <= labels
    assert window.grabWindow().save(str(shots/'pure-white-theme-picker.png'))
    click('theme_light')
    assert window.color().name() == '#fcfcfa' and Store().data['theme'] == 'light'
    click('theme_white')
    assert window.color().name() == '#ffffff' and Store().data['theme'] == 'white'
    control = backend._umeko_control
    catalog = control.execute({'operation': 'themes.list'})
    assert catalog['ok'] and {'white', 'lemon-yellow'} <= set(catalog['builtins']), catalog
    click('theme_lemon-yellow')
    assert window.color().name() == '#fffced' and Store().data['theme'] == 'lemon-yellow'
    theme_image = ROOT / 'app/qml/wallpapers/lemon-yellow.png'
    window.setProperty('page', 'chat')
    check_wallpaper('chatWallpaperLayer', theme_image, 32)
    wallpaper = backend.chatWallpaper
    wallpaper.chooseImage(QUrl.fromLocalFile(str(ROOT / 'app/icons/app.png')))
    for _ in range(80):
        if not wallpaper.draft['busy']:
            break
        QTest.qWait(25)
    assert wallpaper.draft['source']
    assert wallpaper.apply(False, {**wallpaper.defaults, 'opacity': 20})
    custom_image = Path(QUrl(wallpaper.settings['source']).toLocalFile())
    check_wallpaper('chatWallpaperLayer', custom_image, 20)
    window.setProperty('page', 'settings')
    QTest.qWait(150)
    click('chatWallpaperSettings')
    check_wallpaper('wallpaperPreviewLayer', custom_image, 20)
    click('resetChatWallpaper')
    check_wallpaper('wallpaperPreviewLayer', theme_image, 32)
    click('applyChatWallpaper')
    window.setProperty('page', 'chat')
    check_wallpaper('chatWallpaperLayer', theme_image, 32)
    assert not wallpaper.settings['source']
    assert call('wallpaper.get')['wallpaper']['source'] == ''
    assert call('wallpaper.set', {'path': str(theme_image), 'config': {'opacity': 30}})['ok']
    assert call('wallpaper.set', {'config': {'mode': 'fit'}})['ok']
    saved = call('wallpaper.get')['wallpaper']
    assert saved['opacity'] == 30 and saved['mode'] == 'fit' and saved['source']
    assert not call('wallpaper.set', {'config': {'opacity': 36}})['ok']
    assert call('wallpaper.reset')['ok']
    check_wallpaper('chatWallpaperLayer', theme_image, 32)

    bundle = Path(profile.name) / 'fixture.zip'
    bundle_theme = {'format': 'umeko-theme', 'version': 1, 'id': 'fixture-pack',
                    'name': 'Fixture pack', 'base': 'light', 'colors': {'bg': '#F8F0D7'}}
    with ZipFile(bundle, 'w') as archive:
        archive.writestr('fixture.umeko-theme.json', json.dumps(bundle_theme))
        archive.write(theme_image, 'background.png')
        archive.writestr('wallpaper.json', '{"mode":"fit","opacity":28}')
    assert call('themes.import', {'path': str(bundle)})['ok']
    imported = Store().data
    assert imported['theme'] == 'custom:fixture-pack'
    assert imported['chatWallpaper']['opacity'] == 28 and imported['chatWallpaper']['mode'] == 'fit'
    assert window.color().name() == '#f8f0d7'
    invalid = Path(profile.name) / 'invalid.zip'
    with ZipFile(invalid, 'w') as archive:
        archive.writestr('fixture.json', json.dumps({**bundle_theme, 'id': 'invalid'}))
        archive.writestr('bad.png', b'not an image')
    assert not call('themes.import', {'path': str(invalid)})['ok']
    assert Store().data['theme'] == imported['theme']
    assert Store().data['chatWallpaper'] == imported['chatWallpaper']
    assert call('themes.remove', {'id': 'custom:fixture-pack'})['ok']
    assert call('wallpaper.reset')['ok']
    window.setProperty('page', 'settings')
    for identifier in ('dark', 'white'):
        result = control.execute({'operation': 'themes.select', 'arguments': {'id': identifier}})
        assert result['ok'] and backend.config['theme'] == identifier, result
    custom = Path(profile.name)/'white-theme.json'
    custom.write_text(json.dumps({'format':'umeko-theme', 'version':1, 'id':'blue-white', 'name':'Test white',
                                 'base':'white', 'colors':{'accent':'#2356ce'}}), encoding='utf-8')
    assert backend.importTheme(str(custom))
    QTest.qWait(100)
    assert window.color().name() == '#ffffff'
    backend.removeTheme('custom:blue-white')
    assert backend.config['theme'] == 'white'
    backend.setDark(True)
    backend.setDark(False)
    assert backend.config['theme'] == 'white'
    window.setProperty('page', 'chat')
    QTest.qWait(150)
    click('promptInput')
    # Record the actual focused input and default branding at native UI size.
    QTest.qWait(200)
    assert window.grabWindow().save(str(shots/'pure-white-welcome.png'))
    window.setProperty('page', 'settings')
    window.setProperty('settingsTab', 6)
    QTest.qWait(150)
    assert window.grabWindow().save(str(shots/'pure-white-about.png'))
    assert not warnings, '\n'.join(warnings)
    print('THEMES_UI_OK: built-in palette, wallpaper controls, atomic ZIP import and persistence')
finally:
    backend.close()
    window.hide()
    import shiboken6
    shiboken6.delete(engine)
    profile.cleanup()
