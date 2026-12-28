"""Rasterize system character art and package platform application icons.

Ordinary UI vector icons live directly as hand-authored SVGs in app/icons/
(with optional hierarchical soft-tint variants in app/icons/tint/) and are
never overwritten at build time.
"""
from pathlib import Path
import struct

root = Path(__file__).resolve().parent / "app/icons"
root.mkdir(parents=True, exist_ok=True)
(root / "logo.svg").write_bytes((root / "characters/system/robot.svg").read_bytes())
try:
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
    from PySide6.QtGui import QGuiApplication, QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer

    app = QGuiApplication.instance() or QGuiApplication([])
    # The system character is authored as vectors and uses the same raster pack
    # entry points as every other built-in character.
    system = root / "characters/system"
    for name in ("robot", "push", "pull"):
        rendered = QImage(256, 256, QImage.Format_ARGB32_Premultiplied)
        rendered.fill(Qt.transparent)
        painter = QPainter(rendered)
        QSvgRenderer(str(system / (name + ".svg"))).render(painter)
        painter.end()
        assert rendered.save(str(system / (name + ".png")))
    background = QImage(1, 1, QImage.Format_ARGB32)
    background.fill(Qt.transparent)
    assert background.save(str(system / "background.png"))
    image = QImage(str(system / "robot.png"))
    assert not image.isNull()
    assert image.save(str(root / "app.png"))
    assert image.save(str(root / "app.ico"))
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.WriteOnly)
    assert image.save(buffer, "PNG")
    block = b"ic08" + struct.pack(">I", len(data) + 8) + bytes(data)
    (root / "app.icns").write_bytes(b"icns" + struct.pack(">I", len(block) + 8) + block)
    print("App icons packaged from system character artwork.")
except ImportError:
    pass
