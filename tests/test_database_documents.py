"""Native document and business-knowledge preflight contracts.

The helper is intentionally exercised through the same JSON boundary used by
the desktop host.  CI on unsupported platforms skips these cases because the
local database capability is Windows x64 only.
"""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

from app.database import SUPPORTED
from app.local_capabilities import request_assets


ROOT = Path(__file__).resolve().parents[1]


class NativeDocumentPreflightTests(unittest.TestCase):
    def setUp(self):
        if not SUPPORTED:
            self.skipTest("local database capability is Windows x64 only")
        executable = "umeko-local-capabilities.exe" if os.name == "nt" else "umeko-local-capabilities"
        if not (ROOT / "build" / "local-capabilities" / executable).is_file():
            self.skipTest("native local capabilities helper is not built")

    def invoke(self, operation, root, *paths, kind=None):
        arguments = {"path": str(root / "home"), "paths": [str(path) for path in paths]}
        if kind is not None:
            arguments["kind"] = kind
        return request_assets(ROOT, root / "assets", operation, timeout=10, **arguments)

    def test_docx_and_utf16_text_are_accepted(self):
        with TemporaryDirectory() as value:
            root = Path(value)
            docx = root / "guide.docx"
            with zipfile.ZipFile(docx, "w") as archive:
                archive.writestr("word/document.xml", "<w:document><w:t>业务说明</w:t></w:document>")
            text = root / "guide.txt"
            text.write_bytes("字段说明".encode("utf-16"))
            self.assertTrue(self.invoke("document-check", root, docx, text)["ok"])

    def test_document_errors_keep_per_file_messages(self):
        with TemporaryDirectory() as value:
            root = Path(value)
            empty = root / "empty.md"
            empty.write_text(" \n\t", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "该文档是空的"):
                self.invoke("document-check", root, empty)
            unsupported = root / "image.png"
            unsupported.write_bytes(b"png")
            with self.assertRaisesRegex(ValueError, "数据库参考文档支持"):
                self.invoke("document-check", root, unsupported)

    def test_rule_json_is_only_checked_for_readability(self):
        with TemporaryDirectory() as value:
            root = Path(value)
            rules = root / "rules.json"
            rules.write_text("this is deliberately not standard json", encoding="utf-8")
            descriptions = root / "descriptions.csv"
            descriptions.write_text("table,column,description\nitems,id,identifier\n", encoding="utf-8")
            self.assertTrue(self.invoke("rule-check", root, rules, kind="rules")["ok"])
            self.assertTrue(self.invoke("rule-check", root, descriptions, kind="descriptions")["ok"])

    def test_rule_kind_rejects_wrong_extension(self):
        with TemporaryDirectory() as value:
            root = Path(value)
            csv = root / "rules.csv"
            csv.write_text("name,value\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "业务规则支持导入"):
                self.invoke("rule-check", root, csv, kind="rules")
            json_file = root / "description.json"
            json_file.write_text("{}", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "字段说明支持导入"):
                self.invoke("rule-check", root, json_file, kind="descriptions")


if __name__ == "__main__":
    unittest.main()
