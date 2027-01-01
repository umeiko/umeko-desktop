"""Offscreen appearance controls and real chat layout; no model, PTY or input injection."""
import os
from contextlib import ExitStack
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
# Honor the caller's test sandbox, including Windows paths outside the checkout.
temp_root = os.environ.get("TMP") or os.environ.get("TEMP")
if temp_root:
    Path(temp_root).mkdir(parents=True, exist_ok=True)
sandbox = tempfile.TemporaryDirectory(prefix="umeko-appearance-", dir=temp_root)
os.environ["UMEKO_DATA_DIR"] = str(Path(sandbox.name) / "profile")
os.environ["UMEKO_LANGUAGE"] = "zh"
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")

from PySide6.QtCore import Q_ARG, QMetaObject, QObject, QPointF, Qt, Signal, Slot, QUrl
from PySide6.QtGui import QFontDatabase, QTextBlockFormat, QTextTable
from PySide6.QtTest import QSignalSpy, QTest
from app.storage import Store
from app.terminal_view import TerminalView
from main import create_application

seed = Store()
seed.data["agent"]["agentDir"] = str(Path(sandbox.name) / "agent")
seed.save()


class QuietTray(QObject):
    """Keep application's Qt signal connections without constructing a native tray."""
    quitRequested = Signal()
    notificationRequested = Signal(str)
    remindersRequested = Signal()

    def __init__(self, window, icon, parent):
        super().__init__(parent)
        self.tray = None

    def set_language(self, language):
        pass

    def restore(self):
        pass


class QuietNotifications(QObject):
    activated = Signal(str)
    reminderActivated = Signal(str)

    def reminders_due(self, items):
        pass

    def __init__(self, window, tray, root, parent):
        super().__init__(parent)
        self.language = "zh"

    @Slot(str, str, bool, bool)
    def task_finished(self, session, title, success, active):
        pass


def settle():
    QTest.qWait(100)


def descendants(root):
    pending = [root]
    while pending:
        item = pending.pop()
        yield item
        pending.extend(item.childItems())


def find(name, root=None, required=True):
    matches = []
    for item in descendants(root or window.contentItem()):
        if item.objectName() == name:
            matches.append(item)
    # UserMessageBody and MessageBody coexist in each row; their hidden empty
    # SelectableText delegates deliberately share the selection identity.
    if matches:
        return next((item for item in matches if item.isVisible()), matches[0])
    if required:
        raise AssertionError("Missing QML item: " + name)
    return None


def wait(predicate, label):
    for _ in range(300):
        QTest.qWait(10)
        if predicate():
            return
    raise AssertionError(label + "\n" + "\n".join(warnings))


def signal(item, name, *args):
    if isinstance(item, str):
        item = find(item)
    assert QMetaObject.invokeMethod(item, name, Qt.DirectConnection, *args), name
    settle()


def document(item):
    return item.property("textDocument").textDocument()


def blocks(doc):
    block = doc.begin()
    while block.isValid():
        yield block
        block = block.next()


def assert_spacing(item, percent):
    nonempty = [block for block in blocks(document(item)) if block.text().strip()]
    assert nonempty, item.objectName()
    for block in nonempty:
        fmt = block.blockFormat()
        assert fmt.lineHeightType() == QTextBlockFormat.ProportionalHeight.value, block.text()
        assert abs(fmt.lineHeight() - percent) < .01, (block.text(), fmt.lineHeight(), percent)


def show_message(index):
    window.setProperty("page", "chat")
    def conversation_ready():
        view = find("conversation", required=False)
        return view is not None and view.isVisible() and view.property("count") > index
    wait(conversation_ready, "Conversation did not become current")
    signal("conversation", "jumpToMessage", Q_ARG("QVariant", index))
    def message_ready():
        # A model row exists before its asynchronous Loader and viewport restore finish.
        view = find("conversation", required=False)
        if view is None or not view.isVisible() or view.property("restoring"):
            return False
        bubble = find("messageBubble_" + str(index), view, required=False)
        if bubble is None or not bubble.isVisible() or bubble.width() <= 0 or bubble.height() <= 0:
            return False
        rows = view.property("contentItem").childItems()
        return any(row.property("messageSlot") and row.property("index") == index and row.property("bodyReady") for row in rows)
    wait(message_ready, "Message " + str(index) + " did not finish loading")
    return find("messageBubble_" + str(index), find("conversation"))


def text_items(root):
    return [item for item in descendants(root)
            if item.isVisible() and item.property("text") and item.property("font") is not None]


def assert_font(item, family):
    actual = item.property("font").family()
    assert actual == family, (item.objectName(), actual, family)


def assert_inside(item, container, tolerance=2):
    origin = item.mapToItem(container, QPointF(0, 0))
    assert item.width() > 0 and item.height() > 0, item.objectName()
    assert origin.x() >= -tolerance and origin.y() >= -tolerance, item.objectName()
    assert origin.x() + item.width() <= container.width() + tolerance, item.objectName()
    assert origin.y() + item.height() <= container.height() + tolerance, item.objectName()


def assert_row(names):
    controls = [find(name) for name in names]
    row = controls[0].parentItem()
    rects = []
    for control in controls:
        assert_inside(control, row)
        point = control.mapToItem(row, QPointF(0, 0))
        rects.append((point.x(), point.x() + control.width()))
    for left, right in zip(rects, rects[1:]):
        assert left[1] <= right[0] + 1, (names, rects)


def assert_text_fits(item):
    assert item.property("contentHeight") <= item.height() + 2, item.objectName()
    # Keep the Quick/document wrappers alive throughout the layout query.
    quick = item.property("textDocument")
    doc = quick.textDocument()
    assert doc.documentLayout().documentSize().width() <= item.width() + 2, item.objectName()


USER = "User long wrapped text with punctuation and readable lines. " * 16
PROSE = ("Paragraph with **bold**, 中文 and a wrapped sentence. " * 10 +
         "\n\n- List entry alpha\n- List entry beta\n\n" +
         "| Item | Value |\n|---|---|\n| alpha | 42 |\n| beta | 84 |\n\n" +
         "```python\nfor i in range(3):\n    print(i)\n```\n\nFinal paragraph.")
THINKING = "Thinking through a long wrapped example step by step. " * 8

with ExitStack() as mocks:
    # Preserve real QObject/signal types; MagicMock on a QObject class can disturb
    # PySide's dynamic metaobject before the QML window is constructed.
    mocks.enter_context(patch("app.tray.TrayController", QuietTray))
    mocks.enter_context(patch("app.notifications.TaskNotifications", QuietNotifications))
    mocks.enter_context(patch("app.controller.Controller.loadNativeIndex", lambda self: None))
    mocks.enter_context(patch("app.desktop_plugins.DesktopPlugins.start", lambda self, identifier: None))
    app, engine, backend = create_application()
    window = engine.rootObjects()[0]
    warnings = []
    engine.warnings.connect(lambda errors: warnings.extend(error.toString() for error in errors))
    terminal = None
    try:
        window.setWidth(1280)
        window.setHeight(1000)
        default_family = app.font().family()
        assert backend.fontScale == 1 and backend.lineSpacing == "standard"
        window.setProperty("page", "settings")
        window.setProperty("settingsTab", 5)
        settle()

        # Both data-directory entry points use the same picker and confirmation.
        # Exercise the appearance shortcut without moving the running profile.
        assert not find("appearanceDataDirectoryPath").isVisible()
        find("appearanceDirectoryDetails").setProperty("checked", True)
        settle()
        assert find("appearanceDataDirectoryPath").isVisible()
        assert_row(["openUserDataDirectory", "migrateUserDataDirectory"])
        target = Path(sandbox.name).resolve() / "迁移目标"
        target.mkdir()
        with patch("app.native_folder_dialog.linux_folder_command", return_value=None), \
                patch("PySide6.QtWidgets.QFileDialog.getExistingDirectory", return_value=str(target)), \
                patch.object(backend, "_owns_profile_lock", True), \
                patch.object(backend.appAbout.updater, "migrate", return_value=True) as migrate:
            signal("migrateUserDataDirectory", "clicked")
            assert find("confirmDataDirectoryMigration").isVisible()
            signal("cancelDataDirectoryMigration", "clicked")
            migrate.assert_not_called()
            signal("migrateUserDataDirectory", "clicked")
            signal("confirmDataDirectoryMigration", "clicked")
            migrate.assert_called_once_with(target, create_missing=False)

        popup = window.findChild(QObject, "interfaceFontMenu")
        signal(popup, "open")
        assert find("loadInterfaceFont").isEnabled()
        assert_inside(find("loadInterfaceFont"), find("loadInterfaceFont").parentItem())
        search = find("interfaceFontSearch")
        results = find("interfaceFontResults")
        assert search.hasActiveFocus()
        total = results.property("count")
        assert total >= 3
        if results.property("contentHeight") > results.height():
            bar = find("interfaceFontScrollBar")
            assert bar.isVisible() and bar.property("interactive")
        search.setProperty("text", "no-such-umeko-font-987654321")
        settle()
        assert results.property("count") == 0
        signal(search, "accepted")
        assert popup.property("visible") and not backend.config["fontFamily"]
        signal("clearFontSearch", "clicked")
        assert results.property("count") == total
        if "PingFang SC" in backend.availableFonts:
            search.setProperty("text", "苹方")
            settle()
            assert_font(find("interfaceFontSample", results.property("currentItem")), "PingFang SC")
        search.setProperty("text", " S E R I F ")
        settle()
        assert_font(find("interfaceFontSample", results.property("currentItem")), "serif")
        assert not backend.config["fontFamily"]
        signal(search, "accepted")
        assert backend.config["fontFamily"] == "serif"
        assert not popup.property("visible")
        signal(popup, "open")
        assert search.property("text") == ""
        assert_font(find("interfaceFontSample", results.property("currentItem")), "serif")
        search.setProperty("text", "系统默认")
        settle()
        assert_font(find("interfaceFontSample", results.property("currentItem")), default_family)
        signal(search, "accepted")
        assert not backend.config["fontFamily"]

        # Invoke QML controls/signals directly; never synthesize mouse or key events.
        for percentage in (75, 100, 125, 150):
            signal("fontPreset_" + str(percentage), "clicked")
            assert abs(backend.fontScale - percentage / 100) < .001
            assert abs(find("fontScaleSlider").property("value") - percentage / 100) < .001
            assert find("fontScaleValue").property("value") == percentage
            assert find("fontScaleLabel").property("text") == str(percentage) + "%"
            assert [find("fontPreset_" + str(p)).property("checked") for p in (75, 100, 125, 150)] == [p == percentage for p in (75, 100, 125, 150)]
        assert not find("fontScaleSlider").isVisible()
        find("fontScaleDetails").setProperty("checked", True)
        settle()
        slider = find("fontScaleSlider")
        assert slider.isVisible()
        slider.setProperty("value", 1.13)
        signal(slider, "moved")
        assert abs(backend.fontScale - 1.13) < .001
        assert not any(find("fontPreset_" + str(p)).property("checked") for p in (75, 100, 125, 150))
        spin = find("fontScaleValue")
        assert spin.property("editable")
        editor = spin.property("contentItem")
        editor.forceActiveFocus()
        editor.setProperty("text", "117%")
        find("fontPreset_100").forceActiveFocus()
        settle()
        assert spin.property("value") == 117 and abs(backend.fontScale - 1.17) < .001, (spin.property("value"), backend.fontScale, editor.property("text"))
        assert abs(slider.property("value") - 1.17) < .001
        assert find("fontScaleLabel").property("text") == "117%"

        backend.setFontScale(1)
        record = backend._view
        record.messages = [
            {"role": "user", "text": USER, "attachments": [{"kind": "file", "name": "example.py", "path": str(ROOT / "tests/fixtures/preview/example.py")}]},
            {"role": "assistant", "text": PROSE, "error": False},
            {"role": "assistant", "text": "", "error": False, "thinking": THINKING},
        ]
        backend.chatChanged.emit()
        backend.transcriptChanged.emit()
        settle()
        terminal = TerminalView(window.contentItem())
        terminal.setVisible(False)
        terminal_metrics = (terminal._ch, terminal._cw, terminal.fontFamily)

        # Load each lazy page once before observing its hidden text.
        show_message(1)
        window.setProperty("page", "settings")
        assert find("desktopPluginReadme", required=False) is None
        window.setProperty("settingsTab", 7)
        wait(lambda: find("desktopPluginReadme", required=False) is not None, "Widgets page not loaded")
        assert find("aboutVersion", required=False) is None
        window.setProperty("settingsTab", 6)
        wait(lambda: find("aboutVersion", required=False) is not None, "About page not loaded")
        window.setProperty("settingsTab", 5)
        settle()
        # The virtualized conversation may recycle delegates when it is hidden;
        # observe stable text controls, then reacquire prose on its next show.
        hidden_text = [find("promptInput"), find("desktopPluginReadme"), find("aboutVersion")]
        spies = []
        for item in hidden_text:
            assert not item.isVisible(), item.objectName()
            font_property = item.metaObject().property(item.metaObject().indexOfProperty("font"))
            spies.append(QSignalSpy(item, font_property.notifySignal()))
        for percentage in range(75, 126):
            backend.setFontScale(percentage / 100)
            app.processEvents()
        assert all(spy.count() == 0 for spy in spies), [spy.count() for spy in spies]
        show_message(1)
        shown_prose = find("selectText_1_0")
        assert shown_prose.property("font").pixelSize() == 16
        assert spies[0].count() > 0
        assert_text_fits(shown_prose)
        window.setProperty("page", "settings")
        window.setProperty("settingsTab", 6)
        settle()
        assert find("aboutVersion").isVisible()
        assert find("aboutVersion").property("font").pixelSize() == 16
        window.setProperty("settingsTab", 5)
        backend.setFontScale(1)
        settle()

        for index, style in ((0, "line"), (2, "full"), (1, "color")):
            signal("iconStylePicker", "activated", Q_ARG(int, index))
            assert backend.iconStyle == style
            assert find("iconStylePicker").property("currentIndex") == index

        heights = {}
        for setting, percent in (("standard", 120), ("compact", 100), ("relaxed", 150)):
            window.setProperty("page", "settings")
            signal("lineSpacing_" + setting, "clicked")
            assert backend.lineSpacing == setting
            assert find("lineSpacing_" + setting).property("checked")
            user_bubble = show_message(0)
            user = find("selectText_0_0", user_bubble)
            assert_spacing(user, percent)
            show_message(1)
            prose = find("selectText_1_0")
            assert_spacing(prose, percent)
            doc = document(prose)
            assert any(block.textList() is not None for block in blocks(doc)), "List fixture missing"
            tables = [frame for frame in doc.rootFrame().childFrames() if isinstance(frame, QTextTable)]
            assert len(tables) == 1 and tables[0].rows() == 3
            assert tables[0].cellAt(1, 0).firstCursorPosition().block().blockFormat().lineHeight() == percent
            heights[setting] = (user.property("contentHeight"), prose.property("contentHeight"))
            code = find("codeBlock_1")
            code_shape = [(block.blockFormat().lineHeightType(), block.blockFormat().lineHeight()) for block in blocks(document(code))]
            if setting == "standard":
                original_code_shape = code_shape
                code_height = code.property("contentHeight")
            else:
                assert code_shape == original_code_shape
                assert code.property("contentHeight") == code_height
            show_message(2)
            thinking = find("thinkingText_2_0")
            thinking.parentItem().parentItem().setProperty("expanded", True)
            settle()
            assert_spacing(thinking, percent)
            assert (terminal._ch, terminal._cw, terminal.fontFamily) == terminal_metrics
        assert all(compact < standard < relaxed for compact, standard, relaxed in zip(heights["compact"], heights["standard"], heights["relaxed"])), heights

        # Real controller streaming projection must apply formatting to new blocks.
        record.messages = [{"role": "assistant", "text": "", "error": False}]
        record.phase = "running"
        backend.chatChanged.emit()
        for chunk in ("Streaming paragraph.\n\n", "- Streaming list\n\n", "| A | B |\n|---|---|\n| streamed-cell | 7 |"):
            backend._handle_pi_event(record, {"type": "delta", "text": chunk})
            settle()
        show_message(0)
        streamed = find("selectText_0_0")
        assert "streamed-cell" in document(streamed).toPlainText()
        assert_spacing(streamed, 150)
        backend._handle_pi_event(record, {"type": "done"})
        settle()

        # Font changes reach four visible UI regions, then restore system default.
        picker = find("interfaceFontFamily")
        assert set(QFontDatabase.families()).issubset(backend.availableFonts)
        invalid = Path(sandbox.name) / "invalid.ttf"
        invalid.write_bytes(b"not a font")
        assert not backend.loadInterfaceFont(QUrl.fromLocalFile(str(invalid)))
        assert not backend.loadInterfaceFont(QUrl("https://example.invalid/font.otf"))
        assert backend.config["fontFamily"] == ""
        source = next((font for font in (
            Path("/System/Library/Fonts/Supplemental/Arial.ttf"),
            Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts/arial.ttf",
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        ) if font.is_file()), None)
        if source:
            imported = Path(sandbox.name) / "本地字体.TTF"
            imported.write_bytes(source.read_bytes())
            for _ in range(2):
                assert backend.loadInterfaceFont(QUrl.fromLocalFile(str(imported)))
            imported.unlink()
            settle()
            selected = backend.config["fontFamily"]
            assert selected and selected == app.font().family() == picker.property("currentText")
            assert len(list((backend.store.directory / "fonts").iterdir())) == 1
            # Check restore on a fresh Qt font database, as on restart. Windows
            # holds file-backed fonts open for the lifetime of the process.
            subprocess.run([sys.executable, "-c", """
import sys
from pathlib import Path
from PySide6.QtGui import QGuiApplication
from app.interface_fonts import restore_fonts
app = QGuiApplication([])
assert sys.argv[2] in restore_fonts(Path(sys.argv[1]))
""", str(backend.store.directory), selected], cwd=ROOT, check=True, timeout=30)
            assert Store().data["fontFamily"] == selected
        family = "serif"
        picker.setProperty("currentIndex", backend.availableFonts.index(family))
        signal(picker, "activated", Q_ARG(int, backend.availableFonts.index(family)))
        for chosen in (family, default_family):
            if chosen == default_family:
                picker.setProperty("currentIndex", 0)
                signal(picker, "activated", Q_ARG(int, 0))
                assert backend.config["fontFamily"] == ""
            show_message(0)
            assert_font(find("selectText_0_0"), chosen)
            assert_font(find("promptInput"), chosen)
            assert_font(find("taskStatusText", find("composerTaskStatus")), chosen)
            sidebar_labels = text_items(find("settingsButton"))
            assert sidebar_labels
            for label in sidebar_labels:
                assert_font(label, chosen)
            window.setProperty("page", "settings")
            settle()
            assert_font(find("fontScaleLabel"), chosen)

        # Exercise extreme requested presets on full long-chat and settings layouts.
        record.messages = [{"role": "user", "text": USER, "attachments": [{"kind": "file", "name": "example.py", "path": str(ROOT / "tests/fixtures/preview/example.py")}]}, {"role": "assistant", "text": PROSE, "error": False}]
        backend.chatChanged.emit()
        backend.transcriptChanged.emit()
        for scale in (.75, 1.25):
            backend.setFontScale(scale)
            window.setProperty("page", "chat")
            wait(lambda: not find("sidebarWidthMotion").property("moving"), "Restore chat sidebar")
            settle()
            assert_inside(find("settingsButton"), find("sidebar"))
            assert_inside(find("searchChatsButton"), find("sidebar"))
            assert find("projectList").y() + find("projectList").height() <= find("settingsButton").y()
            for index in (0, 1):
                bubble = show_message(index)
                assert_inside(bubble, bubble.parentItem())
                if index == 0:
                    filename = find("userAttachmentName_0_0")
                    assert filename.property("font").pixelSize() == int(12 * scale)
                    assert_inside(find("userAttachment_0_0"), bubble)
                for item in descendants(bubble):
                    if item.isVisible() and item.property("textDocument") is not None and item.property("text"):
                        assert_text_fits(item)
                        assert_inside(item, bubble)
                if index == 1:
                    prose = find("selectText_1_0")
                    doc = document(prose)
                    table = next(frame for frame in doc.rootFrame().childFrames() if isinstance(frame, QTextTable))
                    assert doc.documentLayout().frameBoundingRect(table).right() <= prose.width() + 2
            conversation, composer = find("conversation"), find("composer")
            assert conversation.y() + conversation.height() <= composer.y()
            assert_inside(composer, find("chatPage"))
            window.setProperty("page", "settings")
            settle()
            assert_row(["fontPreset_75", "fontPreset_100", "fontPreset_125", "fontPreset_150"])
            assert_row(["fontScaleSlider", "fontScaleValue"])
            assert_row(["lineSpacing_compact", "lineSpacing_standard", "lineSpacing_relaxed"])
            appearance = find("appearanceSettings")
            scroll = find("settingsScroll")
            assert appearance.width() <= scroll.width() + 2
            for name in ("fontScaleValue", "fontScaleLabel", "interfaceFontFamily"):
                control = find(name)
                assert_inside(control, control.parentItem())
        assert not warnings, "\n".join(warnings)
        print("APPEARANCE_UI_OK: font search/preview, profile migration shortcut, controls, hidden-font deferral/reveal, attachment sizing, prose spacing, streaming, font propagation/reset and 75%/125% layouts")
    finally:
        if terminal is not None:
            terminal.timer.stop()
        backend.close()
        import shiboken6
        shiboken6.delete(engine)
        sandbox.cleanup()
