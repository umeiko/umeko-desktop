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
    def test_form_choices_use_the_application_picker(self):
        for path in [*QML.glob("Database*.qml"), QML / "CoworkActionSetup.qml"]:
            self.assertNotRegex(path.read_text(encoding="utf-8"), r"\bComboBox\s*\{", path.name)

    def test_database_translations(self):
        english = (QML / "english.js").read_text(encoding="utf-8")
        keys = [json.loads(m[0]) for m in QUOTED.finditer(english)
                if english[m.end():m.end()+1] == ":"]
        for key in ("启动失败", "数据库", "正在启动", "已就绪", "运行中", "更多操作"):
            self.assertEqual(keys.count(key), 1, key)
        self.assertIn('"启动失败": "Startup failed"', english)
        keys = set(keys)
        missing = []
        for path in [ROOT / "app/database.py", ROOT / "app/database_sources.py", ROOT / "app/database_knowledge.py", ROOT / "app/local_capabilities.py",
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

    def test_phase2_copy_keys_are_unique(self):
        """The Phase 2 contract must not add another english.js occurrence."""
        english = (QML / "english.js").read_text(encoding="utf-8")
        keys = [json.loads(m[0]) for m in QUOTED.finditer(english)
                if english[m.end():m.end()+1] == ":"]
        phase2 = (
            "数据库（表格、文档与业务规则问答）", "在本机分析表格、参考文档与业务规则并用自然语言问答",
            "用自己的表格、文档和业务规则回答问题", "拖入表格或参考文档，或点击添加",
            "支持 .xlsx · .xls · .csv · .docx · .md · .txt · .pdf",
            "① 在下方添加数据表、参考文档或业务规则",
            "③ 在右侧「数据库」面板查看引用出处、参考规则、SQL 和导出 CSV",
            "添加资料", "添加参考文档", "添加业务知识", "新建业务规则", "导入业务规则",
            "导入表字段说明", "数据表", "参考文档", "业务规则", "选择参考文档",
            "选择规则文件", "选择字段说明文件", "替换文档", "删除文档", "确认删除文档？",
            "确认删除规则？", "编辑规则", "规则名称", "规则内容", "适用范围", "保存规则",
            "导入预览与确认", "标准格式直接解析，未调用模型。", "由当前对话模型整理提取，请核对无误后再保存。",
            "正在提取并整理知识条目…", "确认导入（%1 项）", "取消转换", "查看提示（%1）",
            "忽略", "仅本次查询参考",
            "加入数据库资料库", "本次参考", "入库", "涉及资料", "文档引用", "本次参考的业务规则",
            "逐字核验", "第 %1–%2 页", "数据库引擎已更新，请等待当前查询结束后重启应用以启用新功能。",
            "当前本地数据引擎版本较旧，更新组件后可使用参考文档与业务规则功能。",
            "该 PDF 未包含可提取的文字（可能是扫描图片），请先 OCR 处理后再导入。",
            "该文档已加密或受密码保护，请先取消密码后再导入。", "该文档是空的，没有可索引的文字内容。",
            "数据库参考文档支持 .docx、.md、.txt 和 .pdf 文件。",
            "业务规则支持导入 .json、.docx、.md、.txt 或 .pdf 文件。",
            "字段说明支持导入 .csv、.docx、.md、.txt 或 .pdf 文件。",
            "该文件未符合标准格式，是否使用当前对话模型智能提取？",
            "这个文档文件已损坏或无法读取，请检查文件后重试。", "编辑字段说明", "保存说明", "清空说明",
            "未逐字核验", "该引用来源当前不可访问",
            "原数据表结构已变更，请重新导入预览后再提交。", "导入预览已过期，请重新选择文件生成预览。",
            "部分字段在当前数据表中未找到，已保留记录但暂不生效。",
            "请等待当前回答完成后，再发送包含参考文档的消息。", "仅显示表或字段说明",
        )
        self.assertEqual([key for key in phase2 if keys.count(key) != 1], [])


if __name__ == "__main__":
    unittest.main()
