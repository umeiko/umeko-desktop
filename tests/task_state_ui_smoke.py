"""Render task lifecycle labels with deterministic events and no model calls."""
import copy
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")
os.environ["UMEKO_LANGUAGE"] = "zh"
profile = tempfile.TemporaryDirectory(prefix="umeko-task-state-ui-")
os.environ["UMEKO_DATA_DIR"] = profile.name

from PySide6.QtCore import QObject, QUrl
from PySide6.QtQml import QQmlComponent
from PySide6.QtTest import QTest
from app.storage import Store
from main import create_application

app, engine, backend = create_application()
assert engine.rootObjects(), "Actual Main.qml did not load"
window = engine.rootObjects()[0]
warnings = []
engine.warnings.connect(lambda errors: warnings.extend(error.toString() for error in errors))


def find(name, root=None):
    pending = [root if root is not None else window.contentItem()]
    while pending:
        item = pending.pop()
        if item.objectName() == name:
            return item
        pending.extend(item.childItems())
    raise AssertionError("Missing rendered item: " + name)


def settle():
    QTest.qWait(150)


def live_turn(session_id, phase="running"):
    record = backend._view
    record.id, record.title = session_id, "Task status fixture"
    record.action, record.phase, record.ready = "prompt", phase, True
    record.failed, record.cancelled = False, False
    record.prompt_started = time.monotonic() - 12
    record.messages = [{"role": "user", "text": "Fixture task", "error": False},
        {"role": "assistant", "text": "Fixture response", "error": False}]
    backend._pool.touch(record, current=True)
    backend._index_record(record)
    backend.changed.emit()
    backend.chatChanged.emit()
    settle()
    return record


def assert_turn(state, label, icon=None):
    status = find("turnStatus")
    assert status.isVisible(), "Conversation task status is hidden"
    assert status.property("state") == state, status.property("state")
    text = find("taskStatusText", status)
    assert text.isVisible() and label in text.property("text"), text.property("text")
    spinner = find("taskStatusSpinner", status)
    assert spinner.isVisible() == (state in ("running", "stopping"))
    if icon:
        glyph = find("taskStatusIcon", status)
        assert glyph.isVisible() and glyph.property("name") == icon
    composer_status = find("composerTaskStatus")
    composer_label = find("taskStatusText", composer_status)
    assert label in composer_label.property("text"), composer_label.property("text")
    if not backend.loading:
        status_text = find("composerStatus")
        assert not status_text.isVisible() and not status_text.property("text"), "Permanent shortcut hint returned"


def check_turn_lifecycle():
    settle()
    # Prompt startup must already show a running label and active indicator.
    record = live_turn("ui-finished", phase="loading")
    assert_turn("running", "运行中")
    record.phase = "running"
    backend._handle_pi_event(record, {"type": "tool_args_preparing", "tools": [{"id": "t", "name": "read"}]})
    settle()
    receipt = find('composerTaskStatus')
    QTest.mouseMove(window, receipt.mapToScene(receipt.boundingRect().center()).toPoint())
    QTest.qWait(680)
    tool_tip = receipt.findChild(QObject, 'taskStatusTip')
    assert tool_tip.property('shown') and 'read' in tool_tip.property('text')
    backend._handle_pi_event(record, {"type": "done"})
    settle()
    assert_turn("finished", "已完成", "check")

    # Inspection is a session operation, not a new user turn. A previous
    # completion receipt must not compete with its activity label.
    record.action, record.phase = 'inspect', 'loading'
    backend._handle_pi_event(record, {"type": "ready"})
    settle()
    activity = find('composerStatus')
    assert activity.isVisible() and activity.property('text') == '正在检查工具'
    assert not find('composerTaskStatus').isVisible()
    QTest.mouseMove(window, activity.mapToScene(activity.boundingRect().center()).toPoint())
    QTest.qWait(680)
    tip = activity.findChild(QObject, 'composerActivityTip')
    assert tip.property('shown') and 'MCP' in tip.property('text')
    backend._handle_pi_event(record, {"type": "done"})
    settle()
    assert not activity.isVisible() and not tip.property('shown')
    backend._handle_pi_event(record, {"type": "ready"})
    settle()
    assert not backend.loading and not activity.isVisible()
    assert_turn("finished", "已完成", "check")

    record = live_turn("ui-failed")
    backend._handle_pi_event(record, {"type": "error", "message": "Fixture provider error"})
    backend._handle_pi_event(record, {"type": "done"})
    settle()
    assert_turn("failed", "失败", "x")
    failed_sidebar = find("sessionStatus_ui-failed")
    assert failed_sidebar.isVisible()
    assert find("taskStatusIcon", failed_sidebar).isVisible()
    assert find("taskStatusIcon", failed_sidebar).property("name") == "x"
    assert find("taskStatusIcon", failed_sidebar).property("sourceName") == "x-bold"

    record = live_turn("ui-stopped")
    backend.stop()
    settle()
    assert_turn("stopping", "正在停止")
    backend._handle_pi_event(record, {"type": "done"})
    settle()
    assert_turn("stopped", "已停止", "stop")
    stopped_sidebar = find("sessionStatus_ui-stopped")
    assert stopped_sidebar.isVisible()
    assert find("taskStatusIcon", stopped_sidebar).isVisible()
    assert find("taskStatusIcon", stopped_sidebar).property("name") == "stop"
    assert find("taskStatusIcon", stopped_sidebar).property("sourceName") == "stop-bold"

    # A background completion keeps its terminal marker and unread distinction.
    background = live_turn("ui-background")
    backend._activate(backend._new_view())
    backend._handle_pi_event(background, {"type": "done"})
    settle()
    sidebar = find("sessionStatus_ui-background")
    assert sidebar.isVisible()
    assert sidebar.property("state") == "finished"
    assert sidebar.property("unread") is True
    assert not find("taskStatusSpinner", sidebar).isVisible()
    assert not find("taskStatusIcon", sidebar).isVisible()
    dot = find("taskStatusDot", sidebar)
    assert dot.isVisible()
    assert dot.property("color").name().lower() in ("#2563eb", "#60a5fa")
    assert not backend.running

    # A clock is independent of the last outcome and of the unread marker.
    def clocks(enabled):
        backend.desktopPlugins.host_event('scheduled-tasks', {'event': 'widget.event', 'arguments': {
            'topic': 'scheduledTasks.sessions', 'data': {'enabled': enabled,
            'ids': ['ui-background', 'ui-stopped', 'ui-failed']}}})
        settle()
    clocks(True)
    for name, marker in [('ui-background', 'taskStatusDot'), ('ui-stopped', 'taskStatusIcon'),
                         ('ui-failed', 'taskStatusIcon')]:
        status = find('sessionStatus_' + name)
        clock, original = find('taskScheduledClock', status), find(marker, status)
        assert clock.isVisible() and original.isVisible()
        assert clock.property('name') == 'scheduled-clock'
        assert clock.property('color').alpha() == 255  # The line icon is tinted with the theme colour.
        assert clock.width() == clock.height() == find('taskStatusDotSlot', status).width()
        assert clock.mapToScene(clock.boundingRect().topRight()).x() < original.mapToScene(original.boundingRect().topLeft()).x()
    clocks(False)
    assert not find('taskScheduledClock', sidebar).isVisible() and dot.isVisible()

    # Recreate the view from history and the real saved metadata, with no Pi launch.
    row = next(row for row in backend._sessions if row["id"] == background.id)
    row["messages"] = copy.deepcopy(background.messages)
    backend._pool.records.pop(background.key)
    backend.store = Store(backend.store.directory)
    backend.setConversationVisible(True)
    with patch.object(backend, "_command_pi", return_value=True):
        backend.openSession(background.id)
    settle()
    assert backend._view is not background
    assert not backend.running
    assert_turn("finished", "已完成", "check")
    read_sidebar = find("sessionStatus_ui-background")
    assert read_sidebar.property("unread") is False
    assert not read_sidebar.isVisible() and read_sidebar.property("fullWidth") == 0
    assert not find("taskStatusDot", read_sidebar).isVisible()
    assert not find("taskStatusIcon", read_sidebar).isVisible()
    assert not find("taskStatusText", read_sidebar).isVisible()

    # Normal historical text has no host completion receipt. Reading it, or
    # receiving a non-task ready event, must not add a sidebar Done badge.
    backend._sessions.append({"id": "ui-history-only", "title": "History only", "file": "",
        "workspace": profile.name, "messages": [{"role":"assistant", "text":"Past answer", "stopReason":"stop"}]})
    backend.chatChanged.emit()
    with patch.object(backend, "_command_pi") as command:
        backend.openSession("ui-history-only")
        backend._handle_pi_event(backend._view, {"type":"done"})
        command.assert_not_called()
    settle()
    assert not find("sessionStatus_ui-history-only").isVisible()
    assert not find("turnStatus").isVisible()
    assert "lastTurn" not in backend.store.data["sessionMeta"]["ui-history-only"]
    assert backend._view.process is None
    assert find("replyEndMascot_0").isVisible()
    assert not warnings, "\n".join(warnings)
    print("TASK_STATE_UI_OK: live spinner, terminal labels, background unread and persisted history", flush=True)


def check_child_status_and_translations():
    components, items = [], []

    def create(filename, properties):
        component = QQmlComponent(engine, QUrl.fromLocalFile(str(ROOT / "app/qml" / filename)))
        component.setParent(engine)
        components.append(component)
        item = component.createWithInitialProperties(properties)
        assert item is not None, "\n".join(error.toString() for error in component.errors())
        item.setParent(engine)
        items.append(item)
        return item

    original_language = backend.store.data["ui"]["language"]
    try:
        child = create("SubagentTile.qml", {"agent": {"id": "fixture-child", "status": "running"}, "showStatus": False})
        status = create("TaskStatus.qml", {"status": {"state": "running", "elapsed": 12}})
        labels = {
            "zh": {"running": "运行中", "stopping": "正在停止", "finished": "已完成", "failed": "失败", "stopped": "已停止"},
            "en": {"running": "Running", "stopping": "Stopping", "finished": "Done", "failed": "Failed", "stopped": "Stopped"},
        }
        for language, expected in labels.items():
            backend.store.data["ui"]["language"] = language
            backend.appearanceChanged.emit()
            for state, label in expected.items():
                status.setProperty("status", {"state": state, "elapsed": 12})
                QTest.qWait(10)
                assert status.property("label") == label, (language, state, status.property("label"))
            for state, outcome in (("running", "running"), ("completed", "finished"), ("error", "failed"), ("stopped", "stopped")):
                child.setProperty("agent", {"id": "fixture-child", "status": state, "name": "Fixture child", "task": "Fixture task"})
                QTest.qWait(10)
                label = expected[outcome]
                title = child.findChild(QObject, "subagentTitle_fixture-child")
                assert title is not None
                assert child.property("showStatus") is False
                assert child.property("statusLabel") == label, (language, state, child.property("statusLabel"))
                assert title.property("visible") and label in title.property("text"), title.property("text")
        assert not warnings, "\n".join(warnings)
        print("TASK_STATE_EXTRA_UI_OK: inline child outcomes and Chinese/English labels", flush=True)
    finally:
        backend.store.data["ui"]["language"] = original_language
        backend.appearanceChanged.emit()


def check_pre_first_token_stop():
    # 1) Pre-first-token empty assistant bubble must switch immediately from 正在生成… to 正在停止… on Stop.
    record = backend._view
    record.id, record.title = "ui-pre-ttft-stop", "Pre-TTFT stop fixture"
    record.action, record.phase, record.ready = "prompt", "running", True
    record.tool_status = "正在生成"
    record.failed, record.cancelled = False, False
    record.stop_token, record.stop_state, record.stop_detail = "", "", ""
    record.stop_requested_at = 0.0
    record.prompt_started = time.monotonic() - 2
    record.messages = [
        {"role": "user", "text": "Pre-first-token prompt", "error": False},
        {"role": "assistant", "text": "", "error": False},
    ]
    backend._pool.touch(record, current=True)
    backend._index_record(record)
    backend.changed.emit()
    backend.chatChanged.emit()
    backend.transcriptChanged.emit()
    settle()

    def assistant_bubble_text(row_index=1):
        pending = [window.contentItem()]
        while pending:
            item = pending.pop()
            if item.property("messageIndex") == row_index and item.property("blocks") is not None:
                return item.property("text")
            pending.extend(item.childItems())
        raise AssertionError(f"Missing rendered assistant MessageBody at row {row_index}")

    assert backend.toolStatus == "正在生成", backend.toolStatus
    assert assistant_bubble_text() == "正在生成…", assistant_bubble_text()
    assert_turn("running", "运行中")

    with patch.object(backend._pool, "write") as write, patch.object(backend._pool, "retire") as retire:
        backend.stop()
        settle()
        write.assert_called_once_with(record, {"type": "abort"})
        assert backend.toolStatus == "正在停止", backend.toolStatus
        assert assistant_bubble_text() == "正在停止…", assistant_bubble_text()
        assert_turn("stopping", "正在停止（已请求）")

        # Simulate cleaning progress, then timeout recovery via _force_stop.
        backend._pool.event.emit(record, {"type": "stop_state", "state": "cleaning"})
        settle()
        assert backend.toolStatus == "正在清理进程", backend.toolStatus
        assert assistant_bubble_text() == "正在清理进程…", assistant_bubble_text()
        assert_turn("stopping", "正在清理进程")

        backend._force_stop(record, record.stop_token)
        settle()
        retire.assert_called_once_with(record)
    assert not backend.running and not backend.busy
    assert record.messages[-1]["text"] == "" and not record.messages[-1]["error"]
    assert_turn("stop_timed_out", "停止清理超时", "x")

    # 2) During cold-start loading phase, Stop button stays enabled and stops cleanly.
    record = live_turn("ui-loading-stop", phase="loading")
    record.tool_status = "正在加载 Pi"
    backend.chatChanged.emit()
    settle()
    send_button = find("sendButton")
    assert backend.loading and backend.running
    assert send_button.property("stopAction") is True
    assert send_button.property("disabled") is False, "Stop button must stay enabled during loading phase"
    backend.stop()
    settle()
    assert not backend.running and not backend.busy
    assert_turn("stopped", "已停止", "stop")

    # 3) TaskStatus maps terminal stopStage values explicitly and omits frozen 0s when no startedAt/elapsed exists.
    component = QQmlComponent(engine, QUrl.fromLocalFile(str(ROOT / "app/qml/TaskStatus.qml")))
    status_item = component.createWithInitialProperties({"status": {"state": "stopping", "stopStage": "stop_timed_out"}})
    assert status_item is not None, "\n".join(error.toString() for error in component.errors())
    try:
        for stage, expected in (
            ("stop_requested", "正在停止（已请求）"),
            ("stopping", "正在清理进程"),
            ("stopped", "已停止"),
            ("stop_failed", "停止清理失败"),
            ("stop_timed_out", "停止清理超时"),
            ("", "正在停止"),
        ):
            status_item.setProperty("status", {"state": "stopping", "stopStage": stage})
            QTest.qWait(10)
            assert status_item.property("label") == expected, (stage, status_item.property("label"))
            assert "0s" not in status_item.property("statusText"), (stage, status_item.property("statusText"))
    finally:
        status_item.deleteLater()
        app.processEvents()
    assert not warnings, "\n".join(warnings)
    print("PRE_FIRST_TOKEN_STOP_UI_OK", flush=True)


def check_legacy_unread():
    backend._sessions.append({"id": "legacy-unread", "title": "Older unread session", "file": "", "workspace": ""})
    backend.store.data['sessionMeta']['legacy-unread'] = {'unread': True}
    backend.changed.emit()
    backend.chatChanged.emit()
    settle()
    status = find('sessionStatus_legacy-unread')
    assert status.isVisible() and status.property('state') == 'unread'
    assert find('taskStatusText', status).property('text') == '未读'
    assert find('taskStatusIcon', status).property('name') == 'chat'
    print('LEGACY_UNREAD_UI_OK', flush=True)


try:
    if "--legacy-only" not in sys.argv and "--extra-only" not in sys.argv:
        check_turn_lifecycle()
        check_pre_first_token_stop()
    if "--legacy-only" not in sys.argv:
        check_child_status_and_translations()
    if "--extra-only" not in sys.argv:
        check_legacy_unread()
finally:
    backend.close()
    import shiboken6
    shiboken6.delete(engine)
    app.processEvents()
    profile.cleanup()
