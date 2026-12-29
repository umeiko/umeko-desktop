"""Exercise nested folds for mixed ReAct steps in the real QML transcript."""
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")
os.environ["UMEKO_LANGUAGE"] = "zh"

from PySide6.QtCore import QEventLoop, QTimer, QEvent, QMetaObject, QPointF, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtTest import QTest
from main import create_application


def descendants(root):
    pending = [root]
    while pending:
        item = pending.pop()
        yield item
        pending.extend(item.childItems())


with TemporaryDirectory(prefix="umeko-activity-fold-") as profile:
    os.environ["UMEKO_DATA_DIR"] = profile
    os.environ["PI_CODING_AGENT_DIR"] = str(Path(profile) / "agent")
    app, engine, backend = create_application()
    window = engine.rootObjects()[0]
    window.resize(1100, 820)
    window.setProperty("page", "chat")
    warnings = []
    engine.warnings.connect(lambda errors: warnings.extend(error.toString() for error in errors))

    def wait_for(predicate, description):
        loop = QEventLoop()
        deadline = QTimer()
        deadline.setSingleShot(True)
        deadline.timeout.connect(loop.quit)
        deadline.start(10000)
        window.afterAnimating.connect(loop.quit)
        try:
            while deadline.isActive():
                value = predicate()
                if value:
                    return value
                window.update()
                loop.exec()
        finally:
            window.afterAnimating.disconnect(loop.quit)
        raise AssertionError((description, backend.messageModel.rowCount(), warnings))

    def lookup(name):
        return next((item for item in descendants(window.contentItem()) if item.objectName() == name), None)

    def find(name):
        return wait_for(lambda: lookup(name), name)

    def displayed(name):
        item = lookup(name)
        return item is not None and item.isVisible()

    def preview_text():
        label = lookup("activityProcessSummary")
        return label.property("text") if label is not None else ""

    def click(item, x, y):
        wait_for(lambda: item.isVisible() and item.isEnabled() and item.width() > x, item.objectName())
        point = item.mapToScene(QPointF(x, y)).toPoint()
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)

    def shortcut(key):
        app.sendEvent(window, QKeyEvent(QEvent.KeyPress, key, Qt.ControlModifier))
        app.sendEvent(window, QKeyEvent(QEvent.KeyRelease, key, Qt.ControlModifier))

    selection = find("chatSelection")

    def publish(messages):
        backend._view.messages = messages
        backend.chatChanged.emit()
        backend.transcriptChanged.emit()
        QTest.qWait(50)

    # Keep references to the actual delegates. Recreating an identical-looking
    # editor with a restored fold would still lose the user's selection.
    call = {"id": "live", "name": "bash", "state": "running",
            "arguments": {"command": "check input"}, "result": "first line"}
    reply = {"role": "assistant", "tools": [call]}
    stream = [{"role": "user", "text": "Run checks"}, reply]
    publish(stream)
    header = find("toggleTools_1_0")
    click(header, 12, 10)
    click(find("toggleToolDetail_live"), 80, 10)
    detail = find("toolDetail_live")
    state = find("toolState_live")
    icon = find("toolIcon_live")
    assert state.isVisible() and state.property("name") == "hourglass"
    start = detail.property("text").index("first line")
    selection.setProperty("anchor", {"row": 1, "block": 1, "offset": start})
    selection.setProperty("cursor", {"row": 1, "block": 1, "offset": start + 10})
    QMetaObject.invokeMethod(selection, "refresh")
    selected = detail.property("selectedText")
    assert selected == "first line"
    call["result"] += "\nnext line"
    publish(stream)
    assert detail.property("text").endswith("next line") and detail.property("selectedText") == selected
    reply["entryId"] = "saved"
    reply["tools"].append({"id": "second", "name": "super_agent", "state": "queued",
                           "arguments": {"action": "create", "name": "Review"}})
    stream.append({"role": "assistant", "text": "Progress"})
    publish(stream)
    assert find("toggleTools_1_0") is header
    assert find("toolDetail_live") is detail
    assert detail.property("selectedText") == selected
    QMetaObject.invokeMethod(selection, "clear")
    badge = find("toolIcon_second")
    assert badge.property("badgeName") == "tool-badge-create"
    second_state = find("toolState_second")
    assert second_state.property("name") == "hourglass"
    tip = next(item for item in second_state.childItems() if item.property("text") == "排队中")
    call.update(state="done", arguments={"command": "check final"}, result="finished")
    reply["tools"][1].update(state="running", arguments={"action": "chat"})
    publish(stream)
    assert find("toolState_live") is state and not state.isVisible()
    assert find("toolIcon_live") is icon and find("toolIcon_second") is badge
    assert badge.property("badgeName") == "tool-badge-chat"
    assert tip.property("text") == "运行中"
    assert detail.isVisible() and "check final" in detail.property("text") and "finished" in detail.property("text")
    assert any(item.property("text") == "check final" for item in icon.parentItem().childItems())
    reply["tools"][1].update(state="error", result="failed")
    stream.pop()
    publish(stream)
    assert find("toolState_second") is second_state and second_state.property("name") == "x"
    assert second_state.isVisible() and tip.property("text") == "出错"
    assert find("toolDetail_live") is detail
    color = detail.property("color")
    backend.setTheme("dark" if backend.store.data["theme"] != "dark" else "light")
    wait_for(lambda: detail.property("color") != color, "open tool follows the theme")
    assert find("toolDetail_live") is detail and detail.isVisible()
    size = detail.property("font").pixelSize()
    backend.setFontScale(1.25)
    wait_for(lambda: detail.property("font").pixelSize() > size, "open tool follows font scale")
    assert find("toolDetail_live") is detail and detail.isVisible()
    backend.setFontScale(1)
    reply["tools"].pop()
    publish(stream)
    assert lookup("toolIcon_second") is None and find("toolDetail_live") is detail
    reply["tools"][0] = dict(call, id="replacement")
    publish(stream)
    assert lookup("toolDetail_live") is None and not find("toolDetail_replacement").isVisible()
    reply["entryId"] = "another"
    publish(stream)
    assert find("toggleTools_1_0") is not header and lookup("toolDetail_replacement") is None

    # Mixed reasoning and tools fold together within each range of the response.
    react_messages = [
        {"role": "user", "text": "检查两个阶段，并报告结果。"},
        {"role": "assistant", "text": "先检查运行配置。"},
        {"role": "assistant", "thinking": "逐项核对本地配置与运行记录，再查出缺失项。", "tools": [
            {"id": "react-check", "name": "bash", "arguments": {"command": "check --config"},
             "state": "error", "result": "PROCESS_RESULT: missing option"}]},
        {"role": "assistant", "thinking": "使用补齐的参数重试。", "tools": [
            {"id": "react-retry", "name": "bash", "arguments": {"command": "check --retry"},
             "state": "running"}]},
        {"role": "assistant", "text": "配置差异已定位。"},
        {"role": "assistant", "thinking": "验证下一阶段。", "tools": [
            {"id": "react-final", "name": "bash", "arguments": {"command": "verify"},
             "state": "done"}]},
        {"role": "assistant", "text": "验证完成。"},
    ]
    publish(react_messages)
    process = find("toggleActivityProcess_1_10000")
    wait_for(process.isVisible, "mixed processing fold is visible")
    wait_for(lambda: displayed("activityProcessSpinner"), "running tool shows the spinner")
    summary = "逐项核对本地配置与运行记录，再查出缺失项。 · 调用工具 2 次"
    wait_for(lambda: preview_text() == summary, "collapsed summary includes reasoning and tool count")
    assert lookup("toggleThinking_1_10000") is None
    # A single thought and call after intervening prose stay individually visible.
    assert find("toggleThinking_1_60000").isVisible()
    assert find("toggleTools_1_70000").isVisible()
    preview = os.getenv("UMEKO_REACT_FOLD_PREVIEW")
    if preview:
        window.grabWindow().save(preview + "-collapsed.png")
    click(process, 15, 10)
    thought = find("toggleThinking_1_10000")
    tools = find("toggleTools_1_20000")
    assert thought.isVisible() and tools.isVisible()
    assert not find("thinkingText_1_10000").isVisible()
    click(thought, 15, 10)
    click(tools, 15, 10)
    click(find("toggleToolDetail_react-check"), 100, 10)
    wait_for(lambda: displayed("thinkingText_1_10000"), "opened reasoning text")
    wait_for(lambda: displayed("toolDetail_react-check"), "opened tool result")
    if preview:
        window.grabWindow().save(preview + "-expanded.png")
    react_messages[3]["tools"][0]["state"] = "done"
    react_messages[2]["tools"][0]["result"] += "\nMore streamed output."
    backend.chatChanged.emit()
    backend.transcriptChanged.emit()
    wait_for(lambda: "More streamed output" in find("toolDetail_react-check").property("text"), "streaming tool output")
    assert find("toolDetail_react-check").isVisible()
    assert not find("activityProcessSpinner").isVisible()
    assert find("activityProcessSummary").property("text") == summary
    click(find("toggleActivityProcess_1_10000"), 15, 10)
    wait_for(lambda: lookup("toggleThinking_1_10000") is None, "processing fold closed")
    selection.forceActiveFocus()
    shortcut(Qt.Key_A)
    shortcut(Qt.Key_C)
    QTest.qWait(50)
    copied = app.clipboard().text()
    assert "PROCESS_RESULT" not in copied and "逐项核对本地配置与运行记录" not in copied, copied
    assert "先检查运行配置。" in copied and "配置差异已定位。" in copied and "验证完成。" in copied, copied
    QMetaObject.invokeMethod(selection, "clear")
    click(find("toggleActivityProcess_1_10000"), 15, 10)
    wait_for(lambda: displayed("toolDetail_react-check"), "reopening retains the tool detail fold")
    wait_for(lambda: displayed("thinkingText_1_10000"), "reopening retains the thought fold")

    english_thought = ("Compare the runtime configuration with the local example and verify each option "
                       "before running the validation command and documenting the result.")
    react_messages[2]["thinking"] = english_thought
    backend.chatChanged.emit()
    backend.transcriptChanged.emit()
    suffix = "… · 调用工具 2 次"
    wait_for(lambda: preview_text().startswith("Compare the runtime"), "English reasoning preview")
    wide = preview_text()
    assert wide.endswith(suffix), wide
    assert len(wide.removesuffix(suffix)) > 35, wide
    assert english_thought.startswith(wide.removesuffix(suffix) + " "), wide

    window.setMinimumWidth(660)
    window.resize(660, 820)
    wait_for(lambda: 0 < len(preview_text()) < len(wide), "narrow window truncates the reasoning preview")
    narrow = preview_text()
    assert narrow.endswith(suffix) and len(narrow) < len(wide), (wide, narrow)
    assert english_thought.startswith(narrow.removesuffix(suffix) + " "), narrow

    window.resize(1100, 820)
    QTest.qWait(150)
    click(find("toggleActivityProcess_1_10000"), 15, 10)
    backend._view.phase = "running"
    backend.chatChanged.emit()
    QTest.qWait(100)
    assert not find("activityProcessSpinner").isVisible(), "completed group spun during later prose"
    # Between tool calls the last group is still active even with no running tools.
    backend._view.messages = react_messages[:4]
    backend.chatChanged.emit()
    backend.transcriptChanged.emit()
    wait_for(lambda: displayed("activityProcessSpinner"), "spinner stays visible between tools")
    if preview:
        window.grabWindow().save(preview + "-running.png")
    backend._view.phase = "idle"
    backend.chatChanged.emit()
    wait_for(lambda: not displayed("activityProcessSpinner"), "spinner stops when the reply finishes")

    react_messages[2]["thinking"] = "Read the configuration " + "检查构建配置和记录" * 20
    backend.chatChanged.emit()
    backend.transcriptChanged.emit()
    wait_for(lambda: preview_text().startswith("Read the configuration 检"), "mixed Chinese and English reasoning preview")
    assert preview_text().endswith(suffix), preview_text()

    backend._view.messages = [
        {"role": "user", "text": "核对构建配置。"},
        {"role": "assistant", "tools": [
            {"id": "tool-read-config", "name": "read", "state": "done", "path": "/preview/检查入口.md"},
            {"id": "tool-read-profile", "name": "read", "state": "done", "path": "/preview/build-profile.toml"},
            {"id": "tool-run-check", "name": "bash", "state": "done", "arguments": {"command": "python --version"}},
        ]},
        {"role": "assistant", "text": "构建配置已核对。"},
    ]
    backend.chatChanged.emit()
    backend.transcriptChanged.emit()
    wait_for(lambda: lookup("activityProcessSummary") is None, "replaced the mixed activity with tools only")
    assert find("toolHistorySummary").property("text") == "执行了 3 项操作 · 读取 检查入口.md、运行命令"

    # Receipts arriving between calls should not restart the assistant or count
    # as extra calls. The original command/output is still available on demand.
    messages = [
        {"role": "user", "text": "检查网页截图，整理测试结果。"},
        {"role": "assistant", "thinking": "检查截图尺寸和页面布局。", "tools": [
            {"id": "capture", "name": "bash", "state": "done", "arguments": {"command": "node capture.js"}}]},
        {"role": "notice", "customType": "umeko-background-job-result", "backgroundJobs": [
            {"id": "old", "status": "killed", "command": "node capture.js --preview"},
            {"id": "shot", "status": "completed", "command": "node capture.js --width 1440",
             "output": {"stdout": "Captured 1440x900", "stderr": "Retry 1"}}]},
        {"role": "assistant", "thinking": "核对移动端样式。", "tools": [
            {"id": "verify", "name": "bash", "state": "done", "arguments": {"command": "node verify.js"}}]},
    ]
    backend._view.messages = messages
    backend.chatChanged.emit()
    backend.transcriptChanged.emit()
    wait_for(lambda: "调用工具 2 次 · 后台任务（2）" in preview_text(), "receipt count")
    assert backend.messageModel.rowCount() == 2 and not displayed("backgroundJobReceipt")
    click(find("toggleActivityProcess_1_0"), 15, 10)
    click(find("toggleToolDetail_background-result-shot"), 80, 10)
    detail = "toolDetail_background-result-shot"
    wait_for(lambda: displayed(detail), "receipt detail")
    receipt_editor = find(detail)
    process_header = find("toggleActivityProcess_1_0")
    assert all(text in find(detail).property("text") for text in ("--width 1440", "Captured 1440x900", "Retry 1"))
    messages.extend([
        {"role": "notice", "customType": "umeko-background-job-result", "backgroundJobs": [
            {"id": "mobile", "status": "failed", "command": "node verify.js --mobile", "exitCode": 1}]},
        {"role": "assistant", "text": "桌面端截图已生成。移动端验证失败，需要检查导航栏。", "stopReason": "stop"},
    ])
    backend.chatChanged.emit()
    backend.transcriptChanged.emit()
    wait_for(lambda: "调用工具 2 次 · 后台任务（3） · 1 项失败" in preview_text(), "live failure receipt")
    assert backend.messageModel.rowCount() == 2 and displayed(detail)
    assert find(detail) is receipt_editor and find("toggleActivityProcess_1_0") is process_header
    assert displayed("toggleToolDetail_background-result-mobile")
    # Appending the final answer moves the fold header while following the
    # tail. Render the updated layout before mapping the next pointer click.
    expanded = window.grabWindow()
    if preview:
        expanded.save(preview + "-jobs-expanded.png")
    click(find("toggleActivityProcess_1_0"), 15, 10)
    wait_for(lambda: lookup(detail) is None, "receipt unloaded on collapse")
    collapsed = window.grabWindow()
    if preview:
        collapsed.save(preview + "-jobs-collapsed.png")
    click(find("toggleActivityProcess_1_0"), 15, 10)
    wait_for(lambda: displayed(detail), "retained receipt expansion")
    click(find("toggleActivityProcess_1_0"), 15, 10)
    wait_for(lambda: lookup(detail) is None, "close receipt before changing tasks")

    # Cross both the old 24k hidden-output and 16-step boundaries without
    # making extra process headers. Start with commands only, then add vision.
    messages = [{"role": "user", "text": "检查网页截图。"}]
    for i in range(10):
        messages.append({"role": "assistant", "thinking": "核对命令结果。" * 100, "tools": [
            {"id": f"cmd-{i}", "name": "bash", "state": "done", "arguments": {"command": "ls"},
             "result": "command output " * 300}]})
    backend._view.messages = messages
    backend.chatChanged.emit()
    backend.transcriptChanged.emit()
    wait_for(lambda: "调用工具 10 次" in preview_text(), "long run of commands")
    assert backend.messageModel.rowCount() == 2
    messages.append({"role": "assistant", "thinking": "检查图片。", "tools": [
        {"id": "inspect", "name": "analyze_image", "state": "done", "arguments": {"model": "Vision"},
         "result": "IMAGE_DETAIL " * 400}]})
    messages.append({"role": "assistant", "text": "核对完成。", "stopReason": "stop"})
    backend.chatChanged.emit()
    backend.transcriptChanged.emit()
    wait_for(lambda: "调用工具 11 次" in preview_text(), "appended vision output")
    assert sum(item.objectName() == "activityProcessSummary" for item in descendants(window.contentItem())) == 1
    assert backend.messageModel.rowCount() == 2
    window.grabWindow()
    click(find("toggleActivityProcess_1_0"), 15, 10)
    wait_for(lambda: displayed("toggleTools_1_210000"), "last tool is still accessible")
    window.grabWindow()
    click(find("toggleTools_1_210000"), 12, 10)
    wait_for(lambda: displayed("toggleToolDetail_inspect"), "vision detail toggle")
    window.grabWindow()
    click(find("toggleToolDetail_inspect"), 80, 10)
    wait_for(lambda: displayed("toolDetail_inspect"), "vision result")
    assert "IMAGE_DETAIL" in find("toolDetail_inspect").property("text")
    vision_editor = find("toolDetail_inspect")
    messages[-2]["tools"][0]["result"] = "Updated vision result"
    backend.chatChanged.emit()
    backend.transcriptChanged.emit()
    wait_for(lambda: "Updated vision result" in find("toolDetail_inspect").property("text"), "deferred detail refresh")
    assert find("toolDetail_inspect") is vision_editor

    # Reuse the same row, block offsets and tool IDs in a different session.
    # The retained pane must keep its folds without lending them to the new one.
    original = backend._view
    other = backend._new_view(original.workspace)
    other.messages = list(messages)
    other.messages[-2] = dict(messages[-2], tools=[dict(messages[-2]["tools"][0], result="Other session output")])
    backend._activate(other)
    wait_for(lambda: any(item.objectName() == "toggleActivityProcess_1_0" and item.isVisible()
                         for item in descendants(window.contentItem())) and not vision_editor.isVisible(),
             "other session has its own process header")
    assert not any(item.objectName() == "toggleTools_1_210000" and item.isVisible()
                   for item in descendants(window.contentItem()))
    def visible_item(name):
        return wait_for(lambda: next((item for item in descendants(window.contentItem())
                                     if item.objectName() == name and item.isVisible()), None), name)

    def click_settled(name, x, y):
        # Both retained panes can contain the same object names. Resolve the
        # visible delegate again after polish and require a stable hit point.
        previous = None

        def ready():
            nonlocal previous
            window.grabWindow()
            item = next((item for item in descendants(window.contentItem())
                         if item.objectName() == name and item.isVisible() and item.isEnabled()
                         and item.width() > x and item.height() > y), None)
            if item is None:
                previous = None
                return None
            point = item.mapToScene(QPointF(x, y)).toPoint()
            current = (item, point, item.size())
            stable = current == previous
            previous = current
            if stable and window.contentItem().contains(point):
                return item

        click(wait_for(ready, name), x, y)

    click_settled("toggleActivityProcess_1_0", 15, 10)
    click_settled("toggleTools_1_210000", 12, 10)
    click_settled("toggleToolDetail_inspect", 80, 10)
    other_editor = visible_item("toolDetail_inspect")
    assert other_editor is not vision_editor and other_editor.property("text").endswith("Other session output")
    assert "Updated vision result" not in other_editor.property("text")
    backend._activate(original)
    wait_for(vision_editor.isVisible, "retained tool editor returns with its session")
    assert vision_editor.property("text").endswith("Updated vision result")

    assert not warnings, "\n".join(warnings)
    backend.close()
    import shiboken6
    shiboken6.delete(engine)

print("ACTIVITY_FOLD_UI_OK: prose boundaries, mixed steps, live status, retained folds and visible-only copying")
