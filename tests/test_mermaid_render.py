"""Real offline layout geometry, SVG safety and source-preserving failure paths."""
import base64
import math
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

from PySide6.QtCore import QCoreApplication
from PySide6.QtQml import QJSEngine
from PySide6.QtSvg import QSvgRenderer

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import mermaid_render as renderer
from app import native_core
from app.transcript_index import text_fragments


FLOW = """flowchart TD
    A([用户发送消息]) --> B[Umeko 智能体]
    B --> C{需要调用工具吗？}
    C -->|是| D[执行工具]
    D --> E[获取执行结果]
    E --> B
    C -->|否| F[生成最终回复]
    F --> G([展示给用户])"""


class MermaidTests(unittest.TestCase):
    def test_fragmentation_never_suggests_a_partial_graph_is_complete(self):
        block = '~~~mermaid\n' + FLOW + '\n~~~'
        chunks = list(text_fragments('intro\n' * 30 + block, limit=len(block) + 1))
        self.assertEqual(chunks[-1], block)
        first, *rest = text_fragments(block, limit=88)
        self.assertTrue(first.startswith('~~~mermaid'))
        self.assertFalse(first.endswith('~~~'))
        self.assertTrue(rest)
        self.assertTrue(all(chunk.startswith('~~~\n') for chunk in rest))

    def test_streaming_source_is_not_rendered(self):
        from PySide6.QtGui import QGuiApplication
        app = QCoreApplication.instance() or QGuiApplication([])
        engine = QJSEngine()
        script = (ROOT / 'app/qml/markdown.js').read_text(encoding='utf-8').replace('.pragma library', '', 1)
        self.assertFalse(engine.evaluate(script).isError())
        js = engine.globalObject().property('blocks')
        for closing, incomplete in [('', True), ('\n~~~', True), ('\n~~~~', False)]:
            text = '~~~~Mermaid\n' + FLOW + closing
            blocks = js.call([engine.toScriptValue(v) for v in (text, True, False)]).toVariant()
            self.assertEqual(bool(blocks[0].get('incomplete')), incomplete)
            rust = native_core.split_blocks(text)
            if rust is not None:
                self.assertEqual(rust, blocks)

    def test_active_and_remote_content_cannot_reach_qt(self):
        def svg(body):
            return b'<svg xmlns="http://www.w3.org/2000/svg" width="60" height="40">' + body + b'</svg>'

        for body in (b'<script/>', b'<image href="file:///test"/>', b'<foreignObject/>', b'<use href="#g"/>'):
            with self.assertRaises(ValueError):
                renderer.diagram_svg(svg(body), False)
        result = renderer.diagram_svg(svg(b'<style>@import url(https://invalid)</style>'
                                          b'<rect fill="url(https://invalid)" onclick="go()" />'), False)
        clean = base64.b64decode(result['url'].split(',', 1)[1])
        self.assertNotIn(b'http:', clean.replace(b'http://www.w3.org/2000/svg', b''))
        self.assertNotIn(b'https:', clean)
        self.assertNotIn(b'onclick', clean)

    def test_bounded_dedup_and_retry(self):
        service = renderer.MermaidRenderer()
        self.addCleanup(service.close)
        with patch.object(service.pool, 'submit') as submit:
            self.assertFalse(service.request('a' * (renderer.MAX_SOURCE + 1), False))
            key = service.request(FLOW, False)
            self.assertEqual(service.request(FLOW, False), key)
            self.assertEqual(submit.call_count, 1)
            self.assertTrue(service.lookup(key)['pending'])
            service._store(key, {})
            self.assertEqual(service.lookup(key), {})
            service.request(FLOW, False, True)
            self.assertEqual(submit.call_count, 2)
            self.assertNotEqual(service.request(FLOW, True), key)
            with patch.object(renderer, 'CACHE_BYTES', 8):
                service._store(key, {'url': '123456789'})
                self.assertNotIn(key, service.cache)
                self.assertEqual(service.weight, 0)
                self.assertEqual(service.lookup(key), {})

    def test_missing_node_and_timeout_return_source(self):
        for failure in (FileNotFoundError(), subprocess.TimeoutExpired('node', 6)):
            with patch.object(renderer.subprocess, 'run', side_effect=failure):
                self.assertEqual(renderer._render(FLOW, False), {})


@unittest.skipUnless(renderer.SERVICE.is_file(), 'run prepare_runtime.py first')
class MermaidLayoutTests(unittest.TestCase):
    def test_round_trip_through_qtsvg(self):
        from PySide6.QtGui import QGuiApplication
        app = QCoreApplication.instance() or QGuiApplication([])
        for source in (FLOW, 'sequenceDiagram\n A->>B: request\n B-->>A: response',
                       'stateDiagram-v2\n [*] --> On\n On --> Off',
                       'classDiagram\nExporter <|.. HTML\nExporter ..> Report : reads',
                       'erDiagram\nCUSTOMER ||--o{ ORDER : places',
                       'xychart-beta\n x-axis [Jan, Feb, Mar]\n y-axis 0 --> 100\n bar [40,60,80]\n line [20,45,50]'):
            with self.subTest(source=source):
                raw = renderer._render(source, False)
                self.assertTrue(raw)
                svg = base64.b64decode(raw['url'].split(',', 1)[1])
                self.assertTrue(QSvgRenderer(svg).isValid())
                self.assertNotIn(b'@import', svg)
                self.assertNotIn(b'var(', svg)
                if source == FLOW:
                    self.assertIn(b'stroke-dasharray="2 2"', svg)
                    self.assertIn('需要调用工具吗？'.encode(), svg)
                if source.startswith('classDiagram'):
                    root = ET.fromstring(svg)
                    self.assertIsNotNone(root.find('.//{*}path[@marker-end="url(#cls-arrow)"]'))
                    for tip in root.findall('.//{*}marker/*'):
                        self.assertEqual(tip.get('stroke-dasharray'), 'none')
                if source.startswith('xychart'):
                    self.assertIsNotNone(ET.fromstring(svg).find('.//{*}path[@stroke-width="2.5"]'))

    def test_sequence_self_calls_return_towards_the_lifeline(self):
        from PySide6.QtGui import QGuiApplication, QImage, QPainter
        app = QCoreApplication.instance() or QGuiApplication([])
        src = ('sequenceDiagram\n    participant A as 学习助手\n    participant B as 本地资料库\n'
               '    A->>A: 检查标题和来源\n    A-->>A: 核对引用\n    A-)A: 异步检查\n    A->>B: 保存')
        svg = base64.b64decode(renderer._render(src, False)['url'].split(',', 1)[1])
        root = ET.fromstring(svg)
        paths = root.findall('.//{*}path[@marker-end]')
        self.assertEqual(len(paths), 3)
        self.assertEqual(paths[1].get('stroke-dasharray'), '6 4')
        self.assertEqual(paths[2].get('marker-end'), 'url(#seq-arrow-open)')
        self.assertEqual(len(root.findall('.//{*}line[@marker-end]')), 1)
        for path in paths:
            parts = path.get('d').split()
            self.assertEqual(parts.count('Q'), 2)
            self.assertGreater(float(parts[-5]), float(parts[-2]))
            self.assertAlmostEqual(float(parts[-2]) - float(parts[1]), 5, delta=0.01)

        # Check Qt's marker orientation, not just the coordinates in the SVG.
        diagram = QSvgRenderer(svg)
        image = QImage(diagram.defaultSize() * 4, QImage.Format_RGB32)
        with QPainter(image) as painter:
            diagram.render(painter)
        x, y = map(float, paths[0].get('d').split()[-2:])
        scale = image.width() / float(root.get('width'))
        px, py = round(x * scale), round(y * scale)
        def wing(dx):
            return min(image.pixelColor(px + dx, py - dy).lightness() for dy in range(5, 12))
        self.assertLess(wing(8), wing(-8))

    def test_independent_ports_and_short_arrows(self):
        for source, count in [(FLOW, 7), ('graph LR;A-->B; B-->C; C-->A', 3),
                              ('graph TD;A-->|again|A', 1), ('graph TD;A-->B & C & D;B & C & D-->E', 6),
                              ('flowchart TD;A-->B{OK?};B-- 是 -->C;B-- 否 -->D;D-->A', 4)]:
            with self.subTest(source=source):
                svg = subprocess.check_output([renderer.node_executable(), str(renderer.SERVICE)],
                                              input=source.encode(), timeout=10)
                root = ET.fromstring(svg)
                boxes = {}
                for group in root.findall('.//{*}g[@class="node"]'):
                    rect = group.find('{*}rect')
                    boxes[group.get('data-id')] = [float(rect.get(k)) for k in ('x', 'y', 'width', 'height')]
                edges = root.findall('.//{*}polyline[@class="edge"]')
                self.assertEqual(len(edges), count)
                ends = []
                for edge in edges:
                    points = [tuple(map(float, pair.split(','))) for pair in edge.get('points').split()]
                    self.assertGreaterEqual(math.dist(*points[-2:]), 12)
                    if edge.get('data-to') == 'B':
                        ends.append(points[-1])
                    for name, (x, y, w, h) in boxes.items():
                        if name in (edge.get('data-from'), edge.get('data-to')):
                            continue
                        for (ax, ay), (bx, by) in zip(points, points[1:]):
                            self.assertFalse(min(ax, bx) < x + w and max(ax, bx) > x and
                                             min(ay, by) < y + h and max(ay, by) > y, name)
                if source == FLOW:
                    self.assertEqual(len(ends), 2)
                    self.assertGreater(math.dist(*ends), 20)
                    self.assertEqual(len(root.findall('.//{*}g[@class="edge-label"]')), 2)
                    # Check what Qt receives, after corner rounding and arrow offsets.
                    data = renderer.diagram_svg(svg, False)
                    styled = ET.fromstring(base64.b64decode(data['url'].split(',', 1)[1]))
                    paths = styled.findall('.//{*}path[@marker-end]')
                    self.assertEqual(len(paths), len(edges))
                    for edge, path in zip(edges, paths):
                        target = edge.get('data-to')
                        if target not in ('C', 'E'):
                            continue
                        segments = path.get('d').split()
                        start_x, start_y = map(float, segments[-5:-3])
                        tip_x, tip_y = map(float, segments[-2:])
                        self.assertAlmostEqual(start_x, tip_x, delta=0.01)
                        self.assertGreaterEqual(tip_y - start_y, 9)
                        self.assertAlmostEqual(boxes[target][1] - tip_y, 5, delta=0.01)

    def test_unsupported_broken_or_oversize_input(self):
        for source in ('pie\n "A": 1', 'flowchart TD\nA-->', 'graph LR;A-->B;B-->|x|',
                       'graph LR;A-->B;click B "https://example.invalid"', 'graph TD\n' + 'A\n' * 513):
            with self.subTest(source=source):
                self.assertFalse(renderer._render(source, False))
