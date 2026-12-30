"""Native QML check of the side question pane; requests use the Node bridge test."""
import json
import sqlite3
from contextlib import closing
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
from PySide6.QtCore import QMetaObject, QMimeData, QObject, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent
from PySide6.QtTest import QTest
from app.message_attachments import split_attachments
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


def click(name):
    item = find(name)
    point = item.mapToScene(QPointF(item.width() / 2, item.height() / 2))
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, QPoint(round(point.x()), round(point.y())))


def drop_side_file(path):
    composer = find("sideComposer")
    point = composer.mapToScene(QPointF(composer.width() / 2, composer.height() / 2)).toPoint()
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(path))])
    app.sendEvent(window, QDragEnterEvent(point, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
    app.sendEvent(window, QDragMoveEvent(point, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
    assert find("sideChatFileDropOverlay").isVisible()
    drop = QDropEvent(QPointF(point), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
    app.sendEvent(window, drop)
    assert drop.isAccepted()
    wait(lambda: find("sideComposerAttachments").isVisible() and find("sidePromptInput").hasActiveFocus(),
         "The file did not appear in the side composer")
    assert not backend.attachments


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
    main_model = "main-fixture-with-an-intentionally-long-model-alias-128k"
    assert backend.saveProvider("", "Preview models", "openai", "http://127.0.0.1:1/v1", "fixture-only",
                                json.dumps([{"upstream": model, "alias": model, "reasoningLevels": ["low", "high"],
                                             "reasoningLevelsAuto": False, "reasoningFormatAuto": False}
                                            for model in (main_model, "side-fixture")]))
    provider = next(row["id"] for row in backend.config["providers"] if row["name"] == "Preview models")
    backend.selectModel(provider, main_model)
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
        selector = find("modelSelector")
        provider_label = selector.findChild(QObject, "composerProviderName")
        model_label = selector.findChild(QObject, "composerModelName")
        wait(lambda: provider_label.isVisible() and model_label.property("text") == main_model,
             "The wide model selector did not show the provider and model")
        find("promptInput").forceActiveFocus()
        assert any(row["id"] == "side-chat" and row["sessionEnabled"] for row in backend.desktopPlugins.sessionPlugins)
        click("desktopPluginMenuButton")
        menu = window.findChild(QObject, "desktopPluginSessionMenu")
        wait(lambda: menu.property("desiredOpen") and not menu.property("animating"), "Widget menu did not open")
        wait(lambda: find("openDesktopPlugin_side-chat", required=False) is not None, "Side chat missing from Widget menu")
        cache = backend._draft_cache
        scope = backend._draft_scope(record, "side")
        assert cache.update(scope, text="保留", immediate=True)
        cache.repository.flush()
        cache.repository._drop_draft(scope.encode())
        with closing(sqlite3.connect(cache.repository.path)) as db:
            db.execute("BEGIN EXCLUSIVE")
            click("openDesktopPlugin_side-chat")
            wait(lambda: pane("side"), "Widget did not open the side pane")
            assert backend.sideChat.state["loadFailed"]
            assert find("sidePromptInput").property("readOnly")
        backend.sideChat.setDraft("blocked")
        assert not backend.sideChat.state["draft"]
        backend.sideChat.closeView()
        backend.sideChat.open()
        editor = find("sidePromptInput")
        wait(lambda: editor.property("text") == "保留" and not editor.property("readOnly"), "Side restore failed")
        editor.setProperty("text", "新输入")
        cache.flush(wait=True)
        with closing(sqlite3.connect(cache.repository.path)) as db:
            row = db.execute("SELECT payload_json FROM drafts WHERE scope_key=?", (scope.encode(),)).fetchone()
            assert json.loads(row[0])["text"] == "新输入"
        editor.setProperty("text", "")
        wait(lambda: find("sidePromptInput").hasActiveFocus(), "Side input did not take focus")
        assert find("sidePaneTitle").property("text") == "侧边聊天"
        assert find("sidePaneUsage", required=False) is None
        cmds = {row["command"]: row for row in backend.slashCommands.entries if "command" in row}
        assert cmds["/btw"]["icon"] == "side-chat" and "/side" not in cmds
        assert find("sideContextUsage").isVisible()
        click("sideModelSelector")
        popup = window.findChild(QObject, "sideModelPopup")
        wait(lambda: popup.property("desiredOpen") and not popup.property("animating"), "Side model popup did not open")
        click("modelOption_" + provider + "_side-fixture")
        wait(lambda: backend.sideChat.state["model"]["alias"] == "side-fixture", "Side model choice was not applied")
        assert backend.config["selectedModel"] == main_model
        wait(lambda: find("sidePromptInput").hasActiveFocus(), "Model picker did not restore side input focus")
        if app.platformName() == "offscreen":
            app.clipboard().setText("侧聊" * 1100)
            QTest.keyClick(window, Qt.Key_V, Qt.ControlModifier)
            wait(lambda: backend.sideChat.state["attachments"], "Long paste did not create a side attachment")
            pasted = Path(backend.sideChat.state["attachments"][0]["path"])
            assert pasted.read_text(encoding="utf-8") == "侧聊" * 1100
            assert not backend.attachments and not find("sidePromptInput").property("text")
            click("removeComposerAttachment")
            app.clipboard().clear()
        attachment = Path(os.environ["UMEKO_DATA_DIR"]) / "侧聊资料.txt"
        attachment.write_text("The entry point is main.py.", encoding="utf-8")
        drop_side_file(attachment)
        click("removeComposerAttachment")
        wait(lambda: not backend.sideChat.state["attachments"], "Removing the side attachment failed")
        drop_side_file(attachment)
        find("sidePromptInput").setProperty("text", "入口文件是哪个？")
        QTest.keyClick(window, Qt.Key_Return)
        wait(lambda: write.called, "Side question was not sent")
        payload = write.call_args.args[0]
        assert payload["type"] == "side_question", payload
        question, attached = split_attachments(payload["question"])
        assert question == "入口文件是哪个？"
        assert [item["path"] for item in attached] == [str(attachment.resolve())]
        assert not backend.sideChat.state["attachments"] and not backend.attachments
        assert backend.sideChat.presentation.model.rows[0]["attachments"][0]["name"] == attachment.name
        assert payload["model"] == "side-fixture", payload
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
        window.setProperty("webPreferredWidth", 2000)
        wait(lambda: abs(find("chatPage").width() - 320) < 2 and pane("side"), "Chat cannot be squeezed to 320")
        permission = find("composerPermissionStatus")
        assert permission.property("text") == "" and permission.property("glyph") == "lock"
        assert not provider_label.isVisible()
        assert model_label.isVisible() and model_label.property("text") == main_model
        assert model_label.width() > 0 and model_label.property("truncated") and main_model in selector.property("hint")
        utility = find("composerUtilityControls")
        trailing = find("composerSendControls")
        chevron = selector.findChild(QObject, "composerModelChevron")
        assert QMetaObject.invokeMethod(chevron.parentItem(), "forceLayout", Qt.DirectConnection)
        assert chevron.mapToItem(selector, QPointF(chevron.width(), 0)).x() <= selector.width() + .5
        assert selector.x() + selector.width() <= trailing.x()
        assert utility.y() + utility.height() <= selector.y() or utility.x() + utility.width() <= selector.x()
        assert window.grabWindow().save(str(output / "side-chat-compact.png"))
        window.setProperty("webPreferredWidth", 0)
        # Hiding the pane keeps the question running; its answer is then unread.
        wait(lambda: pane("side"), "The side pane did not settle after resizing")
        drop_side_file(attachment)
        assert not find("sidePromptInput").property("text")
        QTest.keyClick(window, Qt.Key_Return)
        second_payload = write.call_args.args[0]
        assert second_payload["type"] == "side_question"
        assert split_attachments(second_payload["question"]) == ("", attached)
        second = second_payload["id"]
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
        running = write.call_args.args[0]["id"]
        backend.sideChat.handle(record, {"type": "side_delta", "id": running, "text": "尚未写完的上下文"})
        wait(lambda: find("sendSideQuestionButton").property("glyph") == "stop",
             "Running side chat did not reuse Send as Stop")

        def submit_side(text, key=Qt.Key_Return, modifier=Qt.NoModifier):
            field = find("sidePromptInput")
            field.setProperty("text", text)
            field.forceActiveFocus()
            QTest.keyClick(window, key, modifier)

        write.reset_mock()
        def current_question():
            return next(call.args[0] for call in reversed(write.call_args_list) if call.args[0]["type"] == "side_question")

        submit_side("普通排队")
        drop_side_file(attachment)
        submit_side("可以编辑的附件消息")
        wait(lambda: find("sideQueuedMessages").isVisible() and len(backend.sideChat.queuedMessages) == 2,
             "Side follow-ups did not enter the queue")
        write.assert_not_called()
        click("side_editQueued_1")
        wait(lambda: find("sidePromptInput").property("text") == "可以编辑的附件消息"
             and len(backend.sideChat.state["attachments"]) == 1, "Editing did not restore the draft and attachment")
        click("removeComposerAttachment")
        submit_side("")
        submit_side("", Qt.Key_S, Qt.ControlModifier)
        assert write.call_args.args[0] == {"type": "side_cancel", "ids": [running]}
        backend.sideChat.handle(record, {"type": "side_done", "id": running, "state": "cancelled"})
        assert current_question()["question"] == "普通排队"
        assert current_question()["history"][-1]["question"] == "现在在做什么"
        assert "尚未写完的上下文" in current_question()["history"][-1]["answer"]
        running = current_question()["id"]
        submit_side("后续消息")
        submit_side("现在优先处理", Qt.Key_S, Qt.ControlModifier)
        assert write.call_args.args[0] == {"type": "side_cancel", "ids": [running]}
        backend.sideChat.handle(record, {"type": "side_done", "id": running, "state": "cancelled"})
        assert current_question()["question"] == "现在优先处理"
        running = current_question()["id"]
        click("side_removeQueued_0")
        assert not backend.sideChat.queuedMessages and not backend.attachments

        backend.sideChat.handle(record, {"type": "side_retry", "id": running, "active": True, "waiting": True,
                                         "attempt": 1, "maxAttempts": 3, "delayMs": 5000, "continuation": True})
        wait(lambda: find("sideNetworkRetry").isVisible(), "Retry indicator was not shown")
        report = "00000000-0000-4000-8000-000000000001"
        backend.sideChat.handle(record, {"type": "side_done", "id": running, "state": "error",
                                         "error": "Provider request failed [Umeko:" + report + "]"})
        assert not find("sideNetworkRetry").isVisible()
        assert any(row.get("diagnosticId") == report for row in backend.sideChat.presentation.model.rows)
        submit_side("展示这个文件")
        running = write.call_args.args[0]["id"]
        document = attachment.with_suffix(".md")
        document.write_text("# Side deliverable", encoding="utf-8")
        backend.store.data["desktop"]["autoOpenSubmissions"] = False
        backend.sideChat.handle(record, {"type": "side_tool", "id": running, "tool": {
            "id": "side-delivery", "name": "submit_to_chatbox", "state": "done",
            "media": [{"kind": "markdown", "name": document.name, "path": str(document)}]}})
        backend.sideChat.handle(record, {"type": "side_done", "id": running, "state": "done"})
        wait(lambda: find("chatboxCard_side-delivery_0", required=False), "Chatbox media card did not appear")
        click("openChatbox_side-delivery_0")
        wait(lambda: pane("document"), "The side chat media card did not open its preview")
        click("backDocumentPreviewButton")
        wait(lambda: pane("side"), "Closing the preview did not return to the originating side chat")
        wait(lambda: find("openChatbox_side-delivery_0", required=False), "The delivered card was not restored")
        card = find("openChatbox_side-delivery_0")
        QTest.mouseClick(window, Qt.RightButton, Qt.NoModifier, card.mapToScene(card.boundingRect().center()).toPoint())
        wait(lambda: find("attachChatbox_side-delivery_0", required=False), "The delivery menu did not open")
        menu = find("attachChatbox_side-delivery_0").parent()
        wait(lambda: menu.property("desiredOpen") and not menu.property("animating"), "The delivery menu did not settle")
        click("attachChatbox_side-delivery_0")
        wait(lambda: [item["path"] for item in backend.sideChat.state["attachments"]] == [str(document.resolve())],
             "The delivered file did not attach to the side composer")
        assert not backend.attachments
        submit_side("试试自动打开")
        running = current_question()["id"]
        backend.setConversationVisible(True)
        backend.store.data["desktop"]["autoOpenSubmissions"] = True
        backend.sideChat.handle(record, {"type": "side_tool", "id": running, "tool": {
            "id": "side-auto-delivery", "name": "submit_to_chatbox", "state": "done",
            "media": [{"kind": "markdown", "name": document.name, "path": str(document)}]}})
        wait(lambda: pane("document"), "The existing auto-open setting was not applied")
        backend.sideChat.handle(record, {"type": "side_done", "id": running, "state": "done"})
        click("backDocumentPreviewButton")
        wait(lambda: pane("side"), "Automatic preview lost its originating side chat")
        assert backend.messageCount == 2, "Side queue or Chatbox made changes to the main history"
    assert not [line for line in warnings if "Side" in line or "side" in line], "\n".join(warnings)
    print("SIDE_CHAT_UI_OK: Widget entry, model picker, file drop, draft insertion, unread, /btw, queue, Ctrl+S, retry, failure details and Chatbox preview")
finally:
    backend._view.process = None
    backend.close()
    import shiboken6
    shiboken6.delete(engine)
