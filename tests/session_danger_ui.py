"""Real full-window QML checks with synthetic approval events, no agent process."""
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
language = sys.argv[1]
os.environ.update(QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software", QT_QUICK_CONTROLS_STYLE="Basic", UMEKO_LANGUAGE=language)
temporary = tempfile.TemporaryDirectory(prefix="umeko-danger-ui-")
base = Path(temporary.name)
os.environ["UMEKO_DATA_DIR"] = str(base / "profile")

# These fixtures load Main.qml directly, bypassing main.py's Qt setup.
from app.platform_support import configure_qml_gc
configure_qml_gc()

from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt, QUrl
from PySide6.QtGui import QFont, QFontDatabase, QKeyEvent
from PySide6.QtQml import QQmlApplicationEngine, QQmlExpression
from PySide6.QtQuick import QQuickItem
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from app.controller import Controller
from app.storage import Store
from app.syntax_highlight import register_text_types
from app.terminal_view import register_terminal_types

app = QApplication([])
if os.name == "nt":
    for font in ("msyh.ttc", "segoeui.ttf", "consola.ttf"):
        QFontDatabase.addApplicationFont(str(Path(os.environ["WINDIR"]) / "Fonts" / font))
app.setFont(QFont("Microsoft YaHei UI", 10) if os.name == "nt" else QFontDatabase.systemFont(QFontDatabase.GeneralFont))
store = Store()
store.data["ui"].update(language=language, fontScale=1.0, sidebarWidth=280)
store.data.update(selectedProvider="test", selectedModel="test-model", providers=[{
    "id": "test", "name": "Test", "api": "openai", "baseUrl": "", "key": "",
    "models": [{"alias": "test-model", "upstream": "test-model"}]}])
store.data["agent"]["agentDir"] = str(base / "agent")
store.save()
register_text_types()
register_terminal_types()
with patch("app.provider_plugins.BundledProviders.sync", return_value=[]), \
        patch("app.desktop_plugins.DesktopPlugins.start", lambda *args, **kwargs: None), \
        patch.object(Controller, "_command_pi", lambda *args, **kwargs: False), \
        patch("app.controller.LocalServer") as server:
    server.return_value.port = 0
    backend = Controller(ROOT)
    backend._pool.write = Mock()
    engine = QQmlApplicationEngine()
    warnings = []
    engine.warnings.connect(lambda errors: warnings.extend(error.toString() for error in errors))
    engine.rootContext().setContextProperty("backend", backend)
    engine.load(QUrl.fromLocalFile(str(ROOT / "app/qml/Main.qml")))
    assert engine.rootObjects(), warnings
    window = engine.rootObjects()[0]
    window.resize(1440, 960)

    def find(name):
        # Popup content is reparented into the overlay and is found visually.
        stack = [window.contentItem()]
        while stack:
            item = stack.pop()
            if item.objectName() == name:
                return item
            stack.extend(item.childItems())
        return window.findChild(QObject, name)

    def settle(check):
        for _ in range(200):
            app.processEvents()
            if check():
                return
            QTest.qWait(10)
        raise AssertionError("UI state did not arrive: " + repr(warnings))

    def evaluate(obj, code):
        expression = QQmlExpression(engine.rootContext(), obj, code)
        value = expression.evaluate()
        assert not expression.hasError(), expression.error().toString()
        return value

    def capture(name):
        target = os.environ.get("UMEKO_DANGER_CAPTURE_DIR")
        if target:
            output = Path(target)
            output.mkdir(parents=True, exist_ok=True)
            QTest.qWait(400)  # Capture a settled frame; no assertion depends on animation.
            app.processEvents()
            assert window.grabWindow().save(str(output / f"{language}-{name}.png"))

    def approval(category=1, command="rm -rf ~/.umeko"):
        backend._handle_pi_event(backend._view, {"type": "ui_request", "id": "demo-approval", "method": "confirm",
            "dangerCategory": category, "title": "批准工具操作" if language == "zh" else "Approve tool operation",
            "detail": ("原因：递归删除的目标是 Umeko 数据。\n\n原始命令：\n" if language == "zh" else
                       "Reason: Recursive deletion targets Umeko data.\n\nOriginal command:\n") + command})
        settle(lambda: find("denyToolButton") is not None and find("denyToolButton").hasActiveFocus())

    def check_approval_layout():
        popup = find("toolApproval")
        assert popup.property("modal") and popup.property("dim")
        backdrop = find("approvalBackdrop")
        assert backdrop.isVisible() and backdrop.property("color").alphaF() > 0.2
        assert backdrop.width() >= window.width() and backdrop.height() >= window.height()
        for name in ("grantDangerousToolButton", "allowToolButton", "denyToolButton", "closeApprovalButton"):
            item = find(name)
            top = item.mapToScene(item.boundingRect().topLeft())
            bottom = item.mapToScene(item.boundingRect().bottomRight())
            assert top.x() >= popup.property("x") and top.y() >= popup.property("y"), name
            assert bottom.x() <= popup.property("x") + popup.property("width"), name
            assert bottom.y() <= popup.property("y") + popup.property("height"), name

    try:
        record = backend._view
        record.id, record.title = "danger-demo", "会话授权" if language == "zh" else "Chat approvals"
        record.messages = [{"role": "user", "text": "清理项目中的旧数据。" if language == "zh" else "Clean up old project data."},
                           {"role": "assistant", "text": "此操作需要确认。" if language == "zh" else "This operation needs approval."}]
        backend._index_record(record)
        backend.changed.emit()
        backend.chatChanged.emit()
        window.resize(1060, 700)
        backend.setTheme("dark")
        backend.setFontScale(2.0)
        command = "rm -rf ~/.umeko/" + "example/" * 140 + "<test>"
        approval(command=command)
        settle(lambda: find("approvalDetailsScroll").property("contentHeight") > find("approvalDetailsScroll").height())
        check_approval_layout()
        assert find("approvalSectionText_1").property("text") == command
        capture("dark-long")
        with patch.object(backend, "_write_pi") as reply:
            find("closeApprovalButton").clicked.emit()
            reply.assert_called_once_with({"type": "ui_response", "id": "demo-approval", "value": False})
        assert not backend.pendingApproval and not backend.dangerousAllowed
        backend.setFontScale(1.0)
        backend.setTheme("white")
        window.resize(1440, 960)
        approval()
        check_approval_layout()
        # Clicking the dimmed composer cannot change permissions or dismiss the dialog.
        status = find("composerPermissionStatus")
        point = status.mapToScene(status.boundingRect().center()).toPoint()
        popup = find("toolApproval")
        assert point.y() > popup.property("y") + popup.property("height")
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)
        assert backend.pendingApproval and not backend.dangerousAllowed
        assert not find("composerPermissionMenu").property("visible")
        with patch.object(backend, "_write_pi") as reply:
            QTest.keyClick(window, Qt.Key_Escape)
            settle(lambda: not backend.pendingApproval)
            reply.assert_called_once_with({"type": "ui_response", "id": "demo-approval", "value": False})
        approval()
        with patch.object(backend, "_write_pi") as reply:
            find("allowToolButton").clicked.emit()
            reply.assert_called_once_with({"type": "ui_response", "id": "demo-approval", "value": True})
        assert not backend.pendingApproval and not backend.dangerousAllowed
        approval()
        button = find("grantDangerousToolButton")
        assert button.isVisible() and not button.hasActiveFocus()
        assert button.property("text") == ("允许本会话的所有危险操作" if language == "zh" else
                                           "Allow all high-risk actions in this chat")
        label = button.property("contentItem")
        assert label.property("paintedWidth") <= label.width() + 1
        assert label.property("paintedHeight") <= label.height() + 1
        capture("dialog")
        # Deliver Qt events only inside this offscreen window, never OS input.
        for key in (Qt.Key_Return, Qt.Key_Enter):
            target = window.activeFocusItem()
            QCoreApplication.sendEvent(target, QKeyEvent(QEvent.KeyPress, key, Qt.NoModifier))
            QCoreApplication.sendEvent(target, QKeyEvent(QEvent.KeyRelease, key, Qt.NoModifier))
            assert not backend.dangerousAllowed
            if not backend.pendingApproval:
                approval()
        button.forceActiveFocus()
        QCoreApplication.sendEvent(button, QKeyEvent(QEvent.KeyPress, Qt.Key_Return, Qt.NoModifier))
        QCoreApplication.sendEvent(button, QKeyEvent(QEvent.KeyRelease, Qt.Key_Return, Qt.NoModifier))
        assert not backend.dangerousAllowed
        button.clicked.emit()
        settle(lambda: backend.dangerousAllowed and not backend.pendingApproval)
        status = find("composerPermissionStatus")
        assert status.property("text") == ("自动 · 本会话已授权" if language == "zh" else "Auto · Chat authorized")
        assert status.property("glyph") == "lock"
        assert ("全部危险操作" if language == "zh" else "All dangerous operations") in status.property("hint")
        status.clicked.emit()
        menu = find("composerPermissionMenu")
        settle(lambda: find("revokeDangerousApproval") is not None and menu.property("visible"))
        assert find("revokeDangerousApproval").property("text") == ("撤销本会话授权" if language == "zh" else "Revoke chat authorization")
        menu_item = menu.property("contentItem")
        assert menu_item.mapToScene(menu_item.boundingRect().topLeft()).y() + menu_item.height() <= status.mapToScene(status.boundingRect().topLeft()).y()
        capture("grants")
        find("revokeDangerousApproval").triggered.emit()
        settle(lambda: not backend.dangerousAllowed)
        evaluate(menu, "close()")
        # Switch same-model chats: status must update even without config changes.
        backend.store.data["sessionMeta"][record.id]["dangerousAllowed"] = True
        backend._sync_dangerous_approval(record)
        backend.newSession()
        assert not backend.dangerousAllowed
        assert status.property("text") == ("自动" if language == "zh" else "Auto")
        backend.openSession(record.id)
        assert backend.dangerousAllowed
        assert status.property("text") == ("自动 · 本会话已授权" if language == "zh" else "Auto · Chat authorized")
        status.clicked.emit()
        assert find("revokeDangerousApproval").property("text") == ("撤销本会话授权" if language == "zh" else "Revoke chat authorization")
        find("revokeDangerousApproval").triggered.emit()
        assert not backend.dangerousAllowed
        relevant = [warning for warning in warnings if "dangerous" in warning.lower() or "Composer.qml" in warning or "ApprovalDialog.qml" in warning or "ApprovalDetails.qml" in warning]
        assert not relevant, relevant
        print(f"SESSION_DANGER_UI_OK {language}: safe focus, Enter, explicit grant, status, menu, revoke, chat switch", flush=True)
    finally:
        backend.close()
        import shiboken6
        shiboken6.delete(engine)
        app.processEvents()
        temporary.cleanup()
