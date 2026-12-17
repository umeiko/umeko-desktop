"""Exercise both mode destinations and the experimental badge at the real sidebar minimum."""
import os
from pathlib import Path
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.update(QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from main import create_application


def run(output):
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="umeko-cowork-mode-") as temporary:
        base = Path(temporary).resolve()
        os.environ.update(UMEKO_DATA_DIR=str(base / "profile"), PI_CODING_AGENT_DIR=str(base / "agent"))
        app, engine, backend = create_application()
        window = engine.rootObjects()[0]
        window.resize(1180, 760)
        warnings = []
        engine.warnings.connect(lambda rows: warnings.extend(row.toString() for row in rows))

        def wait(test, detail):
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                QTest.qWait(25)
                if test():
                    return
            raise AssertionError((detail, warnings[-10:]))

        def item(name):
            stack = [window.contentItem()]
            while stack:
                row = stack.pop()
                if row.objectName() == name:
                    return row
                stack.extend(row.childItems())
            raise AssertionError(f"Missing UI item: {name}")

        button = item("openCoworkButton")
        badge = item("coworkSidebarExperimentalBadge")
        label = item("coworkSidebarModeLabel")
        glyph = item("coworkModeIcon")
        sidebar = item("sidebar")
        settings = item("settingsButton")

        def click():
            assert button.isVisible() and button.isEnabled()
            QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier,
                             button.mapToScene(button.boundingRect().center()).toPoint())

        def capture(name):
            QTest.mouseMove(window, QPoint(360, 120))
            QTest.qWait(200)
            assert window.grabWindow().save(str(output / name)), name

        def width(pixels):
            assert backend.saveSidebarLayout(pixels, False)
            wait(lambda: abs(sidebar.width() - pixels) <= 0.75 and button.isEnabled(), pixels)

        def check_cards():
            # The longer full-toolset badge used to force the entire card beyond
            # its bounds, including the description and the settings button.
            QTest.qWait(150)
            for role in ("office", "papers"):
                card = item("coworkCard_" + role)
                bounds = card.mapRectToScene(card.boundingRect()).adjusted(8, 8, -8, -8)
                for part in ("coworkCardEdit_", "coworkDescription_", "coworkUse_"):
                    child = item(part + role)
                    rect = child.mapRectToScene(child.boundingRect())
                    assert bounds.contains(rect), (role, part, rect, bounds)
                description = item("coworkDescription_" + role)
                assert not description.property("truncated")
                assert description.property("paintedWidth") <= description.width() + 1

        def check_hover_corners(role):
            card = item("coworkCard_" + role)
            bounds = card.mapRectToScene(card.boundingRect())
            QTest.mouseMove(window, QPoint(10, 120))
            QTest.qWait(200)
            idle = window.grabWindow()
            QTest.mouseMove(window, bounds.center().toPoint())
            QTest.qWait(200)
            assert card.property("cardHovered")
            hovered = window.grabWindow()
            assert bounds == card.mapRectToScene(card.boundingRect())
            scale = hovered.width() / window.width()
            # A rectangular highlight used to spill into both transparent corners.
            for x in (bounds.left() + 1, bounds.right() - 2):
                pt = QPoint(round(x * scale), round((bounds.top() + 1) * scale))
                assert hovered.pixelColor(pt) == idle.pixelColor(pt), (role, pt)
            hovered.save(str(output / f"hover-{role}.png"))
            QTest.mouseMove(window, QPoint(10, 120))

        def incoming(text, mark, wrapped):
            wait(lambda: label.property("text") == text and badge.isVisible(), text)
            assert button.property("text") == text and button.property("hint").endswith(mark)
            assert badge.property("text") == mark
            assert not label.property("truncated")
            outer = button.mapRectToScene(button.boundingRect())
            words = label.mapRectToScene(label.boundingRect())
            experiment = badge.mapRectToScene(badge.boundingRect())
            assert outer.contains(words) and outer.contains(experiment), (outer, words, experiment)
            assert not words.intersects(experiment), (words, experiment)
            assert button.mapRectToScene(button.boundingRect()).bottom() < settings.mapRectToScene(settings.boundingRect()).top()
            if wrapped:
                assert experiment.top() >= words.bottom(), (words, experiment)
            elif wrapped is False:
                assert experiment.left() > words.right() and experiment.top() < words.bottom(), (words, experiment)
            print(f"entry {text}, sidebar={sidebar.width():.2f}, label={words}, badge={experiment}", flush=True)

        try:
            backend.setLanguage("zh")
            wait(lambda: backend.language == "zh", "Chinese locale")
            assert button.isVisible(), "Cowork enabled by default"
            encoding = backend._view
            width(300)
            incoming("协同办公", "实验版", wrapped=False)
            assert glyph.property("source").fileName() == "cowork-mode.svg"
            capture("238-zh-enter-cowork.png")
            click()
            wait(lambda: backend.cowork.active and label.property("text") == "返回 Umeko", "enter")
            assert not badge.isVisible() and button.property("hint") == "返回 Umeko"
            assert glyph.property("source").fileName() == "umeko-mode.svg"
            assert item("newChatButton").property("text") == "工作台"
            assert item("newChatButton").property("glyph") == "cowork-workspace"
            capture("238-zh-return-umeko.png")
            home = item("coworkHome")
            check_hover_corners("ocr")
            backend.setTheme("dark")
            check_hover_corners("study")
            backend.setTheme("white")
            window.resize(1150, 800)
            check_cards()
            assert item("coworkCard_office").width() < 270
            backend.setFontScale(1.5)
            check_cards()
            backend.setFontScale(1)
            window.resize(1180, 760)
            for _ in range(3):
                click()
                wait(lambda: not backend.cowork.active and backend._view is encoding, "quick return")
                click()
                wait(lambda: backend.cowork.active and item("coworkHome").isVisible(), "quick enter")
                assert item("coworkHome") is home, "Re-created Cowork cards on a warm switch"
            assert not backend.cowork.saveInstance('', 'study', 'Resume fixture', str(base))
            study_view = backend._view
            assert study_view.cowork
            pane = item("webPane")
            motion = item("webPaneMotion")

            def assert_workspace_layout(opened):
                assert pane.property("opened") == opened
                assert not motion.property("moving"), "Automatic workspace switch still animates"
                assert pane.width() == (pane.property("preferredWidth") if opened else 0)

            assert_workspace_layout(True)
            click()
            wait(lambda: not backend.cowork.active and backend._view is encoding, "return same session")
            assert_workspace_layout(False)
            assert item("newChatButton").property("glyph") == "plus"
            width(200)
            incoming("协同办公", "实验版", wrapped=False)
            assert label.property("lineCount") == 1, (label.width(), label.property("contentWidth"), label.parentItem().parentItem().width())
            capture("238-zh-narrow-experimental.png")
            click()
            wait(lambda: backend.cowork.active and label.property("text") == "返回 Umeko", "narrow enter")
            assert backend._view is study_view, "Cowork discarded the previous Study Buddy draft"
            assert_workspace_layout(True)
            backend.cowork.showOverview()
            assert not backend.cowork.activeRole
            assert not badge.isVisible()
            click()
            wait(lambda: not backend.cowork.active and backend._view is encoding, "narrow return")
            backend.setLanguage("en")
            incoming("Cowork", "Experimental", wrapped=None)
            assert label.property("lineCount") == 1
            click()
            wait(lambda: backend.cowork.active and label.property("text") == "Back to Umeko", "English enter")
            assert item("newChatButton").property("text") == "Workspace"
            check_cards()
            assert not backend.cowork.activeRole, "Explicit Cowork home was not restored"
            assert not badge.isVisible()
            click()
            wait(lambda: not backend.cowork.active and backend._view is encoding, "English return")
            assert backend.saveDesktopSettings('{"coworkEnabled":false}')
            wait(lambda: not button.isVisible(), "disabled again")
            assert settings.isVisible()
            assert not [warning for warning in warnings if "Binding loop" in warning], warnings
            print("PASS: same Qt button, zh/en, default enabled, 300/200px, badge containment and session restore.")
        finally:
            backend.close()
            window.close()
            QTest.qWait(125)


if __name__ == "__main__":
    run(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "build/cowork-mode-switch")
