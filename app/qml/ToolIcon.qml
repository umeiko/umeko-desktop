import QtQuick
import "ToolIcons.js" as Tools

StyledIcon {
    id: root
    required property string toolName
    property string origin: ""
    property string action: ""
    property bool sessionMessage: false
    readonly property string iconName: sessionMessage ? "chat" : Tools.icon(toolName, origin)
    readonly property string badgeName: iconName === "tool-agent" ? Tools.badge(action) : ""

    width: Theme.icon(16)
    height: width
    assetName: iconName
    softTint: true
    Accessible.ignored: true

    Loader {
        active: root.badgeName !== ""
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        anchors.margins: -Math.round(root.width * 0.16)
        width: Math.round(root.width * 0.6875)
        height: width
        // The plate masks the icon beneath so the micro badge stays legible in both modes.
        sourceComponent: Rectangle {
            radius: width / 2
            color: Theme.surface
            border.color: Theme.line
            StyledIcon {
                anchors.fill: parent
                anchors.margins: Math.max(1, Math.round(parent.width * 0.09))
                assetName: root.badgeName
                softTint: false
                semanticTint: true
                tint: root.badgeName === "tool-badge-delete" ? Theme.danger : Theme.ink
                Accessible.ignored: true
            }
        }
    }
}
