"""Offscreen smoke for the native task window while Sakiko owns the surface.

This test does not start Sakiko, a browser engine, Pi, or a provider.  It
drives the real DesktopPet QML object through its hosted action boundary.
"""
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
profile = tempfile.TemporaryDirectory(prefix="umeko-external-pet-ui-")
os.environ.update(
    UMEKO_DATA_DIR=str(Path(profile.name) / "profile"),
    PI_CODING_AGENT_DIR=str(Path(profile.name) / "agent"),
    QT_QPA_PLATFORM="offscreen",
    QT_QUICK_BACKEND="software",
    UMEKO_PET_TEST_MUTE="1",
    UMEKO_LANGUAGE="zh",
)

from PySide6.QtCore import QObject, QPointF
from PySide6.QtQml import QQmlEngine, QQmlExpression
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QSystemTrayIcon

QSystemTrayIcon.show = lambda *args: None
from main import create_application


app, engine, backend = create_application()
main = engine.rootObjects()[0]
pet = backend.desktopPlugins.pet


def wait(predicate, message):
    for _ in range(250):
        QTest.qWait(20)
        if predicate():
            return
    raise AssertionError(message)


def evaluate(obj, expression):
    query = QQmlExpression(QQmlEngine.contextForObject(obj), obj, expression)
    result = query.evaluate()[0]
    assert not query.hasError(), query.error().toString()
    return result


class StubAssistant:
    def status(self):
        return {"bound": True, "id": "external-ui-fixture"}

    def soul_snapshot(self):
        return {"enabled": False, "degraded": True, "state": {},
                "memories": [], "thoughts": [], "diary": []}

    def apply_soul_persona(self, persona, previous_persona):
        pass

    def reconcile(self):
        return None

    def schedule_sync(self):
        return None


try:
    # Keep the fixture independent of the global-agent service and provider.
    pet.reminders.changed.disconnect(pet.assistant.schedule_reminders)
    pet.assistant.reminder_timer.stop()
    pet.assistant = StubAssistant()
    pet.ui("show", {})
    wait(lambda: main.findChild(QObject, "desktopPetWindow") is not None,
         "native pet window did not load")
    window = main.findChild(QObject, "desktopPetWindow")
    composer = window.findChild(QObject, "desktopPetTaskComposer")
    task_window = window.findChild(QObject, "desktopPetTaskWindow")
    assert composer is not None and task_window is not None

    anchor = {"x": 120, "y": 160, "width": 420, "height": 620,
              "headTop": 190, "screenName": "offscreen", "dpr": 1}
    pet._set_external_anchor(anchor)
    messages = []
    pet.externalCaptionSync.connect(messages.append)
    pet.reaction.emit("fixture")
    assert window.property("caption") == "fixture"
    pet._set_external_active(True)
    QTest.qWait(80)
    assert pet.visible, "external mode must preserve the logical pet visibility"
    assert not window.property("visible"), "native sprite window stayed visible"

    # Caption state belongs to the host and survives the renderer handoff.
    assert messages[-1]["source"] == "silent"
    pet.external_bridge._action({"kind":"open_composer"})
    wait(lambda: bool(composer.property("opened")),
         "external open_composer did not open the task composer")
    assert window.property("caption") == "fixture"
    assert composer.property("activationPhase") in ("active", "awaiting_activation")
    assert evaluate(task_window, "transientParent === null")
    assert abs(task_window.property("x") + task_window.property("width") / 2 - 330) <= 1

    # Offscreen Qt owns this focus change. Supply coordinates without moving the cursor.
    from unittest.mock import patch
    with patch.object(pet, "cursorPosition", return_value={"x": 330, "y": 700}):
        main.requestActivate()
        wait(lambda: not task_window.isActive(), "offscreen focus did not leave composer")
        composer.setProperty("activationPhase", "awaiting_activation")
        QTest.qWait(1500)
        assert not task_window.isActive() and composer.property("desiredOpen")
        task_window.requestActivate()
        wait(lambda: composer.property("activationPhase") == "active", "activation failed")

    # The external drop action uses DesktopPet's normal attachment path.
    dropped = Path(profile.name) / "drop.txt"
    dropped.write_text("fixture", encoding="utf-8")
    pet.external_bridge._action({"kind":"drop_files", "urls":[dropped.as_uri()]})
    wait(lambda: len(pet.taskAttachments) == 1,
         "external drop_files did not create a task attachment")
    assert composer.property("opened")

    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    pet.reminders.clock = lambda: now
    pet.handle("createItem", {"title": "fixture", "dueAt": (now + timedelta(minutes=2)).isoformat()})
    now += timedelta(minutes=3)
    pet.reminders.check()
    notice = window.findChild(QObject, "desktopPetExternalReminderWindow")
    wait(lambda: notice and notice.isVisible(), "external reminder missing")
    assert notice.y() + notice.height() <= anchor["headTop"]
    assert notice.findChild(QObject, "desktopPetReminderUnreadDot").isVisible()
    assert notice.findChild(QObject, "desktopPetReminderCardTitle").property("text") == "fixture"
    for head in (10, 600):
        pet._set_external_anchor(dict(anchor, headTop=head, y=head-20, height=300))
        QTest.qWait(80)
        assert task_window.isVisible() and not task_window.geometry().intersects(notice.geometry())
        assert (notice.y() > head) == (head == 10)
    evaluate(notice.findChild(QObject, "desktopPetReminderView"), "clicked()")
    wait(lambda: not notice.isVisible() and not pet.reminderCard, "view did not dismiss reminder")

    # Returning to the built-in renderer shows the same QML object and keeps
    # the draft/composer state available for the user.
    pet._set_external_active(False)
    wait(lambda: bool(window.property("visible")),
         "native sprite window did not restore after external disconnect")
    assert composer.property("opened")
    main.setProperty("settingsTab", 7)
    main.setProperty("page", "settings")
    QTest.qWait(150)
    main.findChild(QObject, "desktopPluginsPage").setProperty("selectedId", "desktop-pet")
    wait(lambda: main.findChild(QObject, "desktopPetExternalEnabledSwitch"), "settings missing")
    settings = main.findChild(QObject, "desktopPetSettings")
    wait(lambda: evaluate(settings, 'snapshot.soulPresets && snapshot.soulPresets.some(p => p.id === "sakiko")'),
         "preset absent from live settings")
    switch = settings.findChild(QObject, "desktopPetExternalEnabledSwitch")
    details = settings.findChild(QObject, "desktopPetExternalSettings")
    assert not switch.isVisible() and not details.isVisible()
    evaluate(settings, 'snapshot = Object.assign({}, snapshot, {externalCompanion: {configured:true, enabled:false}})')
    assert switch.isVisible() and not details.isVisible()
    evaluate(settings, 'call("configureExternalCompanion", {width: 500})')
    wait(lambda: evaluate(settings, 'ext.width === 500'), "settings RPC did not update width")
    for name in ("ExternalWidthSlider", "ExternalSoulExprSwitch", "SwitchSakikoPersonaButton"):
        assert settings.findChild(QObject, "desktopPet" + name) is not None
    pet.ui("hide", {})
    evaluate(settings, 'call("configureExternalCompanion", {enabled: true})')
    wait(lambda: evaluate(settings, "ext.enabled"), "external settings disabled")
    assert switch.isVisible() and details.isVisible()
    assert pet.config["soulPersona"] != "sakiko"
    evaluate(settings.findChild(QObject, "desktopPetSwitchSakikoPersonaButton"), "clicked()")
    wait(lambda: settings.property("selectedSoulPersona") == "sakiko" or settings.property("error"), "switch failed")
    assert not settings.property("error"), settings.property("error")
    assert pet.config["soulPersona"] == "sakiko"
    evaluate(settings, 'call("configureExternalCompanion", {enabled: false})')
    wait(lambda: not evaluate(settings, "ext.enabled"), "external settings still enabled")
    assert not details.isVisible() and switch.isVisible() == bool(evaluate(settings, "ext.configured"))
finally:
    pet.ui("hide", {})
    for identifier in list(backend.desktopPlugins.workers):
        backend.desktopPlugins.stop(identifier)
    QTest.qWait(250)
    app.quit()
    profile.cleanup()
