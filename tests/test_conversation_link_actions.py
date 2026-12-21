"""Exercise real chat QML offscreen; every external action is a recorder."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class ConversationLinkActionsTests(unittest.TestCase):
    def test_real_qml_and_controller_actions_offscreen(self):
        with tempfile.TemporaryDirectory(prefix="conversation-links-") as temporary:
            env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software",
                       QSG_RHI_BACKEND="software", QT_QUICK_CONTROLS_STYLE="Basic",
                       TMP=temporary, TEMP=temporary,
                       UMEKO_DATA_DIR=str(Path(temporary) / "profile"),
                       PI_CODING_AGENT_DIR=str(Path(temporary) / "agent"), PYTHONUTF8="1")
            command = [sys.executable, str(Path(__file__).resolve()), "--offscreen-child"]
            child = subprocess.run(command, cwd=ROOT, env=env, capture_output=True,
                                   text=True, encoding="utf-8", timeout=90,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.assertEqual(child.returncode, 0, child.stdout + child.stderr)


def offscreen_suite():
    # Set these before importing Qt, even if this file is invoked directly.
    os.environ.update(QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software",
                      QSG_RHI_BACKEND="software", QT_QUICK_CONTROLS_STYLE="Basic")
    from PySide6.QtCore import (QObject, Property, Signal, Slot, QMetaObject, Q_ARG,
                                Q_RETURN_ARG, Qt, QUrl, QEventLoop, QTimer)
    from PySide6.QtGui import QFont, QFontDatabase, QTextCursor
    from PySide6.QtQml import QQmlApplicationEngine
    from PySide6.QtQuick import QQuickWindow  # Register the window Python wrapper.
    from PySide6.QtWidgets import QApplication
    from app import native_core
    from app.conversation_state import ConversationState
    from app.syntax_highlight import register_text_types
    from app.text_links import resolve_spans
    import shiboken6

    if not native_core.available():
        raise AssertionError("The native text engine must be available for these tests")

    application = QApplication.instance() or QApplication([])
    if os.name == "nt":
        for filename in ("msyh.ttc", "segoeui.ttf"):
            QFontDatabase.addApplicationFont(str(Path(os.environ["WINDIR"]) / "Fonts" / filename))
    application.setFont(QFont("Microsoft YaHei UI" if os.name == "nt" else "sans-serif", 10))
    register_text_types()

    def settle():
        # Let QML bindings, zero-delay selection refreshes and popup layout run.
        # There are no elapsed-time or frame-rate assertions.
        loop = QEventLoop()
        QTimer.singleShot(60, loop.quit)
        loop.exec()

    def wait_until(check):
        deadline = time.monotonic()+5
        while not check():
            if time.monotonic() > deadline: raise AssertionError('Link scanner did not settle')
            settle()

    def qml_call(obj, name, *args):
        result = QMetaObject.invokeMethod(
            obj, name, Qt.DirectConnection, Q_RETURN_ARG("QVariant"),
            *(Q_ARG("QVariant", arg) for arg in args))
        return result.toVariant() if hasattr(result, "toVariant") else result

    class Backend(QObject):
        changed = Signal()
        viewChanged = Signal()

        def __init__(self, workspace):
            super().__init__()
            self.values = {"language": "en", "busy": False,
                           "fontScale": 1.0,
                           "themeStyle": {"base": "light", "colors": {}},
                           "config": {"theme": "light"}, "lineSpacing": "standard",
                           "messageText": "", "tools": []}
            self.calls = []

        language = Property(str, lambda self: self.values["language"], notify=changed)
        busy = Property(bool, lambda self: self.values["busy"], notify=changed)
        fontScale = Property(float, lambda self: self.values["fontScale"], notify=changed)
        themeStyle = Property("QVariantMap", lambda self: self.values["themeStyle"], notify=changed)
        config = Property("QVariantMap", lambda self: self.values["config"], notify=changed)
        lineSpacing = Property(str, lambda self: self.values["lineSpacing"], notify=changed)
        messageText = Property(str, lambda self: self.values["messageText"], notify=changed)
        tools = Property("QVariantList", lambda self: self.values["tools"], notify=changed)
        messageCount = Property(int, lambda self: 1, constant=True)
        messageModel = Property("QVariantMap", lambda self: {"paged": False}, constant=True)

        def update(self, **values):
            self.values.update(values)
            self.changed.emit()
            settle()

        @Slot(str, bool, int, result=str)
        def renderMarkdownHtml(self, text, dark, base_px):
            return native_core.render_markdown_html(text, dark, base_px) or ""

        @Slot(str)
        def openConversationUrl(self, url):
            self.calls.append(("url", url))

        @Slot(str)
        def copy(self, value):
            self.calls.append(("copy", value))

        @Slot(int, result="QVariantMap")
        def displayMessage(self, index):
            return {"role": "assistant", "text": self.values["messageText"]}

    source = '''import QtQuick
import QtQuick.Controls
import "QML_DIRECTORY" as Umeko
ApplicationWindow {
    width: 900; height: 680; visible: true; color: Umeko.Theme.bg
    title: "Conversation link fixture"
    property string earlierText: ""
    function usesRichText(editor) { return editor.textFormat === TextEdit.RichText }
    function linkAtOffset(editor, offset) {
        const r = editor.positionToRectangle(offset)
        return editor.conversationLinkAt(r.x + 1, r.y + r.height / 2)
    }
    function selectionPoint(editor, offset) {
        const r = editor.positionToRectangle(offset)
        return editor.mapToItem(selection, r.x + 1, r.y + r.height / 2)
    }
    Column {
        id: content; x: 42; y: 30; width: 800; spacing: 20
        Text { text: backend.language === "zh" ? "对话中的网址" : "URLs in conversation"
               color: Umeko.Theme.ink; font.pixelSize: 21; font.family: Umeko.Theme.fontFamily }
        Text { text: backend.language === "zh" ? "测试对话" : "Test conversation"
               color: Umeko.Theme.muted; font.pixelSize: 12; font.family: Umeko.Theme.fontFamily }
        Loader {
            width: parent.width
            active: earlierText.length > 0
            sourceComponent: Umeko.MessageBody {
                width: parent.width; messageIndex: 2
                selectionController: selection; text: earlierText
            }
        }
        Umeko.MessageBody {
            objectName: "assistantBody"; width: parent.width; messageIndex: 0
            selectionController: selection; text: backend.messageText
        }
        Umeko.ToolHistory {
            objectName: "history"; width: parent.width; messageIndex: 1
            selectionController: selection; tools: backend.tools
            expansionState: ({expanded: true, details: ({"tool-1": true})})
        }
    }
    Umeko.ChatSelection {
        id: selection; anchors.fill: parent; z: 10
        view: QtObject { property real contentY: 0; function beginBrowsing() {} function scrollBy(delta) {} }
    }
}'''.replace("QML_DIRECTORY", QUrl.fromLocalFile(str(ROOT / "app/qml")).toString())

    class Harness:
        def __init__(self):
            self.temporary = tempfile.TemporaryDirectory(prefix="chat-link-fixture-")
            self.workspace = Path(self.temporary.name).resolve()
            for filename in ("main.py", "README.md", "app.py", "example.com"):
                (self.workspace / filename).write_text("fixture only\n", encoding="utf-8")
            (self.workspace / "src").mkdir()
            (self.workspace / "src" / "app.py").write_text("fixture only\n", encoding="utf-8")
            self.backend = Backend(self.workspace)
            self.engine = QQmlApplicationEngine()
            self.warnings = []
            self.engine.warnings.connect(lambda errors: self.warnings.extend(e.toString() for e in errors))
            self.engine.rootContext().setContextProperty("backend", self.backend)
            self.engine.loadData(source.encode("utf-8"))
            if not self.engine.rootObjects():
                raise AssertionError("\n".join(self.warnings))
            self.window = self.engine.rootObjects()[0]
            settle()

        def find(self, name, parent=None):
            # Repeater delegates belong to a visual parent without necessarily
            # being children of it in QObject's ownership tree. Menus also keep
            # nonvisual action objects, so traverse both kinds of relationship.
            pending, visited = [parent or self.window], set()
            while pending:
                item = pending.pop()
                identity = shiboken6.getCppPointer(item)[0]
                if identity in visited:
                    continue
                visited.add(identity)
                if item.objectName() == name:
                    return item
                pending.extend(item.children())
                if hasattr(item, "childItems"):
                    pending.extend(item.childItems())
                if callable(getattr(item, "contentItem", None)):
                    content_item = item.contentItem()
                    if content_item is not None:
                        pending.append(content_item)
            raise AssertionError("Missing QML object: " + name)

        def prose(self):
            editor = self.find("selectText_0_0")
            if not qml_call(self.window, "usesRichText", editor):
                raise AssertionError("Expected the real Markdown renderer to produce RichText")
            return editor

        @staticmethod
        def document(editor):
            return editor.property("textDocument").textDocument()

        @staticmethod
        def fragments(document):
            block = document.begin()
            while block.isValid():
                iterator = block.begin()
                while not iterator.atEnd():
                    fragment = iterator.fragment()
                    if fragment.isValid():
                        yield fragment
                    iterator += 1
                block = block.next()

        def anchors(self, editor):
            decorator = self.find("conversationLinks", editor)
            wait_until(lambda:not decorator.pending)
            rows = []
            for fragment in self.fragments(self.document(editor)):
                style = fragment.charFormat()
                href = style.anchorHref()
                if href:
                    info = decorator.linkInfo(href)
                    rows.append({"text": fragment.text(), "href": href, "info": info,
                                 "position": fragment.position(), "color": style.foreground().color().name(),
                                 "underline": style.fontUnderline()})
            return rows

        def activate(self, editor, row, button):
            qml_call(editor, "activateConversationLink", row["href"], button, 28, 20)
            settle()

        def close(self):
            self.window.hide()
            shiboken6.delete(self.engine)
            self.temporary.cleanup()

    class RealQmlActions(unittest.TestCase):
        def setUp(self):
            self.h = Harness()
            self.addCleanup(self.h.close)

        def tearDown(self):
            self.assertEqual(self.h.warnings, [], "\n".join(self.h.warnings))

        def shown_conversation(self):
            state = ConversationState(self.h.backend)
            self.addCleanup(state.close)
            self.h.find("chatSelection").setProperty("dataSource", state)
            return state

        def set_conversation_busy(self, state, busy):
            state.busy_value = busy
            state.update([])

        def test_streaming_subagent_scans_once_when_it_finishes(self):
            h = self.h
            state = self.shown_conversation()
            self.set_conversation_busy(state, True)
            url = "https://example.com/new"
            with patch("app.text_links.resolve_spans", wraps=resolve_spans) as scan:
                h.backend.update(messageText="First " + url)
                h.anchors(h.prose())
                h.backend.update(messageText="First " + url + " and more text")
                h.anchors(h.prose())
                self.assertEqual(scan.call_count, 0)

                self.set_conversation_busy(state, False)
                self.assertEqual(h.anchors(h.prose())[0]["info"]["target"], url)
                self.assertEqual(scan.call_count, 1)

        def test_subagent_keeps_earlier_links_while_deferring_new_links(self):
            h = self.h
            state = self.shown_conversation()
            old_url = "https://example.com/earlier"
            h.window.setProperty("earlierText", old_url)
            earlier = h.find("selectText_2_0")
            old_link = h.anchors(earlier)[0]
            self.assertEqual(old_link["info"]["target"], old_url)

            self.set_conversation_busy(state, True)
            h.backend.update(messageText="New reply https://example.com/later")
            self.assertEqual(h.anchors(earlier)[0]["info"]["target"], old_url)
            h.activate(earlier, old_link, Qt.LeftButton)
            self.assertIn(("url", old_url), h.backend.calls)
            self.assertTrue(all(not row["info"] for row in h.anchors(h.prose())))

        def test_idle_subagent_links_work_when_parent_is_busy(self):
            h = self.h
            self.shown_conversation()
            url = "https://example.com/finished"
            h.backend.update(busy=True, messageText="See " + url)
            editor = h.prose()
            links = [row for row in h.anchors(editor) if row["info"]]
            self.assertEqual([row["info"]["target"] for row in links], [url])
            h.activate(editor, links[0], Qt.LeftButton)
            self.assertIn(("url", url), h.backend.calls)

        def test_switch_from_streaming_subagent_to_finished_and_back(self):
            h = self.h
            state = self.shown_conversation()
            streaming_url = "https://example.com/live"
            finished_url = "https://example.com/done"

            def show(key, busy, url):
                state.switch_to(key)
                self.set_conversation_busy(state, busy)
                h.backend.update(messageText="See " + url)
                return [row["info"]["target"] for row in h.anchors(h.prose()) if row["info"]]

            self.assertEqual(show("live", True, streaming_url), [])
            self.assertEqual(show("done", False, finished_url), [finished_url])
            self.assertEqual(show("live", True, streaming_url), [])

        def test_conversation_state_idle_notification_resumes_links(self):
            h = self.h
            state = self.shown_conversation()
            self.set_conversation_busy(state, True)
            url = "https://example.com/conversation"
            h.backend.update(busy=True, messageText="See " + url)
            editor = h.prose()
            self.assertTrue(all(not row["info"] for row in h.anchors(editor)))

            self.set_conversation_busy(state, False)
            targets = [row["info"]["target"] for row in h.anchors(editor) if row["info"]]
            self.assertEqual(targets, [url])

        def test_paths_and_bare_domains_stay_plain_in_replies_and_tool_output(self):
            h = self.h
            values = ("a/b", "1/2", "and/or", "src/app.py:12", r"C:\x\y",
                      "~/notes.md", "main.py", "README.md", "example.com", "app.py")
            plain = " ".join(values)
            web = "http://example.com/http https://example.com/https www.example.org/guide"
            h.backend.update(messageText=plain + "\n\n" + web,
                             tools=[{"id": "tool-1", "name": "read", "state": "done",
                                     "arguments": {}, "result": plain + "\n" + web}])
            for editor in (h.prose(), h.find("toolDetail_tool-1")):
                with self.subTest(editor=editor.objectName()):
                    self.assertTrue(all(value in h.document(editor).toPlainText() for value in values))
                    anchors = h.anchors(editor)
                    # Bare www links use HTTPS in native Markdown and plain tool output.
                    self.assertEqual([row["info"]["target"] for row in anchors], [
                        "http://example.com/http", "https://example.com/https", "https://www.example.org/guide"])
                    self.assertEqual([row["info"]["kind"] for row in anchors], ["url"] * 3)

        def test_assistant_web_inline_code_and_fenced_code(self):
            h = self.h
            h.backend.update(messageText="Visit `www.example.org/inline` and https://example.com/guide.\n\n```text\nmain.py https://example.com/fenced\n```")
            anchors = h.anchors(h.prose())
            self.assertEqual([row["info"]["target"] for row in anchors], [
                "https://www.example.org/inline", "https://example.com/guide"])
            self.assertTrue(all(row["underline"] for row in anchors))
            self.assertTrue(all(row["href"].startswith("umeko-conversation:") for row in anchors))
            code = h.find("codeBlock_1")
            self.assertEqual(h.anchors(code), [])
            self.assertEqual(h.document(code).toPlainText().strip(), "main.py https://example.com/fenced")

        def test_markdown_web_anchors_remain_and_local_unsafe_targets_are_stripped(self):
            h = self.h
            h.backend.update(messageText=("[HTTP](http://example.com/http) [HTTPS](https://example.com/https) "
                "[WWW](https://www.example.org/guide) [Relative](www.example.org/guide) "
                "[Local](src/app.py:12) [File](file:///tmp/readme) "
                "[Unsafe](javascript:alert) [Bare](example.com)"))
            editor = h.prose()
            anchors = h.anchors(editor)
            self.assertEqual([row["info"]["target"] for row in anchors], [
                "http://example.com/http", "https://example.com/https", "https://www.example.org/guide"])
            self.assertEqual([row["text"] for row in anchors], ["HTTP", "HTTPS", "WWW"])
            for label in ("Relative", "Local", "File", "Unsafe", "Bare"):
                self.assertIn(label, h.document(editor).toPlainText())

        def test_left_and_context_web_actions_use_recorders(self):
            h = self.h
            h.backend.update(messageText="main.py https://example.com/guide")
            editor = h.prose()
            url, = h.anchors(editor)
            self.assertEqual(qml_call(h.window, "linkAtOffset", editor, 2), "")
            self.assertEqual(qml_call(h.window, "linkAtOffset", editor, url["position"] + 2), url["href"])
            selection = h.find("chatSelection")

            def route(button, moved=False, modifiers=0):
                point = qml_call(h.window, "selectionPoint", editor, url["position"] + 2)
                self.assertTrue(qml_call(selection, "rememberLink", point.x(), point.y()))
                selection.setProperty("pointerMoved", moved)
                activated = qml_call(selection, "activateLink", point.x(), point.y(), button, modifiers)
                settle()
                return activated

            self.assertFalse(route(1, moved=True))
            self.assertFalse(route(1, modifiers=Qt.ShiftModifier.value))
            self.assertEqual(h.backend.calls, [])
            self.assertTrue(route(1))
            self.assertEqual(h.backend.calls, [("url", "https://example.com/guide")])
            self.assertTrue(route(2))
            menu = h.find("conversationLinkMenu", selection)
            self.assertTrue(menu.property("visible"))
            self.assertTrue(h.find("copyConversationUrl", menu).property("visible"))
            QMetaObject.invokeMethod(h.find("copyConversationUrl", menu), "triggered", Qt.DirectConnection)
            self.assertEqual(h.backend.calls[-1], ("copy", "https://example.com/guide"))

        def test_tool_detail_links_leave_raw_markdown_and_fences_intact(self):
            h = self.h
            result = "Created src/app.py:12\nhttp://example.com/http https://example.com/guide www.example.org\n[Docs](https://example.com/docs)\n```text\nmain.py https://example.com/fenced\n```"
            h.backend.update(tools=[{"id": "tool-1", "name": "read", "state": "done", "arguments": {}, "result": result}])
            editor = h.find("toolDetail_tool-1")
            self.assertEqual(h.document(editor).toPlainText(), "{}\n\n" + result)
            anchors = h.anchors(editor)
            # Tool output is plain text: only the explicit URL inside Markdown
            # syntax becomes an anchor; the label and brackets stay visible.
            self.assertEqual([row["info"]["target"] for row in anchors], [
                "http://example.com/http", "https://example.com/guide", "https://www.example.org",
                "https://example.com/docs"])
            self.assertEqual(anchors[-1]["text"], "https://example.com/docs")
            h.activate(editor, anchors[1], 1)
            self.assertEqual(h.backend.calls, [("url", "https://example.com/guide")])

        def test_streaming_completion_preserves_text_font_and_blocks(self):
            h = self.h
            h.backend.update(busy=True, messageText="Open main.py and `app.py:12` https://example.com/guide")
            editor = h.prose()
            document = h.document(editor)
            def appearance():
                fonts = []
                for position in range(document.characterCount() - 1):
                    cursor = QTextCursor(document)
                    cursor.setPosition(position)
                    cursor.movePosition(QTextCursor.NextCharacter, QTextCursor.KeepAnchor)
                    font = cursor.charFormat().font()
                    fonts.append((font.families(), font.pointSizeF(), font.pixelSize(), font.weight(), font.italic()))
                return document.toPlainText(), document.blockCount(), fonts
            before = appearance()
            # The bare URL gets its conversation anchor after the stream.
            streaming_anchors = h.anchors(editor)
            self.assertTrue(all(not row["info"] for row in streaming_anchors))
            self.assertFalse(any(row["href"].startswith("umeko-conversation:")
                                 for row in streaming_anchors))
            h.backend.update(busy=False)
            self.assertEqual(len(h.anchors(editor)), 1)
            self.assertEqual(appearance(), before)

        def test_theme_updates_link_accent_without_font_size_change(self):
            h = self.h
            h.backend.update(messageText="main.py https://example.com/guide")
            editor = h.prose()
            font_before = editor.property("font").pixelSize()
            h.backend.update(themeStyle={"base": "dark", "colors": {"accent": "#d5a34c"}})
            self.assertEqual({r["color"] for r in h.anchors(editor)}, {"#d5a34c"})
            self.assertEqual(editor.property("font").pixelSize(), font_before)

        def test_selection_keeps_original_text_and_code_copy(self):
            h = self.h
            h.backend.update(messageText="main.py https://example.com/guide\n\n```text\nmain.py\n```")
            editor = h.prose()
            plain = h.document(editor).toPlainText()
            selection = h.find("chatSelection")
            selection.setProperty("anchor", {"row": 0, "block": 0, "offset": 0})
            selection.setProperty("cursor", {"row": 0, "block": 0, "offset": len(plain)})
            qml_call(selection, "refresh")
            self.assertEqual(editor.property("selectedText"), plain)
            link = h.anchors(editor)[0]
            point = qml_call(h.window,'selectionPoint',editor,link['position']+2)
            self.assertTrue(qml_call(selection,'rememberLink',point.x(),point.y()))
            self.assertFalse(qml_call(selection,'activateLink',point.x(),point.y(),Qt.RightButton.value,0))
            self.assertTrue(selection.property('hasSelection'))
            QMetaObject.invokeMethod(h.find("copyCode_1"), "clicked", Qt.DirectConnection)
            self.assertEqual(h.backend.calls[-1][0], "copy")
            self.assertEqual(h.backend.calls[-1][1].strip(), "main.py")

        def test_background_scan_discards_obsolete_text(self):
            from app.text_links import resolve_spans
            h = self.h
            entered, release = threading.Event(), threading.Event()
            threads, gui_progress = [], []
            main_thread = threading.get_ident()
            def slow(text, *args, **kwargs):
                threads.append(threading.get_ident())
                if 'https://example.com/obsolete' in text:
                    entered.set();release.wait(5)
                return resolve_spans(text, *args, **kwargs)
            with patch('app.text_links.resolve_spans',side_effect=slow):
                try:
                    h.backend.update(messageText='https://example.com/obsolete')
                    wait_until(entered.is_set)
                    QTimer.singleShot(0,lambda:gui_progress.append(True))
                    h.backend.update(messageText='https://example.com/final')
                    self.assertTrue(gui_progress)
                finally:
                    release.set()
                anchors=h.anchors(h.prose())
            self.assertEqual([row['info']['target'] for row in anchors],['https://example.com/final'])
            self.assertTrue(threads)
            self.assertNotIn(main_thread,threads)

        def test_existing_links_remain_usable_while_new_reply_streams(self):
            h=self.h
            h.backend.update(messageText='https://example.com/obsolete')
            self.assertEqual(h.anchors(h.prose())[0]['info']['kind'],'url')
            with patch('app.text_links.resolve_spans',side_effect=AssertionError('No scan during generation')):
                h.backend.update(busy=True)
                self.assertEqual(h.anchors(h.prose())[0]['info']['kind'],'url')
                h.backend.update(messageText='https://example.com/streamed')
                self.assertTrue(all(not row['info'] for row in h.anchors(h.prose())))

        def test_unicode_offsets_still_hit_the_decorated_link(self):
            h = self.h
            h.backend.update(messageText='😀 中文 **www.example.org**')
            editor=h.prose();link=h.anchors(editor)[0]
            self.assertEqual(link['position'],len('😀 中文 '.encode('utf-16-le'))//2)
            self.assertEqual(qml_call(h.window,'linkAtOffset',editor,link['position']+2),link['href'])

    class ControllerActions(unittest.TestCase):
        def test_url_only_allows_web_and_never_uses_real_desktop_services(self):
            from app.controller import Controller
            with patch("app.controller.QDesktopServices.openUrl", return_value=True) as opener:
                fake = SimpleNamespace()
                for value, expected in (("http://example.com/guide", "http://example.com/guide"),
                                        ("https://example.com/guide", "https://example.com/guide"),
                                        ("www.example.org", "https://www.example.org")):
                    Controller.openConversationUrl(fake, value)
                    self.assertEqual(opener.call_args.args[0].toString(), expected)
                self.assertEqual(opener.call_count, 3)
                for value in ("file:///tmp/run.exe", "javascript:alert(1)", "data:text/plain,hello",
                              "example.com", "main.py", "src/app.py:12", r"C:\x\y", "~/notes.md"):
                    Controller.openConversationUrl(fake, value)
                self.assertEqual(opener.call_count, 3)

    suite = unittest.TestSuite((unittest.defaultTestLoader.loadTestsFromTestCase(RealQmlActions),
                               unittest.defaultTestLoader.loadTestsFromTestCase(ControllerActions)))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return result.wasSuccessful()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--offscreen-child", action="store_true")
    arguments, remaining = parser.parse_known_args()
    if arguments.offscreen_child:
        raise SystemExit(0 if offscreen_suite() else 1)
    unittest.main(argv=[sys.argv[0], *remaining])
