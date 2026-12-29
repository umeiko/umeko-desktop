"""Prepare immutable history bodies in the paging worker, never in the GUI loop."""
import hashlib
import json
import re
from pathlib import Path

from PySide6.QtGui import QGuiApplication, QTextDocument
from PySide6.QtQml import QJSEngine
import shiboken6

# How long one history batch waits for its formula images before the rest stay as source.
FORMULA_WAIT = 4.0
# First-frame open caps formula wait so a cold or busy math process cannot freeze opening.
FIRST_FRAME_FORMULA_WAIT = 0.6
IMAGE = re.compile(r'<img\b[^>]*>', re.I)


class LocalDocument(QTextDocument):
    def loadResource(self, kind, url):
        return None


def _keep_formula(match):
    tag = match.group(0)
    return tag if 'src="image://umath/' in tag else '[图片]'


class HistoryPresentation:
    def __init__(self):
        from .transcript_index import WeightedLRU
        self.cache = WeightedLRU(24 * 1024 * 1024)
        self.script = (Path(__file__).parent / 'qml/markdown.js').read_text(encoding='utf-8').replace('.pragma library', '', 1)

    def prepare(self, rows, cancelled=lambda: False, *, formula_wait=FORMULA_WAIT):
        engine = None
        gui = isinstance(QGuiApplication.instance(), QGuiApplication)
        renderer = style = None
        if gui:
            from .math_render import shared
            renderer = shared()
            style = renderer.style()
        style_key = json.dumps(style, sort_keys=True)

        def js():
            nonlocal engine
            if engine is None:
                engine = QJSEngine()
                engine.evaluate(self.script)
            return engine

        def call(name, *arguments):
            engine = js()
            return engine.globalObject().property(name).call([engine.toScriptValue(value) for value in arguments])

        def key(text, compact, formulas=None):
            # Formula bodies depend on the text colour, font and scale, and on
            # whether every formula was ready; plain bodies do not.
            extra = '' if formulas is None else '\0' + style_key + '\0' + str(formulas)
            return hashlib.sha256((str(compact) + '\0' + text + extra).encode('utf-8')).digest()

        def cached(text, compact):
            for formulas in (None, True):
                value = self.cache.get(key(text, compact, formulas))
                if value is not None:
                    return value
            return None

        # Pass 1: split new bodies into blocks and collect their formulas.
        from . import native_core
        pending = {}
        def want(text, compact):
            if cached(text, compact) is not None or (text, compact) in pending:
                return
            blocks = native_core.split_blocks(text, True, compact)
            if blocks is None:
                blocks = call('blocks', text, True, compact).toVariant()
            spans = []
            if gui:
                for block in blocks:
                    if not block['code'] and ('$' in block['text'] or '\\' in block['text']):
                        spans.extend(span for span in call('mathSpans', block['text']).toVariant() if span['closed'])
            pending[text, compact] = blocks, spans

        for row in rows.values():
            activity = row.get('activity', [])
            if activity:
                for position, step in enumerate(activity):
                    if step.get('kind') == 'text' and not step.get('error'):
                        want(step.get('text', ''), position < len(activity) - 1)
            elif row.get('role') == 'assistant' and not row.get('error'):
                want(row.get('text', ''), False)
            if cancelled():
                return {}

        # Wait here, on the paging worker, so a body is cached and shown once,
        # with its final formula images and height.
        table, complete = {}, True
        requests = [{'tex': span['tex'], 'display': span['display']} for _blocks, spans in pending.values() for span in spans]
        if cancelled():
            return {}
        if requests and renderer is not None:
            try:
                table, complete = renderer.wait_table(requests, formula_wait, style, cancelled=cancelled)
            except TypeError as exc:
                if 'unexpected keyword argument' not in str(exc):
                    raise
                table, complete = renderer.wait_table(requests, formula_wait, style)
            if cancelled():
                return {}

        def blocks(text, compact=False):
            value = cached(text, compact)
            if value is not None:
                return value
            if (text, compact) not in pending:  # evicted since pass 1
                want(text, compact)
            raw_result, spans = pending[text, compact]
            result = [dict(block) for block in raw_result]
            missing_formula = bool(
                spans
                and not complete
                and any((('D' if span['display'] else 'I') + span['tex']) not in table for span in spans)
            )
            if gui:
                for block in result:
                    if cancelled():
                        return None
                    if not block['code']:
                        # If any formula in this body timed out, omit static pre-rendered HTML
                        # so QML renders immediately via markup() and subscribes to
                        # mathRenderer.revision to swap in images as soon as they finish.
                        if missing_formula and ('$' in block['text'] or '\\' in block['text']):
                            block.pop('html', None)
                            continue
                        if spans or '<br' in block['text'].lower() or '](' in block['text']:
                            normalized = call('forQt', block['text'], table if spans else None, None, True).toString()
                        else:
                            normalized = block['text']
                        html = native_core.render_markdown_html(normalized, False, 13)
                        if html is None:
                            document = LocalDocument()
                            document.setMarkdown(normalized)
                            html = document.toHtml()
                            # Inherit the current theme/font instead of baking the
                            # worker's application default font into cached HTML.
                            html = re.sub(r'<body[^>]*>', '<body>', html)
                            html = IMAGE.sub(_keep_formula, html)
                            if spans:
                                html = renderer.retag(html)
                        block['html'] = html
            if missing_formula:
                return result
            return self.cache.put(key(text, compact, complete if spans else None), result)

        prepared = {}
        try:
            for index, row in rows.items():
                if cancelled():
                    break
                result = dict(row)
                activity = row.get('activity', [])
                if activity:
                    result['activity'] = [dict(step) for step in activity]
                    for position, step in enumerate(result['activity']):
                        if step.get('kind') == 'text' and not step.get('error'):
                            step['_rendered'] = blocks(step.get('text', ''), position < len(activity) - 1)
                elif row.get('role') == 'assistant' and not row.get('error'):
                    result['_rendered'] = blocks(row.get('text', ''))
                if not cancelled():
                    prepared[index] = result
            return prepared
        finally:
            if engine is not None:
                shiboken6.delete(engine)
