"""Small offscreen assertions shared by the Database widget smoke test.

The helper intentionally receives the running smoke-test case instead of
creating another application.  This keeps the check on the same real QML
window and backend state as the routing test.
"""

from unittest.mock import patch

from PySide6.QtCore import QObject
from PySide6.QtTest import QTest


def _find_descendant(item, object_name):
    if item is None:
        return None
    pending = [item] if hasattr(item, "childItems") else []
    while pending:
        current = pending.pop()
        if current.objectName() == object_name:
            return current
        pending.extend(current.childItems())
    return item.findChild(QObject, object_name)


def check_database_chips(case, backend, row, switch):
    """Check the widened Database menu and the spreadsheet usage pill.

    ``case`` is an instance of ``DatabaseWidgetOffscreenTests``.  The helper
    closes the plugin menu while the composer chip is exercised, then opens it
    again and returns the refreshed ``(row, switch)`` pair for the caller.
    """

    english = backend.language == "en"
    menu = case._find("desktopPluginSessionMenu")
    case.assertIsNotNone(menu)
    case.assertGreaterEqual(float(menu.property("width")), 300.0)
    quick_list = case._find("desktopPluginQuickList")
    case.assertIsNotNone(quick_list)
    case.assertGreaterEqual(int(quick_list.property("count")), 1)
    case.assertIsNotNone(row)
    case.assertIsNotNone(switch)
    case.assertGreaterEqual(float(row.property("width")), 280.0)
    left = switch.mapToItem(row, switch.boundingRect().topLeft()).x()
    content = _find_descendant(row, "databaseMenuContent")
    case.assertLessEqual(content.x() + content.width(), left)
    case.assertGreaterEqual(left, -0.5)
    case.assertLessEqual(switch.mapToItem(row, switch.boundingRect().topRight()).x(), float(row.property("width")) + 0.5)
    case.assertIn("1 ready" if english else "1 项可用", case._all_text(row))

    # The composer is behind the popup.  Close it before adding a fixture
    # spreadsheet and restore it after the pill transition is checked.
    menu.close()
    QTest.qWait(450)
    path = backend.store.directory / "database-chip.csv"
    path.write_text("sku,price\nA,123\n", encoding="utf8")
    attachment = {
        "id": "database-chip-fixture",
        "kind": "file",
        "name": path.name,
        "path": str(path),
    }
    backend._view.attachments = [attachment]
    backend.attachmentsChanged.emit()
    QTest.qWait(180)
    row_attachments = case._find("composerAttachments")
    case.assertIsNotNone(row_attachments)
    pill = _find_descendant(row_attachments, "databaseAttachmentUsagePill")
    case.assertIsNotNone(pill)
    case.assertTrue(bool(pill.property("visible")))
    case.assertIn("Database" if english else "数据库", case._all_text(pill))
    case._click(pill)
    QTest.qWait(300)
    usage_menu = pill.parentItem().findChild(QObject, "databaseAttachmentUsageMenu")
    case.assertIsNotNone(usage_menu)
    ordinary = case._find("useOrdinaryAttachment")
    case.assertIsNotNone(ordinary)
    case._click(ordinary)
    QTest.qWait(120)
    case.assertEqual(attachment.get("databaseUsage"), "ordinary")
    pill = _find_descendant(row_attachments, "databaseAttachmentUsagePill")
    case.assertIn("Ordinary file" if english else "普通附件", case._all_text(pill))

    # Toggle back to make this helper verify both menu entries while restoring
    # the default state for subsequent checks.  Mock native preflight so UI
    # smoke shards without a compiled helper or on long temp roots still check
    # the QML menu -> controller -> preflight wiring deterministically.
    with patch.object(backend.database, "preflight") as preflight:
        case._click(pill)
        QTest.qWait(300)
        usage_menu = pill.parentItem().findChild(QObject, "databaseAttachmentUsageMenu")
        database = case._find("useDatabaseAttachment")
        case.assertIsNotNone(database)
        case._click(database)
        QTest.qWait(120)
        preflight.assert_called_once()
        case.assertEqual(attachment.get("databaseUsage"), "database")
    backend._view.attachments = []
    backend.attachmentsChanged.emit()
    QTest.qWait(120)

    case._click(case._find("desktopPluginMenuButton"))
    case._wait(lambda: case._find("openDesktopPlugin_database") is not None, "native menu row after chip check")
    new_row = case._find("openDesktopPlugin_database")
    new_switch = _find_descendant(new_row, "databaseSessionSwitch")
    case.assertIsNotNone(new_switch)
    QTest.qWait(450)
    return new_row, new_switch


if __name__ == "__main__":
    import json
    import unittest
    from unittest.mock import patch
    from database_ui_offscreen import DatabaseWidgetOffscreenTests

    class EnglishChipTest(DatabaseWidgetOffscreenTests):
        def test_english_chips(self):
            backend, profile, manager, warnings = self._create_database_app()
            backend.dismissProviderWelcome()
            backend.setLanguage("en")
            home = backend.database.daemon.home
            home.mkdir(parents=True, exist_ok=True)
            (home / "bridge.json").write_text(json.dumps({
                "scopes": {"global": [{"source_id": "sales", "state": "ready"}]}
            }), encoding="utf8")
            original = manager.paths
            self.enterContext(patch.object(manager, "paths", side_effect=lambda key, **kw:
                {"engine": "fixture", "weights": "fixture"} if key.startswith("data-qa-") else original(key, **kw)))
            for asset in manager._rows.values():
                asset["state"] = "installed"
            manager.changed.emit()
            manager.assetsChanged.emit()
            QTest.qWait(550)
            self._click(self._find("desktopPluginMenuButton"))
            self._wait(lambda: self._find("openDesktopPlugin_database"), "Database menu")
            QTest.qWait(450)
            row = self._find("openDesktopPlugin_database")
            check_database_chips(self, backend, row, _find_descendant(row, "databaseSessionSwitch"))
            self.assertFalse(warnings, warnings)

    unittest.main(defaultTest="EnglishChipTest.test_english_chips")

