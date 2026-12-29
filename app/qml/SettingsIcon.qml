import QtQuick
import QtQuick.Layouts

Item {
    id: root
    required property string name
    readonly property int iconSize: Theme.icon(24)
    Layout.preferredWidth: iconSize
    Layout.preferredHeight: iconSize
    implicitWidth: iconSize
    implicitHeight: iconSize
    StyledIcon {
        anchors.fill: parent
        assetName: root.name
        tint: Theme.iconMuted
    }
}
