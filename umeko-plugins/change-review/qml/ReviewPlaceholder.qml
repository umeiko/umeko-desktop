import QtQuick
import "../../../app/qml" as Umeko

Column {
    id: placeholder
    required property string title
    property string description: ""
    property string glyph: "diff"
    width: Math.max(0, parent.width - 32)
    anchors.centerIn: parent
    spacing: Umeko.Theme.control(8)
    Rectangle {
        visible: placeholder.parent.height > Umeko.Theme.control(122)
        anchors.horizontalCenter: parent.horizontalCenter
        width: Umeko.Theme.control(42); height: width; radius: 13
        color: Umeko.Theme.accentBg
        Umeko.Glyph {
            anchors.centerIn: parent; name: placeholder.glyph; color: Umeko.Theme.accent
            width: Umeko.Theme.icon(22); height: width
        }
    }
    ReviewLabel {
        width: parent.width; horizontalAlignment: Text.AlignHCenter
        text: placeholder.title; pixels: 13; font.weight: Font.DemiBold
    }
    ReviewLabel {
        width: parent.width; horizontalAlignment: Text.AlignHCenter
        visible: !!text; text: placeholder.description; color: Umeko.Theme.muted
        wrapMode: Text.Wrap; maximumLineCount: 2; pixels: 11
    }
}
