import QtQuick
Item {
    id: root
    property string name: "chat"
    property string sourceName: ""
    property color color: Theme.muted
    implicitWidth: Theme.icon(20); implicitHeight: Theme.icon(20)
    width: implicitWidth; height: implicitHeight
    StyledIcon {
        anchors.fill: parent
        assetName: root.sourceName || root.name
        tint: root.color
    }
}
