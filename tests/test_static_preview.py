import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.document_preview import DocumentPreview, read_preview
from app.static_preview import ASSET_LIMIT, StaticPreview


class StaticPreviewTests(unittest.TestCase):
    def test_relative_assets_traversal_hidden_files_size_and_revocation(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            root = directory / "site"
            root.mkdir()
            (root / "index.html").write_text('<link rel="stylesheet" href="style.css"><h1>Preview</h1>')
            (root / "style.css").write_text('h1{color:green}')
            (root / ".env").write_text('not-public')
            (directory / "outside.txt").write_text('outside')
            with (root / "large.js").open('wb') as stream:
                stream.truncate(ASSET_LIMIT + 1)
            preview = StaticPreview()
            try:
                url = preview.open(root / "index.html")
                with urllib.request.urlopen(url) as response:
                    self.assertIn(b'<h1>Preview</h1>', response.read())
                    self.assertEqual(response.headers['Referrer-Policy'], 'no-referrer')
                prefix = url.rsplit('/', 1)[0]
                with urllib.request.urlopen(prefix + '/style.css') as response:
                    self.assertIn(b'green', response.read())
                for path, status in [('/.env', 404), ('/%2e%2e/outside.txt', 404), ('/large.js', 413), ('/missing.js', 404)]:
                    with self.assertRaises(urllib.error.HTTPError) as error:
                        urllib.request.urlopen(prefix + path)
                    self.assertEqual(error.exception.code, status)
                preview.revoke()
                with self.assertRaises(urllib.error.HTTPError):
                    urllib.request.urlopen(url)
            finally:
                preview.close()

    def test_pdf_preview_serves_only_the_selected_file_and_supports_ranges(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            pdf = directory / '文稿.pdf'
            data = b'%PDF-1.7\npreview fixture\n%%EOF'
            pdf.write_bytes(data)
            (directory / 'other.pdf').write_bytes(data)
            (directory / 'index.html').write_text('<h1>Preview</h1>')
            reader = DocumentPreview()
            try:
                reader._state = read_preview(str(pdf), 'pdf')
                with patch('app.webview.configuration', return_value={'available': True}):
                    reader._presentation()
                self.assertEqual(reader.state['fileType'], 'pdf')
                self.assertEqual(reader.state['mode'], 'rendered')
                url = reader.state['previewUrl']
                with urllib.request.urlopen(urllib.request.Request(url, method='HEAD')) as response:
                    self.assertEqual(response.headers['Content-Type'], 'application/pdf')
                    self.assertEqual(response.headers['Content-Disposition'], 'inline')
                    self.assertEqual(response.headers['Accept-Ranges'], 'bytes')
                    self.assertEqual(response.read(), b'')
                for span, start, end in (('0-7', 0, 7), ('9-', 9, len(data) - 1), ('-5', len(data) - 5, len(data) - 1)):
                    request = urllib.request.Request(url, headers={'Range': f'bytes={span}'})
                    with urllib.request.urlopen(request) as response:
                        self.assertEqual(response.status, 206)
                        self.assertEqual(response.headers['Content-Range'], f'bytes {start}-{end}/{len(data)}')
                        self.assertEqual(response.read(), data[start:end + 1])
                with self.assertRaises(urllib.error.HTTPError) as error:
                    urllib.request.urlopen(urllib.request.Request(url, headers={'Range': 'bytes=999-'}))
                self.assertEqual(error.exception.code, 416)
                prefix = url.rsplit('/', 1)[0]
                for name in ('other.pdf', 'index.html'):
                    with self.assertRaises(urllib.error.HTTPError) as error:
                        urllib.request.urlopen(prefix + '/' + name)
                    self.assertEqual(error.exception.code, 404)
                reader.cancel()
                with self.assertRaises(urllib.error.HTTPError) as error:
                    urllib.request.urlopen(url)
                self.assertEqual(error.exception.code, 404)
            finally:
                reader.close()

    def test_preferences_are_global_per_type_and_survive_new_reader(self):
        saved = SimpleNamespace(data={'ui': {}}, save=Mock())
        reader = DocumentPreview(store=saved)
        with tempfile.TemporaryDirectory() as temporary:
            markdown = Path(temporary) / 'one.md'
            markdown.write_text('# Heading\n\n**Bold**')
            html = Path(temporary) / 'index.html'
            html.write_text('<h1>Hello</h1>')
            reader._state = read_preview(str(markdown))
            reader._presentation()
            self.assertEqual(reader.state['mode'], 'rendered')
            reader.setMode('markdown', 'source')
            self.assertEqual(reader.state['mode'], 'source')
            reader.setMode('html', 'source')
            self.assertEqual(saved.data['ui']['documentPreviewModes'], {'markdown': 'source', 'html': 'source'})
            other = DocumentPreview(store=saved)
            other._state = read_preview(str(html))
            with patch('app.webview.configuration', return_value={'available': True}):
                other._presentation()
                self.assertEqual(other.state['fileType'], 'html')
                self.assertEqual(other.state['mode'], 'source')
                other.setMode('html', 'rendered')
                self.assertTrue(other.state['previewUrl'].startswith('http://127.0.0.1:'))
                self.assertEqual(saved.data['ui']['documentPreviewModes']['markdown'], 'source')
                other.close()
            reader.close()

    def test_html_streams_past_asset_limit_and_missing_webview_keeps_preference(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'large.html'
            with path.open('wb') as stream:
                stream.write(b'<!doctype html><title>Report</title><!--')
                stream.seek(ASSET_LIMIT + 1)
                stream.write(b'--><p>END</p>')
            from app.cowork_study import CoworkStudy
            self.assertEqual(CoworkStudy._verified_output(path.resolve(), 'report'), {'title': 'Report'})
            reader = DocumentPreview()
            self.addCleanup(reader.close)
            reader._state = read_preview(str(path), defer_html=True)
            self.assertNotIn('text', reader.state)
            with patch('app.webview.configuration', return_value={'available': True}):
                reader.setMode('html', 'rendered')
                self.assertEqual(reader.state['mode'], 'rendered')
                self.assertTrue(reader.state['renderable'])
                with urllib.request.urlopen(reader.state['previewUrl']) as response:
                    self.assertEqual(response.headers.get_content_type(), 'text/html')
                    self.assertEqual(int(response.headers['Content-Length']), path.stat().st_size)
                    end = b''
                    for piece in iter(lambda: response.read(65536), b''):
                        end = (end + piece)[-10:]
                    self.assertEqual(end, b'<p>END</p>')
            path.write_text('<html>offline</html>')
            reader._state = read_preview(str(path))
            with patch('app.webview.configuration', return_value={'available': False}):
                reader.refreshWebPolicy()
                self.assertEqual(reader.state['mode'], 'source')
                self.assertEqual(reader._modes['html'], 'rendered')
                self.assertFalse(reader.state['renderable'])
                self.assertIn('网页预览组件', reader.state['renderNote'])
