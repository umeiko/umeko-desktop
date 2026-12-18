"""Exercise both Git dialogs in the real settings page without network access."""
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import shiboken6
from PySide6.QtCore import QObject
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QSystemTrayIcon

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
work = tempfile.TemporaryDirectory(prefix='git-dialogs-')
os.environ.update(UMEKO_DATA_DIR=work.name, PI_CODING_AGENT_DIR=str(Path(work.name)/'agent'),
                  UMEKO_LANGUAGE='zh', QT_QPA_PLATFORM='offscreen', QT_QUICK_BACKEND='software')
QSystemTrayIcon.show = lambda self: None
from main import create_application

app, engine, backend = create_application()
window = engine.rootObjects()[0]
manager = backend.desktopPlugins
warnings = []
engine.warnings.connect(lambda errors: warnings.extend(e.toString() for e in errors))


def find(name):
    stack = [window.contentItem()]
    while stack:
        item = stack.pop()
        if item.objectName() == name:
            return item
        stack.extend(item.childItems())
    return window.findChild(QObject, name)


def wait(condition, description):
    for _ in range(400):
        QTest.qWait(20)
        if condition():
            return
    raise AssertionError(description + '\n' + manager.status + '\n' + '\n'.join(warnings))


def activate(name):
    wait(lambda: find(name) and find(name).isVisible() and find(name).isEnabled(), name)
    find(name).clicked.emit()
    QTest.qWait(80)


def fixture(source, *, parent=None, **kwargs):
    if parent:
        Path(parent).mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(dir=parent))
    target = stage / 'demo'
    if source.subdir == 'pet':
        target.mkdir()
        shutil.copyfile(ROOT / 'app/icons/yanami-installer.png', target / 'idle.png')
        (target / 'pet.json').write_text(json.dumps({
            'format': 'umeko-pet', 'version': 1, 'id': 'demo-cat',
            'name': 'Demo Cat', 'states': {'idle': 'idle.png'}
        }), encoding='utf-8')
    else:
        shutil.copytree(ROOT / 'plugin-runtime/examples/application-service', target)
    return stage, target, 'a' * 40, 'https://example.org/demo.git'


try:
    window.resize(1440, 940)
    window.setProperty('page', 'settings')
    with patch('app.git_install.clone_git_source', fixture), patch('app.desktop_pet.clone_git_source', fixture, create=True):
        for theme in ('white', 'dark'):
            backend.setTheme(theme)
            window.setProperty('settingsTab', 8)
            wait(lambda: find('petTabSettingsLoader') and find('petTabSettingsLoader').isVisible(),
                 'Pet settings did not load')
            activate('desktopPetImportGitButton')
            assert find('desktopPetImportGitButton').property('text') == '从 Git 安装…'
            assert find('desktopPetGitUrlField').isVisible()
            if theme == 'white':
                pet_url = find('desktopPetGitUrlField')
                pet_url.setProperty('text', 'http://example.org/demo.git')
                pet_url.accepted.emit()
                QTest.qWait(200)
                assert pet_url.property('text') == 'http://example.org/demo.git'
                assert pet_url.isEnabled()
                activate('desktopPetGitCancelButton')
            else:
                find('desktopPetGitUrlField').setProperty('text', 'https://example.org/demo.git#main:pet')
                activate('desktopPetGitInstallButton')
                wait(lambda: any(row['id'] == 'demo-cat' for row in manager.pet.appearances),
                     'Pet appearance missing')
                wait(lambda: not find('desktopPetGitInstallDialog').property('visible'),
                     'Pet dialog stayed open after success')
            window.setProperty('settingsTab', 7)
            wait(lambda: find('desktopPluginsPage') and find('desktopPluginsPage').isVisible(),
                 'Widgets settings did not load')
            activate('importDesktopPluginGitButton')
            field = find('gitPluginUrlField')
            field.setProperty('text', 'http://example.org/demo.git')
            field.accepted.emit()
            dialog = find('desktopPluginGitInstallDialog')
            wait(lambda: dialog.property('errorText'), 'Missing URL validation message')
            assert field.property('text') == 'http://example.org/demo.git'
            if theme == 'white':
                dialog.setProperty('token', 'in-flight')
                dialog.setProperty('confirming', True)
                dialog.cancelImport()
                assert dialog.property('token') == 'in-flight'
                dialog.close()
                wait(lambda: not dialog.property('visible'), 'Dialog did not close')
                activate('importDesktopPluginGitButton')
                assert not dialog.property('confirming') and not dialog.property('token')
                assert not dialog.property('inspecting') and field.isEnabled()
            field.setProperty('text', 'https://example.org/demo.git#main:demo')
            activate('inspectGitPluginButton')
            wait(lambda: find('confirmGitPluginButton').isVisible(), 'Missing confirmation')
            assert manager.gitPreview['permissions'] == ['workspace.read', 'session.write']
            assert manager.gitPreview['id'] == 'file-watch-service'
            if theme == 'white':
                activate('cancelGitInstallButton')
            else:
                activate('confirmGitPluginButton')
                wait(lambda: any(row['id'] == 'file-watch-service' and not row['enabled']
                                 for row in manager.rows), 'Plugin was not installed disabled')
            wait(lambda: not manager.gitPreview, 'Preview survived cancellation')
    assert not [w for w in warnings if any(k in w for k in ('GitInstallDialog', 'desktop-pet/qml/Settings', 'DesktopPluginsPage'))], warnings
    print('Git install dialogs passed in light and dark themes')
finally:
    backend.close()
    shiboken6.delete(engine)
    app.processEvents()
    work.cleanup()
