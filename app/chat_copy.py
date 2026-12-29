"""Render selected plain text in a worker, including unloaded display pages."""
import json
import zlib
from PySide6.QtGui import QGuiApplication, QTextDocument
from PySide6.QtQml import QJSEngine

from .math_render import restore
from .transcript_index import connect, StaleIndex


def _indexed_selection(snapshot, first, last, loaded):
    loaded = loaded or {}
    positions = range(first, last + 1)
    last_missing = next((row for row in reversed(positions) if row not in loaded), None)
    if last_missing is None:
        for row in positions:
            yield row, loaded[row]
        return

    # Keep the original row coordinates throughout the read transaction.
    offset = snapshot.row_offset
    with connect(snapshot.database) as db:
        db.execute('BEGIN')
        meta = dict(db.execute("SELECT key,value FROM meta WHERE key IN ('revision','prefix_revision','prefix_rows')"))
        if int(meta.get('revision', -1)) != snapshot.revision:
            # An append can update the index without changing every visible row.
            same_prefix = (int(meta.get('prefix_revision', -1)) == snapshot.revision
                           and last_missing + offset < int(meta.get('prefix_rows', 0)))
            if not same_prefix:
                raise StaleIndex('聊天内容已更新，请重新选择后再试')
        rows = iter(db.execute('SELECT seq,body,continuation FROM display WHERE seq>=? AND seq<=? ORDER BY seq',
                               (first + offset, last_missing + offset)))
        entry = next(rows, None)
        for row in positions:
            if row in loaded:
                yield row, loaded[row]
                continue
            seq = row + offset
            while entry is not None and entry['seq'] < seq:
                entry = next(rows, None)
            if entry is None or entry['seq'] != seq:
                raise StaleIndex('聊天内容已更新，请重新选择后再试')
            message = json.loads(zlib.decompress(entry['body']))
            message['continuation'] = bool(entry['continuation'])
            yield row, message


def selected_text(script, snapshot, overlay, anchor, cursor, expanded, loaded=None):
    def order(value):
        return value['row'], value['block'], value['offset']
    start, end = sorted((anchor, cursor), key=order)
    engine = QJSEngine()
    result = engine.evaluate(script.replace('.pragma library', '', 1))
    if result.isError():
        raise RuntimeError(result.toString())
    document, pieces = QTextDocument(), []
    formulas = None
    if isinstance(QGuiApplication.instance(), QGuiApplication):
        from .math_render import shared
        formulas = shared()
    base = snapshot.count if snapshot else 0

    def append(row, message):
        expression = 'selectionSegments(' + json.dumps(message) + ',' + str(row) + ',' + json.dumps(expanded) + ')'
        value = engine.evaluate(expression)
        if value.isError():
            raise RuntimeError(value.toString())
        for segment in value.toVariant():
            sources = []
            if segment.get('markdown'):
                from . import native_core
                spans = engine.evaluate('mathRequests(mathSpans(' + json.dumps(segment['text']) + '))').toVariant() if formulas else []
                table = formulas.wait_table(spans, 2.0)[0] if spans else None
                formatted = engine.evaluate('forQt(' + json.dumps(segment['text']) + ',' + json.dumps(table) + ')').toString()
                html = native_core.render_markdown_html(formatted, False, 13)
                if html is not None:
                    document.setHtml(html)
                else:
                    document.setMarkdown(formatted)
                if table:
                    sources = formulas.image_sources(document)
            else:
                document.setPlainText(segment['text'])
            text = document.toPlainText()
            raw = text.encode('utf-16-le', errors='surrogatepass')
            first, last = (row, segment['block'], 0), (row, segment['block'], len(raw) // 2)
            if last <= order(start) or first >= order(end):
                continue
            lo = start['offset'] if first < order(start) else 0
            hi = end['offset'] if last > order(end) else len(raw) // 2
            selected = restore(raw[lo * 2:hi * 2], sources, lo)
            if segment.get('copyPrefix') and (start['row'] < row or start['block'] < segment['block']):
                from . import native_core
                prefix_html = native_core.render_markdown_html(segment['copyPrefix'], False, 13)
                if prefix_html is not None:
                    document.setHtml(prefix_html)
                else:
                    document.setMarkdown(segment['copyPrefix'])
                prefix = document.toPlainText()
                if selected.startswith(prefix):
                    selected = selected[len(prefix):]
            if segment.get('copyJoin') and pieces:
                pieces[-1] += ('' if segment['copyJoin'] == 'direct' or pieces[-1].endswith('\n') else '\n') + selected
            else:
                pieces.append(selected)

    if snapshot and start['row'] < base:
        first, last = max(0, start['row']), min(base - 1, end['row'])
        for row, message in _indexed_selection(snapshot, first, last, loaded):
            append(row, message)
    for row in range(max(base, start['row']), min(base + len(overlay), end['row'] + 1)):
        append(row, overlay[row - base])
    return '\n\n'.join(pieces).replace('\u2029', '\n').replace('\u2028', '\n')
