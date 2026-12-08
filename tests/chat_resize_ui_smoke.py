"""Side Widget and chat-edge layout regression with a loaded transcript."""
import json
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")
os.environ["UMEKO_LANGUAGE"] = "zh"

from PySide6.QtCore import QMetaObject, Qt
from PySide6.QtTest import QTest
from main import create_application


def run(base, output):
    os.environ["UMEKO_DATA_DIR"] = str(base / "profile")
    os.environ["PI_CODING_AGENT_DIR"] = str(base / "agent")
    transcript = base / "resize.jsonl"
    with transcript.open("w", encoding="utf-8") as out:
        def write(entry):
            out.write(json.dumps(entry, ensure_ascii=False) + "\n")

        write({"type": "session", "id": "fixture", "cwd": str(base)})
        for i in range(160):
            body = (f"第 {i // 2 + 1} 轮：核对工作区布局和日志预览" if i % 2 == 0 else
                    "布局检查已完成。\n\n"
                    "- 主会话保留当前位置，侧边聊天独立展开。\n"
                    "- 输入区与消息列保持对齐，窗口变化时自动调整。\n\n"
                    "| 检查项 | 状态 |\n| --- | --- |\n| 消息宽度 | 已检查 |\n| 滚动位置 | 已记录 |\n\n"
                    "```python\nprint('Umeko layout preview')\n```")
            write({"type": "message", "id": f"m{i}", "parentId": f"m{i-1}" if i else None,
                   "message": {"role": "assistant" if i % 2 else "user", "content": body}})

    app, engine, backend = create_application()
    window = engine.rootObjects()[0]
    window.resize(1980, 960)
    warnings = []
    engine.warnings.connect(lambda errors: warnings.extend(error.toString() for error in errors))

    def wait(predicate, label):
        for _ in range(400):
            QTest.qWait(10)
            if predicate():
                return
        raise AssertionError((label, warnings[:10]))

    def find(name):
        stack = [window.contentItem()]
        while stack:
            item = stack.pop()
            if item.objectName() == name:
                return item
            stack.extend(item.childItems())
        raise AssertionError(name)

    def distance(view):
        return view.property("originY") + view.property("contentHeight") - view.height() - view.property("contentY")

    def invoke(item, method):
        assert QMetaObject.invokeMethod(item, method, Qt.DirectConnection), method

    def shot(name):
        if output:
            output.mkdir(parents=True, exist_ok=True)
            assert window.grabWindow().save(str(output / f"{name}.png"))

    try:
        backend._sessions = [{"id": "fixture", "file": str(transcript), "title": "布局回归 · 演示会话",
                              "workspace": str(base)}]
        backend.chatChanged.emit()
        backend.openSession("fixture")
        wait(lambda: backend.activeSession == "fixture" and backend.messageCount == 160, "transcript")
        view, host, composer, controls, pane = (find(name) for name in
            ("conversation", "conversationHost", "composer", "chatWidthControls", "webPane"))
        wait(lambda: view.isVisible() and not view.property("restoring") and view.property("atYEnd"), "tail")
        assert backend.sideChat.state["available"]
        assert abs(host.width() - 830) < 0.01 and abs(composer.width() - 850) < 0.01
        changes = {"messages": [], "composer": [], "pane": []}
        host.widthChanged.connect(lambda: changes["messages"].append(host.width()))
        composer.widthChanged.connect(lambda: changes["composer"].append(composer.width()))
        pane.widthChanged.connect(lambda: changes["pane"].append(pane.width()))
        bad_samples = []
        for pinned in (True, False):
            if not pinned:
                invoke(view, "beginBrowsing")
                view.setProperty("contentY", view.property("contentY") - 136)
                wait(lambda: abs(distance(view) - 136) < 3 and not view.property("followTail"), "off tail")
            for opened in (True, False):
                for values in changes.values():
                    values.clear()
                invoke(window, "toggleSideChat")
                wait(lambda: pane.property("opened") == opened and not pane.property("moving"), "side Widget")
                assert len(changes["pane"]) > 3, changes["pane"]
                assert view.property("followTail") == pinned
                assert abs(distance(view) - (0 if pinned else 136)) < 4, (pinned, distance(view))
                deviations = {
                    name: (len(changes[name]), round(max((abs(x - want) for x in changes[name]), default=0), 3))
                    for name, want in (("messages", 830), ("composer", 850))
                }
                print("WIDGET", pinned, opened, len(changes["pane"]), deviations, flush=True)
                bad_samples.extend((pinned, opened, name, delta) for name, (_, delta) in deviations.items() if delta > 0.01)
                if opened:
                    shot("Umeko-398-侧聊展开-贴底" if pinned else "Umeko-398-侧聊展开-浏览历史")
        assert not bad_samples, ("Transient chat widths", bad_samples)

        assert controls.property("expandable")
        for side in ("Left", "Right"):
            button = find("expandChat" + side)
            center = button.mapToScene(button.boundingRect().center()).toPoint()
            QTest.mouseMove(window, center)
            wait(lambda: button.opacity() > 0.95, "width control hover")
            anchor = host.x() + host.width() if side == "Left" else host.x()
            for expanded in (True, False):
                before = host.width()
                changes["messages"].clear()
                point = button.mapToScene(button.boundingRect().center()).toPoint()
                QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)
                wait(lambda: controls.property("expanded" + side) == expanded
                     and abs(controls.property(side.lower() + "Reveal") - int(expanded)) < 0.001, "width control")
                assert (host.width() - before) * (1 if expanded else -1) > 70
                samples = [before, *changes["messages"]]
                assert len(samples) > 3
                assert all((b - a) * (1 if expanded else -1) >= -0.01
                           for a, b in zip(samples, samples[1:])), samples
                assert abs((host.x() + host.width() if side == "Left" else host.x()) - anchor) < 0.01
                assert not view.property("followTail")
            print("EDGE", side, "OK", flush=True)
        assert not warnings, warnings
        print("CHAT_RESIZE_UI_OK", flush=True)
    finally:
        backend.close()
        import shiboken6
        shiboken6.delete(engine)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="umeko-chat-resize-") as temp:
        run(Path(temp), Path(sys.argv[1]) if len(sys.argv) > 1 else None)
