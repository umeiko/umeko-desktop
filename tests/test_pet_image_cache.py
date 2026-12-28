"""Render the real pet loader in isolation from other tests' QCoreApplication."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class PetImageTests(unittest.TestCase):
    def test_offscreen_images(self):
        subprocess.run(
            [sys.executable, '-m', 'tests.test_pet_image_cache'], cwd=ROOT,
            env=dict(os.environ, QT_QPA_PLATFORM='offscreen', QT_QUICK_BACKEND='software',
                     UMEKO_PET_TEST_MUTE='1'),
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), check=True, timeout=45,
        )


def render_cases():
    from PIL import Image
    from PySide6.QtCore import QEvent, QUrl
    from PySide6.QtGui import QColor, QGuiApplication, QImage
    from PySide6.QtQml import QQmlApplicationEngine
    from PySide6.QtQuick import QQuickImageProvider, QQuickItem
    from PySide6.QtTest import QSignalSpy, QTest
    from shiboken6 import delete

    from app.desktop_plugins import DesktopPlugins
    from app.pet_packs import import_pack
    from app.syntax_highlight import register_text_types
    from tests.test_desktop_plugins import Host

    class AtlasProvider(QQuickImageProvider):
        def __init__(self):
            super().__init__(QQuickImageProvider.Image)
            self.requests = []

        def requestImage(self, name, size, requested_size):
            self.requests.append(name)
            image = QImage(str(atlas_path))
            size.setWidth(image.width())
            size.setHeight(image.height())
            if name == 'blank':
                image.fill(0)
            return image

    def pixels(item):
        result = item.grabToImage()
        assert result and QSignalSpy(result.ready).wait(3000)
        image = result.image()
        assert not image.isNull()
        return image

    def animation():
        return window.findChild(QQuickItem, 'desktopPetAnimation')

    def select(name):
        pet.configure({'appearance': name}, persist=False)
        app.sendPostedEvents(None, QEvent.DeferredDelete)
        assert window.property('activeAppearance') == name
        if name == 'sprite':
            item = next(i for i in art.findChildren(QQuickItem) if i.property('sourceSize') is not None)
            if item.property('sourceSize').isEmpty():
                assert QSignalSpy(item.statusChanged).wait(3000)
            assert not item.property('sourceSize').isEmpty()
        else:
            assert animation().property('ready')

    app = QGuiApplication([])
    assert app.platformName() == 'offscreen'
    register_text_types()
    atlas_path = ROOT / 'umeko-plugins/desktop-pet/assets/yanami/live/atlas.png'
    with tempfile.TemporaryDirectory() as folder:
        host = Host(Path(folder))
        manager = DesktopPlugins(host)
        pet = manager.pet
        pet.configure({'paused': True, 'speechSoundEnabled': False, 'soulHooksEnabled': False}, persist=False)
        engine = QQmlApplicationEngine()
        provider = AtlasProvider()
        engine.addImageProvider('pet-test', provider)
        engine.rootContext().setContextProperty('backend', dict(
            fontScale=1, language='zh', iconStyle='line', themeStyle=dict(base='light', colors={}),
            config=dict(ui={}, agent={}, server={})))
        engine.setInitialProperties({'pet': pet})
        engine.load(QUrl.fromLocalFile(str(ROOT / 'app/qml/DesktopPetWindow.qml')))
        window = engine.rootObjects()[0]
        try:
            assert window.isVisible()
            loader = window.findChild(QQuickItem, 'desktopPetAnimationLoader')
            art = loader.childItems()[0]
            original = pixels(animation())
            assert animation().property('loaded') == len(json.loads(pet.petSkeleton())['layers'])
            select('komari')
            assert pixels(animation()) != original
            select('yanami')
            assert pixels(animation()) == original

            # Exercise actual v1 import metadata, asynchronous stills and streamed frames.
            pack = Path(folder) / 'sprite'
            pack.mkdir()
            meta = dict(format='umeko-pet', version=1, id='sprite', name='Sprite',
                        states={'idle': 'still.png', 'working': 'move.gif', 'thinking': 'move.webp'})
            (pack / 'pet.json').write_text(json.dumps(meta), encoding='utf-8')
            red, blue = [Image.new('RGB', (32, 48), c) for c in ('red', 'blue')]
            red.save(pack / 'still.png')
            for filename in ('move.gif', 'move.webp'):
                red.save(pack / filename, save_all=True, append_images=[blue], duration=300, loop=0, lossless=True)
            import_pack(pack, pet.pack_directory)
            pet.load_packs()
            select('sprite')
            still = pixels(art)
            assert still.pixelColor(0, 0) == QColor('red')
            blue.save(pack / 'still.png')
            import_pack(pack, pet.pack_directory, overwrite=True)
            pet.load_packs()
            select('sprite')
            replaced = pixels(art)
            assert replaced.pixelColor(0, 0) == QColor('blue')
            for action in ('working', 'thinking'):
                pet.motion.state = action
                pet.changed.emit()
                app.sendPostedEvents(None, QEvent.DeferredDelete)
                movie = animation()
                if not movie.property('frameCount'):
                    assert QSignalSpy(movie.frameCountChanged).wait(3000)
                assert movie.property('frameCount') == 2
                assert not movie.property('cache')
                assert pixels(art) == still
                movie.setProperty('currentFrame', 1)
                assert pixels(art) == replaced
                # Installing an unrelated catalog entry must not rewind playback.
                current = movie.property('source')
                pet.load_packs('other')
                pet.changed.emit()
                assert movie.property('source') == current
                assert movie.property('currentFrame') == 1
                pet.configure({'paused': False}, persist=False)
                assert QSignalSpy(movie.currentFrameChanged).wait(2000)
                assert QSignalSpy(movie.currentFrameChanged).wait(2000)
                blue.save(pack / meta['states'][action], save_all=True, append_images=[red],
                          duration=300, loop=0, lossless=True)
                import_pack(pack, pet.pack_directory, overwrite=True)
                pet.load_packs('sprite')
                pet.configure({'paused': True}, persist=False)
                assert movie.property('source').toLocalFile() != current.toLocalFile()
                assert pixels(art) == replaced
                movie.setProperty('currentFrame', 1)
                assert pixels(art) == still

            pet.configure({'visible': False}, persist=False)
            app.sendPostedEvents(None, QEvent.DeferredDelete)
            assert not loader.childItems() and not pet._movie_links
            QTest.qWait(400)
            assert not list(pet.directory.glob('.movie-*'))
            pet.configure({'visible': True}, persist=False)

            # Reinstall while the same rig is visible, without changing its URL or geometry.
            pet.motion.state = 'idle'
            live = Path(folder) / 'live'
            live.mkdir()
            for filename in ('rig.json', 'atlas.png', 'hit.png'):
                shutil.copyfile(atlas_path.parent / filename, live / filename)
            meta = dict(format='umeko-pet', version=2, id='custom', name='Live',
                        live=dict(rig='rig.json', atlas='atlas.png', hit='hit.png'))
            (live / 'pet.json').write_text(json.dumps(meta), encoding='utf-8')
            import_pack(live, pet.pack_directory)
            pet.load_packs()
            select('custom')
            before = pixels(animation())
            Image.new('RGBA', (2048, 2048)).save(live / 'atlas.png')
            import_pack(live, pet.pack_directory, overwrite=True)
            pet.load_packs()
            pet.changed.emit()
            assert animation().property('ready')
            assert pixels(animation()) != before

            # Both views and their software slices must use one decode. Keep
            # one view on the old atlas until the other has finished switching.
            select('yanami')
            puppet = animation()
            engine.load(QUrl.fromLocalFile(str(ROOT / 'app/qml/DesktopPetWindow.qml')))
            second_window = engine.rootObjects()[1]
            other = second_window.findChild(QQuickItem, 'desktopPetAnimation')
            for item in (puppet, other):
                item.setProperty('atlasSource', 'image://pet-test/full')
                assert pixels(item) == original
            puppet.setProperty('atlasSource', 'image://pet-test/blank')
            assert pixels(puppet) != original
            assert pixels(other) == original
            assert provider.requests == ['full', 'blank'], provider.requests
            other.setProperty('atlasSource', 'image://pet-test/blank')
            assert pixels(other) == pixels(puppet)
            # A released 2048² atlas must be fetched again on the return trip.
            puppet.setProperty('atlasSource', 'image://pet-test/full')
            assert pixels(puppet) == original
            assert provider.requests == ['full', 'blank', 'full'], provider.requests
            pet.configure({'visible': False}, persist=False)
            app.sendPostedEvents(None, QEvent.DeferredDelete)
            assert not loader.childItems() and animation() is None
            assert second_window.findChild(QQuickItem, 'desktopPetAnimation') is None
            pet.configure({'visible': True}, persist=False)
            assert pixels(animation()) == original
        finally:
            manager.close()
            delete(engine)
            app.processEvents()


if __name__ == '__main__':
    os.environ.update(QT_QPA_PLATFORM='offscreen', QT_QUICK_BACKEND='software', UMEKO_PET_TEST_MUTE='1')
    render_cases()
