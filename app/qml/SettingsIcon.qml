import QtQuick
import QtQuick.Controls.impl
import QtQuick.Layouts

IconImage {
    required property string name
    readonly property int iconSize: Theme.icon(24)
    Layout.preferredWidth: iconSize
    Layout.preferredHeight: iconSize
    source: "../icons/" + name + ".svg"
    sourceSize: Qt.size(iconSize, iconSize)
    fillMode: Image.PreserveAspectFit
    // Cowork artwork keeps its own colours; line icons follow the theme.
    color: name.startsWith("cowork-") ? "transparent" : Theme.muted
    opacity: enabled ? 0.9 : 0.4
}
