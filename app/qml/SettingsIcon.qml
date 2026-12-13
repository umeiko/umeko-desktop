import QtQuick
import QtQuick.Layouts

Image {
    required property string name
    readonly property int iconSize: Theme.icon(24)
    Layout.preferredWidth: iconSize
    Layout.preferredHeight: iconSize
    source: "../icons/" + name + ".svg"
    sourceSize: Qt.size(iconSize, iconSize)
    fillMode: Image.PreserveAspectFit
}
