"""Run offscreen with QT_SCALE_FACTOR=1, 1.25, 1.5 and 2."""
import math
import os
from pathlib import Path
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")
os.environ.setdefault("UMEKO_PET_TEST_MUTE", "1")

from PIL import Image
from PySide6.QtCore import QObject
from PySide6.QtQuick import QQuickItem
from PySide6.QtTest import QTest
import shiboken6

from app.chatbox import media_view
from main import create_application


def wait(check, label):
    deadline = time.monotonic() + 6
    while time.monotonic() < deadline:
        if check():
            return
        QTest.qWait(15)
    raise AssertionError(label)


with tempfile.TemporaryDirectory(prefix="umeko-image-preview-") as profile:
    folder = Path(profile)
    os.environ["UMEKO_DATA_DIR"] = str(folder / "data")
    os.environ["PI_CODING_AGENT_DIR"] = str(folder / "agent")
    app, engine, backend = create_application()
    warnings = []
    engine.warnings.connect(lambda errors: warnings.extend(e.toString() for e in errors))
    window = engine.rootObjects()[0]
    window.resize(1050, 820)
    viewer = window.findChild(QObject, "imagePreview")
    picture = viewer.findChild(QQuickItem, "imagePreviewPicture")
    stage = viewer.findChild(QQuickItem, "imagePreviewStage")
    dpr = window.devicePixelRatio()

    def check_fit(item, width, height):
        fit = min(1, (stage.width() - 96) / width, (stage.height() - 142) / height)
        expected = (math.ceil(width * min(1, fit * dpr)), math.ceil(height * min(1, fit * dpr)))
        wait(lambda: abs(item.implicitWidth() - expected[0]) <= 1
             and abs(item.implicitHeight() - expected[1]) <= 1, f"expected {expected} at DPR {dpr}")
        assert abs(item.width() - width * fit) < 1 and abs(item.height() - height * fit) < 1
        assert abs(item.property("paintedWidth") - item.width()) < 2
        assert abs(item.property("paintedHeight") - item.height()) < 2

    def check_playing(movie):
        assert movie.property("frameCount") == 2
        frame = movie.property("currentFrame")
        wait(lambda: movie.property("currentFrame") != frame, "animation stopped")

    def check_thumbnail(row):
        window.finishProviderWelcome(False)
        window.setProperty("page", "chat")
        tool = dict(id="photo", name="submit_to_chatbox", state="done", result="photo", media=[row])
        backend._view.messages.append(dict(role="assistant", text="Photo", tools=[tool]))
        backend.chatChanged.emit()

        def thumbnail():
            stack = [window.contentItem()]
            while stack:
                node = stack.pop()
                if node.objectName() == "chatboxImage_photo_0" and node.property("loaded"):
                    return node
                stack.extend(node.childItems())

        wait(thumbnail, "inline thumbnail")
        image = thumbnail()
        assert 0 < image.width() * dpr <= image.implicitWidth() < row["pixelWidth"]
        assert 0 < image.height() * dpr <= image.implicitHeight() < row["pixelHeight"]

    try:
        Image.new("RGB", (4800, 3000), "red").save(folder / "photo.jpg")
        orientation = Image.Exif()
        orientation[274] = 6
        Image.new("RGB", (3200, 2000), "green").save(folder / "turned.jpg", exif=orientation)
        Image.new("RGBA", (240, 120), (0, 0, 255, 128)).save(folder / "alpha.png")
        for extension in ("gif", "webp"):
            Image.new("RGB", (2400, 1200), "red").save(
                folder / f"movie.{extension}", save_all=True, duration=100, loop=0,
                append_images=[Image.new("RGB", (2400, 1200), "blue")])
        (folder / "broken.jpg").write_bytes(b"invalid")
        names = ["photo.jpg", "turned.jpg", "alpha.png", "movie.gif", "movie.webp", "broken.jpg", "missing.png"]
        rows = media_view([dict(kind="image", path=str(folder / name)) for name in names])
        assert [r["preview"] for r in rows] == [True] * 5 + [False, False]
        check_thumbnail(rows[0])
        viewer.show(rows[-1], rows[-2:])
        assert not viewer.property("visible")
        window.previewChatImage(rows[0], rows)
        wait(lambda: viewer.property("opened"), "preview")
        check_fit(picture, 4800, 3000)
        window.resize(1200, 900)
        QTest.qWait(80)
        check_fit(picture, 4800, 3000)
        viewer.setProperty("zoom", 0.8)
        assert not viewer.property("fullResolution")
        viewer.setProperty("zoom", 2.0)
        assert picture.isVisible() and picture.implicitWidth() > 0, "fit image disappeared during reload"
        wait(lambda: picture.implicitWidth() == 4800 and picture.implicitHeight() == 3000, "native pixels")
        for zoom in (1.0, 1.18, 2.4, 1.0):
            viewer.setProperty("zoom", zoom)
            assert picture.implicitWidth() == 4800
        check_fit(picture, 4800, 3000)
        viewer.step(1)
        assert not picture.isVisible() or picture.implicitWidth() < picture.implicitHeight()
        check_fit(picture, 2000, 3200)
        viewer.step(-1)
        viewer.step(2)
        check_fit(picture, 240, 120)
        for fmt in ("gif", "webp"):
            viewer.step(1)
            movie = viewer.findChild(QQuickItem, "imagePreviewMovie")
            assert movie, fmt
            check_fit(movie, 2400, 1200)
            check_playing(movie)
            viewer.setProperty("zoom", 2.0)
            wait(lambda: movie.implicitWidth() == 2400, fmt + " zoom")
            check_playing(movie)
        viewer.step(1)
        assert viewer.property("currentIndex") == 0
        check_fit(picture, 4800, 3000)
        viewer.close()
        wait(lambda: picture.property("source").isEmpty() and not viewer.property("visible"), "release")
        assert not warnings, warnings
        print(f"IMAGE_PREVIEW_DECODE_OK DPR={dpr}")
    finally:
        backend.close()
        shiboken6.delete(engine)
