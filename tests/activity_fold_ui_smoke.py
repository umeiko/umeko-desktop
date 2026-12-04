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

from PySide6.QtCore import QEvent, QMetaObject, QPointF, Qt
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
    warnings = []
    engine.warnings.connect(lambda errors: warnings.extend(error.toString() for error in errors))

    def find(name):
        item = next((item for item in descendants(window.contentItem()) if item.objectName() == name), None)
        assert item is not None, name
        return item

    def click(item, x, y):
        point = item.mapToScene(QPointF(x, y)).toPoint()
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)

    def shortcut(key):
        app.sendEvent(window, QKeyEvent(QEvent.KeyPress, key, Qt.ControlModifier))
        app.sendEvent(window, QKeyEvent(QEvent.KeyRelease, key, Qt.ControlModifier))

    selection = find("chatSelection")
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
    backend._view.messages = react_messages
    backend.chatChanged.emit()
    backend.transcriptChanged.emit()
    QTest.qWait(150)
    process = find("toggleActivityProcess_1_10000")
    assert process.isVisible()
    assert find("activityProcessSpinner").isVisible()
    summary = "逐项核对本地配置与运行记录，再查出缺失项。 · 调用工具 2 次"
    assert find("activityProcessSummary").property("text") == summary
    assert not any(item.objectName() == "toggleThinking_1_10000" for item in descendants(window.contentItem()))
    # A single thought and call after intervening prose stay individually visible.
    assert find("toggleThinking_1_60000").isVisible()
    assert find("toggleTools_1_70000").isVisible()
    preview = os.getenv("UMEKO_REACT_FOLD_PREVIEW")
    if preview:
        window.grabWindow().save(preview + "-collapsed.png")
    click(process, 15, 10)
    QTest.qWait(80)
    thought = find("toggleThinking_1_10000")
    tools = find("toggleTools_1_20000")
    assert thought.isVisible() and tools.isVisible()
    assert not find("thinkingText_1_10000").isVisible()
    click(thought, 15, 10)
    click(tools, 15, 10)
    QTest.qWait(70)
    click(find("toggleToolDetail_react-check"), 100, 10)
    QTest.qWait(70)
    assert find("thinkingText_1_10000").isVisible()
    assert find("toolDetail_react-check").isVisible()
    if preview:
        window.grabWindow().save(preview + "-expanded.png")
    react_messages[3]["tools"][0]["state"] = "done"
    react_messages[2]["tools"][0]["result"] += "\nMore streamed output."
    backend.chatChanged.emit()
    backend.transcriptChanged.emit()
    QTest.qWait(70)
    assert find("toolDetail_react-check").isVisible()
    assert "More streamed output" in find("toolDetail_react-check").property("text")
    assert not find("activityProcessSpinner").isVisible()
    assert find("activityProcessSummary").property("text") == summary
    click(find("toggleActivityProcess_1_10000"), 15, 10)
    QTest.qWait(80)
    selection.forceActiveFocus()
    shortcut(Qt.Key_A)
    shortcut(Qt.Key_C)
    QTest.qWait(50)
    copied = app.clipboard().text()
    assert "PROCESS_RESULT" not in copied and "逐项核对本地配置与运行记录" not in copied, copied
    assert "先检查运行配置。" in copied and "配置差异已定位。" in copied and "验证完成。" in copied, copied
    QMetaObject.invokeMethod(selection, "clear")
    click(find("toggleActivityProcess_1_10000"), 15, 10)
    QTest.qWait(80)
    assert find("toolDetail_react-check").isVisible(), "reopening the process lost the tool detail fold"
    assert find("thinkingText_1_10000").isVisible(), "reopening the process lost the thought fold"

    english_thought = ("Compare the runtime configuration with the local example and verify each option "
                       "before running the validation command and documenting the result.")
    react_messages[2]["thinking"] = english_thought
    backend.chatChanged.emit()
    backend.transcriptChanged.emit()
    QTest.qWait(80)
    suffix = "… · 调用工具 2 次"
    wide = find("activityProcessSummary").property("text")
    assert wide.endswith(suffix), wide
    assert len(wide.removesuffix(suffix)) > 35, wide
    assert english_thought.startswith(wide.removesuffix(suffix) + " "), wide

    window.setMinimumWidth(660)
    window.resize(660, 820)
    QTest.qWait(150)
    narrow = find("activityProcessSummary").property("text")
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
    QTest.qWait(100)
    assert find("activityProcessSpinner").isVisible(), "spinner disappeared between tools"
    if preview:
        window.grabWindow().save(preview + "-running.png")
    backend._view.phase = "idle"
    backend.chatChanged.emit()
    QTest.qWait(100)
    assert not find("activityProcessSpinner").isVisible(), "spinner outlived the reply"

    react_messages[2]["thinking"] = "Read the configuration " + "检查构建配置和记录" * 20
    backend.chatChanged.emit()
    backend.transcriptChanged.emit()
    QTest.qWait(100)
    mixed = find("activityProcessSummary").property("text")
    assert mixed.startswith("Read the configuration 检") and mixed.endswith(suffix), mixed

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
    QTest.qWait(100)
    assert find("toolHistorySummary").property("text") == "执行了 3 项操作 · 读取 检查入口.md、运行命令"
    assert not any(item.objectName() == "activityProcessSummary" for item in descendants(window.contentItem()))

    assert not warnings, "\n".join(warnings)
    backend.close()
    import shiboken6
    shiboken6.delete(engine)

print("ACTIVITY_FOLD_UI_OK: prose boundaries, mixed steps, live status, retained folds and visible-only copying")
