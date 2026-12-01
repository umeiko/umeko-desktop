"""Native QML check of the side question pane; requests use the Node bridge test."""
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")
os.environ.setdefault("UMEKO_LANGUAGE", "zh")
os.environ["UMEKO_DATA_DIR"] = tempfile.mkdtemp(prefix="umeko-side-chat-ui-")
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from main import create_application

app, engine, backend = create_application()
window = engine.rootObjects()[0]
warnings = []
engine.warnings.connect(lambda errors: warnings.extend(error.toString() for error in errors))


def find(name, required=True):
    pending = [window.contentItem()]
    while pending:
        item = pending.pop()
        if item.objectName() == name:
            return item
        pending.extend(item.childItems())
    if required:
        raise AssertionError(name)
    return None


def wait(predicate, label):
    for _ in range(300):
        QTest.qWait(10)
        if predicate():
            return
    raise AssertionError(label + "\n" + "\n".join(warnings))


def pane(mode):
    item = find("webPane", required=False)
    return item is not None and item.property("opened") and item.property("mode") == mode and not item.property("moving")


try:
    QTest.qWait(300)
    window.setWidth(1500)
    window.setHeight(950)
    record = backend._view
    session = Path(os.environ["UMEKO_DATA_DIR"]) / "2026-12-01_side.jsonl"
    session.write_text(json.dumps({"type": "session", "id": "side-ui"}) + "\n")
    record.id, record.file, record.title = "side-ui", str(session), "旁问 · 界面验收"
    record.process, record.ready = object(), True
    record.messages = [{"role": "user", "text": "整理一下项目结构"}, {"role": "assistant", "text": "入口在 main.py，界面在 app/qml。"}]
    backend.chatChanged.emit()
    wait(lambda: backend.messageCount == 2, "No main transcript")
    with patch.object(backend, "_write_pi") as write:
        window.setProperty("page", "chat")
        find("promptInput").forceActiveFocus()
        QTest.keyClick(window, Qt.Key_Semicolon, Qt.ControlModifier)
        wait(lambda: pane("side"), "Ctrl+; did not open the side pane")
        wait(lambda: find("sidePromptInput").hasActiveFocus(), "Side input did not take focus")
        find("sidePromptInput").setProperty("text", "入口文件是哪个？")
        QTest.keyClick(window, Qt.Key_Return)
        wait(lambda: write.called, "Side question was not sent")
        payload = write.call_args.args[0]
        assert payload["type"] == "side_question" and payload["question"] == "入口文件是哪个？", payload
        backend.sideChat.handle(record, {"type": "side_delta", "id": payload["id"], "text": "是 main.py。"})
        backend.sideChat.handle(record, {"type": "side_done", "id": payload["id"], "state": "done", "text": "是 main.py。", "tools": ["read"]})
        wait(lambda: find("sideConversation").property("count") == 2, "Side answer not shown")
        assert backend.messageCount == 2, "side content entered the main conversation"
        find("promptInput").setProperty("text", "")
        # Click the row's own button: it must reach SideChat, not the pane's ConversationState.
        insert = find("sideInsertMessage_1")
        insert.parentItem().parentItem().setProperty("opacity", 1)
        wait(lambda: insert.isEnabled() and insert.isVisible(), "Insert button not shown")
        insert.clicked.emit()
        wait(lambda: "旁问：入口文件是哪个？" in find("promptInput").property("text"), "Answer was not placed in the main input")
        assert not any(call.args[0].get("type") == "prompt" for call in write.call_args_list), "insert sent the draft"
        output = ROOT / "artifacts/screenshots"
        output.mkdir(parents=True, exist_ok=True)
        assert window.grabWindow().save(str(output / "side-chat-pane.png"))
        # Hiding the pane keeps the question running; its answer is then unread.
        backend.sideChat.ask("还有别的入口吗？")
        second = write.call_args.args[0]["id"]
        find("promptInput").forceActiveFocus()
        QTest.keyClick(window, Qt.Key_Semicolon, Qt.ControlModifier)
        wait(lambda: not find("webPane").property("opened"), "Ctrl+; did not hide the side pane")
        assert not any(call.args[0].get("type") == "side_cancel" for call in write.call_args_list)
        backend.sideChat.handle(record, {"type": "side_done", "id": second, "state": "done", "text": "没有。"})
        wait(lambda: find("sideChatUnread").isVisible(), "Unread mark not shown")
        backend.sideChat.open()
        wait(lambda: pane("side") and not find("sideChatUnread").isVisible(), "Opening did not clear the unread mark")
        # The pane replaces a subagent view; the subagent keeps its own entry.
        find("webPane").setProperty("mode", "web")
        find("promptInput").setProperty("text", "/btw 现在在做什么")
        find("promptInput").forceActiveFocus()
        QTest.keyClick(window, Qt.Key_Return)
        wait(lambda: write.call_args.args[0].get("question") == "现在在做什么", "/btw from the main input was not sent")
        wait(lambda: pane("side"), "/btw did not open the side pane")
    assert not [line for line in warnings if "Side" in line or "side" in line], "\n".join(warnings)
    print("SIDE_CHAT_UI_OK: Ctrl+; open and hide, side input, answer rows, insert draft, unread mark, /btw from the main input")
finally:
    backend._view.process = None
    backend.close()
    import shiboken6
    shiboken6.delete(engine)
