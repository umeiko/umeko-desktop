"""Exercise actual QML components with no desktop window or input events."""
import os
from pathlib import Path
import sys

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["QT_QUICK_BACKEND"] = "software"
from PySide6.QtCore import QUrl, QObject
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlComponent, QQmlEngine

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
app = QGuiApplication([])
from test_slash_commands import Backend, SlashCommands

backend = Backend()
backend._view.workspace = "project"
commands = SlashCommands(backend)
engine = QQmlEngine()
engine.rootContext().setContextProperty("backend", dict(
    language="en", fontScale=1, themeStyle={"base": "light"}, iconStyle="line", lineSpacing="standard",
    interfaceSettings={"agent": {}, "server": {}, "ui": {}}, canGrantDangerousApproval=False,
    pendingApproval=dict(method="confirm", batchLimit=4, batchTotal=6, detail="Plan")))
component = QQmlComponent(engine)
component.setData(b"""
import QtQuick
import "."
Item {
    width: 800; height: 600
    CompactCommandMenu { id: menu; query: "/bat"; onChosen: entry => parent.chosen = entry.command }
    ApprovalDialog {}
    property string chosen: ""
    function choose() { menu.chooseSelection() }
}
""", QUrl.fromLocalFile(str(ROOT / "app/qml/BatchSmoke.qml")))
root = component.create()
assert root, component.errorString()
menu = root.findChild(QObject, "compactCommandMenu")
menu.setProperty("entries", engine.toScriptValue(commands.entries))
app.processEvents()
root.choose()
assert root.property("chosen") == "/batch"
limit = root.findChild(QObject, "batchLimit")
assert limit.property("value") == 4 and limit.property("to") == 6
print("BATCH_UI_OK")
