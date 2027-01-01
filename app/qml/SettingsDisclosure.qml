import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

AbstractButton {
    id: button
    property bool expanded: false
    property bool opensMenu: false
    hoverEnabled: true
    implicitHeight: Theme.control(34)
    implicitWidth: implicitContentWidth + leftPadding + rightPadding
    leftPadding: 6
    rightPadding: 2
    HoverHandler { cursorShape: Qt.PointingHandCursor }
    background: Rectangle {
        radius: Theme.radius(6)
        color: button.hovered ? Qt.alpha(Theme.settingsInk, 0.05) : "transparent"
        border.color: button.visualFocus ? Theme.settingsMark : "transparent"
    }
    contentItem: RowLayout {
        spacing: 6
        Text {
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            text: button.text
            textFormat: Text.PlainText
            horizontalAlignment: Text.AlignRight
            verticalAlignment: Text.AlignVCenter
            font.family: Theme.fontFamily
            font.pixelSize: Theme.settingsBodySize()
            color: button.hovered ? Theme.settingsInk : Theme.settingsMuted
            elide: Text.ElideMiddle
        }
        Glyph {
            name: button.opensMenu ? "chevron-down" : "chevron-right"
            width: Theme.icon(14)
            height: width
            color: Theme.settingsMuted
            rotation: button.expanded ? 90 : 0
        }
    }
}
