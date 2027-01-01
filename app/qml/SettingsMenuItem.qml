import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

MenuItem {
    id: entry
    property string detail: ""
    property bool destructive: false
    implicitWidth: Math.max(Theme.control(172), row.implicitWidth + leftPadding + rightPadding)
    implicitHeight: Math.max(Theme.control(34), row.implicitHeight + 12)
    leftPadding: 11
    rightPadding: 11
    hoverEnabled: true
    opacity: enabled ? 1 : 0.45
    indicator: null
    Accessible.description: detail
    HoverHandler { cursorShape: entry.enabled ? Qt.PointingHandCursor : Qt.ArrowCursor }
    contentItem: RowLayout {
        id: row
        spacing: 12
        Text {
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            text: entry.text
            textFormat: Text.PlainText
            font.family: Theme.fontFamily
            font.pixelSize: Theme.settingsBodySize(visible)
            color: entry.destructive ? Theme.danger : Theme.settingsInk
            elide: Text.ElideRight
            HoverTip { active: entry.hovered && parent.truncated; text: parent.text }
        }
        Text {
            visible: !!entry.detail
            text: entry.detail
            font.family: Theme.fontFamily
            font.pixelSize: Theme.settingsMetaSize(visible)
            color: Theme.settingsMuted
        }
        Glyph {
            visible: entry.checkable
            opacity: entry.checked ? 1 : 0
            name: "check"
            Layout.preferredWidth: Theme.icon(15)
            Layout.preferredHeight: Layout.preferredWidth
            color: Theme.settingsMark
        }
    }
    background: Rectangle {
        radius: Theme.radius(6)
        color: entry.highlighted || entry.hovered ? Theme.settingsSelected : "transparent"
    }
}
