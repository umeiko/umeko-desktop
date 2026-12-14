"""Parity, bounds, and fallback tests for the native Rust `umeko-core` library."""
import os
import unittest
from unittest.mock import patch

from app import conversation_links, native_core, native_diagnostics, syntax_highlight, text_links


SAMPLES = {
    'python': '@dataclass\nclass Box:\n    def get(self, x: int = 42) -> str:\n        # 中文注释 😀\n        return f"𠮷={x}"\n',
    'javascript': '// js\nexport async function run(a = 1) { return `hi ${a}`; }\n',
    'typescript': 'interface Item { id: number; name: string }\nconst x: Item = { id: 1, name: "a" };\n',
    'json': '{"key": "value", "count": 42, "ok": true, "none": null}\n',
    'yaml': '# cfg\nname: "umeko"\nenabled: true\ncount: 3\n',
    'bash': '#!/bin/bash\nif [ "$USER" = "umeko" ]; then echo "ok"; fi\n',
    'powershell': '<# doc #>\nfunction Get-ItemInfo { param($Path = "C:\\a") return 1 }\n',
    'c': '#include <stdio.h>\nint main(void) { return 0; /* end */ }\n',
    'cpp': 'template<typename T> class Vec { public: size_t size() const { return 0; } };\n',
    'csharp': 'public class App { public async Task Run() { var s = "ok"; } }\n',
    'java': '@Override\npublic class Main { public static void main(String[] args) { int n = 7; } }\n',
    'go': 'package main\nfunc main() { s := `raw`; n := 10; _ = s; _ = n }\n',
    'rust': '#[derive(Debug)]\nfn parse<\'a>(s: &\'a str) -> Option<usize> { let r = r#"hi"#; Some(r.len()) }\n',
    'sql': '-- query\nSELECT COUNT(*) FROM messages WHERE id > 10 AND role = \'user\';\n',
    'html': '<!-- comment --><div class="card" data-id="1">&amp;</div>\n',
    'xml': '<root attr="1"><!-- x --><item/></root>\n',
    'css': '/* style */\n@media screen { .card { color: #ff00aa; width: 100%; } }\n',
    'diff': 'diff --git a/a b/a\n@@ -1,2 +1,2 @@\n-old\n+new\n',
}


class NativeCoreTests(unittest.TestCase):
    def setUp(self):
        native_core.reset_cache()

    def tearDown(self):
        native_core.reset_cache()

    def test_all_18_languages_produce_valid_utf16_spans(self):
        if not native_core.available():
            self.skipTest('umeko-core native library not built')
        valid_groups = set(syntax_highlight.COLORS[False].keys())
        self.assertEqual(set(SAMPLES.keys()), syntax_highlight.LANGUAGES)
        for lang, code in SAMPLES.items():
            with self.subTest(language=lang):
                tokens = syntax_highlight.tokenize(code, lang)
                self.assertGreater(tokens.count, 0)
                raw_lines = code.split('\n')
                for line_idx, spans in tokens.lines.items():
                    self.assertGreaterEqual(line_idx, 0)
                    self.assertLess(line_idx, len(raw_lines))
                    line_utf16 = len(raw_lines[line_idx].rstrip('\r').encode('utf-16-le')) // 2
                    for start, length, group in spans:
                        self.assertIn(group, valid_groups)
                        self.assertGreaterEqual(start, 0)
                        self.assertGreater(length, 0)
                        self.assertLessEqual(start + length, line_utf16)

    def test_link_scanner_matches_python_fallback_exactly(self):
        if not native_core.available():
            self.skipTest('umeko-core native library not built')
        corpus = [
            '😀 https://example.com/a?q=1#part http://localhost:8123 www.example.org',
            '结果：example.com，网址（www.example.org）。另见 https://example.com/a_(b).',
            'https://example.com\n```python\nhttps://example.org\n```\nwww.example.net\n~~~\nhttp://example.edu',
            '[文档](https://example.com/docs_(1)) 和 [站点](www.example.org/x) 以及 https://例子.中国/路径',
            'http://127.0.0.1:3000/x https://[::1]:3000 file:///tmp/a javascript:alert(1) https://user:pw@a.com',
            '纯文本没有链接 123/456 src/app.py:12 README.md example.com',
            'HTTP:不通 HTTPS:不通 www不通 中文http://example.com 随后 https://example.com/ok',
        ]
        for text in corpus:
            with self.subTest(text=text[:40]):
                native_links = conversation_links.recognize_links(text)
                native_fences = conversation_links.fenced_ranges(text)
                native_spans = text_links.resolve_spans(text, [], {}, lambda: False)
                with patch.dict(os.environ, {'UMEKO_DISABLE_NATIVE_CORE': '1'}):
                    native_core.reset_cache()
                    self.assertFalse(native_core.available())
                    py_links = conversation_links.recognize_links(text)
                    py_fences = conversation_links.fenced_ranges(text)
                    py_spans = text_links.resolve_spans(text, [], {}, lambda: False)
                native_core.reset_cache()
                self.assertEqual(native_links, py_links)
                self.assertEqual(native_fences, py_fences)
                self.assertEqual(native_spans, py_spans)

    def test_fallback_works_when_native_core_disabled(self):
        with patch.dict(os.environ, {'UMEKO_DISABLE_NATIVE_CORE': '1'}):
            native_core.reset_cache()
            self.assertFalse(native_core.available())
            links = conversation_links.recognize_links('see https://example.com')
            self.assertEqual(len(links), 1)
            self.assertEqual(links[0].target, 'https://example.com')
            fallbacks = {row['id']: row for row in native_diagnostics.fallbacks(probe=False)}
            self.assertIn('umeko-core', fallbacks)
            self.assertEqual(fallbacks['umeko-core']['stage'], 'disabled')

    def test_multibyte_http_prefix_and_lone_surrogate_never_crash(self):
        for text in (
            'HTTP:不通',
            'HTTPS:不通',
            'www不通',
            'http:a不通',
            'HTTP:不通 https://example.com/ok',
            'bad\ud800surrogate https://example.com/ok',
            '[' * 50000 + ' https://example.com/ok',
        ):
            with self.subTest(sample=text[:30]):
                links = conversation_links.recognize_links(text)
                if 'https://example.com/ok' in text:
                    self.assertEqual([item.target for item in links], ['https://example.com/ok'])
                else:
                    self.assertEqual(links, [])

    def test_runtime_ffi_failure_trips_fallback_and_records_diagnostics(self):
        class FailingLib:
            def umeko_core_scan_links(self, *_args):
                return False

        with patch.object(native_core, '_library', return_value=FailingLib()):
            self.assertIsNone(native_core.scan_links('https://example.com'))
        self.assertFalse(native_core.available())
        links = conversation_links.recognize_links('see https://example.com')
        self.assertEqual([item.target for item in links], ['https://example.com'])
        fallbacks = {row['id']: row for row in native_diagnostics.fallbacks(probe=False)}
        self.assertIn('umeko-core', fallbacks)
        self.assertEqual(fallbacks['umeko-core']['stage'], 'runtime')
        self.assertIn('scan_links', fallbacks['umeko-core']['reason'])


if __name__ == '__main__':
    unittest.main()
