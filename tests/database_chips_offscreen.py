"""Small offscreen assertions shared by the Database widget smoke test.

The helper intentionally receives the running smoke-test case instead of
creating another application.  This keeps the check on the same real QML
window and backend state as the routing test.
"""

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
    case.assertIn("1 项可用", case._all_text(row))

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
    case.assertIn("数据库", case._all_text(pill))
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
    case.assertIn("普通附件", case._all_text(pill))

    # Toggle back to make this helper verify both menu entries while restoring
    # the default state for subsequent checks.
    case._click(pill)
    QTest.qWait(300)
    usage_menu = pill.parentItem().findChild(QObject, "databaseAttachmentUsageMenu")
    database = case._find("useDatabaseAttachment")
    case.assertIsNotNone(database)
    case._click(database)
    QTest.qWait(120)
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

