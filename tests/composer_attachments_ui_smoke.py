"""Native QML check that every composer attachment stays reachable when they overflow the row."""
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
os.environ["UMEKO_DATA_DIR"] = tempfile.mkdtemp(prefix="umeko-composer-attachments-ui-")
from PySide6.QtCore import QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QImage, QWheelEvent
from PySide6.QtTest import QTest
from main import create_application

app, engine, backend = create_application()
window = engine.rootObjects()[0]
warnings = []
engine.warnings.connect(lambda errors: warnings.extend(error.toString() for error in errors))


def items(name):
    found, pending = [], [window.contentItem()]
    while pending:
        item = pending.pop()
        if item.objectName() == name and item.isVisible():
            found.append(item)
        pending.extend(item.childItems())
    return found


def wait(predicate, label):
    for _ in range(300):
        QTest.qWait(10)
        if predicate():
            return
    raise AssertionError(label + "\n" + "\n".join(warnings))


def remove_buttons():
    # Chips of the main composer, ordered left to right in the row.
    return sorted(items("removeComposerAttachment"), key=lambda button: button.mapToScene(QPointF(0, 0)).x())


def row_of(button):
    item = button.parentItem()
    while item is not None and not item.inherits("QQuickFlickable"):
        item = item.parentItem()
    assert item is not None, "attachment row"
    return item


def inside(button, row):
    left = button.mapToItem(row, QPointF(0, 0)).x()
    return left >= -0.5 and left + button.width() <= row.width() + 0.5


def wheel(row, delta):
    point = row.mapToScene(QPointF(row.width() / 2, row.height() / 2))
    event = QWheelEvent(point, point, QPoint(0, 0), QPoint(0, delta), Qt.NoButton, Qt.NoModifier,
                        Qt.NoScrollPhase, False)
    app.sendEvent(window, event)
    QTest.qWait(30)


def add(paths):
    assert backend.addAttachments(json.dumps([QUrl.fromLocalFile(str(path)).toString() for path in paths]))


folder = Path(tempfile.mkdtemp(prefix="umeko-attachment-images-"))
images = []
for index in range(8):
    path = folder / f"屏幕截图 2026-12-14 15301{index}.png"
    image = QImage(64, 40, QImage.Format_RGB32)
    image.fill(0x3a7bd5 + index * 1000)
    assert image.save(str(path))
    images.append(path)

try:
    QTest.qWait(300)
    window.setWidth(1320)
    window.setHeight(860)
    QTest.qWait(200)
    add(images[:3])
    wait(lambda: len(remove_buttons()) == 3, "three attachments")
    row = row_of(remove_buttons()[0])
    assert all(inside(button, row) for button in remove_buttons()), "three attachments fit as before"
    assert not items("composerAttachmentsScrollBar"), "no scrollbar for attachments that fit"
    single_row = row.height()

    add(images[3:5])
    wait(lambda: len(remove_buttons()) == 5, "five attachments")
    QTest.qWait(100)
    row = row_of(remove_buttons()[0])
    buttons = remove_buttons()
    assert inside(buttons[-1], row), "the newest attachment is scrolled into view"
    assert items("composerAttachmentsScrollBar"), "a visible scrollbar shows that more attachments exist"
    assert row.height() > single_row, "the scrollbar sits below the chips"

    for _ in range(12):
        wheel(row, 120)
    assert inside(remove_buttons()[0], row), "the mouse wheel reaches the first attachment"
    for _ in range(12):
        wheel(row, -120)
    assert inside(remove_buttons()[-1], row), "the mouse wheel reaches the last attachment"

    add(images[5:8])
    wait(lambda: len(remove_buttons()) == 8, "eight attachments")
    QTest.qWait(100)
    assert inside(remove_buttons()[-1], row_of(remove_buttons()[0])), "eight attachments: the newest is visible"

    window.setWidth(1060)
    QTest.qWait(200)
    row = row_of(remove_buttons()[0])
    for _ in range(20):
        wheel(row, 120)
    assert inside(remove_buttons()[0], row), "minimum width: first attachment reachable"
    for _ in range(20):
        wheel(row, -120)
    assert inside(remove_buttons()[-1], row), "minimum width: last attachment reachable"

    for _ in range(8):
        buttons = [button for button in remove_buttons() if inside(button, row_of(button))]
        assert buttons, "a visible remove button"
        point = buttons[0].mapToScene(QPointF(buttons[0].width() / 2, buttons[0].height() / 2))
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, QPoint(round(point.x()), round(point.y())))
        QTest.qWait(60)
    wait(lambda: not remove_buttons(), "all attachments removed through visible buttons")
    errors = [warning for warning in warnings if "ComposerAttachments" in warning]
    assert not errors, errors
    print("COMPOSER_ATTACHMENTS_UI_OK")
finally:
    app.quit()
