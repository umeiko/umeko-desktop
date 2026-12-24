"""Small offscreen assertions shared by the Database widget smoke test.

The helper intentionally receives the running smoke-test case instead of
creating another application.  This keeps the check on the same real QML
window and backend state as the routing test.
"""

from unittest.mock import patch

from PySide6.QtCore import QObject, Qt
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


def check_database_chips(case, backend, row):
    """Check the Database menu and usage button, returning the reopened menu row."""
    english = backend.language == "en"
    menu = case._find("desktopPluginSessionMenu")
    case.assertIsNotNone(menu)
    quick_list = case._find("desktopPluginQuickList")
    case.assertIsNotNone(quick_list)
    case.assertGreaterEqual(int(quick_list.property("count")), 1)
    case.assertIsNotNone(row)
    case.assertIsNone(_find_descendant(row, "databaseSessionSwitch"))
    content = _find_descendant(row, "databaseMenuContent")
    case.assertLessEqual(content.x() + content.width(), row.width())
    case.assertIn("1 ready" if english else "1 项可用", case._all_text(row))

    # The composer is behind the popup.  Close it before adding a fixture
    # spreadsheet and restore it after the button transition is checked.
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
    button = _find_descendant(row_attachments, "databaseAttachmentUsageButton")
    case.assertIsNotNone(button)
    case.assertTrue(bool(button.property("visible")))
    icon = _find_descendant(row_attachments, "databaseAttachmentIcon")
    case.assertTrue(icon.isVisible())
    case.assertEqual(icon.property("assetName"), "file-database")
    marked_width = button.parentItem().width()
    case.assertNotIn("Database" if english else "数据库", case._all_text(button))
    case._click(button)
    QTest.qWait(300)
    usage_menu = button.parentItem().findChild(QObject, "databaseAttachmentUsageMenu")
    case.assertIsNotNone(usage_menu)
    ordinary = case._find("useOrdinaryAttachment")
    case.assertIsNotNone(ordinary)
    case.assertTrue(case._find("useDatabaseAttachment").property("checked"))
    case._click(ordinary)
    QTest.qWait(120)
    case.assertEqual(attachment.get("databaseUsage"), "ordinary")
    button = _find_descendant(row_attachments, "databaseAttachmentUsageButton")
    case.assertNotIn("Ordinary file" if english else "普通附件", case._all_text(button))
    case.assertFalse(_find_descendant(row_attachments, "databaseAttachmentIcon").isVisible())
    case.assertLess(button.parentItem().width(), marked_width)

    # Toggle back to make this helper verify both menu entries while restoring
    # the default state for subsequent checks.  Mock native preflight so UI
    # smoke shards without a compiled helper or on long temp roots still check
    # the QML menu -> controller -> preflight wiring deterministically.
    with patch.object(backend.database, "preflight") as preflight:
        QTest.mouseClick(case.window, Qt.RightButton, Qt.NoModifier,
                         button.mapToScene(button.boundingRect().center()).toPoint())
        QTest.qWait(300)
        usage_menu = button.parentItem().findChild(QObject, "databaseAttachmentUsageMenu")
        database = case._find("useDatabaseAttachment")
        case.assertTrue(case._find("useOrdinaryAttachment").property("checked"))
        case.assertTrue(database.isVisible())
        case._click(database)
        QTest.qWait(120)
        preflight.assert_called_once()
        case.assertEqual(attachment.get("databaseUsage"), "database")
        case.assertTrue(_find_descendant(row_attachments, "databaseAttachmentIcon").isVisible())
    backend._view.attachments = []
    backend.attachmentsChanged.emit()
    QTest.qWait(120)

    case._click(case._find("desktopPluginMenuButton"))
    case._wait(lambda: case._find("openDesktopPlugin_database") is not None, "native menu row after chip check")
    new_row = case._find("openDesktopPlugin_database")
    QTest.qWait(450)
    return new_row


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
            check_database_chips(self, backend, row)
            self.assertFalse(warnings, warnings)

    unittest.main(defaultTest="EnglishChipTest.test_english_chips")
