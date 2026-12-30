"""Native QML check that composer attachments wrap and stay reachable in all three composers.

Main composer, side chat (PaneChatComposer) and group chat (global-agents plugin, limit 8):
up to three attachments keep the single-row height, more wrap onto a second row, and past
two rows the chips scroll vertically. Every remove button stays inside the row, is reachable
with the scroll bar and the mouse wheel, and the text input is never covered. A row the
user dragged up with the scroll bar stays there when the window is resized. A terminal
chip (main composer only) keeps its folder, hover tip and remove button, alone or among
wrapped images. A large paste saved as a .txt attachment wraps with images like any other chip.
With one and two attachment rows, the margin that returns focus to the main input starts below
the chips, so a click on a chip or its remove button never lands on it.
"""
import json
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")
os.environ.setdefault("UMEKO_LANGUAGE", "zh")
profile = Path(tempfile.mkdtemp(prefix="umeko-composer-attachments-ui-"))
os.environ["UMEKO_DATA_DIR"] = str(profile)
os.environ["PI_CODING_AGENT_DIR"] = str(profile / "pi")
settings = profile / "desktop-plugins/settings.json"
settings.parent.mkdir(parents=True, exist_ok=True)
settings.write_text(json.dumps({"config": {"desktop-pet": {"visible": False}}}), encoding="utf-8")
from PySide6.QtCore import QMimeData, QObject, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QImage, QWheelEvent
from PySide6.QtQml import QQmlEngine, QQmlExpression
from PySide6.QtTest import QTest
from app.message_attachments import terminal_attachment
from main import create_application

app, engine, backend = create_application()
# The first-run provider welcome would cover the composer that grows with wrapped rows.
backend.dismissProviderWelcome()
window = engine.rootObjects()[0]
warnings = []
engine.warnings.connect(lambda errors: warnings.extend(error.toString() for error in errors))


def descendants(root, name):
    found, pending = [], [root]
    while pending:
        item = pending.pop()
        if item.objectName() == name and item.isVisible():
            found.append(item)
        pending.extend(item.childItems())
    return found


def find(name):
    found = descendants(window.contentItem(), name)
    return found[0] if found else None


def wait(predicate, label):
    for _ in range(500):
        QTest.qWait(10)
        if predicate():
            return
    raise AssertionError(label + "\n" + "\n".join(warnings[-20:]))


def evaluate(item, code):
    expression = QQmlExpression(QQmlEngine.contextForObject(item), item, code)
    value, _ = expression.evaluate()
    assert not expression.hasError(), expression.error().toString()
    return value


def buttons(row):
    # Remove buttons in reading order: top to bottom, then left to right.
    found = descendants(row, "removeComposerAttachment")
    return sorted(found, key=lambda b: (round(b.mapToItem(row, QPointF(0, 0)).y() + row.property("contentY")),
                                        b.mapToItem(row, QPointF(0, 0)).x()))


def inside(button, row):
    point = button.mapToItem(row, QPointF(0, 0))
    return (point.x() >= -0.5 and point.x() + button.width() <= row.width() + 0.5
            and point.y() >= -0.5 and point.y() + button.height() <= row.height() + 0.5)


def horizontally_inside(button, row):
    point = button.mapToItem(row, QPointF(0, 0))
    return point.x() >= -0.5 and point.x() + button.width() <= row.width() + 0.5


def wheel(row, delta):
    point = row.mapToScene(QPointF(row.width() / 2, row.height() / 2))
    event = QWheelEvent(point, point, QPoint(0, 0), QPoint(0, delta), Qt.NoButton, Qt.NoModifier,
                        Qt.NoScrollPhase, False)
    app.sendEvent(window, event)
    QTest.qWait(30)


folder = Path(tempfile.mkdtemp(prefix="umeko-attachment-images-"))
images = []
for index in range(8):
    path = folder / f"屏幕截图 2026-12-14 15301{index}.png"
    image = QImage(64, 40, QImage.Format_RGB32)
    image.fill(0x3a7bd5 + index * 1000)
    assert image.save(str(path))
    images.append(path)
urls = [QUrl.fromLocalFile(str(path)).toString() for path in images]


def check_surface(label, row_name, input_name, add, count, single_row):
    """Add up to `count` attachments, then check the row layout. Returns the row height."""
    row = None

    def ready():
        nonlocal row
        row = find(row_name)
        return row is not None and len(buttons(row)) == count
    wait(ready, f"{label}: {count} attachments")
    QTest.qWait(120)
    row = find(row_name)
    chips = buttons(row)
    assert all(horizontally_inside(b, row) for b in chips), f"{label} {count}: a chip runs past the right edge"
    tops = sorted({round(b.mapToItem(row, QPointF(0, 0)).y() + row.property("contentY")) for b in chips})
    scrollbar = descendants(row, "composerAttachmentsScrollBar")
    if single_row is not None and count <= 3 and len(tops) == 1:
        assert abs(row.height() - single_row) < 0.5, f"{label} {count}: single-row height changed"
    if len(tops) <= 2:
        assert not scrollbar, f"{label} {count}: scrollbar shown although every chip is visible"
        assert all(inside(b, row) for b in chips), f"{label} {count}: a chip is clipped"
    else:
        assert scrollbar and float(scrollbar[0].property("opacity")) > 0, f"{label} {count}: no visible scrollbar for hidden rows"
        assert row.height() < (tops[2] - tops[0]) + 1, f"{label} {count}: more than two rows shown"
        assert inside(chips[-1], row), f"{label} {count}: the newest attachment is not scrolled into view"
        # Drag the scroll bar from the bottom (newest attachment shown) to the top.
        bar = scrollbar[0]
        start = bar.mapToScene(QPointF(bar.width() / 2, bar.height() - 4)).toPoint()
        end = bar.mapToScene(QPointF(bar.width() / 2, -40)).toPoint()
        QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, start)
        for step in range(1, 9):
            QTest.mouseMove(window, start + (end - start) * step / 8)
            QTest.qWait(15)
        QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, end)
        QTest.qWait(60)
        assert row.property("contentY") < 1 and inside(buttons(row)[0], row), f"{label} {count}: dragging the scroll bar did not reach the first row"
        # Resizing the window (the rows change) must not send the row back to the newest
        # attachment. The group chat page lays itself out again at other widths, so only
        # the two composers of the main window are resized here.
        if label != "group":
            width = window.width()
            for size in (width + 400, width):
                window.setWidth(size)
                QTest.qWait(150)
            row = find(row_name)
            assert row.property("contentY") < 1, f"{label} {count}: the row jumped back after a resize ({row.property('contentY')})"
        for _ in range(10):
            wheel(row, 120)
        assert inside(buttons(row)[0], row), f"{label} {count}: the wheel does not reach the first attachment"
        for _ in range(10):
            wheel(row, -120)
        assert inside(buttons(row)[-1], row), f"{label} {count}: the wheel does not reach the last attachment"
    if os.environ.get("UMEKO_SMOKE_SHOTS"):
        window.grabWindow().save(str(Path(os.environ["UMEKO_SMOKE_SHOTS"]) / f"{label}-{round(window.width())}-{count}.png"))
    text_input = find(input_name)
    input_top = text_input.mapToScene(QPointF(0, 0)).y()
    row_bottom = row.mapToScene(QPointF(0, row.height())).y()
    assert input_top >= row_bottom - 0.5, f"{label} {count}: the attachments cover the text input"
    return row.height(), len(tops)


def check_removal(label, row_name, count_now):
    for _ in range(count_now):
        # The Flow lays the remaining chips out again on the next frame.
        wait(lambda: any(inside(b, find(row_name)) for b in buttons(find(row_name))), f"{label}: no visible remove button yet")
        row = find(row_name)
        visible = [b for b in buttons(row) if inside(b, row)]
        assert visible, (f"{label}: no visible remove button", row.property("contentY"), row.property("contentHeight"), row.height(),
                         [round(b.mapToItem(row, QPointF(0, 0)).y()) for b in buttons(row)])
        point = visible[0].mapToScene(QPointF(visible[0].width() / 2, visible[0].height() / 2))
        before = len(buttons(row))
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, QPoint(round(point.x()), round(point.y())))
        wait(lambda: not find(row_name) or len(buttons(find(row_name))) == before - 1, f"{label}: click did not remove")
    wait(lambda: find(row_name) is None, f"{label}: all attachments removed")


def hover_tip(chip):
    tips = [item for item in chip.childItems() if item.property("heading") is not None and item.property("delay") is not None]
    assert len(tips) == 1, "terminal chip: no hover tip"
    return tips[0]


def check_terminal_chip(label, ref):
    """The terminal chip fits its row, shows its folder and the right hover tip and remove hint."""
    chip = find("terminalAttachment")
    assert chip is not None, f"{label}: no terminal chip"
    flow_width = evaluate(chip, "attachmentFlow.width")
    assert chip.width() <= flow_width + 0.5, f"{label}: terminal chip wider than its row ({chip.width()} > {flow_width})"
    assert evaluate(chip, "attachmentName.text") == ref["name"]
    if flow_width >= evaluate(chip, "Theme.control(150)"):
        assert evaluate(chip, "showFolder && folderText.visible && folderText.text") == ref["initialFolder"], f"{label}: folder not shown"
        assert evaluate(chip, "folderText.width") > 0, f"{label}: folder has no room"
    tip = hover_tip(chip)
    assert tip.property("heading") == "终端 · " + ref["name"], f"{label}: tip heading {tip.property('heading')!r}"
    assert tip.property("text") == "启动目录 · " + ref["initialFolder"], f"{label}: tip text {tip.property('text')!r}"
    remove = [b for b in descendants(chip, "removeComposerAttachment")][0]
    assert remove.property("hint") == "移除本条消息的终端引用", f"{label}: remove hint {remove.property('hint')!r}"
    row = find("composerAttachments")
    assert inside(remove, row), f"{label}: the terminal remove button is clipped"
    # Hovering the chip (not its remove button) shows the tip after its delay.
    QTest.mouseMove(window, chip.mapToScene(QPointF(12, chip.height() / 2)).toPoint())
    wait(lambda: tip.property("shown"), f"{label}: hover tip not shown")
    QTest.mouseMove(window, QPoint(5, 5))
    return chip, remove


def check_terminal(width):
    ref = {**terminal_attachment(dict(terminalId="terminal-ID-aabbccddeeff", name="PowerShell <&> " + "verylong" * 10,
                                      initialFolder="分析" * 50)), "id": "terminal-fixture"}
    view = backend._view
    # Alone on one row.
    view.attachments.append(dict(ref))
    backend.attachmentsChanged.emit()
    wait(lambda: find("terminalAttachment") is not None, "terminal alone: chip shown")
    QTest.qWait(120)
    row = find("composerAttachments")
    assert len(buttons(row)) == 1 and not descendants(row, "composerAttachmentsScrollBar"), "terminal alone: not a single row"
    chip, remove = check_terminal_chip(f"terminal alone {width}", ref)
    if os.environ.get("UMEKO_SMOKE_SHOTS"):
        window.grabWindow().save(str(Path(os.environ["UMEKO_SMOKE_SHOTS"]) / f"terminal-{width}-alone.png"))
    point = remove.mapToScene(remove.boundingRect().center()).toPoint()
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)
    wait(lambda: not view.attachments and find("terminalAttachment") is None, "terminal alone: click did not remove")
    # Among eight images, past two rows: the terminal is the newest and scrolled into view.
    assert backend.addAttachments(json.dumps(urls))
    view.attachments.append(dict(ref))
    backend.attachmentsChanged.emit()
    height, rows = check_surface("terminal mixed", "composerAttachments", "promptInput", None, 9, None)
    assert rows > 2, f"terminal mixed {width}: only {rows} rows"
    row = find("composerAttachments")
    chip, remove = check_terminal_chip(f"terminal mixed {width}", ref)
    if os.environ.get("UMEKO_SMOKE_SHOTS"):
        window.grabWindow().save(str(Path(os.environ["UMEKO_SMOKE_SHOTS"]) / f"terminal-{width}-mixed.png"))
    point = remove.mapToScene(remove.boundingRect().center()).toPoint()
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)
    wait(lambda: find("terminalAttachment") is None and len(view.attachments) == 8, "terminal mixed: click did not remove the terminal")
    assert all(item["kind"] != "terminal" for item in view.attachments)
    check_removal("terminal mixed", "composerAttachments", 8)


def check_large_paste(width):
    """Ctrl+V of a large text in the main composer adds a .txt chip that wraps with the images."""
    assert backend.addAttachments(json.dumps(urls[:4]))
    wait(lambda: find("composerAttachments") is not None and len(buttons(find("composerAttachments"))) == 4, "paste: 4 images")
    prompt = find("promptInput")
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, prompt.mapToScene(QPointF(40, prompt.height() / 2)).toPoint())
    data = QMimeData()
    data.setText("粘贴的长文本 " * 400)
    app.clipboard().setMimeData(data)
    QTest.keyClick(window, Qt.Key_V, Qt.ControlModifier)
    wait(lambda: len(backend.attachments) == 5, "paste: the large text became an attachment")
    app.clipboard().clear()  # the clipboard owns the data; do not leave it for shutdown
    pasted = backend.attachments[-1]
    assert Path(pasted["path"]).suffix == ".txt" and prompt.property("text") == "", pasted
    assert backend.addAttachments(json.dumps(urls[4:7]))
    check_surface("paste", "composerAttachments", "promptInput", None, 8, None)
    row = find("composerAttachments")
    chip = [b for b in buttons(row) if pasted["name"] in (b.property("Accessible.name") or evaluate(b, "Accessible.name"))]
    assert len(chip) == 1, f"paste {width}: no remove button for {pasted['name']}"
    assert horizontally_inside(chip[0], row), f"paste {width}: the .txt chip runs past the right edge"
    if os.environ.get("UMEKO_SMOKE_SHOTS"):
        window.grabWindow().save(str(Path(os.environ["UMEKO_SMOKE_SHOTS"]) / f"paste-{width}.png"))
    check_removal("paste", "composerAttachments", 8)
    assert not backend.attachments


def check_margin(width):
    """The main composer's margin area sits below the chips and gives the input focus back."""
    prompt = find("promptInput")
    scroll = find("promptScroll")
    for count, rows in ((3, 1), (5, 2)):
        assert backend.addAttachments(json.dumps(urls[:count]))
        wait(lambda: find("composerAttachments") is not None and len(buttons(find("composerAttachments"))) == count
             and len({round(b.mapToScene(QPointF(0, 0)).y()) for b in buttons(find("composerAttachments"))}) == rows,
             f"margin {width}: {rows} row(s)")
        QTest.qWait(50)
        row = find("composerAttachments")
        areas = [item for item in row.parentItem().childItems()
                 if item.metaObject().className().startswith("QQuickMouseArea") and item.property("cursorShape") == Qt.IBeamCursor]
        assert len(areas) == 1, f"margin {width}: no margin area"
        top = areas[0].mapToScene(QPointF(0, 0)).y()
        chips_bottom = max(b.mapToScene(QPointF(0, b.height())).y() for b in buttons(row) if inside(b, row))
        row_bottom = row.mapToScene(QPointF(0, row.height())).y()
        assert top >= row_bottom and top >= chips_bottom, (f"margin {width}: the margin overlaps the chips", rows, top, row_bottom, chips_bottom)
        # The window content item is a focus scope and can retain the prompt
        # as its active child. Move focus to an actual attachment control.
        buttons(row)[0].forceActiveFocus()
        wait(lambda: not prompt.property("activeFocus"), f"margin {width}: input lost focus")
        gap = scroll.mapToScene(QPointF(scroll.width() / 2, -1.5))
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, gap.toPoint())
        wait(lambda: prompt.property("activeFocus"), f"margin {width}: the margin click did not focus the input")
        check_removal("margin", "composerAttachments", count)


def check_uploading(label, row_name, items, notify, can_send):
    """Remote project (B2): chips still uploading to the server wrap like the others, say
    「上传中…」, and sending waits until every upload has finished. A terminal chip is never
    uploaded and never blocks sending."""
    for index, item in enumerate(items):
        if item.get("kind") != "terminal" and index % 2 == 0:
            item.update(uploading=True, source="local", localPath=item["path"])
    notify()
    count = len(items)
    wait(lambda: find(row_name) is not None and len(buttons(find(row_name))) == count, f"{label}: {count} uploading chips")
    QTest.qWait(120)
    row = find(row_name)
    chips = buttons(row)
    tops = {round(b.mapToItem(row, QPointF(0, 0)).y() + row.property("contentY")) for b in chips}
    assert len(tops) >= 2, f"{label}: {count} chips did not wrap ({len(tops)} row)"
    assert all(horizontally_inside(b, row) for b in chips), f"{label}: a chip runs past the right edge"
    names = {}
    for b in chips:
        chip = b.parentItem()
        names[evaluate(chip, "modelData.id")] = (evaluate(chip, "attachmentName.text"), round(float(chip.property("opacity")), 2))
    for item in items:
        text, opacity = names[item["id"]]
        if item.get("uploading"):
            assert text == item["name"] + " · 上传中…" and opacity == 0.65, (label, item["name"], text, opacity)
        else:
            assert text == item["name"] and opacity == 1, (label, item["name"], text, opacity)
    assert not can_send(), f"{label}: send is possible while attachments upload"
    for item in items:
        if item.pop("uploading", None):
            item.update(path="/home/umeko-dev/.local/share/umeko/attachments/key-1/0123456789ab/" + item["name"])
    notify()
    wait(can_send, f"{label}: send stays blocked after the uploads finished")
    wait(lambda: all(" · 上传中…" not in evaluate(b.parentItem(), "attachmentName.text") for b in buttons(find(row_name))),
         f"{label}: a finished upload still says 上传中")


def check_changed_chip():
    from app.draft_attachments import capture_attachment_metadata, restore_attachments
    path = profile / "修改记录.txt"
    path.write_text("original", encoding="utf8")
    ref = capture_attachment_metadata(dict(id="changed", kind="file", localFile=True,
                                           path=str(path), name=path.name))
    path.write_text("changed", encoding="utf8")
    items, missing = restore_attachments([ref])
    assert not missing and items[0]["unavailable"]
    backend._view.attachments = items
    backend.attachmentsChanged.emit()
    wait(lambda: find("removeComposerAttachment"), "changed attachment missing")
    chip = find("removeComposerAttachment").parentItem()
    assert evaluate(chip, "border.width === 2 && border.color === Theme.danger")
    assert path.name in evaluate(chip, "attachmentName.text")
    assert "发生变化" in evaluate(chip, "Accessible.name")
    assert "发生变化" in evaluate(chip, "warning")
    assert not backend.send("keep")
    backend.removeAttachment("changed")
    assert not backend._view.attachments


results = []
try:
    QTest.qWait(300)
    check_changed_chip()
    for width in (1320, 1060):
        window.setWidth(width)
        window.setHeight(860)
        QTest.qWait(200)

        # Main composer.
        heights = {}
        assert backend.addAttachments(json.dumps(urls[:3]))
        # Before the next frame lays the chips out, the row already has its one-row height,
        # so the composer does not jump (and a click aimed at a chip still lands on it).
        row = find("composerAttachments")
        assert row is not None and row.property("implicitHeight") >= row.property("chipHeight") + 2, \
            ("the first attachment row starts collapsed", row and row.property("implicitHeight"))
        heights[3] = check_surface("main", "composerAttachments", "promptInput", None, 3, None)
        single = heights[3][0]
        for count, chunk in ((4, urls[3:4]), (5, urls[4:5]), (8, urls[5:8])):
            assert backend.addAttachments(json.dumps(chunk))
            heights[count] = check_surface("main", "composerAttachments", "promptInput", None, count, single)
        results.append(("main", width, heights))
        check_removal("main", "composerAttachments", 8)
        check_terminal(width)
        check_large_paste(width)
        check_margin(width)
        # Remote project uploads (B2): six images, a terminal and a large paste, half uploading.
        assert backend.addAttachments(json.dumps(urls[:6]))
        backend._view.attachments.append({**terminal_attachment(dict(terminalId="terminal-ID-aabbccddeeff", name="dev-linux",
                                                                       initialFolder="proj")), "id": "terminal-upload"})
        backend.attachmentsChanged.emit()
        prompt_input = find("promptInput")
        prompt_input.setProperty("text", "看看这些文件")
        send = find("sendButton")
        check_uploading(f"main {width}", "composerAttachments", backend._view.attachments, backend.attachmentsChanged.emit,
                        lambda: not send.property("disabled"))
        prompt_input.setProperty("text", "")
        check_removal("main uploading", "composerAttachments", 7)

        # Side chat.
        backend.desktopPlugins.openPage("side-chat")
        wait(lambda: find("sidePromptInput") is not None and not find("webPane").property("moving"), "side chat open")
        heights = {}
        assert backend.sideChat.addAttachments(json.dumps(urls[:3]))
        heights[3] = check_surface("side", "sideComposerAttachments", "sidePromptInput", None, 3, None)
        single = heights[3][0]
        for count, chunk in ((4, urls[3:4]), (5, urls[4:5]), (8, urls[5:8])):
            assert backend.sideChat.addAttachments(json.dumps(chunk))
            heights[count] = check_surface("side", "sideComposerAttachments", "sidePromptInput", None, count, single)
        results.append(("side", width, heights))
        check_removal("side", "sideComposerAttachments", 8)
        assert backend.sideChat.addAttachments(json.dumps(urls[:6]))
        side_input = find("sidePromptInput")
        side_input.setProperty("text", "看看这些文件")
        check_uploading(f"side {width}", "sideComposerAttachments", backend.sideChat._state(backend._view).attachments,
                        backend.sideChat.changed.emit, lambda: evaluate(find("sidePromptInput"), "root.canSubmit"))
        side_input.setProperty("text", "")
        check_removal("side uploading", "sideComposerAttachments", 6)
        evaluate(window, "toggleSideChat()")
        wait(lambda: find("sidePromptInput") is None, "side chat closed")
        QTest.qWait(300)

    # Group chat (global-agents plugin), which accepts at most 8 files per message.
    backend.desktopPlugins.global_agents.timer.stop()
    for width in (1320, 1060):
        window.setWidth(width)
        QTest.qWait(200)
        assert backend.desktopPlugins.openPage("global-agents")
        wait(lambda: find("webPane") and find("webPane").property("live"), "global agents page")
        tab = None
        wait(lambda: (find("groupChatTabButton") or None) is not None, "group chat tab")
        tab = find("groupChatTabButton")
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, tab.mapToScene(tab.boundingRect().center()).toPoint())
        wait(lambda: (group := find("groupChat")) is not None and group.property("active"), "group chat active")
        group = find("groupChat")
        heights = {}
        evaluate(group, f"acceptChatFiles({json.dumps(urls[:3])})")
        heights[3] = check_surface("group", "groupChatAttachments", "groupChatComposer", None, 3, None)
        single = heights[3][0]
        for count, chunk in ((4, urls[3:4]), (5, urls[4:5]), (8, urls[5:8])):
            group = find("groupChat")
            evaluate(group, f"acceptChatFiles({json.dumps(chunk)})")
            heights[count] = check_surface("group", "groupChatAttachments", "groupChatComposer", None, count, single)
        results.append(("group", width, heights))
        check_removal("group", "groupChatAttachments", 8)
        backend.desktopPlugins.closePage()
        QTest.qWait(300)

    assert not warnings, warnings
    for surface, width, heights in results:
        print(surface, width, {count: (round(h), rows) for count, (h, rows) in heights.items()})
    print("COMPOSER_ATTACHMENTS_UI_OK")
finally:
    backend.close()
    import shiboken6
    shiboken6.delete(engine)
    app.quit()
