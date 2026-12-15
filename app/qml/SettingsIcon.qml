import QtQuick
import QtQuick.Controls.impl
import QtQuick.Layouts

Item {
    id: root
    required property string name
    readonly property int iconSize: Theme.icon(24)
    Layout.preferredWidth: iconSize
    Layout.preferredHeight: iconSize
    implicitWidth: iconSize
    implicitHeight: iconSize
    readonly property bool coworkArtwork: name.startsWith("cowork-")
    opacity: coworkArtwork ? 1 : enabled ? 0.9 : 0.4
    IconImage {
        anchors.fill: parent
        source: "../icons/" + root.name + ".svg"
        sourceSize: Qt.size(root.iconSize, root.iconSize)
        fillMode: Image.PreserveAspectFit
        // Cowork artwork keeps its own colours; line icons follow the theme.
        color: root.coworkArtwork ? "transparent" : Theme.muted
    }
}
