"""Exercise the v4 material workflow against the real QML and an isolated profile."""
import json
import unittest
from unittest.mock import patch
import database_ui_offscreen as ui
from PySide6.QtCore import QMimeData, QObject, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent
from PySide6.QtTest import QTest


class Materials(ui.DatabaseWidgetOffscreenTests):
    def _drag(self, point, offset):
        QTest.mousePress(self.window, Qt.LeftButton, Qt.NoModifier, point)
        QTest.mouseMove(self.window, point + offset)
        QTest.qWait(60)
        QTest.mouseRelease(self.window, Qt.LeftButton, Qt.NoModifier, point + offset)
        QTest.qWait(120)

    def _drop_files(self, area, paths):
        point = area.mapToScene(QPointF(area.width() - 15, area.height() - 6)).toPoint()
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(path)) for path in paths])
        for event in (QDragEnterEvent, QDragMoveEvent):
            self.application.sendEvent(self.window, event(point, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
        self.assertTrue(area.property("containsDrag"))
        drop = QDropEvent(QPointF(point), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        self.application.sendEvent(self.window, drop)
        self.assertTrue(drop.isAccepted())

    def test_materials(self):
        backend, profile, assets, warnings = self._create_database_app()
        db = backend.database
        (profile / 'capabilities.json').write_text(json.dumps(dict(
            bridge_version='0.4.0', protocol_version=4,
            capabilities=['documents_v1', 'knowledge_v1', 'knowledge_preview_v1'])))
        original = assets.paths
        self.enterContext(patch.object(assets, 'paths', side_effect=lambda key, **kw:
            dict(engine=str(profile / 'rubik.exe'), weights='fixture')
            if key.startswith('data-qa-') else original(key, **kw)))
        for row in assets._rows.values():
            row['state'] = 'installed'
        assets.changed.emit()
        assets.assetsChanged.emit()
        backend.setLanguage('en')
        backend.setTheme('dark')
        self.window.settings(15)
        self._wait(lambda: self._find('databaseOpenLibrary'), 'settings')
        QTest.qWait(500)
        settings = self._find('databaseSettings')
        settings.setWidth(480)
        self.application.processEvents()
        self.assertAlmostEqual(settings.width(), 480, delta=.5)
        for name in ('databaseProjectAddButton', 'databaseGlobalAddButton', 'databaseSettingsDropZone',
                     'databaseTablesGroup', 'databaseDocumentsGroup', 'databaseRulesGroup'):
            self.assertIsNone(settings.findChild(QObject, name), name)
        with patch.object(db.daemon, 'live', return_value=True):
            db.daemon.health_info = dict(bridge_version='0.3.0')
            db.changed.emit()
            self.application.processEvents()
            self.assertTrue(self._find('databaseEngineMismatchBanner').isVisible())
            self.assertFalse(self._find('databaseOldEngineHint').isVisible())
        from PySide6.QtQml import QQmlExpression, QQmlEngine
        db.daemon.health_info = None
        db.changed.emit()
        for zh, prefix in [
            ('数据库服务请求失败', 'Database service request failed.'),
            ('磁盘空间不足，请清理一些空间后再试。', 'Not enough disk space.'),
            ('数据库引擎已更新，请等待当前查询结束后重启应用以启用新功能。', 'The Database engine was updated.'),
            ('当前本地数据引擎版本较旧，更新组件后可使用参考文档与业务规则功能。', 'Your local Database engine')]:
            expr = QQmlExpression(QQmlEngine.contextForObject(settings), settings, f'I18n.t("guide.pdf：{zh}")')
            self.assertTrue(expr.evaluate()[0].startswith('guide.pdf: ' + prefix), zh)

        doc = dict(id='doc1', display_name='Long reference material for quarterly sales.pdf', state='ready')
        # Offline rows load descriptions on demand. A descriptions list marks a daemon snapshot.
        db._knowledge_rows['global', 'global'] = dict(documents=[doc], rules=[])
        db.knowledgeChanged.emit()
        primary = self._find('databaseOpenLibrary')
        self.assertEqual(primary.property('text'), 'Open sidebar')
        self._click(primary)
        self._wait(lambda: self._find('databasePaneSessionSwitch'), 'chat pane')
        QTest.qWait(550)
        pane = self._find('databasePane')
        for scope in ('Session', 'Project', 'Global'):
            button = self._find('database' + scope + 'AddButton')
            self.assertEqual(button.property('text'), 'Add materials')
            self.assertTrue(button.isEnabled())
            self.assertLessEqual(button.mapRectToItem(pane, button.boundingRect()).right(), pane.width() + .5)
        self._click(self._find('databaseGlobalAddButton'))
        QTest.qWait(400)
        action = self._find('databasePaneNewRule')
        self.assertTrue(action.isVisible())
        self._click(action)
        QTest.qWait(400)
        title = self._find('databaseRuleTitle')
        self.assertTrue(title.isVisible())
        title.setProperty('text', 'Sales')
        self._find('databaseRuleContent').setProperty('text', 'Exclude refunds')
        with patch.object(db, '_start_admin_async') as post:
            self._click(self._find('databaseRuleSave'))
            self.assertEqual(post.call_args.args[2:4], ('POST', '/admin/scopes/global/rules'))
            self.assertEqual(post.call_args.args[4]['title'], 'Sales')
        QTest.qWait(400)
        for model in (False, True):
            db._knowledge_preview = dict(visible=True, scope='global', scope_id='global', kind='rules',
                                         status='ready', preview_id='p', forceModelConversion=model,
                                         items=[dict(title='Tax', content='Include tax')])
            db.knowledgePreviewChanged.emit()
            QTest.qWait(420)
            banner = self._find('databasePreviewBanner')
            self.assertTrue(banner.isVisible())
            self.assertIn('active chat model' if model else 'no model call', banner.property('text'))
            if model:
                with patch.object(db, '_submit') as submit:
                    self._click(self._find('databasePreviewCancel'))
                    self.assertTrue(submit.called)
            else:
                with patch.object(db, '_start_admin_async') as post:
                    self._click(self._find('databasePreviewConfirm'))
                    self.assertTrue(post.call_args.args[3].endswith('/previews/p/commit'))
                    self.assertEqual(post.call_args.args[4]['items'][0]['title'], 'Tax')
                    post.call_args.kwargs['after']({})
            QTest.qWait(350)
        grip = self._find('databaseWidthGrip')
        self._wait(grip.isVisible, "database width grip after opening")
        initial_width = pane.width()
        self._drag(grip.mapToScene(grip.boundingRect().center()).toPoint(), QPoint(60, 0))
        self.assertAlmostEqual(pane.width(), initial_width - 60, delta=2)
        pane.setWidth(350)
        backend._view.database_enabled = True
        db._knowledge_rows["global", "global"]["documents"] = []
        key = db._key(backend._view, True)
        source = profile.resolve() / 'sales.csv'
        source.write_text('id,amount\n1,100\n')
        guide = profile.resolve() / 'guide.md'
        guide.write_text('# Sales\nExclude refunds.')
        db.remember_source('session', key, 'document', 'doc1', guide)
        db._knowledge_rows['session', key] = dict(documents=[doc], rules=[])
        table = dict(source_id='sales', name=source.name, path=str(source), state='ready',
                     tables=[dict(name='main.orders', columns=[dict(name='id'), dict(name='amount', type='REAL')])])
        catalog = {'sessions': {key: {'sources': [table]}}}
        with patch.object(db, '_read_catalog', return_value=catalog):
            db.changed.emit()
            db.sourcesChanged.emit()
            db.knowledgeChanged.emit()
            self.application.processEvents()
            def child(name):
                from tests.database_chips_offscreen import _find_descendant
                return _find_descendant(pane, name)
            QTest.qWait(250)
            self.assertAlmostEqual(pane.width(), 350, delta=.5)
            for section_name in ('session', 'project'):
                box = child('databaseScope_' + section_name)
                start_height = box.height()
                pos = box.mapToScene(QPointF(box.width() / 2, box.height() + 5)).toPoint()
                self._drag(pos, QPoint(0, 35))
                self.assertAlmostEqual(box.height(), start_height + 35, delta=2)
            with patch.object(db, 'addSource') as add, patch.object(db, 'addDocument') as add_doc:
                for area, scope, scope_id in [('Session', 'session', key), ('Project', 'project', db.workspaceScopeId),
                                               ('LibraryGlobal', 'global', 'global')]:
                    self._drop_files(child('database' + area + 'DropArea'), [source, guide])
                    add.assert_called_once_with(QUrl.fromLocalFile(str(source)).toString(), scope, scope_id)
                    add_doc.assert_called_once_with(QUrl.fromLocalFile(str(guide)).toString(), scope, scope_id)
                    add.reset_mock()
                    add_doc.reset_mock()
            for suffix in ('table_sales', 'document_doc1'):
                item = child('databaseLibrary_session_' + suffix)
                self.assertTrue(item.isVisible())
                self.assertLessEqual(item.height(), 32)
                rect = item.mapRectToItem(pane, item.boundingRect())
                self.assertGreaterEqual(rect.left(), -.5)
                self.assertLessEqual(rect.right(), 350.5)
                pos = item.mapToScene(item.boundingRect().center()).toPoint()
                QTest.mouseMove(self.window, pos)
                QTest.qWait(40)
                bg = QQmlExpression(QQmlEngine.contextForObject(item), item, 'String(background.color)')
                highlight = bg.evaluate()[0]
                QTest.mouseClick(self.window, Qt.RightButton, Qt.NoModifier, pos)
                for step in range(12):
                    if step == 5:
                        db.sourcesChanged.emit()
                    QTest.mouseMove(self.window, pos + (QPoint(12, 11) if step % 2 else QPoint(-12, 0)))
                    QTest.qWait(18)
                    self.assertEqual(bg.evaluate()[0], highlight)
                self.assertTrue(self._find('databaseMenuDelete').isVisible())
                action = 'databaseDocumentReplace' if suffix.startswith('document') else 'databaseMenuRebuild'
                self.assertTrue(self._find(action).isVisible())
                expected = source if suffix.startswith('table') else guide
                with patch('app.plugin_file_actions.reveal_file', return_value=True) as reveal:
                    self._click(self._find('databaseRevealSource'))
                    reveal.assert_called_once_with(expected)
                    QTest.qWait(200)
                    self._click(item)
                    self._wait(lambda: backend.documentPreview.state.get('fileType') ==
                               ('text' if expected == source else 'markdown'), 'source preview')
                    self.assertEqual(backend.documentPreview.state['path'], str(expected))
                    self.assertEqual(reveal.call_count, 1)
                self._click(self._find('backDocumentPreviewButton'))
                QTest.qWait(200)
                self.assertTrue(item.isVisible())
            # Descriptions are edited on demand in the sidebar, not in Settings.
            row = child('databaseLibrary_session_table_sales')
            QTest.mouseClick(self.window, Qt.RightButton, Qt.NoModifier, row.mapToScene(row.boundingRect().center()).toPoint())
            self._wait(lambda: self._find('databaseSourceMenu').property('opened'), 'table actions')
            self._click(self._find('databaseMenuDescription'))
            QTest.qWait(420)
            selector = self._find('databaseFieldSelector')
            self.assertTrue(selector.isVisible())
            selector.forceActiveFocus()
            QTest.keyClick(self.window, Qt.Key_Down)
            self.assertEqual(selector.property('currentIndex'), 1)
            self._find('databaseDescriptionInput').setProperty('text', 'After refunds')
            with patch.object(db, '_start_admin_async') as post:
                self._click(self._find('databaseDescriptionSave'))
                self.assertEqual(post.call_args.args[:3], ('session', key, 'PUT'))
                self.assertEqual(post.call_args.args[4]['items'], [
                    dict(logical_source_id='sales', table_name='orders', column_name='amount', content='After refunds')])
            QTest.qWait(360)
            # A preview must not replace the list or jump back to the first item on return.
            db._knowledge_rows['session', key]['documents'] = [
                dict(doc, id=f'doc-{i}') for i in range(60)] + [doc]
            db.knowledgeChanged.emit()
            files = child('databaseLibraryList_session')
            self._wait(lambda: files.property('count') == 62, 'long file list')
            files.positionViewAtEnd()
            self._wait(lambda: child('databaseLibrary_session_document_doc1'), 'last document')
            scroll_y = files.property('contentY')
            self.assertGreater(scroll_y, 0)
            self._click(child('databaseLibrary_session_document_doc1'))
            self._wait(lambda: backend.documentPreview.state.get('fileType') == 'markdown', 'last preview')
            self._click(self._find('backDocumentPreviewButton'))
            QTest.qWait(120)
            self.assertAlmostEqual(files.property('contentY'), scroll_y, delta=1)
            self.assertIsNone(child('databaseDescriptionEdit'))
            db._knowledge_preview = dict(visible=True, scope='project', scope_id=db.workspaceScopeId,
                                         kind='rules', status='ready', preview_id='project-preview',
                                         items=[dict(title='Sales', content='Exclude refunds')])
            db.knowledgePreviewChanged.emit()
            QTest.qWait(400)
            confirm = self._find('databasePreviewConfirm')
            self.assertTrue(confirm.isVisible() and confirm.isEnabled())
            with patch.object(db, '_start_admin_async') as post:
                self._click(confirm)
                self.assertEqual(post.call_args.args[:2], ('project', db.workspaceScopeId))
                self.assertTrue(confirm.isVisible())
                post.call_args.kwargs['error_after'](ValueError('schema_changed'))
                self.assertTrue(confirm.isVisible() and confirm.isEnabled())
                self._click(confirm)
                post.call_args.kwargs['after']({})
                QTest.qWait(350)
                self.assertFalse(confirm.isVisible())
        self.assertFalse(warnings, warnings)


if __name__ == '__main__':
    result = unittest.TextTestRunner().run(unittest.TestSuite([Materials('test_materials')]))
    raise SystemExit(not result.wasSuccessful())
