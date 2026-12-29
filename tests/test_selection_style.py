"""Run in a fresh process because Qt Quick's style is process-global."""
import os
from pathlib import Path
import subprocess
import sys
import unittest


class SelectionStyleTests(unittest.TestCase):
    def test_live_theme_selection(self):
        subprocess.run([sys.executable, __file__], check=True, timeout=30,
                       cwd=Path(__file__).resolve().parents[1],
                       env=dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software"))


def check_selection():
    from PySide6.QtCore import QObject, QUrl
    from PySide6.QtGui import QColor, QTextCharFormat
    from PySide6.QtQml import QQmlApplicationEngine
    from PySide6.QtQuick import QQuickTextDocument
    from PySide6.QtQuickControls2 import QQuickStyle
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    sys.path.insert(0, str(Path.cwd()))
    from app.syntax_highlight import SpanHighlighter

    QQuickStyle.setStyle("UmekoStyle")
    QQuickStyle.setFallbackStyle("Basic")
    app = QApplication([])
    # Windows' offscreen platform may otherwise render only missing-glyph boxes.
    if sys.platform == "win32":
        from PySide6.QtGui import QFontDatabase, QFont
        font = Path(os.environ["WINDIR"]) / "Fonts" / "msyh.ttc"
        if font.exists() and QFontDatabase.addApplicationFont(str(font)) >= 0:
            app.setFont(QFont("Microsoft YaHei"))
    engine = QQmlApplicationEngine()
    qml = Path("app/qml").resolve()
    engine.addImportPath(str(qml))

    def theme(style):
        engine.rootContext().setContextProperty("backend", dict(
            themeStyle=style, fontScale=1, language="zh", interfaceSettings=dict(theme="white")))
        app.processEvents()

    theme(dict(base="white"))
    engine.loadData(b"""
import QtQuick
import QtQuick.Controls
import "." as U
Window {
    width: 1000; height: 600; visible: true
    U.CoworkSessionDialog {
        id: dialog; mode: "create"; service: ({templates: []})
        Component.onCompleted: open()
    }
    TextArea {
        objectName: "code"; text: "MMMM"; font.pixelSize: 32; persistentSelection: true
        width: 180; height: 70; background: Rectangle { color: "#abcdef" }
    }
    SpinBox {
        y: 100; objectName: "spin"; editable: true
        property color bg: contentItem.selectionColor
        property color fg: contentItem.selectedTextColor
    }
    ComboBox {
        y: 160; objectName: "combo"; editable: true
        contentItem: TextField { objectName: "comboInput" }
    }
}""", QUrl.fromLocalFile(str(qml / "SelectionCheck.qml")))
    window = engine.rootObjects()[0]
    QTest.qWait(60)
    title = window.findChild(QObject, "coworkInstanceTitle")
    title.setProperty("text", "Coworker")
    title.selectAll()
    assert title.property("selectedText") == "Coworker"
    code = window.findChild(QObject, "code")
    doc = code.property("textDocument")
    assert isinstance(doc, QQuickTextDocument)
    syntax = SpanHighlighter(doc.textDocument())
    fmt = QTextCharFormat()
    fmt.setForeground(QColor("#ff00ff"))
    syntax.lines, syntax.formats, syntax.valid = {0: [(0, 4, "test")]}, {"test": fmt}, True
    syntax.rehighlight()
    window.findChild(QObject, "coworkSessionDialog").close()

    def pixels():
        QTest.qWait(40)
        image = window.grabWindow()
        scale = image.devicePixelRatio()
        return {image.pixelColor(x, y).name() for x in range(int(180 * scale))
                for y in range(int(70 * scale))}

    assert "#ff00ff" in pixels()
    code.selectAll()
    for style, bg, fg in [
        (dict(base="white"), "#2864f0", "#ffffff"),
        (dict(base="light"), "#315e47", "#ffffff"),
        (dict(base="yanami"), "#2f5597", "#ffffff"),
        (dict(base="lemon-yellow"), "#cfe6bf", "#203b26"),
        (dict(base="dark"), "#a5cdb3", "#13271a"),
        (dict(base="white", activeVariant="dark", variants=dict(
            light=dict(selectionBg="#001111"), dark=dict(selectionBg="#aabbcc", selectionText="#222222"))),
         "#aabbcc", "#222222"),
        (dict(colors=dict(selectionBg="#003366", selectionText="#000000")), "#003366", "#ffffff"),
        (dict(colors=dict(selectionBg="#ffffcc", selectionText="#ffffff")), "#ffffcc", "#000000"),
        (dict(colors=dict(selectionBg="#ffffcc", selectionText="#440022")), "#ffffcc", "#440022"),
    ]:
        theme(style)
        for name in ("coworkInstanceTitle", "code", "comboInput", "spin"):
            item = window.findChild(QObject, name)
            keys = ("bg", "fg") if name == "spin" else ("selectionColor", "selectedTextColor")
            actual = tuple(item.property(k).name() for k in keys)
            assert actual == (bg, fg), (name, style, actual)
        colors = pixels()
        assert bg in colors and fg in colors and "#ff00ff" not in colors, (style, bg in colors, fg in colors, "#ff00ff" in colors)
    code.deselect()
    assert "#ff00ff" in pixels()
    window.close()


if __name__ == "__main__":
    check_selection()
