import QtQuick
import "ToolIcons.js" as Tools

Image {
    id: root
    required property string toolName
    property string origin: ""
    property string action: ""
    readonly property string iconName: Tools.icon(toolName, origin)
    readonly property string badgeName: iconName === "tool-agent" ? Tools.badge(action) : ""

    width: Theme.icon(16)
    height: width
    source: Qt.resolvedUrl("../icons/" + iconName + ".svg")
    sourceSize: Qt.size(width, height)
    fillMode: Image.PreserveAspectFit
    Accessible.ignored: true

    Loader {
        active: root.badgeName !== ""
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        anchors.margins: -Math.round(root.width / 8)
        width: Math.round(root.width * 0.625)
        height: width
        sourceComponent: Image {
            source: root.badgeName ? Qt.resolvedUrl("../icons/" + root.badgeName + ".svg") : ""
            sourceSize: Qt.size(width, height)
            Accessible.ignored: true
        }
    }
}
