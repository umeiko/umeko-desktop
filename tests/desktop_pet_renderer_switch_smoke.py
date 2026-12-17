"""Exercise v1, v2 and the built-in rig through the real desktop pet QML window."""
import json
import os
from pathlib import Path
import sys
import tempfile
import zipfile
import wave

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
temp = tempfile.TemporaryDirectory(prefix='umeko-pet-renderers-')
profile = Path(os.environ.get('UMEKO_TEST_PET_PROFILE', Path(temp.name) / 'profile'))
os.environ.update(UMEKO_DATA_DIR=str(profile),
                  PI_CODING_AGENT_DIR=str(Path(temp.name) / 'agent'),
                  QT_QPA_PLATFORM='offscreen', QT_QUICK_BACKEND='software')
from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, Qt
from PySide6.QtGui import QCursor, QGuiApplication, QImage, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QSystemTrayIcon
from main import create_application

QSystemTrayIcon.show = lambda *args: None
app, engine, backend = create_application()
warnings = []
engine.warnings.connect(lambda values: warnings.extend(e.toString() for e in values))
pet = backend.desktopPlugins.pet
root = engine.rootObjects()[0]


def wait(predicate, message, seconds=5):
    for _ in range(seconds * 50):
        QTest.qWait(20)
        if predicate():
            return
    raise AssertionError(message + '\n' + '\n'.join(warnings))


def ui(method, args):
    result = pet.ui(method, args)
    assert result['ok'], result
    return result['result']


def fixture(version):
    folder = Path(temp.name) / str(version)
    folder.mkdir()
    identifier = f'test-pet-v{version}'
    spec = {'format': 'umeko-pet', 'version': version, 'id': identifier,
            'name': identifier, 'states': {'idle': 'idle.png'}}
    sizes = {'idle': (32, 48)}
    if version == 2:
        spec['dragAtlas'] = {'base': 'base.png', 'vertical': 'vertical.png',
                             'tileWidth': 32, 'tileHeight': 32, 'columns': 10}
        spec['idleCues'] = [{'id': 'hello', 'kind': 'invite', 'image': 'idle.png',
                             'text': '测试气泡', 'audio': 'hello.wav', 'durationMs': 1000}]
        sizes.update(base=(320, 160), vertical=(320, 64))
    for name, size in sizes.items():
        im = QImage(*size, QImage.Format_ARGB32)
        im.fill(0xff336699)
        assert im.save(str(folder / f'{name}.png'))
    archive = folder / 'fixture.zip'
    with zipfile.ZipFile(archive, 'w') as z:
        z.writestr('pet.json', json.dumps(spec))
        if version == 2:
            with wave.open(str(folder / 'hello.wav'), 'wb') as output:
                output.setparams((1, 2, 24000, 0, 'NONE', 'not compressed'))
                output.writeframes(b'\0' * 480)
            z.write(folder / 'hello.wav', 'hello.wav')
        for name in sizes:
            z.write(folder / f'{name}.png', f'{name}.png')
    return archive, identifier


def select(window, identifier, rig=False, atlas=False):
    ui('selectAppearance', {'id': identifier})
    wait(lambda: window.property('activeAppearance') == identifier
         and window.property('usePuppet') == rig and window.property('useAtlas') == atlas,
         f'incorrect route for {identifier}')
    if rig:
        wait(lambda: (node := window.findChild(QObject, 'desktopPetAnimation')) is not None
             and node.property('ready'), 'built-in rig not ready')
        assert window.property('spriteSource').toString().endswith('/hit.png')
    if not atlas:
        assert not window.property('useAtlasFrame') and window.property('dropAt') == 0
        assert not pet.state['atlasSpecs']
        assert not pet.idleCue and pet._pending_voice == ''


def drag_event(window, event_type, pos, button, buttons):
    QCursor.setPos(pos)
    local = window.mapFromGlobal(pos)
    event = QMouseEvent(event_type, QPointF(local), QPointF(pos), button, buttons, Qt.NoModifier)
    QGuiApplication.sendEvent(window, event)
    QTest.qWait(25)


try:
    ui('show', {})
    wait(lambda: root.findChild(QObject, 'desktopPetWindow') is not None, 'pet window missing')
    window = root.findChild(QObject, 'desktopPetWindow')
    ui('configure', {'speechSoundEnabled': False, 'soulEnabled': False})
    if os.environ.get('UMEKO_TEST_PET_RESTART'):
        assert pet.config['appearance'] == 'test-pet-v1'
        wait(lambda: not window.property('usePuppet') and not window.property('useAtlas'),
             'legacy renderer did not persist on restart')
        assert window.property('spriteSource').toString().endswith('/idle.png')
        print('PET_RENDERER_RESTART_OK')
    else:
        select(window, 'yanami', rig=True)
        for version in (1, 2):
            archive, identifier = fixture(version)
            if version == 2 and (private := os.environ.get('UMEKO_TEST_PET_V2_ZIP')):
                archive = Path(private)
                with zipfile.ZipFile(archive) as z:
                    identifier = json.loads(z.read('pet.json'))['id']
            ui('importAppearance', {'path': str(archive)})
            wait(lambda: not pet.importing, f'v{version} import hung', seconds=20)
            assert not pet.last_error and any(row['id'] == identifier for row in pet.appearances), pet.last_error
            if version == 2:
                v2 = identifier
        select(window, v2, atlas=True)
        assert pet.state['dragAtlas'] and pet.state['atlasSpecs']['base']
        window.setPosition(300, 220)
        QTest.qWait(100)
        for dx, dy, kind, row in ((-32, 0, 'base', 0), (32, 0, 'base', 3),
                                  (0, -32, 'vertical', 0), (0, 32, 'vertical', 1)):
            pointer = window.findChild(QObject, 'desktopPetPointer')
            start = window.mapToGlobal(QPoint(round(pointer.x() + pointer.width()/2),
                                              round(pointer.y() + pointer.height()/2)))
            drag_event(window, QEvent.MouseButtonPress, start, Qt.LeftButton, Qt.LeftButton)
            to = start + QPoint(dx, dy)
            drag_event(window, QEvent.MouseMove, to, Qt.NoButton, Qt.LeftButton)
            assert window.property('useAtlasFrame') and window.property('atlasKey') == kind
            assert window.property('atlasRow') == row
            assert window.property('spriteSource').toString().startswith('image://petatlas/')
            drag_event(window, QEvent.MouseButtonRelease, to, Qt.LeftButton, Qt.NoButton)
            assert window.property('dropAt') > 0

        # A pending interactive cue must not outlive a skin change.
        action = next(row for row in pet._active_pack()['idleCues'] if row['kind'] == 'invite')
        pet._idle.cue = {**action, 'token': 'before-switch', 'until': pet._idle.clock() + 5}
        pet.idleCueChanged.emit()
        select(window, 'test-pet-v1')
        assert window.property('spriteSource').toString().endswith('/idle.png')
        pet.acceptIdleCue('before-switch')
        assert pet._idle.action is None
        select(window, 'yanami', rig=True)
        select(window, 'test-pet-v1')
        print('PET_RENDERER_SWITCH_OK: yanami -> v2 four-way drag -> v1 -> yanami -> v1')
finally:
    backend.close()
