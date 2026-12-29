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
from types import SimpleNamespace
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
        self.assertEqual(manifest["name"], "数据库")
        self.assertEqual(manifest["lifecycle"], "session")
        self.assertEqual(manifest["page"], "native:database")

    def test_database_resolves_the_requested_chat(self):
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
        manager.b = SimpleNamespace(_view=SimpleNamespace(workbench={"widgets": []}))
        manager.closed = False
        manager.entries = {"database": {"builtin": True, "page": "native:database", "name": "数据库"}}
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
        self.assertFalse(manager.openPage("database"))
        manager.b._view.workbench = None
        self.assertTrue(manager.openPage("database"))
        self.assertEqual(manager._page, "database")

    def test_database_switch_belongs_to_the_pane_only(self):
        menu = (ROOT / "app/qml/DesktopPluginMenu.qml").read_text(encoding="utf-8")
        self.assertNotIn("setSessionEnabled", menu)
        pane = (ROOT / "app/qml/DatabasePane.qml").read_text(encoding="utf-8")
        self.assertIn("DatabaseEngineSwitch", pane)
        switch = (ROOT / "app/qml/DatabaseEngineSwitch.qml").read_text(encoding="utf-8")
        self.assertIn("databasePaneSessionSwitch", switch)
        self.assertIn("!UiSettings.agent.safeMode", switch)

    def test_database_mode_is_wired_into_web_pane(self):
        pane = (ROOT / "app/qml/WebPane.qml").read_text(encoding="utf-8")
        self.assertIn('mode = "database"', pane)
        self.assertIn('backend.database.installed === false ? "DatabaseSetupPane.qml" : "DatabasePane.qml"', pane)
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

    def _create_database_app(self):
        from app.local_capabilities import LocalCapabilities
        from app.storage import Store
        from main import create_application
        import shiboken6

        cls = type(self)
        profile = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))
        self.enterContext(patch.dict(os.environ, {
            "UMEKO_DATA_DIR": str(profile), "UMEKO_LANGUAGE": "zh",
            "PI_CODING_AGENT_DIR": str(profile / "agent"),
        }))
        self.enterContext(patch("app.database.SUPPORTED", True))
        self.enterContext(patch.object(LocalCapabilities, "refresh", lambda self: None))
        store = Store()
        store.data["desktop"]["soundVolume"] = 0
        store.data["agent"]["agentDir"] = str(profile / "agent")
        store.save()
        cls.application, engine, b = create_application()
        self.addCleanup(shiboken6.delete, engine)
        self.addCleanup(b.close)
        self.assertEqual(cls.application.platformName(), "offscreen")
        cls.window = window = engine.rootObjects()[0]
        window.resize(1440, 920)
        warnings = []
        engine.warnings.connect(lambda errors: warnings.extend(e.toString() for e in errors))
        manager = b.localCapabilities
        manager._platform = "windows-x64"
        manager._rows = {key: dict(id=key, capability="data-qa", names=[key, key],
                                  state="missing", version="1", kind="engines",
                                  source={"bytes": 1000}, paths={}, removable=False)
                         for key in ("data-qa-engine", "data-qa-bge-base-zh")}
        manager.changed.emit()
        return b, profile, manager, warnings

    def test_database_routes_and_switch_are_real_qml_offscreen(self):
        from PySide6.QtQml import QQmlExpression, QQmlEngine
        b, profile, manager, warnings = self._create_database_app()
        window = self.window
        window.settings(0)
        QTest.qWait(550)
        self._click(self._find("settingsTab_15"))
        self._wait(lambda: self._find("databaseDownloadButton"), "onboarding")
        self.assertEqual(window.property("settingsTab"), 15)
        title = self._find("workspacePageTitle")
        self.assertEqual(title.property("text"), "数据库")
        b.setLanguage("en")
        self._wait(lambda: title.property("text") == "Database", "English database title")
        expr = QQmlExpression(QQmlEngine.contextForObject(title), title,
                              'I18n.t("sales.xls：数据库支持 .xlsx、.xls 和 .csv 文件。")')
        self.assertEqual(expr.evaluate()[0], "sales.xls: Database supports .xlsx, .xls, and .csv files.")
        expr.setExpression('I18n.t("sales.xls：本地组件库正在迁移或清理，请稍后再试。")')
        self.assertEqual(expr.evaluate()[0],
                         "sales.xls: Local capabilities are being moved or removed. Please try again shortly.")
        b.setLanguage("zh")
        self.assertNotIn("database", [p["id"] for p in b.desktopPlugins.sessionPlugins])
        self.assertNotIn("database", [p["id"] for p in b.desktopPlugins.rows])
        window.settings(0)
        self._find("settingsPage").openDatabaseSettings()
        self.assertEqual(window.property("settingsTab"), 15)
        for term in ("Database", "Excel"):
            window.settings(0)
            QTest.qWait(150)
            search = self._find("globalSettingsSearch")
            search.forceActiveFocus()
            for letter in term:
                QTest.keyClick(window, getattr(Qt, "Key_" + letter.upper()))
            self._wait(lambda: self._find("settingsSearchResult_database"), term)
            QTest.keyClick(window, Qt.Key_Return)
            self._wait(lambda: window.property("settingsTab") == 15, term)
        settings = self._find("databaseSettings")
        def preview(name):
            if output := os.environ.get("UMEKO_DATABASE_PREVIEWS"):
                QTest.qWait(400)
                self.assertTrue(window.grabWindow().save(str(Path(output) / (name + ".png"))))

        if os.environ.get("UMEKO_DATABASE_PREVIEWS"):
            for language in ("en", "zh"):
                b.setLanguage(language)
                for theme in ("dark", "light"):
                    b.setTheme(theme)
                    preview(f"database-{language}-{theme}")
        settings.openManager()
        QTest.qWait(650)
        dialog = window.findChild(QObject, "localCapabilitiesDialog")
        self.assertEqual(dialog.property("packageId"), "data-qa")
        self.assertEqual(self._find("localCapabilityBrowser").property("category"), "documents")
        for name in ("downloadLocalCapabilityPackage", "dataQaImport"):
            self.assertTrue(self._find(name).isVisible())
        manager._download_active = "data-qa"
        manager.downloadsChanged.emit()
        self.assertTrue(self._find("dataQaPause").isVisible())
        manager._download_active = ""
        manager.downloadsChanged.emit()
        self._click(self._find("backLocalCapabilityPackages"))
        self.assertTrue(self._find("localCapabilityPackage_data-qa").isVisible())
        preview("documents")
        dialog.close()
        QTest.qWait(450)

        original = manager.paths
        self.enterContext(patch.object(manager, "paths", side_effect=lambda key, **kw:
            {"engine": "fixture", "weights": "fixture"} if key.startswith("data-qa-") else original(key, **kw)))
        for row in manager._rows.values():
            row["state"] = "installed"
        manager.changed.emit()
        manager.assetsChanged.emit()
        self._wait(lambda: self._find("databaseDefaultSwitch").isVisible(), "installed")
        self.assertEqual(self._find("databaseOpenLibrary").property("text"), "打开侧栏")
        for old in ("databaseQuickStart", "databaseGlobalDropArea",
                    "databaseProjectSelector", "databaseSettingsDropArea", "databaseSettingsProjectDropArea",
                    "databaseProjectAddButton", "databaseGlobalAddButton", "databaseMaterialMenu"):
            self.assertIsNone(settings.findChild(QObject, old), old)
        local = str(profile / "local")
        b.store.data["projects"] = [{"id": "local", "name": "Local", "path": local}]
        with patch.object(b.database, "_remote_workspace", side_effect=lambda path: path != local):
            b.database.changed.emit()
            b.workspaceChanged.emit()
            self.assertEqual(b.database.workspaceScopeId, "")
            self.assertNotIn("database", [p["id"] for p in b.desktopPlugins.sessionPlugins])
        b.database.changed.emit()
        b.workspaceChanged.emit()
        active = b.database.projects[0]
        self.assertEqual(active["id"], b.database.workspaceScopeId)
        toggle = self._find("databaseDefaultSwitch")
        QTest.qWait(450)
        self.assertTrue(toggle.property("checked"))
        self._click(toggle)
        self.assertFalse(b.database.defaultEnabled)
        self._click(toggle)
        home = b.database.daemon.home
        home.mkdir(parents=True, exist_ok=True)
        scopes = {
            "global": [{"source_id": "sales", "name": "sales.xlsx", "state": "ready",
                        "starters": ["销售总额是多少？", "销量最高的是？", "按月汇总"],
                        "tables": [{"name": "Sales", "row_count": 120, "columns": [{"name": "total", "type": "REAL"}]}]}],
            active["id"]: [{"source_id": "orders", "name": "orders.csv", "state": "learning", "progress": 0.45}],
        }
        (home / "bridge.json").write_text(json.dumps({"scopes": scopes}), encoding="utf-8")
        b.database.sourcesChanged.emit()
        b.database.changed.emit()

        def inside(parent, item):
            left = item.mapToItem(parent, QPointF(0, 0)).x()
            self.assertGreaterEqual(left, -0.5)
            self.assertLessEqual(left + item.width(), parent.width() + 0.5)

        self.assertNotIn("sales.xlsx", self._all_text(settings))
        self.assertNotIn("orders.csv", self._all_text(settings))
        loader = self._find("databaseTabLoader")
        normal_width = loader.width()
        b.setLanguage("en")
        loader.setWidth(350)
        QTest.qWait(400)
        self.assertAlmostEqual(settings.width(), 350, delta=1)
        for name in ("databaseDefaultSwitch", "databaseManageComponents", "databaseOpenLibrary", "databaseEngineStatus"):
            control = self._find(name)
            self.assertTrue(control.isVisible(), name)
            inside(settings, control)
        loader.setWidth(normal_width)
        b.setLanguage("zh")
        QTest.qWait(350)
        preview("database-zh-installed-settings")
        prompt = self._find("promptInput")
        prompt.setProperty("text", "existing draft")
        self._click(self._find("databaseOpenLibrary"))
        self._wait(lambda: self._find("databasePaneSessionSwitch"), "settings to library")
        self.assertEqual(window.property("page"), "chat")
        self.assertEqual(prompt.property("text"), "existing draft")
        QTest.qWait(450)
        self._click(self._find("closeDatabasePaneButton"))
        self._wait(lambda: b.desktopPlugins.page.get("id") != "database", "dismiss after guide")
        QTest.qWait(450)
        self.assertTrue(b.database.sessionEnabled)
        self._click(self._find("desktopPluginMenuButton"))
        self._wait(lambda: self._find("openDesktopPlugin_database"), "native menu row")
        row = self._find("openDesktopPlugin_database")
        QTest.qWait(450)
        from tests.database_chips_offscreen import check_database_chips
        row = check_database_chips(self, b, row)
        # The entire menu row now toggles the pane, even where the switch used to be.
        self._click(row, row.width() - 24)
        self.assertEqual(b.desktopPlugins.page.get("id"), "database")
        self.assertTrue(b.database.sessionEnabled)
        self._wait(lambda: self._find("databasePaneSessionSwitch"), "pane")
        QTest.qWait(450)
        self.assertEqual(self._find("databaseEngineLabel").property("text"), "启用Rubik引擎")
        self._click(self._find("databasePaneSessionSwitch"))
        self.assertFalse(b.database.sessionEnabled)
        self.assertEqual(b.desktopPlugins.page.get("id"), "database")
        self._click(self._find("databasePaneSessionSwitch"))
        self.assertTrue(b.database.sessionEnabled)
        pane = self._find("databasePane")
        from tests.database_chips_offscreen import _find_descendant
        tools = b.desktopPlugins.widget_tools
        self.assertIn("widget_database", [t["name"] for t in tools.active(b._view)])
        docs = b.desktopPlugins.bridge.execute("widgets.docs", {"id": "database"}, b._view, None)
        self.assertIn("widget_database", docs["directTools"])
        def use_tool(**args):
            results = []
            err = tools.call(b._view, {"name": "widget_database", "arguments": args}, results.append)
            self.assertIsNone(err, err)
            self._wait(lambda: results, str(args))
            self.assertTrue(results[0]["ok"], results)
            return results[0]["result"]
        listing = use_tool(action="library")
        self.assertEqual({r["id"] for r in listing["items"]}, {"sales", "orders"})
        use_tool(action="show", section="history")
        self.assertEqual(pane.property("tab"), 1)
        use_tool(action="show", section="library")
        self.assertEqual(pane.property("tab"), 0)
        self._wait(lambda: self._find("databaseLibrary_global_table_sales"), "compact source list")
        ready = self._find("databaseLibrary_global_table_sales")
        self.assertLessEqual(ready.height(), 32)
        learning = self._find("databaseLibrary_project_table_orders")
        self.assertIn("学习中 45%", self._all_text(learning))
        self.assertIn("sales.xlsx", self._all_text(ready))
        self.assertTrue(self._find("databaseGlobalAddButton").isEnabled())

        def context():
            QTest.mouseClick(window, Qt.RightButton, Qt.NoModifier, ready.mapToScene(ready.boundingRect().center()).toPoint())
            menu = self._find("databaseSourceMenu")
            self._wait(lambda: menu.property("opened"), "global source menu")
            for name in ("databaseMenuRebuild", "databaseMenuDelete"):
                action = self._find(name)
                self.assertTrue(action.isVisible())
                self.assertGreaterEqual(action.width() + 0.5, action.implicitWidth())
            self.assertGreaterEqual(menu.property("width"), menu.property("widestAction") + 12)
            return menu

        with patch.object(b.database, "rebuildSource") as rebuild:
            menu = context()
            self._click(self._find("databaseMenuRebuild"))
            rebuild.assert_called_once_with("sales", "global", "global")
        self._wait(lambda: not menu.property("visible"), "menu closed")
        context()
        self._click(self._find("databaseMenuDelete"))
        popup = self._find("databaseDeleteDialog")
        self._wait(lambda: popup.property("opened") and not popup.property("animating"), "popup")
        self.assertAlmostEqual(popup.property("x") + popup.property("width") / 2, window.width() / 2, delta=1)
        self.assertAlmostEqual(popup.property("y") + popup.property("height") / 2, window.height() / 2, delta=1)
        preview("database-zh-delete-popup")
        with patch.object(b.database, "deleteSource") as delete:
            self._click(popup.findChild(QObject, "databaseDeleteConfirmed"))
            delete.assert_called_once_with("sales", "global", "global")
        QTest.qWait(400)
        self.assertIsNone(_find_descendant(pane, "databaseStarter_0"))
        self.assertNotIn("查看表结构", self._all_text(pane))
        with patch.object(b.database, "previewSource", return_value={}) as show, patch.object(b, "_send") as send:
            self._click(ready)
            show.assert_called_once_with("global", "global", "table", "sales")
            send.assert_not_called()
        self.assertTrue({"当前会话", "当前项目", "全局", "资料库", "查询记录"}.issubset(self._all_text(pane)))
        self._click(self._find("databaseTab_1"))
        for status, token in (("failed", "danger"), ("ok", "accent")):
            b.database.handle_event(b._view, dict(type="database_trace", phase="end", id=status,
                                                result={"sql": "SELECT region, SUM(amount) FROM sales GROUP BY region",
                                                        "row_count": 3, "duration_ms": 1568,
                                                        "csv_path": str(profile / "sales.csv"),
                                                        "status": status}))
            self._wait(lambda: self._find("databaseBadge_" + status), status)
            badge = self._find("databaseBadge_" + status)
            expression = QQmlExpression(QQmlEngine.contextForObject(badge), badge, "Theme." + token)
            self.assertEqual(badge.property("color"), expression.evaluate()[0])
        trace_list = self._find("databaseTraceList")

        def open_trace(run_id):
            self._wait(lambda: self._find("databaseTraceRow_" + run_id), "query list row " + run_id)
            row = self._find("databaseTraceRow_" + run_id)
            self.assertTrue(trace_list.isVisible())
            self.assertLess(row.height(), 80)
            self.assertIsNone(self._find("databaseTraceMeta"))
            self.assertIsNone(self._find("databaseProposalCard"))
            self._click(row)
            self._wait(lambda: self._find("databaseTraceCard_" + run_id), "query detail " + run_id)
            self.assertFalse(trace_list.isVisible())
            return self._find("databaseTraceCard_" + run_id)

        def back_to_log():
            self._click(self._find("databaseTraceBack"))
            self._wait(lambda: trace_list.isVisible() and not self._find("databaseTraceBack"), "back to log")

        # A document detail shows citations without SQL controls.
        b.database.handle_event(b._view, dict(
            type="database_trace", phase="end", id="pure-doc",
            result={"status": "ok", "mode": "documents",
                    "answer_preview": "退货规则要求保留原始凭证。",
                    "used_sources": [{"name": "退货规则.docx"}, {"name": "财务政策.pdf"}],
                    "citations": [{"title": "退货规则", "display_name": "退货规则.docx",
                                   "path": "/tmp/doc_1.docx", "quote": "原始凭证须保留。",
                                   "verbatim": True, "page_start": 2, "accessible": True},
                                  {"title": "财务政策", "display_name": "财务政策.pdf",
                                   "path": "/tmp/doc_2.pdf", "quote": "报销周期为 15 日。",
                                   "verbatim": True, "page_start": 3, "accessible": True}],
                    "applied_rules": [{"title": "退货规则", "scope": "project"}]}))
        pure_card = open_trace("pure-doc")
        pure_visible_texts = []
        stack = [pure_card]
        while stack:
            node = stack.pop()
            if node.isVisible():
                txt = node.property("text")
                if isinstance(txt, str) and txt:
                    pure_visible_texts.append(txt)
                stack.extend(node.childItems())
        self.assertTrue(any("退货规则.docx" in value for value in pure_visible_texts))
        self.assertTrue(any("第 3 页" in value for value in pure_visible_texts), pure_visible_texts)
        self.assertFalse(any("第 2 页" in value for value in pure_visible_texts), pure_visible_texts)
        pure_meta = pure_card.findChild(QObject, "databaseTraceMeta")
        pure_actions = pure_card.findChild(QObject, "databaseTraceActions")
        self.assertFalse(pure_meta.isVisible())
        self.assertFalse(pure_actions.isVisible())
        back_to_log()
        b.database.handle_event(b._view, dict(
            type="database_trace", phase="end", id="proposal-doc",
            result={"status": "ok", "mode": "documents",
                    "answer_preview": "建议补充这条规则。",
                    "rule_proposal": {"desc": "统计收入时排除已退款订单。",
                                      "triggers": ["收入", "退款"]}}))
        proposal_detail = open_trace("proposal-doc")
        self.assertIsNone(_find_descendant(proposal_detail, "databaseProposalCard"))
        back_to_log()
        b.database.handle_event(b._view, dict(
            type="database_trace", phase="end", id="mixed", timestamp=2000000000000,
            result=dict(mode="mixed", sql="SELECT 1", row_count=1, csv_path=str(profile / "sales.csv"),
                        citations=[dict(display_name="notes.md", quote="one", accessible=False)],
                        rule_proposal=dict(desc="按销售额降序排列。", triggers=["排序"]),
                        status="success")))
        mixed_card = open_trace("mixed")
        find_in = _find_descendant
        self.assertIsNone(find_in(mixed_card, "databaseProposalCard"))
        self.assertTrue(find_in(mixed_card, "databaseTraceActions").isVisible())
        # Narrow English Query log card must never overlap row/duration meta with action buttons.
        prev_w = window.width()
        b.setLanguage("en")
        window.setWidth(1060)
        QTest.qWait(350)
        pane.setWidth(350)
        self.application.processEvents()
        self.assertAlmostEqual(pane.width(), 350, delta=0.5)
        def visible_trace_child(name):
            stack = [window.contentItem()]
            while stack:
                item = stack.pop()
                if item.objectName() == name and item.isVisible():
                    return item
                stack.extend(item.childItems())
            return None
        self._wait(lambda: visible_trace_child("databaseTraceMeta") is not None and
                   visible_trace_child("databaseTraceActions") is not None, "narrow trace card")
        meta = visible_trace_child("databaseTraceMeta")
        actions = visible_trace_child("databaseTraceActions")
        self.assertTrue(meta.isVisible() and actions.isVisible())
        card_frame = meta.parentItem().parentItem()
        meta_rect = meta.mapRectToItem(card_frame, meta.boundingRect())
        actions_rect = actions.mapRectToItem(card_frame, actions.boundingRect())
        self.assertLessEqual(meta_rect.bottom(), actions_rect.top() + 0.5)
        action_buttons = [b_item for name in ("databaseTraceCopySql", "databaseTraceOpenCsv", "databaseTraceOpenFolder")
                          for b_item in [_find_descendant(actions, name)] if b_item and b_item.isVisible()]
        self.assertEqual(len(action_buttons), 3)
        rects = [btn.mapRectToItem(card_frame, btn.boundingRect()) for btn in action_buttons]
        for btn, rect in zip(action_buttons, rects):
            inside(card_frame, btn)
            self.assertGreaterEqual(btn.width() + 0.5, btn.implicitWidth())
            self.assertLessEqual(meta_rect.bottom(), rect.top() + 0.5)
        for i in range(len(rects)):
            for j in range(i + 1, len(rects)):
                self.assertFalse(rects[i].intersects(rects[j]))
        # Exercise the available actions on the mixed query detail.
        for width in (320, 350, 420):
            pane.setWidth(width)
            QTest.qWait(80)
            mixed_card = self._find("databaseTraceCard_mixed")
            section = find_in(mixed_card, "databaseTraceActions")
            bounds = []
            for suffix in ("CopySql", "OpenCsv", "OpenFolder"):
                button = find_in(section, "databaseTrace" + suffix)
                self.assertTrue(button.isVisible())
                inside(section, button)
                inside(mixed_card, button)
                rect = button.mapRectToItem(mixed_card, button.boundingRect())
                self.assertFalse(any(rect.intersects(other) for other in bounds), (width, rect, bounds))
                bounds.append(rect)

        # Navigation and incoming results must keep the selected query.
        b.database.changed.emit()
        self.application.processEvents()
        self.assertIs(self._find("databaseTraceCard_mixed"), mixed_card)
        previous = trace_list.property("count")
        b.database._merge(b._view, [dict(run_id=f"older-{i}", timestamp=1000000000000 + i,
                                       status="success", sql="SELECT 1") for i in range(100)])
        self._wait(lambda: trace_list.property("count") == previous + 100, "history delivery")
        self.assertIs(self._find("databaseTraceCard_mixed"), mixed_card)
        back_to_log()
        trace_list.positionViewAtEnd()
        self._wait(lambda: self._find("databaseTraceRow_older-0"), "last row")
        QTest.qWait(100)
        scroll_y = trace_list.property("contentY")
        self.assertGreater(scroll_y, 0)
        open_trace("older-0")
        back_to_log()
        self.assertAlmostEqual(trace_list.property("contentY"), scroll_y, delta=1)
        trace_list.positionViewAtBeginning()
        self._wait(lambda: self._find("databaseTraceRow_mixed"), "first row")
        mixed_card = open_trace("mixed")
        self.assertIsNone(find_in(mixed_card, "databaseProposalCard"))
        back_to_log()
        previous = trace_list.property("count")
        self._click(self._find("databaseClearHistory"))
        QTest.qWait(420)
        self._click(self._find("databaseClearCancel"))
        QTest.qWait(420)
        self.assertEqual(trace_list.property("count"), previous)
        self._click(self._find("databaseClearHistory"))
        QTest.qWait(420)
        self._click(self._find("databaseClearConfirm"))
        self._wait(lambda: trace_list.property("count") == 0, "history cleared")
        self.assertTrue(self._find("databaseLibrary_global_table_sales"))
        b.setLanguage("zh")
        window.setWidth(prev_w)
        QTest.qWait(250)
        self.assertTrue(b.database.sessionEnabled)
        self.assertTrue(b.database.firstQuerySucceeded)
        previous = prompt.property("text")
        self._click(self._find("databasePaneSettingsButton"))
        self._wait(lambda: self._find("databaseOpenLibrary"), "database settings from history")
        QTest.qWait(350)
        self.assertIsNone(self._find("databaseQuickStart"))
        self._click(self._find("databaseOpenLibrary"))
        self._wait(lambda: window.property("page") == "chat" and
                   b.desktopPlugins.page.get("id") == "database" and self._find("databasePane").property("tab") == 0,
                   "settings returns to library")
        self.assertEqual(prompt.property("text"), previous)
        self.assertIsNone(b._view.staged_starter)
        # Exercise the three real document menu actions on the same composer.
        doc = profile / "reference.md"
        doc.write_text("参考文档内容", encoding="utf8")
        (profile / "capabilities.json").write_text(json.dumps(dict(
            bridge_version="0.4.0", protocol_version=4, capabilities=["documents_v1"])))
        with patch.object(manager, "paths", side_effect=lambda key, **kw: dict(engine=str(profile / "rubik.exe"), weights="fixture") if key.startswith("data-qa-") else original(key, **kw)), \
                patch.object(b.database, "_knowledge_preflight") as preflight:
            manager.assetsChanged.emit()
            attachment = dict(id="reference", kind="file", path=str(doc), name=doc.name, databaseUsage="ordinary")
            b._view.attachments = [attachment]
            b.attachmentsChanged.emit()
            QTest.qWait(400)
            chips = self._find("composerAttachments")
            actions = {"ordinary": "useOrdinaryAttachment", "turn_ref": "useTurnReferenceAttachment",
                       "library": "useLibraryDocumentAttachment"}
            for usage in ("turn_ref", "library", "ordinary"):
                name = actions[usage]
                button = _find_descendant(chips, "databaseAttachmentUsageButton")
                icon = _find_descendant(chips, "databaseAttachmentIcon")
                self.assertEqual(icon.isVisible(), attachment["databaseUsage"] != "ordinary")
                self._click(button)
                QTest.qWait(350)
                self.assertTrue(self._find(actions[attachment["databaseUsage"]]).property("checked"))
                action = self._find(name)
                self.assertTrue(action.isVisible() and action.isEnabled(), name)
                self._click(action)
                QTest.qWait(330)
                self.assertEqual(attachment["databaseUsage"], usage)
            self.assertEqual(preflight.call_count, 2)
            # The user can still undo an explicitly indexed attachment after
            # turning off the database. No reindexing is needed for this.
            self.assertTrue(b.setAttachmentDatabaseUsage("reference", "turn_ref"))
            b.database.setSessionEnabled(False)
            QTest.qWait(200)
            button = _find_descendant(chips, "databaseAttachmentUsageButton")
            self.assertTrue(button.isVisible())
            self._click(button)
            QTest.qWait(300)
            self.assertFalse(self._find("useLibraryDocumentAttachment").isEnabled())
            self._click(self._find("useOrdinaryAttachment"))
            self.assertEqual(attachment["databaseUsage"], "ordinary")
            self.assertEqual(preflight.call_count, 3)
        self.assertFalse(warnings, warnings)


if __name__ == "__main__":
    unittest.main()
