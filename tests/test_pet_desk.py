"""Run the Qt window in its own process (other suites use QCoreApplication)."""
import os
import subprocess
import sys
import unittest
from pathlib import Path

from app.pet_packs import validate_desk


def desk():
    return dict(rest=['neck', 'arm_r'], pointer=['desk_move', 'desk_down'],
                keys={'A': ['', 'desk_a'], 'J': ['desk_j', 'desk_alt'],
                      'Space': ['desk_l', 'desk_r']})


class DeskTests(unittest.TestCase):
    def test_schema(self):
        ids = {'neck', 'arm_r', 'desk_move', 'desk_down', 'desk_a', 'desk_j',
               'desk_alt', 'desk_l', 'desk_r'}
        self.assertEqual(validate_desk(desk(), ids), desk())
        for patch in [dict(rest=['neck']*2), dict(script='run'), dict(keys={}),
                      dict(pointer=['neck', 'desk_down']), dict(keys={'A': ['', 'desk_missing']}),
                      dict(keys={'Enter': ['', 'desk_a']}), dict(keys={'A': [None, []]})]:
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                validate_desk({**desk(), **patch}, ids)

    def test_focused_window(self):
        subprocess.run([sys.executable, '-m', 'tests.test_pet_desk'],
                       cwd=Path(__file__).resolve().parents[1],
                       env=dict(os.environ, QT_QPA_PLATFORM='offscreen'), check=True, timeout=30)


if __name__ == '__main__':
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtGui import QGuiApplication, QWindow
    from PySide6.QtQml import QQmlApplicationEngine
    from PySide6.QtTest import QTest

    from app.pet_desk import DeskInput

    app = QGuiApplication([])
    engine = QQmlApplicationEngine()
    engine.loadData(b'''import QtQuick
        Window { visible: true; width: 250; height: 100
            property bool hiddenField: false
            TextInput { focus: true; anchors.fill: parent
                echoMode: parent.Window.window.hiddenField ? TextInput.Password : TextInput.Normal }
        }''')
    win = engine.rootObjects()[0]
    win.requestActivate()
    QTest.qWait(50)
    assert app.focusWindow() == win
    poses = DeskInput()
    poses.bind(desk())
    for key, expected in [(Qt.Key_A, {'right': 'desk_a'}), (Qt.Key_J, {'left': 'desk_j'}),
                          (Qt.Key_A, {'right': 'desk_a'}), (Qt.Key_Space, {'left': 'desk_l'}),
                          (Qt.Key_Space, {'right': 'desk_r'})]:
        QTest.keyPress(win, key)
        QTest.qWait(130)
        assert poses.pose == expected
        QTest.keyRelease(win, key)
        assert not poses.pose
    assert app.focusObject().property('text') == 'aja  '
    # Logical keys can share the same right-hand fallback layer.
    shared = desk()
    shared['keys']['J'][1] = shared['keys']['A'][1]
    poses.bind(shared)
    QTest.keyPress(win, Qt.Key_A)
    QTest.keyPress(win, Qt.Key_J)
    assert poses.pose == {'left': 'desk_j'}
    QTest.keyRelease(win, Qt.Key_A)
    QTest.qWait(130)
    assert poses.pose == {'left': 'desk_j'}
    QTest.keyRelease(win, Qt.Key_J)
    assert not poses.pose
    poses.bind(desk())

    QTest.keyClick(win, Qt.Key_A, Qt.ControlModifier)
    assert not poses.pose
    win.setProperty('hiddenField', True)
    QTest.keyPress(win, Qt.Key_J)
    assert not poses.pose
    QTest.keyRelease(win, Qt.Key_J)
    win.setProperty('hiddenField', False)
    poses.move(QPoint(10, 10))
    poses.move(QPoint(20, 10))
    assert poses.pose == {'left': 'desk_move'}
    QTest.mousePress(win, Qt.LeftButton)
    QTest.keyPress(win, Qt.Key_J)
    assert poses.pose == {'left': 'desk_down', 'right': 'desk_alt'}
    QTest.mouseRelease(win, Qt.LeftButton)
    assert poses.pose == {'left': 'desk_move', 'right': 'desk_alt'}
    other = QWindow()
    other.show()
    other.requestActivate()
    QTest.qWait(50)
    assert app.focusWindow() == other and not poses.pose
    QTest.keyClick(win, Qt.Key_A)
    assert not poses.pose
    QTest.keyClick(other, Qt.Key_A)
    assert poses.pose == {'right': 'desk_a'}
    QTest.qWait(140)
    assert not poses.pose
    QTest.keyPress(other, Qt.Key_J)
    poses.bind(None)
    QTest.keyClick(other, Qt.Key_A)
    assert not poses.pose
