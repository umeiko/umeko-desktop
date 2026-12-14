import QtQuick
import QtQuick.Controls

ScrollBar {
    id: control
    property bool reveal: false
    property real minThumbRatio: 0.06
    readonly property bool verticalBar: orientation === Qt.Vertical
    readonly property bool shown: size < 0.999 && enabled && (reveal || hovered || pressed)
    readonly property bool emphasized: hovered || pressed
    implicitWidth: verticalBar ? 12 : 40
    implicitHeight: verticalBar ? 40 : 12
    padding: 2
    minimumSize: minThumbRatio
    policy: ScrollBar.AlwaysOn
    interactive: true
    hoverEnabled: true
    visible: size < 0.999 && enabled
    opacity: shown ? 1 : 0
    Behavior on opacity { NumberAnimation { duration: 150; easing.type: Easing.OutCubic } }

    HoverHandler {
        blocking: false
        cursorShape: Qt.ArrowCursor
    }

    background: Rectangle {
        radius: (control.verticalBar ? width : height) / 2
        color: Theme.ink
        opacity: control.emphasized ? (Theme.dark ? 0.08 : 0.05) : 0
        Behavior on opacity { NumberAnimation { duration: 110 } }
    }

    contentItem: Item {
        implicitWidth: control.verticalBar ? 8 : 32
        implicitHeight: control.verticalBar ? 32 : 8
        Rectangle {
            readonly property real thickness: control.emphasized ? 7 : 5
            anchors.verticalCenter: control.verticalBar ? undefined : parent.verticalCenter
            anchors.horizontalCenter: control.verticalBar ? parent.horizontalCenter : undefined
            width: control.verticalBar ? thickness : parent.width
            height: control.verticalBar ? parent.height : thickness
            radius: thickness / 2
            color: Theme.ink
            opacity: control.pressed
                ? (Theme.dark ? 0.58 : 0.50)
                : control.hovered
                    ? (Theme.dark ? 0.42 : 0.36)
                    : (Theme.dark ? 0.25 : 0.22)
            Behavior on width { enabled: control.verticalBar; NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }
            Behavior on height { enabled: !control.verticalBar; NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }
            Behavior on opacity { NumberAnimation { duration: 110 } }
        }
    }
}
