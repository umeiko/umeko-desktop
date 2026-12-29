import codecs
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer
from PySide6.QtTest import QTest
from app.document_preview import READ_LIMIT, DocumentPreview, read_preview, document_kind, _decode_preview_text
from app.document_blocks import source_blocks, parse_markdown


def pump(ms):
    # QTest.qWait can starve the background reader of the GIL on Windows.
    # Run the actual event loop, as the desktop application does.
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


class DocumentPreviewTests(unittest.TestCase):
    def test_short_markdown_also_uses_isolated_block_virtualization(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'short.md'
            text = (
                '# 短文档\n\n顶部说明段落。\n\n'
                '| 列一 | 列二 |\n| --- | --- |\n| A | B |\n\n'
                '```html\n<div>hello</div>\n```\n\n'
                '![No network](http://127.0.0.1:1/never.png)\n'
            )
            path.write_text(text, encoding='utf-8')
            result = read_preview(str(path))
            self.assertTrue(result['chunked'])
            self.assertFalse(result['truncated'])
            self.assertEqual(result['html'], '')
            self.assertEqual(result['text'], text)
            self.assertEqual(''.join(b['text'] for b in result['_source']), text)
            table_blocks = [b for b in result['_blocks'] if '<table' in b.get('html', '')]
            self.assertEqual(len(table_blocks), 1)
            self.assertNotIn('顶部说明段落', table_blocks[0]['html'])
            self.assertTrue(all('<img' not in b.get('html', '') for b in result['_blocks']))
            code_blocks = [b for b in result['_blocks'] if b['kind'] == 'code']
            self.assertEqual(len(code_blocks), 1)
            self.assertEqual(code_blocks[0]['text'], '<div>hello</div>')

    def test_large_markdown_retains_entire_table_code_and_source(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'large.md'
            text = '# 大文档\n\n| Header | Value |\n| --- | --- |\n'
            text += ''.join(f'| row-{i} | **value** |\n' for i in range(5000))
            code = 'println!("测试𠮷");\n' * 5000
            text += '\n```rust\n' + code + '```\n\nEND-OF-DOCUMENT\n'
            path.write_text(text, encoding='utf-8')
            result = read_preview(str(path))
            self.assertTrue(result['chunked']);self.assertFalse(result['truncated'])
            self.assertEqual(result['text'], text)
            self.assertEqual(''.join(b['text'] for b in result['_source']), text)
            self.assertEqual(''.join(b['text'] for b in result['_blocks'] if b['kind']=='code'), code.rstrip())
            html=''.join(b['html'] for b in result['_blocks'])
            self.assertIn('row-4999', html);self.assertIn('END-OF-DOCUMENT', html)
            self.assertGreater(html.count('<th>Header</th>'), 100)

    def test_chunk_boundaries_and_parser_cancellation(self):
        text = ('🙂\n' * 301) + ('x' * 50000)
        blocks = list(source_blocks(text))
        self.assertEqual(''.join(b['text'] for b in blocks), text)
        self.assertTrue(all(len(b['text'])<=8192 and b['text'].count('\n')<=80 for b in blocks))
        with self.assertRaises(InterruptedError):parse_markdown('x' * 100000, cancelled=lambda:True)

    def test_parser_completes_large_input_after_initial_timeout(self):
        text = 'x' * 1_000_000
        blocks = parse_markdown(text)
        self.assertEqual(''.join(block['text'] for block in blocks), text)

    def test_packaged_parser_and_failure_keep_source_accessible(self):
        with patch('app.document_blocks.Path.is_dir', return_value=False):
            self.assertIn('<strong>bold</strong>', parse_markdown('**bold**')[0]['html'])
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'fallback.md';source='**paragraph**\n\n'*2000
            path.write_text(source,encoding='utf-8')
            with patch('app.document_preview.parse_markdown', side_effect=TimeoutError):
                result=read_preview(str(path))
            self.assertEqual(result['text'],source)
            self.assertEqual(''.join(b['text'] for b in result['_source']),source)
            self.assertFalse(result['truncated']);self.assertTrue(result['renderNote'])
            with patch('app.document_preview.MARKDOWN_LIMIT',4096):
                self.assertTrue(read_preview(str(path))['truncated'])

    def test_cache_reopens_without_parsing_and_invalidates_changed_files(self):
        app = QCoreApplication.instance() or QCoreApplication([])
        reader = DocumentPreview()
        def loaded():
            for _ in range(300):
                QTest.qWait(10);time.sleep(.001)
                if not reader.state.get('busy'):break
            self.assertNotIn('error', reader.state)
            self.assertFalse(reader.state.get('busy'))
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'cached.md';path.write_text('# Title\n\nParagraph\n\n'*500,encoding='utf-8')
            with patch('app.document_preview.parse_markdown', wraps=parse_markdown) as parser:
                reader.load(str(path),'markdown');loaded()
                self.assertEqual(reader.state['text'], '')
                self.assertGreater(reader.blocks.rowCount(), 0)
                reader.setMode('markdown','source')
                self.assertEqual(''.join(b['text'] for b in reader.blocks.rows),path.read_text(encoding='utf-8'))
                reader.cancel();reader.load(str(path),'markdown');loaded()
                self.assertEqual(parser.call_count, 1)
                path.write_text(path.read_text(encoding='utf-8')+'\nChanged!\n',encoding='utf-8')
                seen_busy_rows = []
                def observe_busy():
                    if reader.state.get('busy'):
                        seen_busy_rows.append(reader.blocks.rowCount())
                reader.changed.connect(observe_busy)
                try:
                    reader.load(str(path),'markdown');loaded()
                finally:
                    reader.changed.disconnect(observe_busy)
                self.assertEqual(seen_busy_rows, [0])
                self.assertEqual(parser.call_count, 2)
            reader.close()
            self.assertEqual(reader._cache_bytes,0)

    def test_large_sparse_files_long_lines_and_line_counts_are_bounded(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'huge.py'
            with path.open('wb') as stream:
                stream.write(b'x' * 270000)
                stream.truncate(512 * 1024 * 1024)
            result = read_preview(str(path))
            self.assertTrue(result['truncated'])
            self.assertTrue(result['highlight'])
            self.assertTrue(result['chunked'])
            self.assertEqual(''.join(row['text'] for row in result['_source']), 'x' * 270000)
            self.assertLessEqual(max(len(row['text']) for row in result['_source']), 2000)
            path.write_text('line\n' * 2000)
            result = read_preview(str(path), 'text')
            self.assertTrue(result['truncated'])
            self.assertLess(len(result['text'].splitlines()), 1001)

    def test_large_source_is_lossless_bounded_and_highlightable(self):
        from app.syntax_highlight import eligible
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'project.py'
            text = ('def compute():\n    return "𠮷"\n' * 11000
                    + 'a' * 2000 + '\n' + 'x' * 35000 + '\nprint(42)\n')
            path.write_bytes(text.encode())
            result = read_preview(str(path))
            self.assertTrue(result['highlight'])
            self.assertFalse(result['truncated'])
            self.assertEqual(result['lineCount'], text.count('\n') + 1)
            rows = result['_source']
            self.assertEqual(''.join(row['text'] for row in rows), text)
            self.assertTrue(all(eligible(row['text'], row['language']) for row in rows))
            with patch('app.document_preview.CODE_LIMIT', READ_LIMIT):
                result = read_preview(str(path))
            self.assertTrue(result['truncated'])
            self.assertTrue(result['highlight'])
            self.assertNotIn('\ufffd', result['text'])

    def test_large_html_opens_without_source_then_switches_and_falls_back(self):
        app = QCoreApplication.instance() or QCoreApplication([])
        reader = DocumentPreview()
        self.addCleanup(reader.close)
        def loaded():
            for _ in range(300):
                app.processEvents()
                if not reader.state.get('busy'):
                    break
                time.sleep(.005)
            self.assertFalse(reader.state.get('busy'))
            self.assertNotIn('error', reader.state)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'report.htm'
            text = '<!doctype html><!--' + 'x' * (5 << 20) + '--><p>END</p>'
            path.write_bytes(text.encode())
            with patch('app.webview.configuration', return_value={'available': True}):
                reader.load(str(path), 'file')
                loaded()
                self.assertTrue(reader.state['previewUrl'])
                self.assertFalse(reader.state['truncated'])
                self.assertEqual(reader.blocks.rowCount(), 0)
                reader.setMode('html', 'source')
                loaded()
                self.assertTrue(reader.state['highlight'])
                self.assertEqual(''.join(r['text'] for r in reader.blocks.rows), text)
                reader.setMode('html', 'rendered')
                self.assertTrue(reader.state['previewUrl'])
                self.assertEqual(reader.blocks.rowCount(), 0)
            with patch('app.webview.configuration', return_value={'available': False}):
                reader.load(str(path), 'file')
                loaded()
                self.assertEqual(reader.state['mode'], 'source')
                self.assertEqual(''.join(r['text'] for r in reader.blocks.rows), text)
                self.assertEqual(reader._modes['html'], 'rendered')
            reader.cancel()

    def test_utf16_empty_binary_missing_and_complex_markdown(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'notes.txt'
            path.write_text('中文\nhello', encoding='utf-16')
            self.assertEqual(read_preview(str(path))['text'], '中文\nhello')
            path.write_bytes(b'')
            self.assertEqual(read_preview(str(path))['text'], '')
            path.write_bytes(b'a\0b')
            self.assertIn('error', read_preview(str(path)))
            path.unlink()
            self.assertIn('error', read_preview(str(path)))
            path = path.with_suffix('.md');path.write_text('|' * 15000)
            result = read_preview(str(path))
            self.assertTrue(result['chunked']);self.assertFalse(result['truncated'])
            self.assertEqual(''.join(row['text'] for row in result['_source']), '|' * 15000)
            self.assertEqual(document_kind('CMakeLists.txt'), 'code')
            self.assertEqual(document_kind('/tmp/a.pdf', 'file'), '')
            self.assertEqual(document_kind('/tmp/a', 'text'), 'text')

    def test_gbk_without_bom_decodes_like_the_read_tool(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'gbk.txt'
            # Issue 344: BOM-less GBK text must preview as the same Chinese the
            # read tool returns instead of replacement characters.
            path.write_bytes('中文\nhello'.encode('gbk'))
            self.assertEqual(read_preview(str(path))['text'], '中文\nhello')
            # A prefix cut may land inside a multi-byte character: strict decodings
            # must not fail, the partial trailing character is dropped (no U+FFFD),
            # and the long line is bounded like any other preview.
            path.write_bytes(b'A' + '中'.encode('gbk') * (READ_LIMIT // 2 + 1))
            result = read_preview(str(path))
            self.assertTrue(result['truncated'])
            self.assertNotIn('\ufffd', result['text'])
            self.assertTrue(result['text'].startswith('A' + '中' * 200))
            # Bytes that are valid in neither encoding keep the legacy replacement
            # behavior instead of an error.
            path.write_bytes(b'\xff\xff\xff\xffab')
            result = read_preview(str(path))
            self.assertNotIn('error', result)
            self.assertIn('\ufffd', result['text'])

    def test_markdown_names_images_and_math_the_preview_shows_as_text(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'notes.md'
            for text, expected in (('# 标题\n\n正文 $5 和 $6 元\n', []),
                                   ('![销售图](chart.png)\n', ['image']),
                                   ('![销售图][chart]\n\n[chart]: chart.png\n', ['image']),
                                   ('增长率 $g = a/b$\n', ['math']),
                                   ('行内 \\(a+b\\) 和 \\[x^2\\]\n', ['math']),
                                   ('```bash\necho $$\n```\n\n```md\n![alt](img.png)\n```\n', []),
                                   ('行内代码 `$$` 和 `![alt](img.png)`\n', []),
                                   ('$$\nS = 1\n$$\n\n![图](a.png)\n', ['image', 'math'])):
                path.write_text(text, encoding='utf-8')
                self.assertEqual(read_preview(str(path), 'markdown')['textOnly'], expected, text)

    def test_open_preview_follows_changes_on_disk(self):
        app = QCoreApplication.instance() or QCoreApplication([])
        reader = DocumentPreview()
        def shown(expected):
            for _ in range(300):
                pump(10)
                if not reader.state.get('busy') and reader._text == expected:
                    return True
            return False
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'notes.txt'
            path.write_text('第一版\n', encoding='utf-8')
            reader.load(str(path), 'file')
            self.assertTrue(shown('第一版\n'))
            # In-place write, as the edit tool does.
            path.write_text('第二版\n', encoding='utf-8')
            self.assertTrue(shown('第二版\n'), reader._text)
            # Atomic replace, as many editors save; the watch must survive it.
            temporary = Path(directory) / 'notes.tmp'
            temporary.write_text('第三版\n', encoding='utf-8')
            for attempt in range(20):  # the preview may be reading the file at this moment
                try:
                    os.replace(temporary, path)
                    break
                except PermissionError:
                    QTest.qWait(50)
            self.assertTrue(shown('第三版\n'), reader._text)
            path.write_text('第四版\n', encoding='utf-8')
            self.assertTrue(shown('第四版\n'), reader._text)
            # A reload swaps the new text in without a busy, empty page.
            seen = []
            reader.changed.connect(lambda: seen.append((reader.state.get('busy'), reader._text)))
            path.write_text('第五版\n', encoding='utf-8')
            self.assertTrue(shown('第五版\n'), reader._text)
            self.assertNotIn(True, [busy for busy, _ in seen])
            self.assertNotIn('', [text for _, text in seen])
            # Deleted and recreated later: the old text stays, then the new file is followed.
            path.unlink()
            QTest.qWait(1200)
            self.assertEqual((reader._text, reader.state.get('error')), ('第五版\n', None))
            path.write_text('第六版\n', encoding='utf-8')
            self.assertTrue(shown('第六版\n'), reader._text)
            # A program writing every 300 ms: the preview refreshes about once a second,
            # not after every write and not only when the writes stop.
            refreshes = []
            reader.refreshed.connect(lambda: refreshes.append(time.monotonic()))
            QTest.qWait(1100)
            end = time.monotonic() + 3.2
            count = 0
            while time.monotonic() < end:
                count += 1
                path.write_text(f'持续写入 {count}\n', encoding='utf-8')
                pump(300)
            during = list(refreshes)
            # A read can land between the truncate and the write; the last write still shows.
            self.assertTrue(shown(f'持续写入 {count}\n'), reader._text)
            self.assertTrue(2 <= len(during) <= 4, during)
            self.assertTrue(all(b - a > 0.9 for a, b in zip(during, during[1:])), during)
            # A closed preview stops following the file.
            reader.cancel()
            path.write_text('第七版\n', encoding='utf-8')
            QTest.qWait(600)
            self.assertEqual(reader.state, {})
        reader.close()

    def test_slow_parse_shows_while_writes_continue(self):
        # A Markdown file that takes over a second to parse, written every 300 ms: each
        # read finishes and shows before the next starts, instead of the next refresh
        # cancelling it and nothing showing until the writes stop.
        import app.document_preview as module
        app = QCoreApplication.instance() or QCoreApplication([])
        original = module.read_preview
        def slow(path, kind='', cancelled=lambda: False):
            end = time.monotonic() + 1.2
            while time.monotonic() < end:
                if cancelled():
                    return {'path': path, 'busy': False}
                time.sleep(0.02)
            return original(path, kind, cancelled)
        original(__file__, 'markdown')  # import the parser before timing anything
        reader = DocumentPreview()
        with tempfile.TemporaryDirectory() as directory, patch.object(module, 'read_preview', slow):
            path = Path(directory) / 'notes.md'
            path.write_text('# 第一版\n', encoding='utf-8')
            reader.load(str(path), 'markdown')
            for _ in range(300):
                pump(10)
                if not reader.state.get('busy') and reader._text:
                    break
            self.assertEqual(reader._text, '# 第一版\n')
            refreshes = []
            reader.refreshed.connect(lambda: refreshes.append((time.monotonic(), reader._text)))
            pump(1100)
            end = time.monotonic() + 6.0
            count = 0
            while time.monotonic() < end:
                count += 1
                path.write_text(f'# 持续写入 {count}\n', encoding='utf-8')
                pump(300)
            during = list(refreshes)
            self.assertTrue(len(during) >= 2, during)
            self.assertTrue(all(text.startswith('# 持续写入') for _, text in during), during)
            self.assertTrue(all(b - a > 0.9 for (a, _), (b, _) in zip(during, during[1:])), during)
            # After the writes stop the last version shows.
            for _ in range(600):
                pump(10)
                if reader._text == f'# 持续写入 {count}\n':
                    break
            self.assertEqual(reader._text, f'# 持续写入 {count}\n')
            reader.cancel()
        reader.close()

    def test_pending_reload_waits_a_second_after_a_shown_refresh(self):
        # A reload scheduled before a refresh was shown must not show the next version
        # less than a second after it.
        import app.document_preview as module
        app = QCoreApplication.instance() or QCoreApplication([])
        import threading
        original = module.read_preview
        has_read = threading.Event()
        def slow(path, kind='', cancelled=lambda: False):
            # Read first, then take a while to finish, so a write during the wait is
            # not part of this read.
            result = original(path, kind, cancelled)
            has_read.set()
            end = time.monotonic() + 0.1
            while time.monotonic() < end:
                if cancelled():
                    return {'path': path, 'busy': False}
                time.sleep(0.01)
            return result
        reader = DocumentPreview()
        with tempfile.TemporaryDirectory() as directory, patch.object(module, 'read_preview', slow):
            path = Path(directory) / 'notes.txt'
            path.write_text('第一版\n', encoding='utf-8')
            reader.load(str(path), 'file')
            for _ in range(200):
                pump(10)
                if not reader.state.get('busy') and reader._text:
                    break
            self.assertEqual(reader._text, '第一版\n')
            shown = []
            reader.refreshed.connect(lambda: shown.append((time.monotonic(), reader._text)))
            reader._watcher.removePaths(reader._watcher.files())  # drive the timers by hand
            pump(1100)
            path.write_text('第二版\n', encoding='utf-8')
            has_read.clear()
            reader._refresh()  # a refresh read is now running
            reader._watcher.removePaths(reader._watcher.files())
            self.assertTrue(has_read.wait(2))  # that read already has the second version
            path.write_text('第三版，长一点\n', encoding='utf-8')
            reader._reload.start(400)  # scheduled before that refresh shows
            for _ in range(400):
                pump(10)
                if len(shown) >= 2:
                    break
            self.assertEqual(len(shown), 2, shown)
            self.assertGreater(shown[1][0] - shown[0][0], 0.95, shown)
            self.assertEqual([text for _, text in shown], ['第二版\n', '第三版，长一点\n'])
            reader.cancel()
        reader.close()

    def test_reload_state_edges(self):
        app = QCoreApplication.instance() or QCoreApplication([])
        reader = DocumentPreview()
        def wait(check):
            for _ in range(300):
                QTest.qWait(10)
                if check():
                    return True
            return False
        with tempfile.TemporaryDirectory() as directory, patch('app.webview.configuration', return_value={'available': True}):
            page = Path(directory) / 'page.html'
            page.write_text('<p>一</p>', encoding='utf-8')
            reader.load(str(page), 'file')
            self.assertTrue(wait(lambda: reader.state.get('previewUrl')), reader.state)
            first = reader.state['previewUrl']
            # An open HTML page gets a new address after the file changes, so the web view loads it again.
            page.write_text('<p>二</p>', encoding='utf-8')
            self.assertTrue(wait(lambda: reader.state.get('previewUrl') not in ('', first)), reader.state)
            # Each new change gets its retries again.
            reader._retries = 2
            reader._file_changed(str(page))
            self.assertEqual(reader._retries, 0)
            # Opening another file drops the old file's pending reload and refresh state.
            other = Path(directory) / 'other.txt'
            other.write_text('另一个', encoding='utf-8')
            reader._missing.start()
            reader.load(str(other), 'file')
            self.assertEqual((reader._reload.isActive(), reader._missing.isActive(), reader._refresh_generation), (False, False, -1))
            self.assertTrue(wait(lambda: reader._text == '另一个'))
            # A reload that fails while the first load is still busy shows the error instead of staying busy.
            reader._state = {'path': str(other), 'busy': True}
            reader._refresh_generation = reader._generation
            reader._completed(reader._generation, {'path': str(other), 'busy': False, 'error': '文件读取失败'})
            self.assertEqual((reader.state.get('busy'), reader.state.get('error')), (False, '文件读取失败'))
        reader.close()

    def test_legacy_text_edges_match_the_read_tool(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'edge.txt'
            # A euro sign that ends a truncated prefix is kept, not held back as a partial character.
            self.assertEqual(_decode_preview_text('价'.encode('gbk') + b'\x80', True), '价\u20ac')
            # 0x80 followed by digits looks like the start of a four-byte sequence to the
            # incremental decoder; the digits must not be lost, cut or not.
            for tail in (b'5', b'50', b'12'):
                raw = '中'.encode('gbk') + b'\x80' + tail
                for truncated in (False, True):
                    self.assertEqual(_decode_preview_text(raw, truncated), '中\u20ac' + tail.decode(), (raw, truncated))
            # A lead byte cut at the end of a prefix is dropped; the euro sign before it is kept.
            self.assertEqual(_decode_preview_text('中'.encode('gbk') + b'\x80\xd6', True), '中\u20ac')
            path.write_bytes('中'.encode('gbk') + b'\x8050')
            self.assertEqual(read_preview(str(path))['text'], '中\u20ac50')
            # Control characters in GB18030 text: the read tool calls it binary (#385), so
            # the preview keeps the replacement output instead of showing it as Chinese.
            path.write_bytes('价格'.encode('gbk') + b'\x01\x02')
            self.assertNotIn('价格', read_preview(str(path))['text'])
            # UTF-32 is refused by the read tool; do not show it as UTF-16 with NULs.
            path.write_bytes(b'\xff\xfe\x00\x00' + '中文'.encode('utf-32-le'))
            self.assertIn('error', read_preview(str(path)))
            # Invalid UTF-16 after a byte-order mark is refused by the read tool as well.
            path.write_bytes(b'\xff\xfe' + 'ab'.encode('utf-16-le') + b'\x00\xd8' + 'cd'.encode('utf-16-le'))
            self.assertIn('error', read_preview(str(path)))
            path.write_bytes(b'\xff\xfe' + '中文'.encode('utf-16-le'))
            self.assertEqual(read_preview(str(path))['text'], '中文')

    def test_code_page_936_euro_sign_decodes_like_the_read_tool(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'prices.txt'
            # Notepad "ANSI" on Chinese Windows (code page 936) stores the euro sign as
            # the single byte 0x80. The read tool's WHATWG gb18030 decoder returns
            # U+20AC; the preview must show the same text, not replacement characters.
            path.write_bytes('价格：'.encode('gbk') + b'\x8012.50\n' + '备注'.encode('gbk'))
            result = read_preview(str(path))
            self.assertNotIn('error', result)
            self.assertEqual(result['text'], '价格：\u20ac12.50\n备注')
            # 0x80 as the trail byte of a two-byte character is still that character.
            path.write_bytes(b'\x81\x80' + 'ab'.encode('gbk') + b'\x80')
            self.assertEqual(read_preview(str(path))['text'], '\u4e90ab\u20ac')

    def test_utf8_bom_keeps_utf8_even_with_invalid_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'utf8.txt'
            path.write_text('中文\nhello', encoding='utf-8-sig')
            self.assertEqual(read_preview(str(path))['text'], '中文\nhello')

            path.write_bytes(codecs.BOM_UTF8 + b'\x81A')
            self.assertEqual(read_preview(str(path))['text'], '\ufffdA')

    def test_one_reader_latest_request_and_cancellation_keep_ui_responsive(self):
        app = QCoreApplication.instance() or QCoreApplication([])
        entered, release = threading.Event(), threading.Event()
        calls = []
        def read(path, kind, **kwargs):
            calls.append(path)
            if path == 'slow': entered.set();release.wait(5)
            return {'path': path, 'text': path, 'busy': False}
        reader = DocumentPreview()
        with patch('app.document_preview.read_preview', side_effect=read):
            reader.load('slow', 'text');self.assertTrue(entered.wait(1))
            for index in range(50):reader.load(str(index), 'text')
            self.assertEqual(calls, ['slow'])
            ticks = []
            from PySide6.QtCore import QTimer
            timer = QTimer();timer.timeout.connect(lambda:ticks.append(1));timer.start(5)
            QTest.qWait(40);timer.stop();self.assertTrue(ticks)
            release.set()
            for _ in range(100):
                QTest.qWait(10)
                if reader.state.get('path') == '49' and not reader.state.get('busy'):break
            self.assertEqual(calls, ['slow', '49'])
            reader.cancel();QTest.qWait(30);self.assertEqual(reader.state, {})
