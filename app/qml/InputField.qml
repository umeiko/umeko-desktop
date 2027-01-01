import QtQuick
import QtQuick.Controls
TextField { font.family: Theme.fontFamily;
    implicitHeight: Math.max(42, font.pixelSize + 22)
    selectByMouse: true
    palette.base: Theme.surface
    palette.mid: Theme.line
    color: Theme.ink
    placeholderTextColor: Theme.muted
    font.pixelSize: Theme.font(13, visible)
    leftPadding: 13; rightPadding: 13
    background: Rectangle {
        radius: 8; color: parent.palette.base
        border.color: parent.activeFocus ? Theme.accent : parent.palette.mid
        Behavior on border.color { ColorAnimation { duration: 150 } }
    }
}
