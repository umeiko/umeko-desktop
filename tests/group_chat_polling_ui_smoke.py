"""Drive the group chat polling timer with the real QML and a stub backend."""
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import monotonic

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

_STUBS = []  # Context properties must outlive the engine's teardown.

COLORS = {name: "#808080" for name in (
    "accent", "accentBg", "danger", "dark", "hover", "ink", "line", "muted", "surface")}


def run(directory):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ.setdefault("QT_QUICK_BACKEND", "software")
    os.environ["UMEKO_LANGUAGE"] = "zh"

    from PySide6.QtCore import QObject, Property, QTimer, QUrl, Signal, Slot
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQml import QJSValue, QQmlApplicationEngine, QQmlEngine, QQmlExpression
    from PySide6.QtTest import QTest

    app = QGuiApplication.instance() or QGuiApplication([])
    from PySide6.QtQuickControls2 import QQuickStyle
    QQuickStyle.setStyle("Basic")

    class StubSdk(QObject):
        """Only the surface GroupChat.qml touches while polling."""

        response = Signal(str, "QVariantMap")

        def __init__(self):
            super().__init__()
            self.calls = []

        @Property(str, constant=True)
        def language(self):
            return "zh"

        @Property(float, constant=True)
        def scale(self):
            return 1.0

        @Property("QVariantMap", constant=True)
        def colors(self):
            return COLORS

        @Slot(str)
        def copyText(self, text):
            pass

        @Slot(str, "QVariantMap", result=str)
        def call(self, method, args):
            self.calls.append(method)
            identifier = "request-%d" % len(self.calls)
            QTimer.singleShot(5, lambda: self.response.emit(
                identifier, {"ok": True, "result": {"messages": [], "hasOlder": False}}))
            return identifier

    class StubBackend(QObject):
        """Theme.qml reads these while the group page builds its styles."""

        @Property(float, constant=True)
        def fontScale(self):
            return 1.0

        @Property(str, constant=True)
        def lineSpacing(self):
            return "standard"

        @Property("QVariantMap", constant=True)
        def config(self):
            return {"fontFamily": "Helvetica", "theme": "white"}

        @Property("QVariantMap", constant=True)
        def themeStyle(self):
            return {}

        @Property("QVariantMap", constant=True)
        def character(self):
            return {}

        @Property("QVariantMap", constant=True)
        def characterStyle(self):
            return {}

        @Property("QVariantMap", constant=True)
        def subagentCharacterPacks(self):
            return {}

    chat_url = (ROOT / "umeko-plugins/global-agents/qml/GroupChat.qml").resolve().as_uri()
    wrapper = directory / "group-chat-polling.qml"
    wrapper.write_text("""import QtQuick
import QtQuick.Controls

ApplicationWindow {
    id: win
    objectName: "pollWindow"
    visible: true
    width: 1000
    height: 760
    property var chat: null
    property string problem: ""
    Component.onCompleted: {
        const component = Qt.createComponent("%s")
        if (component.status !== Component.Ready) {
            problem = component.errorString()
            return
        }
        chat = component.createObject(win.contentItem, {
            sdk: stubSdk,
            agents: [{id: "1", name: "研发甲"}, {id: "2", name: "复核乙"}, {id: "3", name: "资料丙"}],
            active: true,
            collaborationEnabled: true,
            width: 960,
            height: 700
        })
        if (!chat) problem = "Group chat component could not be created"
    }
}
""" % chat_url, encoding="utf-8")

    sdk = StubSdk()
    backend = StubBackend()
    _STUBS.extend((sdk, backend))
    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("stubSdk", sdk)
    engine.rootContext().setContextProperty("backend", backend)
    warnings = []
    engine.warnings.connect(lambda values: warnings.extend(value.toString() for value in values))
    engine.load(QUrl.fromLocalFile(str(wrapper)))
    assert engine.rootObjects(), "The QML harness failed to load: " + "\n".join(warnings)
    window = engine.rootObjects()[0]

    def wait(check, label, timeout=8.0):
        deadline = monotonic() + timeout
        while monotonic() < deadline:
            QTest.qWait(20)
            if check():
                return
        raise AssertionError(label + "\n" + "\n".join(warnings))

    def read(name):
        value = chat.property(name)
        return value.toVariant() if isinstance(value, QJSValue) else value

    def evaluate(code):
        expression = QQmlExpression(QQmlEngine.contextForObject(chat), chat, code)
        value, _ = expression.evaluate()
        assert not expression.hasError(), expression.error().toString()
        return value

    wait(lambda: window.property("chat") is not None,
         "Group chat did not load: " + str(window.property("problem")))
    chat = window.property("chat")

    index = read("agentIndex")
    assert index and len(index) == 3, "Member index did not cover the member list"
    assert evaluate("agentById('agent:2').name") == "复核乙", "Member lookup missed a member"
    assert not evaluate("agentById('agent:missing').name"), "Unknown members must resolve to an empty row"

    wait(lambda: sdk.calls.count("groupChatHistory") == 1, "Opening the group did not poll history")

    # The visible page polls on the 900 ms timer.
    before = len(sdk.calls)
    QTest.qWait(2200)
    assert len(sdk.calls) >= before + 2, "The visible group stopped polling: %r" % (sdk.calls,)

    # Hiding the window must stop the timer, not keep polling in the background.
    window.hide()
    wait(lambda: not chat.property("pollingActive"), "Hiding the window left polling active")
    hidden_at = len(sdk.calls)
    QTest.qWait(1900)
    assert len(sdk.calls) == hidden_at, "The hidden group kept polling: %r" % (sdk.calls[hidden_at:],)

    # Reopening refreshes at once instead of waiting for the next timer tick.
    window.show()
    wait(lambda: chat.property("pollingActive"), "Showing the window did not resume polling")
    started = monotonic()
    wait(lambda: len(sdk.calls) > hidden_at, "Reopening did not refresh immediately", timeout=0.7)
    assert monotonic() - started < 0.7, "Reopening waited for the polling timer"

    # A poll that lands mid-request is queued once, then served on completion.
    chat.setProperty("reading", True)
    queued_from = len(sdk.calls)
    evaluate("refreshSoon()")
    assert chat.property("refreshQueued") is True, "An in-flight request did not queue the poll"
    assert len(sdk.calls) == queued_from, "A queued poll still hit the backend"
    chat.setProperty("reading", False)
    evaluate("refreshIfQueued()")
    assert len(sdk.calls) == queued_from + 1, "The queued poll did not run after the request settled"
    assert chat.property("refreshQueued") is False, "The queued poll was not cleared"

    # The member index follows membership changes.
    chat.setProperty("agents", [{"id": "1", "name": "研发甲"}, {"id": "4", "name": "新成员"}])
    wait(lambda: len(read("agentIndex")) == 2, "Member index did not follow the member list")
    assert evaluate("agentById('agent:4').name") == "新成员", "Member lookup missed a new member"

    errors = [warning for warning in warnings if "GroupChat.qml" in warning]
    assert not errors, errors
    print("GROUP_CHAT_POLLING_UI_OK: polling cadence, visibility, queued refresh and member index")


if __name__ == "__main__":
    with TemporaryDirectory(prefix="umeko-group-polling-") as directory:
        run(Path(directory))
