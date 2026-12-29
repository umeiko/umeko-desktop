"""Record the built-in desktop pet control offline, using Qt and FFmpeg."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import time

os.environ.update(QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software")
from PySide6.QtCore import QUrl
from PySide6.QtGui import QColor, QGuiApplication
from PySide6.QtQuick import QQuickView
from PySide6.QtTest import QTest

ROOT = Path(__file__).resolve().parents[1]
LIVE = ROOT / "umeko-plugins/desktop-pet/assets/yanami/live"
OUT = ROOT / "docs-site/public/examples"
FPS = 20
HOST = """
import QtQuick
import "__QML__" as App

Item {
    width: 320
    height: 320
    property string rigJson: ""
    property string rigDir: ""
    readonly property bool ready: pet.ready
    function greet() { pet.tap(0.42, 0.44) }
    App.YanamiPuppet {
        id: pet
        anchors.fill: parent
        skeleton: parent.rigJson
        directory: parent.rigDir
        action: "idle"
        paused: false
        dragging: false
        selectedFace: ""
        reply: ""
        spokenText: ""
        failedReply: false
    }
}
"""


def main():
    app = QGuiApplication(sys.argv)
    with tempfile.TemporaryDirectory(prefix="umeko-docs-pet-") as tmp:
        folder = Path(tmp)
        host = folder / "Host.qml"
        host.write_text(HOST.replace("__QML__", (ROOT / "app/qml").as_uri()), encoding="utf-8")
        window = QQuickView()
        window.setColor(QColor("transparent"))
        window.setSource(QUrl.fromLocalFile(str(host)))
        root = window.rootObject()
        if not root:
            raise RuntimeError("Could not load the desktop pet control")
        root.setProperty("rigDir", LIVE.as_uri() + "/")
        root.setProperty("rigJson", (LIVE / "rig.json").read_text(encoding="utf-8"))
        window.show()
        deadline = time.monotonic() + 8
        while not root.property("ready"):
            if time.monotonic() > deadline:
                raise RuntimeError("The desktop pet did not finish loading")
            QTest.qWait(20)
        QTest.qWait(500)
        start = time.monotonic()
        for i in range(FPS * 4):
            QTest.qWait(max(0, round((start + i / FPS - time.monotonic()) * 1000)))
            if i == FPS:
                root.greet()
            if not window.grabWindow().save(str(folder / f"frame-{i:03d}.png")):
                raise RuntimeError(f"Capture failed at frame {i}")
        window.close()
        app.processEvents()
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-framerate", str(FPS),
                        "-i", str(folder / "frame-%03d.png"), "-c:v", "libwebp_anim",
                        "-quality", "87", "-loop", "0", str(OUT / "yanami-live.webp")], check=True)
        (OUT / "yanami-still.png").write_bytes((folder / "frame-000.png").read_bytes())


if __name__ == "__main__":
    main()
