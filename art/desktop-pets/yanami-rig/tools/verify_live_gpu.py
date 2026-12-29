"""Live Direct3D 11 GPU verification and visual showcase for YanamiPuppet.qml."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from PIL import Image, ImageDraw

from PySide6.QtCore import QObject, QUrl, QTimer, QPointF
from PySide6.QtGui import QGuiApplication, QColor
from PySide6.QtQuick import QQuickView, QQuickWindow

ROOT = Path(r"D:\Codex\worktrees\yanami-spine\umeko-desktop")
LIVE_DIR = ROOT / "umeko-plugins" / "desktop-pet" / "assets" / "yanami" / "live"
PREVIEW = ROOT / "art" / "desktop-pets" / "yanami-rig" / "preview"

HOST_QML = """
import QtQuick
import "file:///D:/Codex/worktrees/yanami-spine/umeko-desktop/app/qml" as App

Rectangle {
    id: host
    width: 480
    height: 480
    color: "#f4f6fa"
    property alias puppet: p
    property string rigJson: ""
    property string rigDir: ""
    property string faceSel: ""
    property bool isDrag: false
    property string rep: ""
    property string spk: ""
    property real amp: 0.0
    property real curX: 240
    property real curY: 240

    App.YanamiPuppet {
        id: p
        anchors.centerIn: parent
        width: 440
        height: 440
        skeleton: host.rigJson
        directory: host.rigDir
        action: "idle"
        paused: false
        dragging: host.isDrag
        selectedFace: host.faceSel
        reply: host.rep
        spokenText: host.spk
        failedReply: false
        windowOrigin: Qt.point(20, 20)
        cursorSampler: () => ({ x: host.curX, y: host.curY })
        amplitudeSampler: () => host.amp
    }
}
"""


def qimg_to_pil(qimg) -> Image.Image:
    qimg = qimg.convertToFormat(qimg.Format.Format_RGBA8888)
    buf = bytes(qimg.constBits())
    return Image.frombytes("RGBA", (qimg.width(), qimg.height()), buf)


def main() -> None:
    app = QGuiApplication(sys.argv)
    qml_file = PREVIEW / "_verify_host.qml"
    qml_file.write_text(HOST_QML, encoding="utf-8")

    view = QQuickView()
    view.setTitle("Yanami Live 2.5D GPU Verify")
    view.setColor(QColor("#f4f6fa"))
    view.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
    view.resize(480, 480)
    view.setSource(QUrl.fromLocalFile(str(qml_file)))

    if view.status() == QQuickView.Status.Error:
        for e in view.errors():
            print("QML ERROR:", e.toString())
        sys.exit(2)

    root = view.rootObject()
    root.setProperty("rigJson", (LIVE_DIR / "rig.json").read_text(encoding="utf-8"))
    root.setProperty("rigDir", QUrl.fromLocalFile(str(LIVE_DIR)).toString() + "/")
    view.show()

    # Wait for scene graph + atlas ready
    p = root.findChild(QObject, "desktopPetAnimation")
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        app.processEvents()
        if p and p.property("ready"):
            break
        time.sleep(0.02)

    print("GPU API:", QQuickWindow.graphicsApi())
    print("ready:", p.property("ready"), "meshActive:", p.property("meshActive"),
          "meshFailed:", p.property("meshFailed"), "loaded:", p.property("loaded"))

    if not p.property("ready") or p.property("meshFailed"):
        print("FAIL: Puppet not ready or shader failed!")
        sys.exit(3)

    def pump(ms: int):
        t0 = time.monotonic()
        while (time.monotonic() - t0) * 1000 < ms:
            app.processEvents()
            time.sleep(0.012)

    shots = []

    # 1. Neutral Rest
    pump(250)
    shots.append(("1. Neutral Rest", qimg_to_pil(view.grabWindow())))

    # 2. 2.5D Turn Left + Global Gaze Left
    root.setProperty("curX", -320)
    root.setProperty("curY", 180)
    pump(420)
    shots.append(("2. 2.5D Gaze Left", qimg_to_pil(view.grabWindow())))

    # 3. 2.5D Turn Right + Amazed Star-Eyes + Lip-Sync Speaking
    root.setProperty("curX", 860)
    root.setProperty("curY", 80)
    root.setProperty("faceSel", "amazed")
    root.setProperty("rep", "搞定啦！超棒的！")
    root.setProperty("spk", "搞定啦")
    root.setProperty("amp", 0.85)
    pump(420)
    shots.append(("3. Starry + LipSync", qimg_to_pil(view.grabWindow())))

    # 4. Head Pat -> Happy + Blush + Music FX
    root.setProperty("faceSel", "")
    root.setProperty("rep", "")
    root.setProperty("spk", "")
    root.setProperty("amp", 0.0)
    root.setProperty("curX", 240)
    root.setProperty("curY", 220)
    p.tap(0.5, 0.25)
    pump(260)
    shots.append(("4. Head Pat (Happy)", qimg_to_pil(view.grabWindow())))

    # 5. Playful Wink + Tongue + Sparkle
    root.setProperty("faceSel", "wink")
    root.setProperty("curX", 500)
    root.setProperty("curY", 260)
    pump(380)
    shots.append(("5. Wink + Tongue", qimg_to_pil(view.grabWindow())))

    # 6. Drag Pickup Swing!
    root.setProperty("faceSel", "shy")
    root.setProperty("isDrag", True)
    for _ in range(6):
        p.dragBy(24, -6)
        pump(25)
    pump(140)
    shots.append(("6. Drag Swing + Shy", qimg_to_pil(view.grabWindow())))

    # Also test 192px render crispness
    p.setProperty("width", 192)
    p.setProperty("height", 192)
    root.setProperty("isDrag", False)
    root.setProperty("faceSel", "smile")
    root.setProperty("curX", 240)
    root.setProperty("curY", 240)
    pump(350)
    shot192 = qimg_to_pil(view.grabWindow()).crop((144, 144, 336, 336))

    print("Post-test meshFailed:", p.property("meshFailed"))

    # Assemble 3x2 showcase board + 192px real-size inset
    W_CELL, H_CELL = 380, 405
    board = Image.new("RGBA", (W_CELL * 3 + 240, H_CELL * 2 + 20), (244, 246, 250, 255))
    d = ImageDraw.Draw(board)
    for idx, (label, img) in enumerate(shots):
        r, c = divmod(idx, 3)
        im_s = img.resize((360, 360), Image.Resampling.LANCZOS)
        x0 = 15 + c * W_CELL
        y0 = 15 + r * H_CELL
        board.alpha_composite(im_s, (x0, y0 + 26))
        d.text((x0 + 8, y0 + 4), label, fill=(25, 40, 68, 255))

    # Right column: 192px actual-size GPU render vs 192px reference.png
    ref192 = Image.open(ROOT / "art" / "desktop-pets" / "yanami-rig" / "reference.png").convert("RGBA").resize((192, 192), Image.Resampling.LANCZOS)
    rx = W_CELL * 3 + 22
    d.text((rx, 35), "Actual 192px GPU", fill=(20, 100, 55, 255))
    board.alpha_composite(shot192, (rx, 60))
    d.text((rx, 290), "Reference @ 192px", fill=(25, 40, 68, 255))
    board.alpha_composite(ref192, (rx, 315))

    out_path = PREVIEW / "live_gpu_showcase.png"
    board.save(out_path)
    print("Saved:", out_path)
    view.close()
    qml_file.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
