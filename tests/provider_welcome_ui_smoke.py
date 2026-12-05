"""Verify the unconfigured welcome routes with real QML and a local provider ZIP."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")
os.environ["UMEKO_LANGUAGE"] = "zh"

from PySide6.QtCore import QObject, QMimeData, QMetaObject, QPointF, QUrl, Qt
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent
from PySide6.QtTest import QTest
from main import create_application
from umeko_provider_sdk.packages import pack_package


def wait_for(condition, message):
    for _ in range(120):
        if condition():
            return
        QTest.qWait(25)
    raise AssertionError(message)


def login_demo_package(directory):
    package = directory / "plugin-source"
    shutil.copytree(ROOT / "provider_dev/examples/echo-provider", package)
    manifest_path = package / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest.update(
        id="example-offline-login",
        name="本地登录演示",
        description="离线练习账号密码登录。演示账号 demo，演示密码 umeko-demo。",
        auth={"fields": [
            {"key": "username", "label": "演示账号", "secret": False, "required": True},
            {"key": "password", "label": "演示密码", "secret": True, "required": True},
        ]},
    )
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    entrypoint = package / "scripts/provider.py"
    source = entrypoint.read_text(encoding="utf-8")
    echo_provider, factory, _ = source.partition("\ndef create_provider(")
    assert factory, "Offline Echo fixture has no entry point"
    entrypoint.write_text(echo_provider + '''
from umeko_provider_sdk import ProviderError


class LoginDemoProvider(EchoProvider):
    def authenticate(self, credentials):
        if credentials.get("username") != "demo" or credentials.get("password") != "umeko-demo":
            raise ProviderError("演示账号或密码不正确")
        return super().authenticate(credentials)


def create_provider(context):
    return LoginDemoProvider(context)
''', encoding="utf-8")
    archive = directory / "欢迎页登录演示.ZIP"
    pack_package(package, archive)
    return archive


if len(sys.argv) == 1:
    for path in ("skip", "common", "custom", "zip"):
        subprocess.run([sys.executable, __file__, path], check=True)
    sys.exit(0)

route = sys.argv[1]
keys = {}


def local_keyring(value, decrypt=False, account=""):
    if decrypt:
        return keys[value]
    reference = account or uuid.uuid4().hex
    keys[reference] = value
    return reference


with tempfile.TemporaryDirectory(prefix="umeko-welcome-ui-") as directory, \
        patch("app.storage.keyring_protect", side_effect=local_keyring):
    os.environ["UMEKO_DATA_DIR"] = directory
    os.environ["PI_CODING_AGENT_DIR"] = str(Path(directory) / "agent")
    app, engine, backend = create_application()
    backend._reasoning_discovery.refresh = lambda *_args, **_kwargs: None
    backend._reasoning_discovery.ensure = lambda *_args, **_kwargs: None
    window = engine.rootObjects()[0]
    warnings = []
    engine.warnings.connect(lambda messages: warnings.extend(item.toString() for item in messages))

    def find(name):
        stack = [window.contentItem()]
        while stack:
            item = stack.pop()
            if item.objectName() == name:
                return item
            stack.extend(item.childItems())
        return window.findChild(QObject, name)

    def click(name):
        button = find(name)
        assert button and button.isVisible(), name
        # A newly loaded inline form has its final hit area after Qt Quick
        # polishes the layout. Keep the same wait with or without screenshots.
        point = None
        previous = None
        for _ in range(40):
            QTest.qWait(25)
            if button.isEnabled() and button.width() > 0 and button.height() > 0:
                point = button.mapToScene(button.boundingRect().center()).toPoint()
                if point == previous:
                    break
                previous = point
        else:
            raise AssertionError(f"Click target did not settle: {name}")
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)

    def drop(path, destination, point=None):
        if point is None:
            point = destination.mapToScene(destination.boundingRect().center()).toPoint()
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(path))])
        app.sendEvent(window, QDragEnterEvent(point, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
        app.sendEvent(window, QDragMoveEvent(point, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
        assert destination.property("containsDrag")
        event = QDropEvent(QPointF(point), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        app.sendEvent(window, event)
        assert event.isAccepted()

    def stage(name):
        welcome = find("providerWelcome")
        return welcome and welcome.property("stage") == name

    def snapshot(label):
        output = os.environ.get("UMEKO_WELCOME_SCREENSHOTS")
        if output and route == "zip":
            QTest.qWait(120)
            assert window.grabWindow().save(str(Path(output) / (label + ".png")))

    try:
        wait_for(lambda: stage("choose"), "Missing welcome on an unconfigured profile")
        wait_for(lambda: find("welcomeAssistantAvatar").property("loaded"), "Chat avatar did not load")
        assert find("providerWelcomeBackdrop").isVisible()
        assert find("dismissProviderWelcome").property("text") == "跳过"

        if route == "skip":
            assert backend.desktopPlugins.openPage("file-tree")
            wait_for(lambda: find("webPane").property("opened") and not find("webPane").property("moving")
                     and find("fileTreePluginPage") is not None, "File Explorer did not open")
            assert not find("providerWelcomeBackdrop").isVisible()
            assert backend.providerSetupPending, "Opening a Widget ended provider setup"
            click("closeWebPaneButton")
            wait_for(lambda: stage("choose") and find("providerWelcomeBackdrop").isVisible(),
                     "Provider setup did not return when the Widget closed")
            backend.setLanguage("en")
            backend.setFontScale(2.)
            window.resize(1060, 700)
            wait_for(lambda: find("dismissProviderWelcome").property("text") == "Skip", "Skip did not translate")
            QTest.qWait(120)
            common = find("welcomeCommonProvider")
            custom = find("welcomeCustomProvider")
            assert common.y() + common.height() <= custom.y(), "Large text should stack the choices"
            click("dismissProviderWelcome")
        elif route == "common":
            click("welcomeCommonProvider")
            wait_for(lambda: stage("common"), "Missing preset picker")
            click("commonProvider_kimi")
            password = find("commonProviderKey")
            assert password.isVisible() and find("welcomeBack").isVisible()
            assert not find("commonProviderBack").isVisible()
            password.setProperty("text", "discard-this-key")
            click("welcomeBack")
            assert stage("common") and find("commonProvider_kimi").isVisible()
            assert not password.isVisible() and not password.property("text")
            click("welcomeBack")
            wait_for(lambda: stage("choose"), "Back did not return to setup choices")
            click("welcomeCommonProvider")
            click("commonProvider_kimi")
            find("commonProviderKey").setProperty("text", "fixture-key")
            click("confirmCommonProvider")
            wait_for(lambda: stage("project"), "Preset was not configured")
            click("welcomeProjectNext")
        elif route == "custom":
            click("welcomeCustomProvider")
            wait_for(lambda: stage("custom"), "Missing custom provider form")
            find("providerName").setProperty("text", "Local fixture")
            find("providerUrl").setProperty("text", "http://127.0.0.1:18899/v1")
            find("providerKey").setProperty("text", "fixture-key")
            find("providerModelId_0").setProperty("text", "fixture-model")
            click("welcomeSaveProvider")
            wait_for(lambda: stage("project"), "Custom provider was not configured")
            click("welcomeProjectNext")
        else:
            click("welcomeProviderZip")
            picker = find("welcomeProviderZipPicker")
            wait_for(lambda: picker.property("visible"), "ZIP file picker did not open")
            assert window.property("page") == "chat"
            assert QMetaObject.invokeMethod(picker, "close")
            QTest.qWait(120)

            plain_file = Path(directory) / "attachment.txt"
            plain_file.write_text("Ordinary attachment", encoding="utf-8")
            point = find("welcomeProviderDropArea").mapToScene(QPointF(30, 24)).toPoint()
            drop(plain_file, find("chatFileDropArea"), point)
            wait_for(lambda: len(backend.attachments) == 1, "Ordinary file was not attached")
            backend.removeAttachment(backend.attachments[0]["id"])

            invalid = Path(directory) / "invalid.zip"
            invalid.write_bytes(b"invalid ZIP")
            drop(invalid, find("welcomeProviderDropArea"))
            wait_for(lambda: find("welcomeImportError").isVisible(), "Import error was not shown inline")
            assert backend.providerSetupPending and not backend.providerPlugins.rows

            archive = login_demo_package(Path(directory))
            drop(archive, find("welcomeProviderDropArea"))
            wait_for(lambda: stage("plugin"), "Plugin form did not load after import")
            assert backend.providerSetupPending and not backend.attachments
            provider_id = backend.providerPlugins.rows[0]["id"]
            assert backend.pendingWelcomeProviderId() == provider_id
            password = find("pluginAuth_" + provider_id + "_password")
            assert not find("welcomePluginNext").isEnabled()
            snapshot("plugin")
            find("pluginAuth_" + provider_id + "_username").setProperty("text", "demo")
            password.setProperty("text", "wrong-demo-password")
            assert password.property("displayText") != "wrong-demo-password"
            click("loginPlugin_" + provider_id)
            wait_for(lambda: backend.providerPlugins.accountActivity(provider_id).get("status") == "演示账号或密码不正确",
                     "The demo did not reject invalid credentials")
            assert not find("welcomePluginNext").isEnabled()
            assert not password.property("text")
            password.setProperty("text", "umeko-demo")
            click("loginPlugin_" + provider_id)
            wait_for(lambda: find("welcomePluginNext").isEnabled(), "Plugin login did not load any models")
            assert backend.config["selectedModel"] == "local-echo"
            click("welcomePluginNext")
            wait_for(lambda: stage("project"), "Missing project guide")
            assert not find("providerWelcomeBackdrop").isVisible()
            snapshot("project")
            folder = Path(directory) / "My First Project"
            folder.mkdir()
            drop(folder, find("projectDropArea"))
            wait_for(lambda: stage("chat"), "Folder drop did not advance the guide")
            assert backend.store.data["projects"][0]["path"] == str(folder)

        assert window.property("page") == "chat"
        if route != "skip":
            wait_for(lambda: stage("chat"), "Missing chat guide")
            snapshot("chat")
            click("welcomeStartChat")
            prompt = find("promptInput")
            assert prompt.hasActiveFocus() and prompt.property("text") == ""
            if route == "zip":
                prompt.setProperty("text", "你好，Umeko！")
                click("sendButton")
                wait_for(lambda: any(row["role"] == "assistant" and "Umeko" in row.get("text", "")
                                     for row in backend.messages), "The offline provider did not echo the greeting")
                output = os.environ.get("UMEKO_WELCOME_SCREENSHOTS")
                if output:
                    shutil.copy2(archive, Path(output) / "欢迎页登录演示.zip")
        assert not find("providerWelcomeBackdrop").isVisible()
        saved = json.loads(backend.store.path.read_text(encoding="utf-8"))
        assert saved["ui"]["providerWelcomeDismissed"] is True
        assert not warnings, "\n".join(warnings)
        print("PROVIDER_WELCOME_UI_OK", route)
    finally:
        backend.close()
        import shiboken6
        shiboken6.delete(engine)
