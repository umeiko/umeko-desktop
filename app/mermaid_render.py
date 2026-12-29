"""Offline Mermaid previews. Only passive, bounded SVG reaches Qt Quick."""
import base64
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import hashlib
import math
import os
from pathlib import Path
import re
import subprocess
import sys
from xml.etree import ElementTree as ET

from PySide6.QtCore import QObject, QSaveFile, Signal, Slot, Qt
from PySide6.QtQml import QJSValue

from .pi_runtime import node_environment, node_executable

SERVICE = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[1])) / 'runtime/mermaid-service.cjs'
MAX_SOURCE = 24_000
MAX_SVG = 1024 * 1024
CACHE_BYTES = 12 * 1024 * 1024
_TAGS = set('svg defs marker g text tspan line rect path polygon polyline circle ellipse'.split())
_ATTRS = set(('id viewBox width height x x1 x2 y y1 y2 dx dy d points transform rx ry r cx cy '
              'markerWidth markerHeight refX refY orient markerUnits marker-start marker-end '
              'fill fill-opacity fill-rule stroke stroke-width stroke-opacity opacity stroke-linecap '
              'stroke-linejoin stroke-dasharray text-anchor font-size font-weight font-style').split())


def _rounded_line(points, arrow_start, arrow_end):
    """Round ELK bends while keeping the ends straight for the arrowheads."""
    coords = [tuple(map(float, pair.split(','))) for pair in points.split()]
    if len(coords) < 2:
        return ''

    def near(a, b, radius):
        scale = radius / max(math.dist(a, b), 0.001)
        return tuple(x + (y-x)*scale for x, y in zip(a, b))

    for i, j, arrow in ((0, 1, arrow_start), (-1, -2, arrow_end)):
        if arrow:
            gap = min(5, math.dist(coords[i], coords[j]) / 4)
            coords[i] = near(coords[i], coords[j], gap)
    path = ['M %g %g' % coords[0]]
    for i, (a, b, c) in enumerate(zip(coords, coords[1:], coords[2:])):
        radius = min(6, math.dist(a, b) / 2, math.dist(b, c) / 2)
        if i == 0:
            stem = 13 if arrow_start == 'url(#cls-inherit)' else 9
            radius = min(radius, max(0, math.dist(a, b) - stem))
        if i == len(coords) - 3:
            stem = 13 if arrow_end == 'url(#cls-inherit)' else 9
            radius = min(radius, max(0, math.dist(b, c) - stem))
        path.append('L %.2f %.2f Q %.2f %.2f %.2f %.2f' % (*near(b, a, radius), *b, *near(b, c, radius)))
    path.append('L %g %g' % coords[-1])
    return ' '.join(path)


def diagram_svg(data, dark):
    # QtSvg doesn't resolve the renderer's CSS variables. Materialize local
    # colors and drop stylesheets (including font imports) and all active content.
    if len(data) > MAX_SVG or b'<!' in data:
        raise ValueError('Invalid SVG')
    root = ET.fromstring(data)
    if root.tag != '{http://www.w3.org/2000/svg}svg':
        raise ValueError('No SVG')
    width, height = float(root.attrib['width']), float(root.attrib['height'])
    if not (0 < width <= 16000 and 0 < height <= 16000):
        raise ValueError('Diagram size')
    ink, muted, line, border, card, soft, bg = (
        ('#e4e4e7', '#c3c4ca', '#9b9da6', '#505157', '#303136', '#28292e', '#202126') if dark else
        ('#404044', '#55565b', '#84858b', '#dcdce0', '#f3f3f4', '#f9f9fa', '#ffffff'))
    colors = {'--bg': bg, '--fg': ink, '--_text': ink, '--_text-sec': muted,
              '--_text-muted': muted, '--_text-faint': line, '--_line': line, '--_arrow': line,
              '--_node-fill': card, '--_node-stroke': border, '--_inner-stroke': border,
              '--_group-fill': soft, '--_group-hdr': card, '--_key-badge': border}
    series = ('#6295ed', '#23aa90', '#be8bdf', '#ed9454', '#dd6b82')
    for el in root.iter():
        el.tag = el.tag.rsplit('}', 1)[-1]
        if el.tag not in _TAGS:
            raise ValueError('Unexpected SVG element')
        for child in list(el):
            if child.tag.endswith('}style'):
                el.remove(child)
        cls = el.get('class', '')
        shape = el.get('data-shape', '')
        if cls == 'node' or cls == 'edge-label' or cls == 'actor':
            for child in el:
                if child.tag.endswith('}rect'):
                    if cls == 'edge-label':
                        child.attrib.update(rx='13', ry='13', fill=bg,
                                            x=str(float(child.get('x')) - 3), width=str(float(child.get('width')) + 6),
                                            y=str(float(child.get('y')) + 2), height=str(float(child.get('height')) - 4))
                    elif shape in ('rectangle', 'rounded') or cls == 'actor':
                        child.attrib.update(rx='15', ry='15')
                        if el.get('data-decision'):
                            child.set('stroke-dasharray', '2 2')
                            child.set('fill', soft)
                    elif shape == 'stadium':
                        child.set('stroke', '#74767e' if dark else '#adadb3')
                if child.tag.endswith('}text'):
                    child.set('font-weight', '600')
                    if cls == 'edge-label':
                        child.set('font-size', '12')
        # QtSvg ignores dy on standalone text. Materialize the baseline offset.
        if el.tag == 'text' and 'y' in el.attrib and 'dy' in el.attrib:
            dy = el.attrib.pop('dy')
            offset = float(dy[:-2]) * float(el.get('font-size', '13')) if dy.endswith('em') else float(dy)
            el.set('y', str(float(el.get('y')) + offset))
        if el.tag == 'marker' and el.get('id') in ('arrowhead', 'arrowhead-start', 'seq-arrow'):
            reverse = el.get('id') == 'arrowhead-start'
            el.attrib.update(markerWidth='8', markerHeight='8', refX='2' if reverse else '5', refY='4')
            el[:] = [ET.Element('polyline', {'points': '5,1 2,4 5,7' if reverse else '2,1 5,4 2,7',
                                             'fill': 'none', 'stroke': line, 'stroke-width': '1.1'})]
        if el.tag == 'marker':
            # QtSvg otherwise inherits the dashed relationship's pen on the tip.
            for shape in el:
                shape.set('stroke-dasharray', 'none')
                if el.get('id') == 'cls-inherit':
                    shape.attrib.update(points='4,1 12,5 4,9', **{'stroke-width': '1.1'})
        # QtSvg orients a polyline's marker from the first segment. For
        # sequence self-calls the return leg runs in the opposite direction.
        if el.tag == 'polyline' and (cls in ('edge', 'class-relationship')
                                     or el.get('marker-end') in ('url(#seq-arrow)', 'url(#seq-arrow-open)')):
            path = _rounded_line(el.get('points', ''), el.get('marker-start'), el.get('marker-end'))
            if path:
                el.tag = 'path'
                el.set('d', path)
                del el.attrib['points']
        if cls.startswith('xychart-'):
            match = re.search(r'xychart-color-(\d+)', cls)
            color = series[int(match[1]) % len(series)] if match else border
            if 'xychart-bar' in cls:
                el.set('fill', color)
            else:
                el.set('fill', ink if el.tag == 'text' else 'none' if el.tag in ('line', 'path', 'polyline') else color)
            if match:
                el.set('stroke', color)
            if 'xychart-line-shadow' in cls:
                el.set('opacity', '0.12')
            elif 'xychart-line' in cls:
                el.set('stroke-width', '2.5')
        for attr, val in list(el.attrib.items()):
            if attr not in _ATTRS:
                del el.attrib[attr]
            elif attr in ('fill', 'stroke'):
                val = colors.get(val[4:-1], ink) if val.startswith('var(') else val
                el.set(attr, val if re.fullmatch(r'#[a-fA-F0-9]{3,8}|[a-zA-Z]+', val) else ink)
            elif attr.startswith('marker-') and not re.fullmatch(r'url\(#[\w-]+\)', val):
                del el.attrib[attr]
    root.set('xmlns', 'http://www.w3.org/2000/svg')
    # Keep connectors legible against the standard image viewer's dimmed backdrop.
    root.insert(0, ET.Element('rect', {'width': str(width), 'height': str(height), 'fill': bg}))
    svg = ET.tostring(root, encoding='utf-8')
    return dict(width=width, height=height, background=bg,
                url='data:image/svg+xml;base64,' + base64.b64encode(svg).decode('ascii'))


def _render(source, dark):
    try:
        result = subprocess.run([node_executable(), '--max-old-space-size=192', str(SERVICE)],
                                input=source.encode('utf-8'), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=6, check=True, env=node_environment(),
                                creationflags=0x08000000 if os.name == 'nt' else 0)
        return diagram_svg(result.stdout, dark)
    except (OSError, RuntimeError, subprocess.SubprocessError, ValueError, TypeError, KeyError, ET.ParseError):
        return {}


class MermaidRenderer(QObject):
    ready = Signal(str)
    _finished = Signal(str, object)
    _exported = Signal(str, str)
    error = Signal(str)

    def __init__(self, parent=None, attachments=None):
        super().__init__(parent)
        self.attachments = attachments
        self.exports = {}
        self._exported.connect(self._finish_export, Qt.QueuedConnection)
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix='mermaid')
        self.pending = set()
        self.cache = OrderedDict()
        self.weight = 0
        self.closed = False
        self._finished.connect(self._store, Qt.QueuedConnection)

    @Slot(str, bool, bool, result=str)
    def request(self, source, dark, retry=False):
        if self.closed or len(source) > MAX_SOURCE or not source.strip():
            return ''
        key = hashlib.sha256(source.encode(errors='surrogatepass') + bytes([dark])).hexdigest()
        if retry and self.cache.get(key) == {}:
            del self.cache[key]
        if key in self.cache:
            self.cache.move_to_end(key)
        elif key not in self.pending:
            if len(self.pending) >= 24:
                return ''
            self.pending.add(key)
            self.pool.submit(self._work, key, source, dark)
        return key

    def _work(self, key, source, dark):
        try:
            result = _render(source, dark)
        except Exception:
            # A failed worker must always release its slot and reveal the code.
            result = {}
        if not self.closed:
            self._finished.emit(key, result)

    @Slot(str, object)
    def _store(self, key, result):
        self.pending.discard(key)
        if self.closed:
            return
        self.cache[key] = result
        self.weight += len(result.get('url', ''))
        while len(self.cache) > 96 or self.weight > CACHE_BYTES:
            self.weight -= len(self.cache.popitem(last=False)[1].get('url', ''))
        self.ready.emit(key)

    @Slot(str, result='QVariantMap')
    def lookup(self, key):
        if not key:
            return {}
        return {'pending': True} if key in self.pending else self.cache.get(key, {})

    @Slot(str, QJSValue)
    def exportPng(self, key, callback):
        # Only a file action in the ordinary media menu writes to the profile.
        result = self.cache.get(key)
        if not result or self.closed or not self.attachments:
            self.error.emit('图片暂不可预览')
            return
        if key in self.exports:
            return
        self.exports[key] = callback
        self.pool.submit(self._export, key, result)

    def _export(self, key, result):
        from PySide6.QtGui import QImage, QPainter
        from PySide6.QtSvg import QSvgRenderer
        path = ''
        try:
            self.attachments.mkdir(parents=True, exist_ok=True)
            target = self.attachments / f'mermaid-{key[:24]}.png'
            svg = QSvgRenderer(base64.b64decode(result['url'].split(',', 1)[1]))
            width, height = result['width'], result['height']
            scale = min(3, 4096 / max(width, height))
            image = QImage(math.ceil(width * scale), math.ceil(height * scale), QImage.Format_RGB32)
            if not svg.isValid() or image.isNull():
                return
            with QPainter(image) as painter:
                svg.render(painter)
            file = QSaveFile(str(target))
            if file.open(QSaveFile.WriteOnly) and image.save(file, 'PNG') and file.commit():
                path = str(target)
        finally:
            if not self.closed:
                self._exported.emit(key, path)

    @Slot(str, str)
    def _finish_export(self, key, path):
        callback = self.exports.pop(key, None)
        if callback and not self.closed:
            if path:
                callback.call([QJSValue(path)])
            else:
                self.error.emit('图片保存失败')

    @Slot()
    def close(self):
        self.closed = True
        self.exports.clear()
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.cache.clear()
        self.pending.clear()
        self.weight = 0
