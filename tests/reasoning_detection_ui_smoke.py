"""Gear dialog (quick presets + ephemeral test + offline states) and slider states.

Offscreen only, with a synthetic backend: no Pi, no requests and no real
desktop input. Clicks go to the offscreen window. Set
REASONING_UI_SHOTS to a directory to keep screenshots of each state.
"""
import json
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")

from PySide6.QtCore import QObject, Property, Signal, Slot, QMetaObject, QUrl, Q_ARG, Q_RETURN_ARG, Qt
from PySide6.QtGui import QFontDatabase
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickWindow  # noqa: F401  (types the root window)
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app.thinking_formats import FORMAT_OPTIONS

PROVIDER = "test-provider-id"
# Strings that must never reach the user: internal status ids and raw JSON.
INTERNAL = ("openai-none", "chat-template", "anthropic-adaptive", "anthropic-budget",
            "on-off-verified", "cannot-disable", "on-not-observable", "probing",
            "invalidAccepted", "offSupported", "{", "}")

KNOWN_FORMAT = {"state": "known", "source": "host", "format": "chat-template"}
STATES = {
    "auto-known": {
        "reasoningLevelsAuto": True, "reasoningFormatAuto": True, "reasoningFormat": "chat-template",
        "reasoningDetection": {"state": "known", "source": "catalog", "levels": ["low", "medium", "high"]},
        "reasoningFormatDetection": KNOWN_FORMAT},
    "metadata-known": {
        "reasoningLevelsAuto": True, "reasoningFormatAuto": True, "reasoningFormat": "openrouter",
        "reasoningDetection": {"state": "known", "source": "metadata", "levels": ["low", "medium", "high"]},
        "reasoningFormatDetection": {"state": "known", "source": "host", "format": "openrouter"}},
    "unknown": {
        "reasoningLevelsAuto": True, "reasoningFormatAuto": True, "reasoningFormat": "openai",
        "reasoningDetection": {"state": "unknown"},
        "reasoningFormatDetection": {"state": "unknown"}},
    "failed": {
        "reasoningLevelsAuto": True, "reasoningFormatAuto": True, "reasoningFormat": "openai",
        "reasoningDetection": {"state": "failed", "error": "HTTP 503: service unavailable", "levels": []},
        "reasoningFormatDetection": {"state": "failed", "error": "HTTP 503: service unavailable"}},
    "manual-levels": {
        "reasoningLevels": ["low", "medium", "max"], "reasoningLevelsAuto": False,
        "reasoningFormatAuto": True, "reasoningFormat": "chat-template",
        "reasoningDetection": {"state": "known", "source": "catalog", "levels": ["low", "high"]},
        "reasoningFormatDetection": KNOWN_FORMAT},
    "manual-format": {
        "reasoningLevelsAuto": True, "reasoningFormatAuto": False, "reasoningFormat": "qwen",
        "reasoningDetection": {"state": "known", "source": "catalog", "levels": ["low", "high"]},
        "reasoningFormatDetection": KNOWN_FORMAT},
    "always-thinks": {
        "reasoningLevelsAuto": True, "reasoningFormatAuto": True, "reasoningFormat": "openai",
        "reasoningDetection": {"state": "known", "source": "catalog", "levels": ["low", "high", "max"]},
        "reasoningFormatDetection": {"state": "known", "format": "openai", "offSupported": False}},
}


class Backend(QObject):
    changed = Signal()
    providersChanged = Signal()
    modelSelectionChanged = Signal()
    reasoningChanged = Signal()
    reasoningDetectionChanged = Signal()
    reasoningTestFinished = Signal(str, "QVariantMap")

    def __init__(self):
        super().__init__()
        self.levels = ["low", "high", "max"]
        self.effort = "off"
        self.theme = "light"
        self.lang = "zh"
        self.off_supported = True
        self.detection_state = "known"
        self.rows = {}
        self.tested = []
        self.cancelled = 0

    def _config(self):
        return {"theme": self.theme, "fontFamily": "", "selectedProvider": PROVIDER, "selectedModel": "test-model",
                "providers": [{"id": PROVIDER, "name": "Test provider", "api": "openai",
                               "models": [{"alias": "test-model", "upstream": "test-model"}]}]}

    def _picker(self):
        return [{"id": PROVIDER, "name": "Test provider", "models": [{"alias": "test-model", "upstream": "test-model"}]}]

    config = Property("QVariantMap", _config, notify=changed)
    modelPickerProviders = Property("QVariantList", _picker, notify=providersChanged)
    modelSelection = Property("QVariantMap", lambda self: {"provider": PROVIDER, "model": "test-model"}, notify=modelSelectionChanged)
    providerNames = Property("QVariantMap", lambda self: {PROVIDER: "Test provider"}, notify=providersChanged)
    themeStyle = Property("QVariantMap", lambda self: {}, constant=True)
    fontScale = Property(float, lambda self: 1.0, constant=True)
    lineSpacing = Property(str, lambda self: "standard", constant=True)
    language = Property(str, lambda self: self.lang, notify=changed)
    reasoningLevels = Property("QStringList", lambda self: self.levels, notify=reasoningDetectionChanged)
    reasoningEffort = Property(str, lambda self: self.effort, notify=reasoningChanged)
    reasoningDetectionState = Property(str, lambda self: self.detection_state, notify=reasoningDetectionChanged)
    reasoningOffSupported = Property("QVariant", lambda self: self.off_supported, notify=reasoningDetectionChanged)
    reasoningFormatOptions = Property("QVariantList", lambda self: FORMAT_OPTIONS, constant=True)

    @Slot(str, result=bool)
    def setReasoningEffort(self, value):
        if value not in ["off", *self.levels]:
            return False
        self.effort = value
        self.reasoningChanged.emit()
        return True

    @Slot(str, str)
    def selectModel(self, provider, alias):
        pass

    @Slot(str, str, result="QVariantMap")
    def modelReasoningSettings(self, provider, alias):
        row = self.rows.get(alias) if provider == PROVIDER else None
        if row is None:
            return {}
        states = {"levels": "manual" if row["reasoningLevelsAuto"] is False else row["reasoningDetection"]["state"],
                  "format": "manual" if row["reasoningFormatAuto"] is False else row["reasoningFormatDetection"]["state"]}
        return {**row, "states": states}

    @Slot(str, str, str, str, result=str)
    def testModelReasoning(self, provider, alias, effort, fmt):
        token = f"tok-{len(self.tested) + 1}"
        self.tested.append((provider, alias, effort, fmt, token))
        return token

    @Slot()
    def cancelModelReasoningTest(self):
        self.cancelled += 1

    @Slot(str, result="QVariantMap")
    def contextWindowSuggestion(self, name):
        return {"tokens": 128000, "matched": False}

    @Slot(str, result="QVariantMap")
    def visionSuggestion(self, name):
        return {"vision": False, "matched": False}


def run(shots):
    app = QApplication([])
    if os.name == "nt":
        for name in ("msyh.ttc", "segoeui.ttf"):
            QFontDatabase.addApplicationFont(str(Path(os.environ["WINDIR"]) / "Fonts" / name))
    backend = Backend()
    engine = QQmlApplicationEngine()
    warnings = []
    engine.warnings.connect(lambda errors: warnings.extend(error.toString() for error in errors))
    engine.rootContext().setContextProperty("backend", backend)
    source = b'''import QtQuick
import QtQuick.Controls
import "app/qml"
ApplicationWindow {
    visible: true; width: 900; height: 760
    color: Theme.bg
    property var configuredTarget: []
    function loadModels(raw) { models.load(JSON.parse(raw)) }
    function modelRows() { return models.json() }
    ProviderModels { id: models; objectName: "providerModels"; width: 800; x: 20; y: 20; providerId: "test-provider-id"; api: "openai" }
    Item { id: anchor; x: 40; y: 700; width: 200; height: 32
        ModelPopup {
            objectName: "modelPopup"; parent: anchor
            onConfigureReasoning: (provider, alias) => configuredTarget = [provider, alias]
        }
    }
}'''
    window = None
    try:
        engine.loadData(source, QUrl.fromLocalFile(str(ROOT / "reasoning-detection-fixture.qml")))
        assert engine.rootObjects(), warnings
        window = engine.rootObjects()[0]
        QTest.qWait(50)

        def find(name, root=None):
            pending = [root or window.contentItem()]
            overlay = window.property("overlay")
            if root is None and overlay is not None:
                pending.append(overlay)
            while pending:
                item = pending.pop()
                if item.objectName() == name:
                    return item
                pending.extend(item.childItems())
            item = window.findChild(QObject, name)
            assert item is not None, "Missing QML object: " + name
            return item

        def invoke(item, method, *args):
            assert QMetaObject.invokeMethod(item, method, *args), method
            QTest.qWait(30)

        def visible_texts(item):
            texts, pending = [], [item]
            while pending:
                node = pending.pop()
                if not node.isVisible():
                    continue
                for prop in ("text", "displayText", "placeholderText"):
                    value = node.property(prop)
                    if isinstance(value, str) and value:
                        texts.append(value)
                pending.extend(node.childItems())
            return texts

        dialog = find("providerModelReasoning")
        content = dialog.property("contentItem")

        def check_readable():
            texts = visible_texts(content)
            leaked = [text for text in texts if any(token in text for token in INTERNAL)]
            assert not leaked, leaked
            return texts

        def shot(name):
            QTest.qWait(80)
            if shots:
                assert window.grabWindow().save(str(Path(shots) / (name + ".png"))), name

        def open_state(key):
            if dialog.property("visible"):
                invoke(dialog, "close")
            backend.rows = {"test-model": STATES[key]}
            row = {"upstream": "test-model", "alias": "test-model", **STATES[key]}
            invoke(window, "loadModels", Q_ARG("QVariant", json.dumps([row])))
            invoke(find("providerModelSettings_0"), "clicked")
            assert dialog.property("visible")
            QTest.qWait(60)
            return check_readable()

        def text(name):
            return find(name, content).property("text")

        def shown(name):
            return find(name, content).isVisible()

        def rows():
            return json.loads(QMetaObject.invokeMethod(window, "modelRows", Q_RETURN_ARG("QVariant")))

        for theme in ("light", "dark"):
            backend.theme = theme
            backend.changed.emit()
            suffix = "-" + theme

            texts = open_state("auto-known")
            assert shown("providerModelReasoning_presetsSection")
            assert shown("providerModelReasoning_autoLevels") and not shown("providerModelReasoning_manualLevels")
            assert text("providerModelReasoning_levelsState") == "已离线识别"
            assert "1  Low" in texts and "3  High" in texts, texts
            assert text("providerModelReasoning_formatState") == "已识别：通过 chat_template_kwargs 里的 enable_thinking 开关"
            assert text("providerModelReasoning_formatNote") == "按供应商接口规则离线匹配"
            assert not shown("providerModelReasoning_alwaysThinks")
            assert find("providerModelReasoning_format", content).property("currentIndex") == 0
            shot("dialog-auto-detected" + suffix)

            open_state("metadata-known")
            assert text("providerModelReasoning_levelsState") == "来自供应商模型信息"
            shot("dialog-metadata" + suffix)

            open_state("unknown")
            assert "未识别" in text("providerModelReasoning_levelsState")
            assert not shown("providerModelReasoning_detectedLevels")
            shot("dialog-unknown" + suffix)

            open_state("failed")
            assert text("providerModelReasoning_levelsState") == "识别失败"
            assert text("providerModelReasoning_levelsNote") == "原因：HTTP 503: service unavailable"
            assert text("providerModelReasoning_formatNote") == "原因：HTTP 503: service unavailable"
            shot("dialog-failed" + suffix)

            open_state("manual-levels")
            assert shown("providerModelReasoning_manualLevels") and not shown("providerModelReasoning_autoLevels")
            assert find("providerModelReasoning_count", content).property("value") == 3
            assert [find("providerModelReasoning_name_%d" % i, content).property("text") for i in range(3)] == ["low", "medium", "max"]
            assert find("providerModelReasoning_levelsMode", content).property("currentIndex") == 1
            shot("dialog-manual-levels" + suffix)

            open_state("manual-format")
            picker = find("providerModelReasoning_format", content)
            openai_formats = [o["value"] for o in FORMAT_OPTIONS if o["value"] not in ("anthropic-adaptive", "anthropic-budget")]
            assert picker.property("currentIndex") == openai_formats.index("qwen") + 1
            assert picker.property("displayText") == "通过 enable_thinking 开关"
            assert text("providerModelReasoning_formatNote") == "按所选方式发送，自动识别结果不会覆盖。"
            assert not shown("providerModelReasoning_formatState")
            shot("dialog-manual-format" + suffix)

            open_state("always-thinks")
            assert shown("providerModelReasoning_alwaysThinks")
            assert "本次未找到可关闭思考的方式" in visible_texts(content)
            shot("dialog-always-thinks" + suffix)
            invoke(dialog, "close")

            # Chat slider + always-thinking note + unknown config shortcut.
            backend.levels, backend.off_supported, backend.detection_state = ["low", "medium", "high", "max"], False, "known"
            backend.changed.emit(); backend.reasoningDetectionChanged.emit()
            assert backend.setReasoningEffort("high")
            popup = find("modelPopup")
            invoke(popup, "open")
            QTest.qWait(900)
            slider = find("reasoningEffortSlider")
            note = find("reasoningOffNote")
            assert slider.property("to") == 4 and slider.property("value") == 3
            assert note.isVisible() and note.property("text") == "本次未找到可关闭思考的方式"
            note_bottom = note.mapToScene(note.boundingRect().bottomLeft()).y()
            manage = find("manageProvidersButton")
            assert note_bottom <= manage.mapToScene(manage.boundingRect().topLeft()).y(), "note overlaps the footer"
            shot("slider-always-thinks" + suffix)
            backend.off_supported = True
            backend.reasoningDetectionChanged.emit(); QTest.qWait(50)
            assert not note.isVisible()
            backend.levels = []
            backend.detection_state = "unknown"
            backend.rows = {"test-model": STATES["unknown"]}
            backend.reasoningDetectionChanged.emit(); QTest.qWait(50)
            assert find("reasoningUnknownConfigHint").isVisible()
            invoke(popup, "close")
            QTest.qWait(900)

        # Quick Preset 1-click configuration (DeepSeek / Volcengine / GLM preset) & OpenAI hides Anthropic-only Claude preset.
        open_state("unknown")
        assert window.findChild(QObject, "providerModelReasoning_preset_claude") is None
        chip = find("providerModelReasoning_preset_deepseek", content)
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, chip.mapToScene(chip.boundingRect().center()).toPoint())
        QTest.qWait(60)
        assert shown("providerModelReasoning_manualLevels")
        assert [find("providerModelReasoning_name_%d" % i, content).property("text") for i in range(3)] == ["low", "medium", "high"]
        invoke(dialog, "confirm")
        row = rows()[0]
        assert row["reasoningLevels"] == ["low", "medium", "high"] and row["reasoningLevelsAuto"] is False
        assert row["reasoningFormat"] == "deepseek" and row["reasoningFormatAuto"] is False

        # Anthropic Claude quick preset selects anthropic-budget for 4.5 / 3.7 vs anthropic-adaptive for 4.6 / 5.5.
        models_widget = find("providerModels")
        models_widget.setProperty("api", "anthropic")
        for claude_model, expected_fmt, expected_levels in (
            ("claude-sonnet-4-5", "anthropic-budget", ["low", "medium", "high"]),
            ("claude-3-7-sonnet-20250219", "anthropic-budget", ["low", "medium", "high"]),
            ("claude-sonnet-4-6", "anthropic-adaptive", ["low", "medium", "high", "max"]),
            ("claude-opus-5-5", "anthropic-adaptive", ["low", "medium", "high", "max"]),
        ):
            backend.rows = {claude_model: STATES["unknown"]}
            invoke(window, "loadModels", Q_ARG("QVariant", json.dumps([{"upstream": claude_model, "alias": claude_model, **STATES["unknown"]}])))
            invoke(find("providerModelSettings_0"), "clicked")
            QTest.qWait(50)
            claude_chip = find("providerModelReasoning_preset_claude", content)
            QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, claude_chip.mapToScene(claude_chip.boundingRect().center()).toPoint())
            QTest.qWait(50)
            invoke(dialog, "confirm")
            crow = rows()[0]
            assert crow["reasoningFormat"] == expected_fmt, (claude_model, crow)
            assert crow["reasoningLevels"] == expected_levels, (claude_model, crow)
        models_widget.setProperty("api", "openai")

        # Manual 1-2 call ephemeral test button & English translation of preset labels + structured summary.
        backend.lang = "en"
        backend.changed.emit()
        open_state("auto-known")
        en_texts = visible_texts(content)
        assert "DeepSeek / Volcengine Ark / GLM (thinking.type)" in en_texts, en_texts
        assert "Qwen / DashScope (enable_thinking)" in en_texts, en_texts
        button = find("providerModelReasoning_testConfig", content)
        assert button.property("enabled")
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, button.mapToScene(button.boundingRect().center()).toPoint())
        QTest.qWait(80)
        assert len(backend.tested) == 1
        assert shown("providerModelReasoning_testResult")
        token = backend.tested[0][4]
        backend.reasoningTestFinished.emit(token, {
            "ok": True, "cancelled": False, "status": 200,
            "summaryKey": "检测到思考内容", "offSummaryKey": "关闭档已无思考",
            "detail": " (48 tokens)", "summary": "HTTP 200 · 检测到思考内容 (48 tokens)；关闭档已无思考",
        })
        QTest.qWait(60)
        en_summary = text("providerModelReasoning_testResultText")
        assert "Thinking content detected (48 tokens)" in en_summary and "Off suppressed thinking" in en_summary, en_summary
        backend.lang = "zh"
        backend.changed.emit()
        invoke(dialog, "close")

        # Unsaved rows cannot run the live test button yet.
        invoke(window, "loadModels", Q_ARG("QVariant", json.dumps([{"upstream": "new-model", "alias": "new-model"}])))
        backend.rows = {}
        invoke(find("providerModelSettings_0"), "clicked")
        assert not find("providerModelReasoning_testConfig", content).property("enabled")
        check_readable()
        invoke(dialog, "close")

        assert not warnings, warnings
        print("REASONING_DETECTION_UI_OK: quick presets, ephemeral test, offline states, manual levels/format, always thinks, slider note & unknown hint")
    finally:
        if window is not None:
            window.hide()
        import shiboken6
        shiboken6.delete(engine)


if __name__ == "__main__":
    shots = os.environ.get("REASONING_UI_SHOTS", "")
    if shots:
        Path(shots).mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="umeko-reasoning-detection-ui-") as profile:
        os.environ["UMEKO_DATA_DIR"] = profile
        run(shots)
