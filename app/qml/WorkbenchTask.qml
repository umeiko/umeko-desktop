import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

AbstractButton {
    id: button
    required property var task
    required property color accent
    property bool compact: false
    readonly property bool team: task?.id === "team"
    hoverEnabled: true
    Accessible.name: (task?.name || "") + (team ? " " + teamLabel.text : "")
    Accessible.description: task?.description || ""
    implicitHeight: Math.max(compact ? 46 : team ? 78 : 94, details.implicitHeight + (compact ? 12 : 28))
    padding: 0
    HoverHandler { cursorShape: Qt.PointingHandCursor }
    background: Rectangle {
        radius: button.compact ? 10 : 16
        color: button.down || button.hovered || button.visualFocus ? Qt.alpha(button.accent, .09)
            : button.team ? Qt.alpha(button.accent, Theme.dark ? .10 : .045)
            : button.compact ? "transparent" : Theme.surface
        border.width: button.compact && !button.visualFocus ? 0 : 1
        border.color: button.visualFocus || button.hovered ? button.accent : button.team ? Qt.alpha(button.accent, .25) : Theme.line
        Behavior on color { ColorAnimation { duration: 120 } }
    }
    contentItem: RowLayout {
        spacing: button.compact ? (button.team ? 6 : 10) : 14
        Rectangle {
            Layout.leftMargin: button.compact ? 10 : 18
            implicitWidth: button.compact ? 28 : 40; implicitHeight: implicitWidth
            radius: button.compact ? 8 : 12; color: Qt.alpha(button.accent, Theme.dark ? .16 : .09)
            Glyph {
                anchors.centerIn: parent; width: button.compact ? 16 : 21; height: width
                name: button.task?.icon || ""; color: button.accent
            }
        }
        ColumnLayout {
            id: details
            Layout.fillWidth: true; spacing: 6
            Text {
                Layout.fillWidth: true; text: button.task?.name || ""; color: Theme.ink; textFormat: Text.PlainText
                font.family: Theme.fontFamily; font.pixelSize: Theme.font(button.compact ? 13 : 15)
                font.weight: button.compact ? Font.Medium : Font.DemiBold
                wrapMode: Text.Wrap; maximumLineCount: 2; elide: Text.ElideRight
            }
            Text {
                visible: !button.compact && !!text; Layout.fillWidth: true; text: button.task?.description || ""
                textFormat: Text.PlainText
                color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
                wrapMode: Text.Wrap; lineHeight: 1.18
            }
        }
        Rectangle {
            visible: button.team
            Layout.rightMargin: button.compact ? 6 : 0
            implicitWidth: teamLabel.implicitWidth + 14; implicitHeight: teamLabel.implicitHeight + 8
            radius: 7; color: Qt.alpha(button.accent, .105)
            Text {
                id: teamLabel
                anchors.centerIn: parent; color: button.accent
                font.family: Theme.fontFamily; font.pixelSize: Theme.font(11); font.weight: Font.Medium
                text: backend.language === "en" ? "Multi-agent" : "多智能体协同"
            }
        }
        Glyph {
            visible: !button.team || !button.compact
            Layout.rightMargin: button.compact ? 10 : 16
            name: "arrow-up"; rotation: 45; width: 16; height: width
            color: button.hovered || button.visualFocus ? button.accent : Theme.iconMuted
            opacity: button.hovered || button.visualFocus ? 1 : .62
        }
    }
}
