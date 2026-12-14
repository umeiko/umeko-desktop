import QtQuick
import QtQuick.Controls

ToolButton {
    id: reset
    required property string hint
    text: I18n.t("恢复自动")
    Accessible.name: hint
    implicitWidth: Theme.control(28)
    implicitHeight: implicitWidth
    hoverEnabled: true
    padding: 0
    HoverHandler { cursorShape: Qt.PointingHandCursor }
    HoverTip { active: reset.hovered && !reset.down; text: reset.hint }
    background: Rectangle {
        radius: 7
        color: reset.hovered || reset.visualFocus ? Theme.accentBg : "transparent"
    }
    contentItem: Item {
        Glyph {
            anchors.centerIn: parent
            name: "restore-default"
            color: Theme.accent
            width: Theme.icon(16); height: width
        }
    }
}
