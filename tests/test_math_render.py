import json
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtGui import QColor, QGuiApplication, QImage, QTextDocument
from PySide6.QtQml import QJSEngine

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import math_render
from app.pi_runtime import build_only_packages
from app.text_spacing import DISPLAY, INLINE, apply_spacing, formula_layout
from app.transcript_index import text_fragments


def markdown_engine():
    engine = QJSEngine()
    script = (ROOT / 'app/qml/markdown.js').read_text(encoding='utf-8').replace('.pragma library', '', 1)
    result = engine.evaluate(script)
    assert not result.isError(), result.toString()
    return engine


class FormulaMarkupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])
        cls.engine = markdown_engine()

    def call(self, name, *values):
        function = self.engine.globalObject().property(name)
        return function.call([self.engine.toScriptValue(value) for value in values])

    def spans(self, text):
        return [(span['tex'], span['display']) for span in self.call('mathSpans', text).toVariant()]

    def images(self, text):
        table = {('D' if span['display'] else 'I') + span['tex']: {
            'src': 'image://umath/' + ('d' if span['display'] else 'i') + str(index), 'w': 30, 'h': 20}
            for index, span in enumerate(self.call('mathSpans', text).toVariant())}
        document = QTextDocument()
        document.setMarkdown(self.call('forQt', text, table).toString())
        blocks, block = [], document.begin()
        while block.isValid():
            blocks.append((block.textList() is not None, block.text().replace('\ufffc', '#').replace('\u200a', ''), formula_layout(block)))
            block = block.next()
        return blocks

    def test_delimiters_money_and_code(self):
        self.assertEqual(self.spans('a $x^2$ b $$y$$ c \\(z\\) d \\[w\\]'), [('x^2', False), ('y', True), ('z', False), ('w', True)])
        self.assertEqual(self.spans('价格 $5 和 $10，合计 $15。'), [])
        self.assertEqual(self.spans('code `$x$` and $y$'), [('y', False)])

    def test_numeric_inline_formulas_do_not_consume_prices(self):
        text = r'总数 $8! = 40320$，减去（$2!\times 7! = 10080$），故 $\frac{23040}{2} = 11520$。'
        self.assertEqual(self.spans(text), [('8! = 40320', False), (r'2!\times 7! = 10080', False),
                                            (r'\frac{23040}{2} = 11520', False)])
        self.assertEqual(self.images(text), [(False, '总数 #，减去（#），故 #。', INLINE)])
        self.assertEqual(self.spans(r'价格 $5 至 $10，求 $\frac{1}{2}$'), [(r'\frac{1}{2}', False)])
        self.assertEqual(self.spans(r'价格 $5，最低价！今天活动=$\frac{1}{2}$'), [(r'\frac{1}{2}', False)])
        self.assertEqual(self.spans('USD $9.99 + $2.50; `$2!$` and $2x$'), [('2x', False)])

    def test_display_formula_in_list_is_its_own_paragraph_without_a_marker(self):
        text = '- **示例**：坐标：  \n  \\[\n  x = 3\n  \\]\n- **下一项**'
        self.assertEqual(self.images(text), [(True, '示例：坐标：', 0), (False, '#', DISPLAY), (True, '下一项', 0)])

    def test_display_formula_inside_a_sentence_splits_the_paragraph(self):
        self.assertEqual(self.images('计算得 $$y=1$$ 继续，且 $x$ 为整数。'),
                         [(False, '计算得', 0), (False, '#', DISPLAY), (False, '继续，且 # 为整数。', INLINE)])

    def test_first_list_item_starting_with_a_formula_keeps_the_list(self):
        self.assertEqual(self.images('- $x$ 是整数\n- 其次'), [(True, '# 是整数', INLINE), (True, '其次', 0)])

    def test_table_cells_and_unfinished_formulas_stay_inline(self):
        cells = [text for _list, text, _kind in self.images('| a | b |\n|---|---|\n| $$x$$ | y |')]
        self.assertEqual(cells, ['', 'a', 'b', '#', 'y', ''])
        markup = self.call('forQt', '计算得\n$$y=1', {}).toString()
        self.assertEqual(markup, '计算得\n\\$\\$y\\=1')


class WideFormulaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    @staticmethod
    def sizes(document):
        found, block = [], document.begin()
        while block.isValid():
            iterator = block.begin()
            while not iterator.atEnd():
                style = iterator.fragment().charFormat()
                if style.isImageFormat():
                    image = style.toImageFormat()
                    found.append((image.name(), round(image.width(), 1), round(image.height(), 1)))
                iterator += 1
            block = block.next()
        return found

    def test_display_formula_shrinks_to_a_narrow_text_width_and_grows_back(self):
        document = QTextDocument()
        document.setMarkdown('计算 <img src="image://umath/i1" width="500" height="20" align="middle" /><!-- --> 得\n\n'
                             ' <img src="image://umath/d2" width="900" height="40" align="middle" /><!-- -->')
        apply_spacing(document, 1.2, 400)
        # 400 - 2 * 4 (document margin) - 4 (MathJax's container allowance) = 388
        self.assertEqual(self.sizes(document), [('image://umath/i1', 500, 20), ('image://umath/d2', 388, 17.2)])
        apply_spacing(document, 1.2, 1200)
        self.assertEqual(self.sizes(document), [('image://umath/i1', 500, 20), ('image://umath/d2', 900, 40)])
        apply_spacing(document, 1.2, 0)
        self.assertEqual(self.sizes(document), [('image://umath/i1', 500, 20), ('image://umath/d2', 900, 40)])


class RestoreTests(unittest.TestCase):
    def test_object_characters_become_latex_and_the_spacer_is_dropped(self):
        raw = 'a \u200a\ufffc b \ufffc'.encode('utf-16-le')
        self.assertEqual(math_render.restore(raw, [(3, '$x$'), (7, '$$y$$')]), 'a $x$ b $$y$$')
        self.assertEqual(math_render.restore(raw[6:], [(3, '$x$'), (7, '$$y$$')], 3), '$x$ b $$y$$')


class FragmentTests(unittest.TestCase):
    def test_long_text_is_not_split_inside_a_display_formula(self):
        paragraph = 'word ' * 20 + '\n'
        text = paragraph * 5 + '$$\n' + 'x + 1 \\\\\n' * 30 + '$$\n' + paragraph * 5
        for fragment in text_fragments(text, limit=200):
            self.assertEqual(fragment.count('$$') % 2, 0)


class ServiceTests(unittest.TestCase):
    """The resident process restarts after a crash; a request that crashes it twice fails."""

    def service(self, body):
        script = 'import json, sys\n' + body
        return math_render.MathService([sys.executable, '-c', script])

    def ask(self, service, payload):
        done, box = threading.Event(), {}
        service.request(payload, lambda reply: (box.update(reply), done.set()))
        self.assertTrue(done.wait(20))
        return box

    def test_restart_resends_and_poison_request_fails(self):
        service = self.service(
            'for line in sys.stdin:\n'
            '    request = json.loads(line)\n'
            '    if request["tex"] == "crash": sys.exit(1)\n'
            '    print(json.dumps({"id": request["id"], "svg": request["tex"]}), flush=True)\n')
        try:
            self.assertEqual(self.ask(service, {'tex': 'a'})['svg'], 'a')
            self.assertEqual(self.ask(service, {'tex': 'crash'}), {'error': 'service exited'})
            self.assertEqual(self.ask(service, {'tex': 'b'})['svg'], 'b')
            self.assertGreaterEqual(service.restarts, 1)
        finally:
            service.close()

    def test_requests_arriving_before_the_reader_recovers_are_replayed(self):
        with tempfile.TemporaryDirectory() as folder:
            marker = Path(folder) / 'first-run'
            service = self.service(
                'from pathlib import Path\n'
                f'marker = Path({str(marker)!r})\n'
                'for line in sys.stdin:\n'
                '    request = json.loads(line)\n'
                '    if not marker.exists():\n'
                '        marker.touch()\n'
                '        sys.exit(1)\n'
                '    print(json.dumps({"id": request["id"], "svg": request["tex"]}), flush=True)\n')
            reader_started, release = threading.Event(), threading.Event()
            complete = threading.Event()
            replies = []
            read = service._read

            def delayed_read(process):
                if not reader_started.is_set():
                    reader_started.set()
                    release.wait(10)
                read(process)

            def record(reply):
                replies.append(reply.get('svg'))
                if len(replies) == 2:
                    complete.set()

            try:
                with patch.object(service, '_read', delayed_read):
                    service.request({'tex': 'before exit'}, record)
                    self.assertTrue(reader_started.wait(5))
                    self.assertEqual(service.process.wait(5), 1)
                    service.request({'tex': 'after exit'}, record)
                    release.set()
                    self.assertTrue(complete.wait(10))
                self.assertEqual(replies, ['before exit', 'after exit'])
            finally:
                release.set()
                service.close()

    def test_missing_service_falls_back_to_source(self):
        service = self.service('')
        with patch.object(math_render.subprocess, 'Popen', side_effect=OSError('fixture: unavailable')):
            with self.assertLogs('app.math_render', level='WARNING'):
                self.assertEqual(self.ask(service, {'tex': 'x'}), {'error': 'service unavailable'})

    def test_idle_timeout_stops_child_and_restarts_transparently(self):
        script = (
            'import json, sys\n'
            'for line in sys.stdin:\n'
            '    request = json.loads(line)\n'
            '    print(json.dumps({"id": request["id"], "svg": request["tex"]}), flush=True)\n'
        )
        service = math_render.MathService([sys.executable, '-c', script], idle_timeout=0.15)
        try:
            self.assertEqual(self.ask(service, {'tex': 'first'})['svg'], 'first')
            deadline = __import__('time').monotonic() + 3.0
            while service.idle_stops < 1 and __import__('time').monotonic() < deadline:
                __import__('time').sleep(0.03)
            self.assertEqual(service.idle_stops, 1)
            self.assertEqual(service.restarts, 0)
            self.assertIsNone(service.process)
            self.assertEqual(self.ask(service, {'tex': 'second'})['svg'], 'second')
            self.assertEqual(service.restarts, 0)
        finally:
            service.close()


class RendererTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def entry(self, renderer, tex, display, style):
        key = renderer._entry(tex, display, style)[0]
        image = QImage(4, 4, QImage.Format_ARGB32_Premultiplied)
        image.fill(QColor('#000000'))
        entry = {'key': key, 'src': math_render.URL_PREFIX + key, 'w': 30, 'h': 20, 'f': 30, 'image': image, 'bytes': image.sizeInBytes()}
        entry['url'] = math_render.png_url(image, key)
        renderer.cache.put(key, entry)
        renderer.sources[key] = (tex, display)
        return entry

    def test_prepared_html_follows_the_current_style(self):
        renderer = math_render.MathRenderer()
        try:
            light = self.entry(renderer, 'x', False, renderer._with(13, '#111111'))
            dark = self.entry(renderer, 'x', False, renderer._with(13, '#eeeeee'))
            self.assertTrue(light['key'].startswith('i') and light['key'] != dark['key'])
            html = '<p>a <img src="%s" width="30" height="20" style="vertical-align: middle;" /></p>' % light['src']
            result = renderer.restyle(html, 13, '#eeeeee')
            self.assertIn(dark['url'], result['html'])
            self.assertNotIn('image://', result['html'])
            self.assertFalse(result['missing'])
            self.assertEqual(renderer.source_text(dark['url']), '$x$')
            selected = renderer.selected_url(dark['url'], '#ffffff')
            self.assertEqual(renderer.source_text(selected), '$x$')
            document = QTextDocument()
            document.setHtml(result['html'])
            self.assertEqual(formula_layout(document.begin()), INLINE)
            self.assertEqual(renderer.image_sources(document), [(2, '$x$')])
        finally:
            renderer.close()

    def test_selected_variant_keeps_shape_in_new_colour(self):
        image = QImage(2, 1, QImage.Format_ARGB32_Premultiplied)
        image.setPixelColor(0, 0, QColor(0, 0, 0, 255))
        image.setPixelColor(1, 0, QColor(0, 0, 0, 0))
        result = math_render.recolored(image, '#ffffff')
        self.assertEqual(result.pixelColor(0, 0).name(), '#ffffff')
        self.assertEqual(result.pixelColor(1, 0).alpha(), 0)

    def test_disk_cache_serves_png_and_svg_recolor_without_starting_service(self):
        svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 10"><rect width="20" height="10" fill="currentColor"/></svg>'
        script = (
            'import json, sys\n'
            f'SVG = {svg!r}\n'
            'for line in sys.stdin:\n'
            '    req = json.loads(line)\n'
            '    print(json.dumps({"id": req["id"], "svg": SVG, "width": 20.0, "height": 10.0, "depth": 2.0}), flush=True)\n'
        )
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / 'math.sqlite'
            light_style = {'color': '#111111', 'family': 'Sans Serif', 'px': 13, 'dpr': 1.0}
            dark_style = {'color': '#eeeeee', 'family': 'Sans Serif', 'px': 13, 'dpr': 1.0}
            r1 = math_render.MathRenderer([sys.executable, '-c', script], cache_path=db)
            try:
                table, complete = r1.wait_table([{'tex': 'x^2', 'display': False}], 5.0, light_style)
                self.assertTrue(complete and 'Ix^2' in table)
            finally:
                r1.close()
            # Restart with NO service at all: light color hits PNG cache, dark color hits SVG cache and recolors!
            r2 = math_render.MathRenderer(command=None, cache_path=db)
            try:
                t_light, ok_light = r2.wait_table([{'tex': 'x^2', 'display': False}], 5.0, light_style)
                self.assertTrue(ok_light and 'Ix^2' in t_light)
                t_dark, ok_dark = r2.wait_table([{'tex': 'x^2', 'display': False}], 5.0, dark_style)
                self.assertTrue(ok_dark and 'Ix^2' in t_dark)
                self.assertNotEqual(t_light['Ix^2']['src'], t_dark['Ix^2']['src'])
            finally:
                r2.close()

    def test_disk_cache_evicts_oldest_entries_when_over_budget(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / 'evict.sqlite'
            cache = math_render.FormulaDiskCache(db, limit_bytes=4096, prune_interval=1)
            try:
                payload = b'0' * 1500
                cache.put_image('k1', 10, 10, 10, 1.0, payload)
                cache.put_image('k2', 10, 10, 10, 1.0, payload)
                cache.put_image('k3', 10, 10, 10, 1.0, payload)
                self.assertLessEqual(cache.total_bytes(), 4096)
                self.assertIsNone(cache.get_image('k1'))
                self.assertIsNotNone(cache.get_image('k3'))
            finally:
                cache.close()


class PackagingTests(unittest.TestCase):
    def test_build_only_packages_stay_out_of_the_runtime_release(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'runtime'
            for name in ('ws', '@mathjax/src', '@esbuild/win32-x64', '@earendil-works/pi'):
                (source / 'node_modules' / name).mkdir(parents=True)
                (source / 'node_modules' / name / 'package.json').write_text('{}')
            (source / 'node_modules/.bin').mkdir()
            for shim in ('pi', 'pi.cmd', 'pi.ps1', 'esbuild', 'esbuild.cmd', 'esbuild.ps1'):
                (source / 'node_modules/.bin' / shim).write_text('')
            (source / 'package-lock.json').write_text(json.dumps({'packages': {
                '': {}, 'node_modules/ws': {}, 'node_modules/@earendil-works/pi': {'bin': {'pi': 'dist/cli.js'}},
                'node_modules/@mathjax/src': {'dev': True}, 'node_modules/esbuild': {'dev': True, 'bin': {'esbuild': 'bin/esbuild'}},
                'node_modules/@esbuild/win32-x64': {'dev': True, 'optional': True}}}))
            target = Path(folder) / 'release'
            shutil.copytree(source / 'node_modules', target, ignore=build_only_packages(source))
            self.assertEqual(sorted(path.relative_to(target).as_posix() for path in target.rglob('*') if path.is_file()),
                             ['.bin/pi', '.bin/pi.cmd', '.bin/pi.ps1', '@earendil-works/pi/package.json', 'ws/package.json'])


if __name__ == '__main__':
    unittest.main()
