"""Real Qt Quick controls, isolated because the style is process global."""
import os
from pathlib import Path
import subprocess
import sys
import unittest


class ChoiceControlTests(unittest.TestCase):
    def test_controls(self):
        subprocess.run([sys.executable, __file__], check=True, timeout=30,
                       cwd=Path(__file__).resolve().parents[1],
                       env=dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software"))


def exercise_controls():
    from PySide6.QtCore import QPoint, Qt, QUrl
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQml import QQmlApplicationEngine
    from PySide6.QtQuick import QQuickItem
    from PySide6.QtQuickControls2 import QQuickStyle
    from PySide6.QtTest import QTest

    QQuickStyle.setStyle("UmekoStyle")
    QQuickStyle.setFallbackStyle("Basic")
    app = QGuiApplication([])
    engine = QQmlApplicationEngine()
    qml = Path("app/qml").resolve()
    engine.addImportPath(str(qml))

    def theme(base, scale=1, **colors):
        engine.rootContext().setContextProperty("backend", dict(
            themeStyle=dict(base=base, colors=colors), fontScale=scale, interfaceSettings=dict(theme=base)))
        app.processEvents()

    theme("white")
    engine.loadData(b"""
import QtQuick
import QtQuick.Controls
import "." as U
Window {
    visible: true; width: 420; height: 260
    Column {
        x: 16; y: 16; spacing: 5
        U.Toggle { objectName: "plain" }
        U.ModelSwitch { objectName: "model"; text: "Vision" }
        Switch { objectName: "rtl"; LayoutMirroring.enabled: true; text: "RTL" }
        CheckBox { objectName: "box"; tristate: true; text: "Select" }
        CheckBox { objectName: "disabled"; enabled: false }
    }
}""", QUrl.fromLocalFile(str(qml / "TestControls.qml")))
    window = engine.rootObjects()[0]
    window.requestActivate()
    QTest.qWait(100)

    def find(name, parent=window):
        return parent.findChild(QQuickItem, name)

    def center(item):
        return item.mapToScene(item.boundingRect().center()).toPoint()

    def check_switch(name, checked, fill, mark):
        control = find(name)
        track = find("umekoSoftSwitchIndicator", control)
        thumb = find("umekoSoftSwitchThumb", control)
        dot = find("umekoSwitchOnMark", control)
        assert control.property("checked") == checked
        assert dot.isVisible() == checked
        if checked:
            assert 0 < dot.x() < track.width() - dot.width()
            if control.property("mirrored"):
                assert dot.x() > thumb.x() + thumb.width()
            else:
                assert dot.x() + dot.width() < thumb.x()
        assert track.property("color").name() == fill
        assert thumb.property("color").name() == mark
        assert 0 < thumb.y() and thumb.y() * 2 + thumb.height() == track.height()
        edge = track.width() - thumb.x() - thumb.width() if checked != (name == "rtl") else thumb.x()
        assert abs(edge - thumb.y()) < 0.01, (name, edge, thumb.y())

    switch = find("plain")
    track = find("umekoSoftSwitchIndicator", switch)
    initial = track.property("color").name()
    assert not find("umekoSwitchOnMark", switch).isVisible()
    # Drag across the real indicator, then toggle the compact and mirrored variants by keyboard.
    pos = center(track)
    QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, pos - QPoint(10, 0))
    QTest.mouseMove(window, pos + QPoint(8, 0))
    QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, pos + QPoint(12, 0))
    QTest.mouseMove(window, QPoint(380, 220))
    for name in ("model", "rtl"):
        find(name).forceActiveFocus(Qt.TabFocusReason)
        assert find(name).property("visualFocus")
        QTest.keyClick(window, Qt.Key_Space)
    QTest.qWait(200)
    assert initial != "#2864f0"
    for name in ("plain", "model", "rtl"):
        check_switch(name, True, "#2864f0", "#ffffff")
    box = find("box")
    indicator = find("umekoCheckIndicator", box)
    QTest.mouseMove(window, center(box))
    assert indicator.property("hovered")
    marks = []
    for expected in (Qt.PartiallyChecked, Qt.Checked, Qt.Unchecked):
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, center(box))
        assert indicator.property("checkState") == expected.value
        if expected != Qt.Unchecked:
            # Inspect the center, away from the rounded corners. An absent SVG
            # must fail even when checkState and the tint are both correct.
            image = window.grabWindow()
            origin = center(indicator)
            scale = image.width() / window.width()
            mark = {(x, y) for x in range(-6, 6) for y in range(-6, 6)
                    if image.pixelColor(int((origin.x() + x) * scale),
                                        int((origin.y() + y) * scale)).red() > 180}
            assert mark
            marks.append(mark)
    assert marks[0] != marks[1]
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, center(find("disabled")))
    assert not find("disabled").property("checked")
    for _ in range(4):
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, center(switch))
        assert find("umekoSwitchOnMark", switch).isVisible() == switch.property("checked")
    QTest.mouseMove(window, QPoint(380, 220))
    for base, scale, fill, mark in (("dark", 1.25, "#9dc5ac", "#101820"),
                                    ("white", 1.5, "#5638bb", "#ffffff")):
        theme(base, scale, **(dict(accent=fill) if base == "white" else {}))
        QTest.qWait(210)
        for name in ("plain", "model", "rtl"):
            check_switch(name, True, fill, mark)
        assert indicator.property("markColor").name() == mark
    window.close()


if __name__ == "__main__":
    exercise_controls()
