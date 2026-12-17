"""Evaluate the real delegate expressions while a row is being detached."""
from pathlib import Path
import unittest

from PySide6.QtCore import QCoreApplication, QUrl
from PySide6.QtQml import QJSEngine, QQmlComponent, QQmlEngine


class DetachedConversationRow(unittest.TestCase):
    def test_layout_during_detach(self):
        app = QCoreApplication.instance() or QCoreApplication([])
        engine = QJSEngine()
        lines = (Path(__file__).parents[1] / 'app/qml/ConversationPane.qml').read_text('utf8').splitlines()
        for marker, fallback, live in [
            ('height: bodyReady && measuredHeight', 31, 45),
            ('width: userMessage ? (modelData', 64, 82),
            ('color: userMessage ? Theme.userBubble', 'transparent', 'accent'),
            ('height: replyColumn.implicitHeight', 14, 38),
            ('x: parent.userMessage ||', 0, 14),
            ('y: parent.userMessage ?', 0, 14),
            ('x: modelData', 33, 80),
        ]:
            line = next(s for s in lines if s.strip().startswith(marker)
                        and (marker != 'x: modelData' or 'parent.width - width : 33' in s))
            expr = line.split(':', 1)[1]
            for value, want in [('undefined', fallback), ('null', fallback),
                                ('{role:"user", error:true, text:"x".repeat(513), _estimatedHeight:45}', live)]:
                with self.subTest(marker=marker, model=value):
                    result = engine.evaluate('''(function(modelData) {
                        const parent={width:100,userMessage:false}, width=20, index=1;
                        const pane={messageModel:{estimatedHeight:()=>31}};
                        const userMessage=''' + ('true' if marker.startswith('width') else 'false') + ''';
                        const Theme={accentBg:"accent"}, messageRow={width:100}, userBodyWidth=1;
                        const bodyReady=false, replyColumn={implicitHeight:10};
                        return ''' + expr + '})(' + value + ')')
                    self.assertFalse(result.isError(), result.toString())
                    self.assertEqual(result.toVariant(), want)

    def test_live_binding_detach(self):
        app = QCoreApplication.instance() or QCoreApplication([])
        engine = QQmlEngine()
        component = QQmlComponent(engine)
        source = (Path(__file__).parents[1] / 'app/qml/ConversationPane.qml').read_text('utf8')
        binding = next(line.split(':', 1)[1] for line in source.splitlines()
                       if line.strip().startswith('height: replyColumn.implicitHeight'))
        warnings = []
        engine.warnings.connect(warnings.extend)
        component.setData(('''import QtQml
QtObject {
    property var modelData: ({error:true})
    property bool userMessage: false
    property var replyColumn: ({implicitHeight:10})
    property int observed: ''' + binding + '''
    function detach() { modelData = undefined }
}''').encode(), QUrl())
        row = component.create()
        self.assertIsNotNone(row, component.errorString())
        self.assertEqual(row.property('observed'), 38)
        row.detach()
        self.assertEqual(row.property('observed'), 14)
        self.assertEqual(warnings, [])
