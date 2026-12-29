import QtQuick
import QtQuick.Controls

Switch {
    id: control
    implicitWidth: label.implicitWidth
    implicitHeight: Math.max(Theme.control(32), label.implicitHeight)
    spacing: 8
    padding: 0
    hoverEnabled: true
    HoverHandler { cursorShape: Qt.PointingHandCursor }
    indicator: Rectangle {
        id: track
        width: Theme.control(32)
        height: Theme.control(18)
        radius: height / 2
        anchors.verticalCenter: parent.verticalCenter
        color: control.checked ? Theme.button : Qt.alpha(Theme.muted, control.hovered ? .54 : .32)
        border.color: control.visualFocus ? Theme.accent : "transparent"
        Behavior on color { ColorAnimation { duration: 110 } }
        Rectangle {
            width: parent.height - 4; height: width; radius: width / 2
            anchors.verticalCenter: parent.verticalCenter
            x: 2 + (parent.width - width - 4) * control.visualPosition
            color: control.checked ? Theme.buttonText : "white"
            Behavior on x { enabled: !control.pressed; NumberAnimation { duration: 110 } }
        }
    }
    contentItem: Text {
        id: label
        leftPadding: track.width + control.spacing
        text: control.text
        font.family: Theme.fontFamily
        font.pixelSize: Theme.font(12)
        color: Theme.ink
        verticalAlignment: Text.AlignVCenter
    }
}
