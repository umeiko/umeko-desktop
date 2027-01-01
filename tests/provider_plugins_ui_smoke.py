"""Exercise the real import/account/model UI with an offline SDK package."""
import json
import os
import sys
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault('UMEKO_LANGUAGE','zh')
os.environ["UMEKO_DATA_DIR"] = tempfile.mkdtemp(prefix="umeko-provider-ui-")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")
from PySide6.QtCore import QObject, QMetaObject, Qt, QUrl, QMimeData, QPointF, QRectF
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent, QEnterEvent
from PySide6.QtQuick import QQuickItem
from PySide6.QtQml import QQmlExpression
from PySide6.QtTest import QTest
from main import create_application
from umeko_provider_sdk.packages import pack_package

app, engine, backend = create_application()
window = engine.rootObjects()[0]
warnings = []
engine.warnings.connect(lambda errors: warnings.extend(e.toString() for e in errors))
out = ROOT / "artifacts/screenshots"
out.mkdir(parents=True, exist_ok=True)


def item(name):
    stack = [window.contentItem()]
    while stack:
        current = stack.pop()
        if current.objectName() == name: return current
        stack.extend(current.childItems())
    return window.findChild(QQuickItem, name)


def expose(name):
    target = item(name)
    assert target and target.isVisible(), name
    # Settings are built on first use, so only scroll once the page exists.
    scroll = item("settingsScroll")
    if scroll is None:
        return target
    flick = scroll.property("contentItem")
    parent = target.parentItem()
    while parent and parent != flick: parent = parent.parentItem()
    if parent:
        point = target.mapToItem(flick, target.boundingRect().center())
        flick.setProperty("contentY", max(0, min(flick.property("contentY") + point.y() - flick.height()/2, flick.property("contentHeight") - flick.height())))
        QTest.qWait(80)
    return target


def click(name):
    target = expose(name)
    point = target.mapToScene(target.boundingRect().center()).toPoint()
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)
    QTest.qWait(120)


def hover_description(name, description):
    target = expose(name)
    point = target.mapToScene(target.boundingRect().center()).toPoint()
    app.sendEvent(window, QEnterEvent(QPointF(point), QPointF(point), QPointF(window.mapToGlobal(point))))
    QTest.mouseMove(window, point)
    QTest.qWait(600)
    assert target.property("pinned"), (name, point, target.property("hovered"))
    text = item("helpText_" + name)
    assert text.property("text") == description
    assert QQmlExpression(engine.rootContext(), text, "textFormat === 0").evaluate()[0]
    assert text.property("readOnly") and text.property("selectByMouse")
    assert window.grabWindow().save(str(out / ("provider-description-" + name.split("_")[0] + ".png")))
    QTest.mouseMove(window, window.contentItem().boundingRect().topLeft().toPoint())
    QTest.qWait(500)
    assert not target.property("pinned"), "Description remained open after leaving"


def drop_package(paths):
    area = item("providerPackageDropArea")
    point = area.mapToScene(area.boundingRect().center()).toPoint()
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(path)) for path in paths])
    app.sendEvent(window, QDragEnterEvent(point, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
    app.sendEvent(window, QDragMoveEvent(point, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
    event = QDropEvent(QPointF(point), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
    app.sendEvent(window, event)
    QTest.qWait(120)
    return event.isAccepted()


def check_multimodal_account_layout(entries, folder):
    manifest = json.loads(entries['manifest.json'])
    manifest.update(id='speech-layout-fixture', name='Umeko Local TTS', generationCapabilities=['speech'],
                    defaultGenerationModels=['umeko-local-tts'])
    manifest['auth']['fields'] = [
        {'key': 'model_directory', 'label': 'Model directory / 权重目录', 'secret': False},
        {'key': 'engine_path', 'label': 'Engine path / 引擎路径（umeko-local 或 umeko-local.exe）', 'secret': False},
    ]
    archive = folder / 'speech-layout.zip'
    with zipfile.ZipFile(archive, 'w') as output:
        for name, data in entries.items():
            output.writestr(name, json.dumps(manifest, ensure_ascii=False) if name == 'manifest.json' else data)
    identifier = backend.providerPlugins.importGenerationZip(archive.as_uri(), 'speech')
    assert identifier, backend.providerPlugins.importError
    click('settingsTab_13')
    click('multimodalCategory_speech')
    click('editGenerationProvider_' + identifier)
    card = item('pluginAccountCard_' + identifier)
    weights = item(f'pluginAuth_{identifier}_model_directory')
    engine_path = item(f'pluginAuth_{identifier}_engine_path')
    weights.setProperty('text', r'D:\Umeko-workspace\tts-deploy\models\large-local-narrator-model')
    engine_path.setProperty('text', r'D:\Umeko-workspace\tts-deploy\models\umeko-local.exe')
    buttons = [item(name + identifier) for name in ('renamePluginAccount_', 'removePluginAccount_', 'refreshPluginModels_', 'loginPlugin_')]
    assert all(buttons)

    for width, scale, language in ((1320, 1.0, 'zh'), (1320, 1.25, 'zh'), (1060, 1.7, 'en')):
        window.resize(width, 860 if width == 1320 else 700)
        backend.setFontScale(scale)
        backend.setLanguage(language)
        QTest.qWait(240)
        window.grabWindow()
        rectangles = []
        for control in [weights, engine_path, *buttons]:
            # TextInput's boundingRect can include horizontally scrolled glyphs.
            rect = control.mapRectToItem(card, QRectF(0, 0, control.width(), control.height()))
            assert rect.left() >= card.property('leftPadding') - 1 and rect.right() <= card.width() - card.property('rightPadding') + 1, (
                scale, language, control.objectName(), rect, card.width())
            rectangles.append(rect)
        first, second = rectangles[:2]
        assert not first.intersects(second)
        if scale == 1.0:
            assert abs(first.top() - second.top()) <= 1, (first, second)
        if scale == 1.7:
            assert second.top() >= first.bottom(), (first, second)
    assert weights.property('text').endswith('large-local-narrator-model')
    assert engine_path.property('text').endswith('umeko-local.exe')
    click('closeGenerationPluginEditor')


try:
    QTest.qWait(400)
    click("settingsButton")
    assert backend.config["providers"] == []
    assert not item("employeeInput")
    click("importCustomProviderButton")
    popup = window.findChild(QObject, "customProviderImportDialog")
    assert popup.property("opened")
    assert item("exportProviderSdkButton").isVisible()
    assert item("exportProviderSkillButton").isVisible()
    QTest.qWait(200)
    assert window.grabWindow().save(str(out / "70-provider-import.png"))
    archive = Path(os.environ["UMEKO_DATA_DIR"]) / "echo.zip"
    pack_package(ROOT / "provider_dev/examples/echo-provider", archive)
    wrong_file = archive.with_suffix(".txt")
    wrong_file.write_text("fixture", encoding="utf-8")
    assert not drop_package([wrong_file])
    assert not drop_package([archive, wrong_file])
    assert backend.providerPlugins.rows == []
    assert drop_package([archive]), "ZIP drag and drop was rejected"
    assert not popup.property("opened"), "Import popup remained open after a valid drop"
    QTest.qWait(200)
    provider_id = backend.providerPlugins.rows[0]["id"]
    plugin = backend.providerPlugins.packages[0]
    assert plugin["description"] == backend.providerPlugins.rows[0]["description"]
    hover_description("pluginDescription_" + plugin["id"] + "_" + plugin["version"], plugin["description"])
    hover_description("providerDescription_" + provider_id, plugin["description"])
    field = item("pluginAuth_" + provider_id + "_username")
    assert field
    field.setProperty("text", "Fixture User")
    click("loginPlugin_" + provider_id)
    # The first login may still be persisting the test account in the macOS keychain.
    deadline = time.monotonic() + (30 if sys.platform == "darwin" else 5)
    while provider_id in backend.providerPlugins.busy and time.monotonic() < deadline:
        QTest.qWait(20)
    assert provider_id not in backend.providerPlugins.busy, "Fixture login did not complete"
    QTest.qWait(200)
    assert len(backend.providerPlugins.rows[0]["models"]) == 1
    settings = window.findChild(QObject, "settingsPage")
    assert settings.property("tab") == 0
    assert window.grabWindow().save(str(out / "71-provider-account.png"))
    click("managePluginModels_" + provider_id)
    models_popup = window.findChild(QObject, "pluginModelsDialog")
    assert models_popup.property("opened")
    # The manual API editor is also instantiated; select the visible dialog field.
    fields = []
    stack = [window.contentItem()]
    while stack:
        current = stack.pop()
        if current.objectName() == "providerModelAlias_0": fields.append(current)
        stack.extend(current.childItems())
    field = next(field for field in fields if isinstance(field, QQuickItem) and field.isVisible())
    field.setProperty("text", "offline-alias")
    QMetaObject.invokeMethod(field, "textEdited")
    click("savePluginModelsButton")
    assert backend.providerPlugins.rows[0]["models"][0]["alias"] == "offline-alias"
    assert settings.property("tab") == 0
    assert backend.gateway.complete("offline-alias", [{"role":"user","content":"hello"}]).text == "Echo: hello"
    add = "addPluginAccount_" + plugin["id"] + "_" + plugin["version"]
    uninstall = "uninstallPlugin_" + plugin["id"] + "_" + plugin["version"]
    with backend.providerPlugins._lease(provider_id):
        QTest.qWait(40)
        assert item(add).isEnabled() and not item(uninstall).isEnabled()
        click(add)
        assert len(backend.providerPlugins.rows) == 2
        assert not item(uninstall).isEnabled()
    uninstall_button = item(uninstall)
    QTest.qWait(40)
    assert item(uninstall) is uninstall_button and uninstall_button.isEnabled()
    record = backend._view
    record.provider, record.phase = provider_id, "running"
    backend.chatChanged.emit()
    assert item(add).isEnabled() and not uninstall_button.isEnabled()
    record.phase = "idle"
    backend.chatChanged.emit()
    assert uninstall_button.isEnabled()
    backend.providerPlugins.remove(backend.providerPlugins.rows[-1]["id"])

    click("managePluginModels_" + provider_id)
    assert not item("pluginModelHidden_0").property("checked")
    click("pluginModelHidden_0")
    click("savePluginModelsButton")
    assert backend.providerPlugins.rows[0]["models"][0]["hidden"]
    assert not backend.gateway.models() and not backend.config["selectedModel"]
    click("managePluginModels_" + provider_id)
    assert item("pluginModelHidden_0").property("checked")
    click("pluginModelHidden_0")
    click("savePluginModelsButton")
    assert backend.config["selectedModel"] == "offline-alias"
    for kind, expected in (("sdk", "umeko_provider_sdk/__init__.py"), ("skill", "develop-umeko-provider/SKILL.md")):
        destination = archive.with_name(kind + ".zip")
        assert backend.providerPlugins.exportResource(kind, QUrl.fromLocalFile(str(destination)).toString())
        with zipfile.ZipFile(destination) as stream: assert expected in stream.namelist()
    plugin = backend.providerPlugins.packages[0]
    click("removePluginAccount_" + provider_id)
    assert backend.providerPlugins.rows == []
    assert len(backend.providerPlugins.packages) == 1
    click("addPluginAccount_" + plugin["id"] + "_" + plugin["version"])
    assert len(backend.providerPlugins.rows) == 1
    click("uninstallPlugin_" + plugin["id"] + "_" + plugin["version"])
    assert window.findChild(QObject, "uninstallProviderDialog").property("opened")
    click("confirmUninstallProviderButton")
    assert backend.providerPlugins.packages == []
    assert backend.providerPlugins.rows == []
    # Change code but keep the version; explicit uninstall must release the identity.
    with zipfile.ZipFile(archive) as source: entries = {n: source.read(n) for n in source.namelist()}
    with zipfile.ZipFile(archive, "w") as output:
        for name, value in entries.items(): output.writestr(name, value + (b"\n# corrected fixture" if name.endswith(".py") else b""))
    click("importCustomProviderButton")
    assert drop_package([archive])
    assert len(backend.providerPlugins.packages) == 1
    bad = archive.with_name("bad-path.zip")
    with zipfile.ZipFile(bad, "w") as output: output.writestr("./scripts/../outside.py", "fixture")
    click("importCustomProviderButton")
    assert drop_package([bad])
    error_popup = window.findChild(QObject, "providerImportErrorDialog")
    assert error_popup.property("opened")
    error_text = item("providerImportErrorText")
    assert error_text.property("readOnly") and error_text.property("selectByMouse")
    assert "./scripts/../outside.py" in error_text.property("text")
    assert "PARENT_PATH" in error_text.property("text")
    click("closeProviderImportErrorButton")
    QMetaObject.invokeMethod(popup, "close")
    QTest.qWait(150)
    check_multimodal_account_layout(entries, archive.parent)
    assert not warnings, "\n".join(warnings)
    print("Provider UI: ZIP drop, login/models/inference, exports, account lifecycle, path diagnostics and responsive multimodal settings passed")
finally:
    backend.close()
    window.close()
    import shiboken6
    shiboken6.delete(engine)
