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
        keys = [json.loads(m[0]) for m in QUOTED.finditer(english)
                if english[m.end():m.end()+1] == ":"]
        for key in ("启动失败", "数据库", "正在启动", "已就绪", "运行中", "更多操作"):
            self.assertEqual(keys.count(key), 1, key)
        self.assertIn('"启动失败": "Startup failed"', english)
        keys = set(keys)
        missing = []
        for path in [ROOT / "app/database.py", ROOT / "app/database_sources.py", ROOT / "app/local_capabilities.py",
                     *QML.glob("Database*.qml"), QML / "DesktopPluginMenu.qml",
                     QML / "LocalCapabilitiesDialog.qml", ROOT / "umeko-plugins/database/manifest.json",
                     ROOT / "native/local-capabilities/src/main.rs",
                     ROOT / "native/local-capabilities/src/data_qa.rs",
                     ROOT / "native/local-capabilities/src/bin/umeko-data-launcher.rs"]:
            for line, value in literals(path):
                database = "数据库" in value or "Database" in value
                if path.name in {"main.rs", "LocalCapabilitiesDialog.qml"} and not database:
                    continue
                if path.name == "local_capabilities.py" and not database and value not in {
                    "会话进程尚未退出，未更改组件库", "已暂停，下次会从中断的位置继续下载。",
                    "磁盘空间不足，请清理一些空间后再试。", "还缺这些文件：%1",
                }:
                    continue
                if CJK.search(value) and value not in keys:
                    missing.append((path.name, line, value))
        self.assertFalse(missing, missing)
