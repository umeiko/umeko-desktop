"""Evaluate the real delegate expressions while a row is being detached."""
from pathlib import Path
import unittest

from PySide6.QtCore import QCoreApplication
from PySide6.QtQml import QJSEngine


class DetachedConversationRow(unittest.TestCase):
    def test_layout_during_detach(self):
        app = QCoreApplication.instance() or QCoreApplication([])
        engine = QJSEngine()
        lines = (Path(__file__).parents[1] / 'app/qml/ConversationPane.qml').read_text('utf8').splitlines()
        for marker, fallback, live in [
            ('height: bodyReady && measuredHeight', 31, 45),
            ('height: replyColumn.implicitHeight', 14, 38),
            ('x: parent.userMessage ||', 0, 14),
            ('y: parent.userMessage ?', 0, 14),
            ('x: modelData', 33, 80),
        ]:
            line = next(s for s in lines if s.strip().startswith(marker)
                        and (marker != 'x: modelData' or 'parent.width - width : 33' in s))
            expr = line.split(':', 1)[1]
            for value, want in [('undefined', fallback), ('null', fallback),
                                ('{role:"user", error:true, _estimatedHeight:45}', live)]:
                with self.subTest(marker=marker, model=value):
                    result = engine.evaluate('''(function(modelData) {
                        const parent={width:100,userMessage:false}, width=20, index=1;
                        const pane={messageModel:{estimatedHeight:()=>31}};
                        const userMessage=false, bodyReady=false, replyColumn={implicitHeight:10};
                        return ''' + expr + '})(' + value + ')')
                    self.assertFalse(result.isError(), result.toString())
                    self.assertEqual(result.toInt(), want)
