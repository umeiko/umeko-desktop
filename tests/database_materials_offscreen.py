"""Exercise the v4 material workflow against the real QML and an isolated profile."""
import json
import unittest
from unittest.mock import patch
import database_ui_offscreen as ui
from PySide6.QtCore import QObject
from PySide6.QtTest import QTest


class Materials(ui.DatabaseWidgetOffscreenTests):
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
        self._wait(lambda: self._find('databaseGlobalAddButton'), 'materials')
        QTest.qWait(500)
        settings = self._find('databaseSettings')
        settings.setWidth(480)
        self.application.processEvents()
        self.assertAlmostEqual(settings.width(), 480, delta=.5)
        for name in ('databaseTablesGroup', 'databaseDocumentsGroup', 'databaseRulesGroup'):
            self.assertFalse(any(child.isVisible() for child in settings.findChildren(QObject, name)), name)
        for scope in ('Global', 'Project'):
            heading = self._find('database' + scope + 'Heading')
            button = self._find('database' + scope + 'AddButton')
            self.assertEqual(button.property('text'), 'Add materials')
            a = heading.mapRectToItem(settings, heading.boundingRect())
            b = button.mapRectToItem(settings, button.boundingRect())
            self.assertFalse(a.intersects(b), (a, b))
            self.assertLessEqual(b.right(), 480.5)
        self._find('databaseGlobalAddButton').clicked.emit()
        QTest.qWait(400)
        action = settings.findChild(QObject, 'databaseNewRule')
        self.assertTrue(action.isVisible())
        action.triggered.emit()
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
            QTest.qWait(350)
        with patch.object(db.daemon, 'live', return_value=True):
            db.daemon.health_info = dict(bridge_version='0.3.0')
            db.changed.emit()
            self.application.processEvents()
            self.assertTrue(self._find('databaseEngineMismatchBanner').isVisible())
            self.assertFalse(self._find('databaseOldEngineHint').isVisible())
        self.assertFalse(warnings, warnings)


if __name__ == '__main__':
    result = unittest.TextTestRunner().run(unittest.TestSuite([Materials('test_materials')]))
    raise SystemExit(not result.wasSuccessful())
