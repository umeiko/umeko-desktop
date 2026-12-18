"""Check translatable source literals, including backend errors rendered by I18n."""
import ast
import json
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
QML = ROOT / "app/qml"
QUOTED = re.compile(r'"(?:[^"\\\n]|\\.)*"')
CJK = re.compile(r"[\u3400-\u9fff]")


def literals(path):
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".py":
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                yield node.lineno, node.value
    else:
        for line, code in enumerate(text.splitlines(), 1):
            if code.strip() == "#[cfg(test)]":
                break
            if not code.lstrip().startswith("//"):
                for match in QUOTED.finditer(code):
                    if CJK.search(match[0]):
                        yield line, json.loads(match[0])


class DatabaseTranslations(unittest.TestCase):
    def test_database_translations(self):
        english = (QML / "english.js").read_text(encoding="utf-8")
        keys = {json.loads(m[0]) for m in QUOTED.finditer(english)
                if english[m.end():m.end()+1] == ":"}
        missing = []
        for path in [ROOT / "app/database.py", ROOT / "app/database_sources.py", ROOT / "app/local_capabilities.py",
                     QML / "AgentPage.qml", QML / "DesktopPluginMenu.qml", QML / "WebPane.qml",
                     QML / "LocalCapabilitiesDialog.qml", *QML.glob("Database*.qml"),
                     ROOT / "native/local-capabilities/src/data_qa.rs",
                     ROOT / "native/local-capabilities/src/bin/umeko-data-launcher.rs"]:
            for line, value in literals(path):
                if CJK.search(value) and value not in keys:
                    missing.append((path.name, line, value))
        self.assertFalse(missing, missing)
