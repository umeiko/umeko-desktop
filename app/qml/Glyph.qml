import QtQuick
Item {
    id: root
    property string name: "chat"
    property string sourceName: ""
    property color color: Theme.iconMuted
    property bool softTint: false
    property bool selected: false
    property bool semanticTint: false
    property bool preserveOriginal: false
    property string tone: ""
    implicitWidth: Theme.icon(20); implicitHeight: Theme.icon(20)
    width: implicitWidth; height: implicitHeight
    StyledIcon {
        anchors.fill: parent
        assetName: root.sourceName || root.name
        tint: root.color
        softTint: root.softTint
        selected: root.selected
        semanticTint: root.semanticTint
        preserveOriginal: root.preserveOriginal
        tone: root.tone
    }
}
