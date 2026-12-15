import QtQuick
import QtQuick.Controls.impl
import "ToolIcons.js" as Tools

IconImage {
    id: root
    required property string toolName
    property string origin: ""
    property string action: ""
    readonly property string iconName: Tools.icon(toolName, origin)
    readonly property string badgeName: iconName === "tool-agent" ? Tools.badge(action) : ""

    width: Theme.icon(16)
    height: width
    source: Qt.resolvedUrl("../icons/" + iconName + ".svg")
    sourceSize: width > 0 ? Qt.size(width, height) : Qt.size(64, 64)
    fillMode: Image.PreserveAspectFit
    color: Theme.muted
    opacity: enabled ? 0.9 : 0.4
    Accessible.ignored: true

    Loader {
        active: root.badgeName !== ""
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        anchors.margins: -Math.round(root.width / 8)
        width: Math.round(root.width * 0.625)
        height: width
        // The plate masks the icon beneath, so the line badge stays legible.
        sourceComponent: Rectangle {
            radius: width / 2
            color: Theme.surface
            border.color: Theme.line
            border.width: 1
            IconImage {
                readonly property real inset: Math.max(1, Math.round(parent.width * 0.12))
                anchors.fill: parent
                anchors.margins: inset
                source: root.badgeName ? Qt.resolvedUrl("../icons/" + root.badgeName + ".svg") : ""
                sourceSize: width > 0 ? Qt.size(width, height) : Qt.size(16, 16)
                fillMode: Image.PreserveAspectFit
                color: root.badgeName === "tool-badge-delete" ? Theme.danger : Theme.ink
                Accessible.ignored: true
            }
        }
    }
}
