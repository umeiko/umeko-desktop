"""ModelPopup gates hidden bindings, triggers 0 probes on open, and surfaces unknown-config shortcut."""
import os
from pathlib import Path
import time
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QUICK_BACKEND', 'software')
os.environ.setdefault('QT_QUICK_CONTROLS_STYLE', 'Basic')

from PySide6.QtCore import QObject, Property, QMetaObject, QUrl, Signal, Slot
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem, QQuickWindow  # Register QQuickItem* converter.

ROOT = Path(__file__).resolve().parents[1]


class PopupBackend(QObject):
    changed = Signal()
    providersChanged = Signal()
    modelSelectionChanged = Signal()
    reasoningDetectionChanged = Signal()
    reasoningChanged = Signal()

    def __init__(self):
        super().__init__()
        self.ensure_calls = 0
        self.picker_reads = 0
        self.settings_reads = 0
        self.state = 'unknown'
        self.observed_thinking = False
        self.levels = []

    def _picker_providers(self):
        self.picker_reads += 1
        return [{'id': 'p1', 'name': 'Fixture', 'models': [{'alias': 'opaque', 'upstream': 'opaque'}]}]

    def _reasoning_settings(self):
        self.settings_reads += 1
        return {
            'reasoningLevels': list(self.levels),
            'reasoningLevelsAuto': True,
            'reasoningFormat': 'openai',
            'reasoningFormatAuto': True,
            'reasoningDetection': {'state': self.state, **({'observedThinking': True} if self.observed_thinking else {})},
            'reasoningFormatDetection': {'state': self.state},
            'states': {'levels': self.state, 'format': self.state},
        }

    config = Property('QVariantMap', lambda self: {
        'providers': [], 'fontFamily': '', 'theme': 'light',
        'selectedProvider': 'p1', 'selectedModel': 'opaque'}, notify=changed)
    modelPickerProviders = Property('QVariantList', _picker_providers, notify=providersChanged)
    modelSelection = Property('QVariantMap', lambda self: {'provider': 'p1', 'model': 'opaque'}, notify=modelSelectionChanged)
    providerNames = Property('QVariantMap', lambda self: {'p1': 'Fixture'}, notify=providersChanged)
    themeStyle = Property('QVariantMap', lambda self: {}, constant=True)
    fontScale = Property(float, lambda self: 1.0, constant=True)
    lineSpacing = Property(str, lambda self: 'standard', constant=True)
    language = Property(str, lambda self: 'zh', constant=True)
    reasoningLevels = Property('QStringList', lambda self: self.levels, notify=reasoningDetectionChanged)
    reasoningSettings = Property('QVariantMap', _reasoning_settings, notify=reasoningDetectionChanged)
    reasoningDetectionState = Property(str, lambda self: self.state, notify=reasoningDetectionChanged)
    reasoningOffSupported = Property('QVariant', lambda self: None, notify=reasoningDetectionChanged)
    reasoningFormat = Property(str, lambda self: 'openai', notify=reasoningDetectionChanged)
    modelGroupSelected = Property(bool, lambda self: False, notify=modelSelectionChanged)
    activeExternalPi = Property(bool, lambda self: False, constant=True)
    reasoningEffort = Property(str, lambda self: 'off', notify=reasoningChanged)

    @Slot(str, str, result='QVariantMap')
    def modelReasoningSettings(self, provider, alias):
        return self._reasoning_settings()

    @Slot(result=bool)
    def ensureReasoningDetection(self):
        self.ensure_calls += 1
        return True

    @Slot(str, result=bool)
    def setReasoningEffort(self, effort):
        return effort == 'off'


class ReasoningPopupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def until(self, predicate):
        deadline = time.monotonic() + 4
        while not predicate() and time.monotonic() < deadline:
            self.app.processEvents()
        self.assertTrue(predicate(), 'QML popup event deadline exceeded')

    def test_popup_gates_closed_bindings_never_auto_probes_and_exposes_unknown_config_hint(self):
        backend = PopupBackend()
        engine = QQmlApplicationEngine()
        warnings = []
        engine.warnings.connect(lambda errors: warnings.extend(error.toString() for error in errors))
        engine.rootContext().setContextProperty('backend', backend)
        source = b'''import QtQuick
import QtQuick.Controls
import "app/qml"
ApplicationWindow {
    visible: true; width: 900; height: 700
    property var configured: []
    // Verify ModelSelectorButton handles a sideModel omitting optional format without QML warnings.
    ModelSelectorButton {
        objectName: "fallbackSideModelButton"
        sideModel: ({provider: "", alias: "", effort: "off", levels: []})
    }
    Item { id: anchor; x: 30; y: 600; width: 200; height: 32
        ModelPopup {
            objectName: "testedModelPopup"; parent: anchor
            exit: Transition {}
            onConfigureReasoning: (provider, alias) => configured = [provider, alias]
        }
    }
}'''
        try:
            engine.loadData(source, QUrl.fromLocalFile(str(ROOT / 'reasoning-popup-fixture.qml')))
            self.assertTrue(engine.rootObjects(), warnings)
            window = engine.rootObjects()[0]
            popup = window.findChild(QObject, 'testedModelPopup')
            self.assertIsNotNone(popup)
            self.app.processEvents()
            # Closed popup must not evaluate modelPickerProviders / reasoningSettings on session switches.
            initial_picker = backend.picker_reads
            initial_settings = backend.settings_reads
            backend.modelSelectionChanged.emit()
            backend.reasoningDetectionChanged.emit()
            backend.providersChanged.emit()
            self.app.processEvents()
            self.assertEqual(backend.picker_reads, initial_picker)
            self.assertEqual(backend.settings_reads, initial_settings)
            self.assertEqual(backend.ensure_calls, 0)

            # Opening populates the list, does NOT call ensureReasoningDetection, and shows unknown config hint.
            self.assertTrue(QMetaObject.invokeMethod(popup, 'open'))
            self.until(lambda: popup.property('opened'))
            self.app.processEvents()
            self.assertEqual(backend.ensure_calls, 0, 'opening ModelPopup must not trigger network probes')
            self.assertGreater(backend.picker_reads, initial_picker)
            content = popup.property('contentItem')
            hint = content.findChild(QObject, 'reasoningUnknownConfigHint')
            self.assertIsNotNone(hint)
            self.assertTrue(hint.property('visible'))

            # Passive observedThinking upgrades the hint prompt while staying unknown.
            backend.observed_thinking = True
            backend.reasoningDetectionChanged.emit()
            self.app.processEvents()
            self.assertTrue(hint.property('visible'))
            hint_texts = [c.property('text') for c in hint.childItems() if c.metaObject().indexOfProperty('text') >= 0]
            self.assertIn('检测到思考输出 · 去配置', hint_texts)
            backend.observed_thinking = False

            # Once resolved as known (even with empty levels), the unknown hint hides.
            backend.state = 'known'
            backend.reasoningDetectionChanged.emit()
            self.app.processEvents()
            self.assertFalse(hint.property('visible'))

            # Setting showUnknownConfigHint=false hides the hint even when unknown (e.g. Global Agents).
            backend.state = 'unknown'
            backend.reasoningDetectionChanged.emit()
            self.app.processEvents()
            self.assertTrue(hint.property('visible'))
            popup.setProperty('showUnknownConfigHint', False)
            self.app.processEvents()
            self.assertFalse(hint.property('visible'))

            self.assertTrue(QMetaObject.invokeMethod(popup, 'close'))
            self.until(lambda: not popup.property('visible'))
            self.assertEqual(warnings, [])
        finally:
            import shiboken6
            shiboken6.delete(engine)
            self.app.processEvents()


if __name__ == '__main__':
    unittest.main()
