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
        self.assertEqual(manifest["name"], "数据库")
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
        manager.b = None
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
        self.assertEqual(self._find("databaseQuickStartPrimary").property("text"), "添加表格")
        local = str(profile / "local")
        b.store.data["projects"] = [{"id": "local", "name": "Local", "path": local}]
        with patch.object(b.database, "_remote_workspace", side_effect=lambda path: path != local):
            b.database.changed.emit()
            b.workspaceChanged.emit()
            self.assertEqual(b.database.workspaceScopeId, "")
            self.assertNotIn("database", [p["id"] for p in b.desktopPlugins.sessionPlugins])
            self.assertEqual(settings.property("projectId"), b.database.projects[0]["id"])
            self.assertEqual(self._find("databaseProjectSelector").property("currentIndex"), 0)
        b.database.changed.emit()
        b.workspaceChanged.emit()
        active, second = b.database.projects
        self.assertEqual(active["id"], b.database.workspaceScopeId)
        picker = self._find("databaseProjectSelector")
        picker.forceActiveFocus()
        QTest.keyClick(window, Qt.Key_Down)
        self.assertEqual(settings.property("projectId"), second["id"])
        b.database.changed.emit()
        self.assertEqual(settings.property("projectId"), second["id"])
        self.assertEqual(picker.property("currentIndex"), 1)
        b.workspaceChanged.emit()
        self.assertEqual(settings.property("projectId"), active["id"])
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

        def source_cards(container):
            def find_card(name):
                stack = [container]
                while stack:
                    item = stack.pop()
                    if item.objectName() == name:
                        return item
                    stack.extend(item.childItems())
                self.fail(name)

            QTest.qWait(350)
            ready = find_card("databaseSource_global_sales")
            learning = find_card("databaseSource_project_orders")
            self.assertTrue(ready.isVisible() and learning.isVisible())
            self.assertTrue({"sales.xlsx", "已就绪"}.issubset(self._all_text(ready)))
            self.assertTrue({"orders.csv", "学习中 45%"}.issubset(self._all_text(learning)))
            progress = learning.findChild(QObject, "databaseSourceProgress")
            self.assertTrue(progress.isVisible() and progress.width() > 0)
            self.assertAlmostEqual(progress.property("value"), 0.45)
            return ready

        def inside(parent, item):
            left = item.mapToItem(parent, QPointF(0, 0)).x()
            self.assertGreaterEqual(left, -0.5)
            self.assertLessEqual(left + item.width(), parent.width() + 0.5)

        def reveal(item):
            ancestor = item.parentItem()
            while ancestor:
                if ancestor.property("contentY") is not None:
                    y = item.mapToItem(ancestor, QPointF(0, 0)).y() + ancestor.property("contentY")
                    limit = ancestor.property("contentHeight") - ancestor.height()
                    ancestor.setProperty("contentY", max(0, min(limit, y - ancestor.height() / 2)))
                    QTest.qWait(100)
                    break
                ancestor = ancestor.parentItem()

        card = source_cards(settings)
        self.assertIn("用自己的表格回答问题", self._all_text(settings))
        self.assertIn("试试这样问", self._all_text(card))
        self.assertIn("销售总额是多少？", self._all_text(card))
        self.assertNotIn("按月汇总", self._all_text(card))
        loader = self._find("databaseTabLoader")
        normal_width = loader.width()
        b.setLanguage("en")
        loader.setWidth(350)
        QTest.qWait(400)
        self.assertAlmostEqual(settings.width(), 350, delta=1)
        inside(settings, picker)
        add = self._find("databaseProjectAddButton")
        for scope in ("Global", "Project"):
            heading = self._find(f"database{scope}Heading")
            button = self._find(f"database{scope}AddButton")
            self.assertEqual(heading.property("text"), f"{scope} data sources")
            self.assertEqual(button.property("text"), "Add spreadsheet")
            for control in (heading, button):
                self.assertTrue(control.isVisible())
                inside(settings, control)
                self.assertGreaterEqual(control.width() + 0.5, control.implicitWidth())
        self.assertFalse(picker.mapRectToItem(settings, picker.boundingRect()).intersects(
            add.mapRectToItem(settings, add.boundingRect())))
        more = card.findChild(QObject, "databaseRowMore")
        self.assertTrue(more.isVisible())
        inside(card, more)
        self.assertFalse(card.findChild(QObject, "databaseRowDelete").isVisible())
        reveal(more)
        self._click(more)
        menu = card.findChild(QObject, "databaseRowMoreMenu")
        self._wait(lambda: menu.property("opened"), "source overflow menu")
        for action_name in ("databaseMenuRebuild", "databaseMenuDelete"):
            action = self._find(action_name)
            self.assertTrue(action.isVisible())
            self.assertGreaterEqual(action.width() + 0.5, action.implicitWidth())
        self.assertGreaterEqual(menu.property("width"), menu.property("widestAction") + 12)
        menu.close()
        loader.setWidth(normal_width)
        b.setLanguage("zh")
        QTest.qWait(350)
        reveal(card)
        preview("database-zh-installed-sources")
        with patch.object(b.database, "rebuildSource") as rebuild:
            self._click(card.findChild(QObject, "databaseRowRebuild"))
            rebuild.assert_called_once_with("sales", "global", "global")
        self._click(card.findChild(QObject, "databaseRowDelete"))
        popup = next(p for p in settings.findChildren(QObject, "databaseDeleteDialog") if p.property("visible"))
        self._wait(lambda: popup.property("opened") and not popup.property("animating"), "popup")
        self.assertAlmostEqual(popup.property("x") + popup.property("width") / 2, window.width() / 2, delta=1)
        self.assertAlmostEqual(popup.property("y") + popup.property("height") / 2, window.height() / 2, delta=1)
        preview("database-zh-delete-popup")
        with patch.object(b.database, "deleteSource") as delete:
            self._click(popup.findChild(QObject, "databaseDeleteConfirmed"))
            delete.assert_called_once_with("sales", "global", "global")
        QTest.qWait(400)
        prompt = self._find("promptInput")
        prompt.setProperty("text", "existing draft")
        chat = self._find("databaseQuickStartPrimary")
        self.assertEqual(chat.property("text"), "去对话提问")
        reveal(chat)
        self._click(chat)
        self._wait(lambda: self._find("databasePaneSessionSwitch"), "guide to chat")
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
        switch = next(child for child in row.childItems() if child.objectName() == "databaseSessionSwitch")
        QTest.qWait(450)
        from tests.database_chips_offscreen import check_database_chips
        row, switch = check_database_chips(self, b, row, switch)
        self._click(switch)
        self.assertFalse(b.database.sessionEnabled)
        self.assertTrue(self._find("desktopPluginLauncher").property("popupVisible"))
        self.assertNotEqual(b.desktopPlugins.page.get("id"), "database")
        self._click(row, 32)
        self.assertEqual(b.desktopPlugins.page.get("id"), "database")
        self.assertFalse(b.database.sessionEnabled)
        self._wait(lambda: self._find("databasePaneSessionSwitch"), "pane")
        QTest.qWait(450)
        self._click(self._find("databasePaneSessionSwitch"))
        self.assertTrue(b.database.sessionEnabled)
        pane = self._find("databasePane")
        ready = source_cards(pane)
        from tests.database_chips_offscreen import _find_descendant
        starter = _find_descendant(ready, "databaseStarter_0")
        reveal(starter)
        with patch.object(b, "_send") as send:
            self._click(starter)
            self._wait(lambda: prompt.property("text") == "销售总额是多少？", "starter fills composer")
            self.assertEqual(b._view.staged_starter, ("销售总额是多少？", "sales", "global"))
            self.assertTrue(prompt.hasActiveFocus())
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
        # v0.4 history cards keep document evidence while suppressing SQL-only
        # controls for a pure-document answer.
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
        self._wait(lambda: self._find("databaseTraceCard_pure-doc"), "pure document history card")
        pure_card = self._find("databaseTraceCard_pure-doc")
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
        b.database.handle_event(b._view, dict(
            type="database_trace", phase="end", id="proposal-doc",
            result={"status": "ok", "mode": "documents",
                    "answer_preview": "建议补充这条规则。",
                    "rule_proposal": {"desc": "统计收入时排除已退款订单。",
                                      "triggers": ["收入", "退款"]}}))
        def visible_proposal():
            stack = [window.contentItem()]
            while stack:
                item = stack.pop()
                if item.objectName() == "databaseProposalCard" and item.isVisible():
                    return item
                stack.extend(item.childItems())
            return None
        self._wait(lambda: visible_proposal() is not None, "proposal card")
        proposal = visible_proposal()
        self.assertTrue(proposal.isVisible())
        self.assertTrue(proposal.findChild(QObject, "databaseProposalAccept").isVisible())
        self.assertTrue(proposal.findChild(QObject, "databaseProposalDismiss").isVisible())
        b.database.handle_event(b._view, dict(
            type="database_trace", phase="end", id="mixed", timestamp=2000000000000,
            result=dict(mode="mixed", sql="SELECT 1", row_count=1, csv_path=str(profile / "sales.csv"),
                        citations=[dict(display_name="notes.md", quote="one", accessible=False)],
                        rule_proposal=dict(desc="按销售额降序排列。", triggers=["排序"]),
                        status="success")))
        self._wait(lambda: self._find("databaseTraceCard_mixed"), "mixed history")
        mixed_card = self._find("databaseTraceCard_mixed")
        def find_in(root_item, name):
            stack = [root_item]
            while stack:
                node = stack.pop()
                if node.objectName() == name:
                    return node
                stack.extend(node.childItems())
            return None
        self._wait(lambda: find_in(mixed_card, "databaseProposalCard") is not None, "mixed proposal card")
        mixed_actions = find_in(mixed_card, "databaseTraceActions")
        mixed_proposal = find_in(mixed_card, "databaseProposalCard")
        self.assertIsNotNone(mixed_actions)
        self.assertIsNotNone(mixed_proposal)
        self.assertTrue(mixed_actions.isVisible() and mixed_proposal.isVisible())
        act_rect = mixed_actions.mapRectToItem(mixed_card, mixed_actions.boundingRect())
        prop_rect = mixed_proposal.mapRectToItem(mixed_card, mixed_proposal.boundingRect())
        self.assertGreaterEqual(prop_rect.top(), act_rect.bottom() - 0.5, (act_rect, prop_rect))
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
        b.setLanguage("zh")
        window.setWidth(prev_w)
        QTest.qWait(250)
        self._click(self._find("closeDatabasePaneButton"))
        self.assertTrue(b.database.sessionEnabled)
        self.assertTrue(b.database.firstQuerySucceeded)
        window.settings(15)
        self._wait(lambda: self._find("databaseQuickStartReopen") and self._find("databaseQuickStartReopen").isVisible(), "collapsed guide")
        QTest.qWait(350)
        self.assertFalse(self._find("databaseQuickStart").isVisible())
        reopen = self._find("databaseQuickStartReopen")
        reveal(reopen)
        self._click(reopen)
        self._wait(lambda: self._find("databaseQuickStart").isVisible(), "reopened guide")
        # Returning through a Settings starter also opens the pane.
        card = source_cards(self._find("databaseSettings"))
        second_starter = _find_descendant(card, "databaseStarter_1")
        reveal(second_starter)
        self._click(second_starter)
        self._wait(lambda: window.property("page") == "chat" and
                   b.desktopPlugins.page.get("id") == "database", "settings starter")
        self.assertEqual(prompt.property("text"), "销量最高的是？")
        self.assertEqual(b._view.staged_starter, ("销量最高的是？", "sales", "global"))
        b.setDraft("  销量最高的是？ ")
        self.assertIsNotNone(b._view.staged_starter)
        b.setDraft("新问题")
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
            for name, label, usage in (("useTurnReferenceAttachment", "普通附件", "turn_ref"),
                                       ("useLibraryDocumentAttachment", "本次参考", "library"),
                                       ("useOrdinaryAttachment", "入库", "ordinary")):
                pill = _find_descendant(chips, "databaseAttachmentUsagePill")
                self.assertIn(label, self._all_text(pill))
                self._click(pill)
                QTest.qWait(350)
                action = self._find(name)
                self.assertTrue(action.isVisible() and action.isEnabled(), name)
                self._click(action)
                QTest.qWait(330)
                self.assertEqual(attachment["databaseUsage"], usage)
            self.assertEqual(preflight.call_count, 2)
        self.assertFalse(warnings, warnings)


if __name__ == "__main__":
    unittest.main()
