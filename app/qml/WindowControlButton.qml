import QtQuick
import QtQuick.Controls
import QtQuick.Controls.impl

AbstractButton {
    id: control
    property string operation: "close"
    property bool maximized: false
    property string hint: ""
    implicitWidth: 46
    implicitHeight: Theme.control(36)
    hoverEnabled: true
    focusPolicy: Qt.TabFocus
    Accessible.name: hint
    HoverHandler { cursorShape: control.enabled ? Qt.PointingHandCursor : Qt.ArrowCursor }

    background: Rectangle {
        color: control.operation === "close"
             ? (control.down ? "#c50f1f" : control.hovered ? "#e81123" : "transparent")
             : (control.down ? (Theme.dark ? "#26ffffff" : "#18000000")
                : control.hovered ? (Theme.dark ? "#1affffff" : "#0e000000") : "transparent")
        border.width: control.visualFocus ? 1 : 0
        border.color: control.visualFocus ? Theme.accent : "transparent"
    }

    contentItem: Item {
        readonly property color ink: control.operation === "close" && (control.hovered || control.down)
                                   ? "#ffffff"
                                   : (Theme.dark ? "#d5dad7" : "#3a3f45")
        readonly property real stroke: Math.max(1, Math.round(Theme.fontScale))
        Item {
            anchors.centerIn: parent
            width: 10; height: 10

            // Minimize: crisp horizontal line
            Rectangle {
                visible: control.operation === "minimize"
                anchors.centerIn: parent
                width: 10; height: parent.parent.stroke
                color: parent.parent.ink
            }

            // Maximize (windowed): crisp square outline
            Rectangle {
                visible: control.operation === "maximize" && !control.maximized
                anchors.centerIn: parent
                width: 10; height: 10
                color: "transparent"
                border.color: parent.parent.ink
                border.width: parent.parent.stroke
            }

            // Restore (maximized): overlapping double square with clean transparent interior
            Item {
                visible: control.operation === "maximize" && control.maximized
                anchors.fill: parent
                Rectangle {
                    x: 0; y: 2; width: 8; height: 8
                    color: "transparent"
                    border.color: parent.parent.parent.ink
                    border.width: parent.parent.parent.stroke
                }
                Rectangle { x: 2; y: 0; width: 8; height: parent.parent.parent.stroke; color: parent.parent.parent.ink }
                Rectangle { x: 10 - parent.parent.parent.stroke; y: 0; width: parent.parent.parent.stroke; height: 8; color: parent.parent.parent.ink }
                Rectangle { x: 2; y: 0; width: parent.parent.parent.stroke; height: 2; color: parent.parent.parent.ink }
                Rectangle { x: 8; y: 8 - parent.parent.parent.stroke; width: 2; height: parent.parent.parent.stroke; color: parent.parent.parent.ink }
            }

            // Close: crisp vector cross
            IconImage {
                visible: control.operation === "close"
                anchors.centerIn: parent
                width: 11; height: 11
                source: "../icons/window-close.svg"
                sourceSize: Qt.size(48, 48)
                color: parent.parent.ink
                fillMode: Image.PreserveAspectFit
            }
        }
    }

    HoverTip { active: control.hovered && !control.down; text: control.hint }
}
