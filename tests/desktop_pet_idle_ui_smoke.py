"""A stationary pet should settle, then resume immediately on interaction."""
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
profile = tempfile.TemporaryDirectory(prefix="umeko-pet-idle-")
os.environ.update(QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software",
                  UMEKO_PET_TEST_MUTE="1", PI_OFFLINE="1",
                  UMEKO_DATA_DIR=str(Path(profile.name) / "profile"),
                  PI_CODING_AGENT_DIR=str(Path(profile.name) / "agent"))

import shiboken6
from PySide6.QtCore import QObject
from PySide6.QtTest import QTest
from main import create_application

app, engine, controller = create_application()
warnings = []
engine.warnings.connect(lambda errors: warnings.extend(e.toString() for e in errors))


def wait_for(predicate):
    for _ in range(500):
        if predicate():
            return
        QTest.qWait(20)
    raise AssertionError(warnings or "Pet did not reach the expected motion state")


try:
    main = engine.rootObjects()[0]
    wait_for(lambda: main.findChild(QObject, "desktopPetAnimation") is not None)
    pet = main.findChild(QObject, "desktopPetWindow")
    rig = pet.findChild(QObject, "desktopPetAnimation")
    assert pet.isVisible()
    wait_for(lambda: rig.property("resting"))
    frames = []
    pet.frameSwapped.connect(lambda: frames.append(1))
    QTest.qWait(1000)
    assert not frames, len(frames)
    rig.tap(0.5, 0.3)
    assert not rig.property("resting")
    wait_for(lambda: len(frames) >= 3)
    assert not warnings, warnings[:3]
    print("DESKTOP_PET_IDLE_UI_OK")
finally:
    controller.close()
    shiboken6.delete(engine)
