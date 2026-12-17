import QtQuick
import "ToolIcons.js" as Tools

StyledIcon {
    id: root
    required property string toolName
    property string origin: ""
    property string action: ""
    readonly property string iconName: Tools.icon(toolName, origin)
    readonly property string badgeName: iconName === "tool-agent" ? Tools.badge(action) : ""

    width: Theme.icon(16)
    height: width
    assetName: iconName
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
            color: Theme.lineIcons ? Theme.surface : "transparent"
            border.color: Theme.lineIcons ? Theme.line : "transparent"
            StyledIcon {
                anchors.fill: parent
                anchors.margins: Theme.lineIcons ? Math.max(1, Math.round(parent.width * 0.12)) : 0
                assetName: root.badgeName
                tint: root.badgeName === "tool-badge-delete" ? Theme.danger : Theme.ink
                Accessible.ignored: true
            }
        }
    }
}
