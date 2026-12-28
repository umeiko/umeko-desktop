"""Check the import boundary in fresh interpreters, independent of test order."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest


ROOT = Path(__file__).resolve().parents[1]


class PinyinImportTests(unittest.TestCase):
    def run_isolated(self, source):
        with tempfile.TemporaryDirectory() as profile:
            env = dict(os.environ, QT_QPA_PLATFORM='offscreen', QT_QUICK_BACKEND='software',
                       UMEKO_PET_TEST_MUTE='1', UMEKO_DATA_DIR=profile, UMEKO_DISABLE_COMMAND_HOST='1',
                       PI_CODING_AGENT_DIR=str(Path(profile) / 'agent'), PI_OFFLINE='1')
            result = subprocess.run(
                [sys.executable, '-c', textwrap.dedent(source)], cwd=ROOT, env=env,
                capture_output=True, encoding='utf-8', errors='replace', timeout=60,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_startup_menu_and_first_phonetic_query(self):
        self.run_isolated("""
            import sys
            import main
            from PySide6.QtCore import QUrl
            from PySide6.QtQml import QQmlComponent
            from app import briefing_speech as speech

            app, engine, controller = main.create_application()
            try:
                assert 'pypinyin' not in sys.modules
                assert speech.spoken_copy('128 个节点') == '一百二十八个节点'
                assert speech.pronunciation('银行') == '银háng'
                assert speech._sounds('API café') == ['a', 'p', 'i', 'cafe']

                commands = controller.slashCommands
                titles = ['文档整理', '重庆API', 'AI助手', 'café', 'guide-01']
                skills = [dict(id=t, name=t, scope='global', path=t + '/SKILL.md',
                               description='', attached=True) for t in titles]
                commands._pending = commands.key()
                commands.finished('slash-skills', dict(ok=True, value=dict(skills=skills)))
                entries = [e for e in commands.entries if e['id'] in titles + ['reload']]
                component = QQmlComponent(engine, QUrl.fromLocalFile(str(controller.root / 'app/qml/CompactCommandMenu.qml')))
                menu = component.create()
                assert menu is not None, component.errorString()

                def check(query, expected):
                    menu.setProperty('query', query)
                    actual = [row['id'] for row in menu.property('matches').toVariant()]
                    assert actual == expected, (query, actual, expected)

                menu.setProperty('entries', [e for e in entries if e['id'] in ('reload', 'café')])
                check('/re', ['reload'])
                menu.setProperty('query', '/')
                menu.setProperty('entries', entries)
                check('/', ['reload'] + titles)
                check('/文档', ['文档整理'])
                check('/AI助', ['AI助手'])
                check('/guide-0', ['guide-01'])
                check('/skills', titles)
                assert 'pypinyin' not in sys.modules
                for _ in range(2):
                    check('/wendangzhengli', ['文档整理'])
                    assert 'pypinyin' in sys.modules
                    check('/WDZL', ['文档整理'])
                    check('/skill wd', ['文档整理'])
                    check('/chongqingapi', ['重庆API'])
                    check('/cqa', ['重庆API'])
                    check('/aizhushou', ['AI助手'])
                    check('/azs', ['AI助手'])
                    check('/reload', ['reload'])
                    check('/unknown', [])
                assert not speech.audit_issue('银háng', '银行')
            finally:
                controller.close()
        """)

    def test_concurrent_first_review_and_search(self):
        self.run_isolated("""
            from concurrent.futures import ThreadPoolExecutor
            import sys
            from threading import Barrier
            from app.briefing_speech import _sounds
            from app.phonetics import pinyin_parts

            assert 'pypinyin' not in sys.modules
            barrier = Barrier(2)
            def convert(fn):
                barrier.wait(timeout=5)
                return fn('重庆银行')

            with ThreadPoolExecutor(2) as pool:
                results = list(pool.map(convert, [_sounds, pinyin_parts]))
            assert results == [['chong', 'qing', 'yin', 'hang']] * 2, results
        """)

    def test_missing_dictionary_fails_only_when_needed(self):
        self.run_isolated("""
            import sys
            sys.modules['pypinyin'] = None
            from app.briefing_speech import _sounds
            from app.phonetics import pinyin_parts

            assert _sounds('API') == ['a', 'p', 'i']
            assert pinyin_parts('Résumé') == ['Résumé']
            for convert in (_sounds, pinyin_parts):
                try:
                    convert('银行')
                except ModuleNotFoundError as exc:
                    assert exc.name == 'pypinyin'
                else:
                    raise AssertionError('Missing dictionary was silently ignored')
        """)
