import QtQuick
import QtQuick.Controls

ScrollBar {
    id: bar
    required property bool reveal
    width: 7; padding: 1
    policy: ScrollBar.AsNeeded
    visible: size < 1
    hoverEnabled: true
    opacity: reveal || pressed ? 1 : 0
    Behavior on opacity { NumberAnimation { duration: 160; easing.type: Easing.OutCubic } }
    contentItem: Rectangle {
        implicitWidth: 5
        radius: width / 2
        color: Theme.muted
        opacity: bar.pressed ? 0.85 : bar.hovered || bar.active ? 0.62 : 0.4
    }
    background: null
}
