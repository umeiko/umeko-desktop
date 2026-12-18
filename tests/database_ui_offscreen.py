"""Headless contract checks for the native Database Widget integration.

The real-window acceptance lives on the lab workstation.  These checks keep
the host-side routing and QML hit targets covered in CI without creating a
desktop window on a developer workstation.
"""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["QT_QUICK_BACKEND"] = "software"
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QObject, QPointF, Qt
from PySide6.QtTest import QTest

from app.desktop_plugins import DesktopPlugins


class DatabaseWidgetOffscreenTests(unittest.TestCase):
    def test_manifest_is_a_native_session_page(self):
        manifest = json.loads((ROOT / "umeko-plugins/database/manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["id"], "database")
        self.assertEqual(manifest["lifecycle"], "session")
        self.assertEqual(manifest["page"], "native:database")

    def test_database_resolves_the_requested_chat(self):
        from types import SimpleNamespace
        manager = DesktopPlugins.__new__(DesktopPlugins)
        record = SimpleNamespace(database_enabled=True)
        manager.b = SimpleNamespace(database=SimpleNamespace(sessionEnabled=False,
                                    enabled_for=lambda chat: chat.database_enabled))
        self.assertTrue(manager.session_enabled_for("database", record))

    def test_database_is_exempt_from_worker_cap(self):
        manager = DesktopPlugins.__new__(DesktopPlugins)
        manager.entries = {
            "database": {"builtin": True},
            "web-browser": {"builtin": True},
            "file-tree": {"builtin": True},
        }
        self.assertTrue(manager._native_page("database"))
        self.assertTrue(manager._native_page("web-browser"))
        self.assertFalse(manager._native_page("file-tree"))

    def test_database_native_page_can_open_when_session_switch_is_off(self):
        manager = DesktopPlugins.__new__(DesktopPlugins)
        QObject.__init__(manager)
        manager.closed = False
        manager.entries = {"database": {"builtin": True, "page": "native:database", "name": "Database"}}
        manager._page = ""
        manager._selection = ""
        manager._error = ""
        manager._failed_services = set()
        manager.settings = {"recentPages": {}}
        manager.synchronize = lambda: None
        manager.closePage = lambda: None
        manager.save = lambda: True
        manager.recent_key = lambda: "fixture"
        manager.enabled = lambda _identifier: True
        manager.session_enabled = lambda _identifier: False
        manager._session = {}
        manager.requested.connect(lambda: None)
        self.assertTrue(manager.openPage("database"))
        self.assertEqual(manager._page, "database")

    def test_menu_keeps_database_switch_hit_target_isolated(self):
        menu = (ROOT / "app/qml/DesktopPluginMenu.qml").read_text(encoding="utf-8")
        self.assertIn('entry.databaseEntry ? "databaseSessionSwitch"', menu)
        self.assertIn("onToggled: backend.database.setSessionEnabled(checked)", menu)
        self.assertIn('anchors.right: databaseSwitch.left', menu)
        self.assertIn('backend.config.agent.safeMode', menu)

    def test_database_mode_is_wired_into_web_pane(self):
        pane = (ROOT / "app/qml/WebPane.qml").read_text(encoding="utf-8")
        self.assertIn('mode = "database"', pane)
        self.assertIn('source: active ? "DatabasePane.qml" : ""', pane)
        self.assertIn('pane.mode === "database"', pane)
        self.assertIn('pane.mode === "database" ||', pane)

    def test_database_is_not_exported_as_worker_sdk_example(self):
        script = (ROOT / "scripts/build-desktop-plugin-resources.py").read_text(encoding="utf-8")
        self.assertIn("'database'", script)

    @classmethod
    def _find(cls, name):
        if cls.window is None:
            return None
        pending = [cls.window.contentItem()]
        while pending:
            item = pending.pop()
            if item.objectName() == name:
                return item
            pending.extend(item.childItems())
        return cls.window.findChild(QObject, name)

    @classmethod
    def _wait(cls, predicate, message):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            cls.application.processEvents()
            if predicate():
                return
            QTest.qWait(20)
        raise AssertionError(message)

    @classmethod
    def _click(cls, item, x=None, y=None):
        if x is None:
            point = item.boundingRect().center()
        else:
            height = item.property("height")
            point = QPointF(x, y if y is not None else float(height or 0) / 2)
        QTest.mouseClick(cls.window, Qt.LeftButton, Qt.NoModifier,
                         item.mapToScene(point).toPoint())
        cls.application.processEvents()

    @classmethod
    def _all_text(self, item):
        values = []
        if item is None:
            return values
        try:
            value = item.property("text")
            if value:
                values.append(str(value))
        except (RuntimeError, TypeError):
            pass
        for child in item.childItems():
            values.extend(self._all_text(child))
        return values

    def test_database_routes_and_switch_are_real_qml_offscreen(self):
        from PySide6.QtCore import QUrl
        from PySide6.QtWidgets import QApplication
        from PySide6.QtQml import QQmlApplicationEngine
        from PySide6.QtQuick import QQuickWindow
        from app.controller import Controller
        cls = type(self)
        cls.application = QApplication.instance() or QApplication([])
        self.assertEqual(cls.application.platformName(), "offscreen")
        profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"UMEKO_DATA_DIR": str(profile),
                                                 "PI_CODING_AGENT_DIR": str(profile / "agent")}))
        self.enterContext(patch("app.provider_plugins.BundledProviders.sync", return_value=[]))
        self.enterContext(patch("app.database.SUPPORTED", True))
        b = Controller(ROOT)
        self.addCleanup(b.close)
        engine = QQmlApplicationEngine()
        qml = ROOT / "app/qml"
        engine.addImportPath(str(qml))
        engine.rootContext().setContextProperty("backend", b)
        engine.loadData(b"""import QtQuick
import QtQuick.Controls
ApplicationWindow {
    id: window
    width: 1440; height: 920; visible: true
    DesktopPluginMenu { id: launcher; x: 1180; y: 850 }
    AgentPage { x: 10; y: 10; width: 800 }
    DatabasePane { x: 830; width: 580; height: 760; live: true }
}
""", QUrl.fromLocalFile(str(qml / "DatabaseHarness.qml")))
        self.assertTrue(engine.rootObjects())
        cls.window = engine.rootObjects()[0]
        self.assertIsInstance(cls.window, QQuickWindow)
        self.addCleanup(cls.window.close)
        self._wait(lambda: self._find("openDatabaseSettingsButton"), "Database card")
        self._click(self._find("openDatabaseSettingsButton"))
        self._wait(lambda: self._find("databaseDownloadButton").isVisible(), "onboarding")
        settings = self._find("databaseSettings")
        self.assertEqual(settings.sizeText(203186193), "193.8 MiB")
        self.assertNotIn("database", [p["id"] for p in b.desktopPlugins.sessionPlugins])
        original = b.localCapabilities.paths
        self.enterContext(patch.object(b.localCapabilities, "paths",
            side_effect=lambda key, **kw: {"engine":"rubik.exe", "weights":"bge"} if key.startswith("data-qa-") else original(key, **kw)))
        b.localCapabilities.assetsChanged.emit()
        self._wait(lambda: self._find("databaseDefaultSwitch").isVisible(), "installed")
        self.assertTrue(b.database.sessionEnabled)
        self._click(self._find("desktopPluginMenuButton"))
        self._wait(lambda: self._find("openDesktopPlugin_database"), "native menu row")
        row = self._find("openDesktopPlugin_database")
        switch = next(child for child in row.childItems() if child.objectName() == "databaseSessionSwitch")
        QTest.qWait(450)
        self._click(switch)
        self.assertFalse(b.database.sessionEnabled)
        self.assertTrue(self._find("desktopPluginLauncher").property("popupVisible"))
        self.assertNotEqual(b.desktopPlugins.page.get("id"), "database")
        self._click(row, 32)
        self.assertEqual(b.desktopPlugins.page.get("id"), "database")
        self.assertFalse(b.database.sessionEnabled)
        self._click(self._find("databasePaneSessionSwitch"))
        self.assertTrue(b.database.sessionEnabled)
        pane = self._find("databasePane")
        closed = []
        pane.closed.connect(lambda: closed.append(True))
        self._click(self._find("closeDatabasePaneButton"))
        self.assertEqual(closed, [True])
        self.assertTrue(b.database.sessionEnabled)
        tabs = self._find("databaseTabs")
        self._click(self._find("databaseTab_1"))
        self.assertEqual(tabs.property("currentIndex"), 1)
        self.assertTrue(self._find("databaseTab_1").property("checked"))
        self._click(self._find("databaseTab_0"))
        dialog = pane.findChild(QObject, "databaseDeleteDialog")
        dialog.open()
        QTest.qWait(100)
        self.assertAlmostEqual(dialog.property("x") + dialog.property("width") / 2, cls.window.width() / 2, delta=1)
        self.assertAlmostEqual(dialog.property("y") + dialog.property("height") / 2, cls.window.height() / 2, delta=1)
        dialog.close()
        texts = set(self._all_text(pane))
        expected = {"当前会话", "当前项目", "全局", "SQL 回溯"} if b.language == "zh" else {"Current chat", "Current project", "Global", "SQL Trace"}
        self.assertTrue(expected.issubset(texts), texts)
        sql = 'select 42'
        b.database.handle_event(b._view, dict(type="database_trace", phase="end", id="test", result={"sql": sql}))
        pane.setProperty("tab", 1)
        self._wait(lambda: sql in self._all_text(pane), "SQL trace")
        b.database.copySql(sql)
        self.assertEqual(cls.application.clipboard().text(), sql)
        self.assertEqual(self._find("databaseDeleteConfirmed").property("text"),
                         "Delete source" if b.language == "en" else "删除数据源")
        with patch("app.database.SUPPORTED", False):
            from PySide6.QtQml import QQmlComponent
            component = QQmlComponent(engine, QUrl.fromLocalFile(str(qml / 'DatabaseSettings.qml')))
            unsupported = component.create()
            self.assertFalse(unsupported.property("supported"))
            self.assertFalse(unsupported.findChild(QObject, 'databaseDownloadButton').isVisible())
            unsupported.deleteLater()
        cls.window.close()
        engine.deleteLater()
        cls.application.processEvents()


if __name__ == "__main__":
    unittest.main()
