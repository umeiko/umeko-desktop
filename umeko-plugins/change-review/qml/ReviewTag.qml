import QtQuick
import "../../../app/qml" as Umeko

Rectangle {
    id: tag
    required property string text
    property color ink: Umeko.Theme.accent
    implicitWidth: label.implicitWidth + Umeko.Theme.control(12)
    implicitHeight: label.implicitHeight + Umeko.Theme.control(5)
    radius: 6
    color: Qt.alpha(ink, Umeko.Theme.dark ? 0.15 : 0.09)
    ReviewLabel {
        id: label
        anchors.centerIn: parent
        text: tag.text
        pixels: 10
        font.weight: Font.Medium
        color: tag.ink
    }
}
