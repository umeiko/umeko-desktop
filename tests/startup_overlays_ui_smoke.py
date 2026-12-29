"""First requests must work even before frameSwapped or a warm-up tick."""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.update(QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software", UMEKO_PET_TEST_MUTE="1")
from PySide6.QtCore import QObject
from PySide6.QtQml import QQmlApplicationEngine
import shiboken6
import main


def run():
    warnings = []
    pending_on_load = "--pending-on-load" in sys.argv
    request = {"id": "first", "method": "confirm", "title": "Allow?", "detail": "Test"}

    class ObservedEngine(QQmlApplicationEngine):
        def __init__(self):
            super().__init__()
            self.warnings.connect(lambda errors: warnings.extend(e.toString() for e in errors))

        def load(self, url):
            if pending_on_load:
                self.rootContext().contextProperty("backend")._view.approval = request
            super().load(url)

    main.QQmlApplicationEngine = ObservedEngine
    app, engine, backend = main.create_application()
    window = engine.rootObjects()[0]

    def find(name):
        return window.findChild(QObject, name)

    try:
        assert not window.property("firstFrameNotified")
        for name in ("sideChatApproval", "widgetHostApproval",
                     "workspacePicker", "videoPreview", "settingsPage"):
            assert find(name) is None, name
        for name in ("modelPopup", "subagentMatrix", "requestDetailsDialog"):
            assert find(name) is not None, name

        # No event processing between notification and visibility assertions.
        if not pending_on_load:
            assert find("toolApproval") is None
            backend._view.approval = request
            backend.approvalChanged.emit()
        dialog = find("toolApproval")
        assert dialog.property("visible")
        backend._view.approval = dict(request, id="a", method="editor", detail="text A")
        backend.approvalChanged.emit()
        editor = find("approvalInput")
        assert editor.property("text") == "text A"
        editor.setProperty("text", "typed A")
        editor.selectAll()
        backend.approvalChanged.emit()
        assert editor.property("text") == "typed A"
        backend._view.approval = dict(request, id="b", method="editor", detail="text B")
        backend.approvalChanged.emit()
        assert editor.property("text") == "text B"
        assert editor.property("selectionStart") == editor.property("selectionEnd")
        assert dialog.property("visible")
        side = backend.sideChat
        side._state(backend._view).approval = dict(request, id="side")
        side.changed.emit()
        assert not find("sideChatApproval").property("visible")
        backend._view.approval = {}
        backend.approvalChanged.emit()
        assert find("sideChatApproval").property("visible")
        # A higher priority request hides the editor without resolving it.
        side._state(backend._view).approval = dict(request, id="side-edit", method="editor", detail="origS")
        side.changed.emit()
        side_editor = find("sideChat_approvalInput")
        assert side_editor.property("text") == "origS"
        side_editor.setProperty("text", "typedS")
        side_editor.selectAll()
        backend._view.approval = dict(request, id="preempt")
        backend.approvalChanged.emit()
        assert dialog.property("visible") and not find("sideChatApproval").property("visible")
        backend._view.approval = {}
        backend.approvalChanged.emit()
        assert find("sideChatApproval").property("visible")
        assert side_editor.property("text") == "typedS"
        assert side_editor.property("selectedText") == "typedS"

        host = backend.desktopPlugins.hostServices
        host._approval = dict(request, id="widget")
        host.changed.emit()
        assert find("widgetHostApproval").property("visible")
        assert not find("sideChatApproval").property("visible")
        dialogs = (dialog, find("widgetHostApproval"), find("sideChatApproval"))

        def visible_dialogs():
            return [item.objectName() for item in dialogs if item.property("visible")]

        transitions = []
        for item in dialogs:
            item.visibleChanged.connect(lambda: transitions.append(visible_dialogs()))
        backend._view.approval = dict(request, id="main")
        backend.approvalChanged.emit()
        assert visible_dialogs() == ["toolApproval"]
        backend._view.approval = {}
        backend.approvalChanged.emit()
        assert visible_dialogs() == ["widgetHostApproval"]
        host._approval = {}
        host.changed.emit()
        assert find("sideChatApproval").property("visible")
        assert all(len(state) <= 1 for state in transitions), transitions
        side._state(backend._view).approval = {}
        side.changed.emit()
        backend._view.approval = dict(request, id="second")
        backend.approvalChanged.emit()
        assert find("toolApproval") is dialog and dialog.property("visible")
        # Disconnect the approval subtree while all three loaders are warm.
        assert window.setProperty("approvalController", None)
        assert not visible_dialogs()
        assert not window.property("approvalPending")
        assert not warnings, warnings
        backend._view.approval = {}
        backend.approvalChanged.emit()
        assert window.setProperty("approvalController", backend)
        window.startChat()
        picker = find("workspacePicker")
        assert picker.property("visible") and picker.property("newConversation")
        picker.close()
        window.previewVideo({"source": "local", "url": ""})
        assert find("videoPreview").property("visible")
        find("videoPreview").close()
        assert backend.briefingPlayback is backend.briefingPlayback
        assert backend.themeMarketplace is backend.themeMarketplace
        app.processEvents()
        assert not warnings, warnings
    finally:
        backend.close()
        shiboken6.delete(engine)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as profile:
        os.environ["UMEKO_DATA_DIR"] = profile
        run()
    print("STARTUP_OVERLAYS_UI_OK")
