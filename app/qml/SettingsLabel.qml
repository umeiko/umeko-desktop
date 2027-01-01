import QtQuick
import QtQuick.Layouts

// A flexible name column. Keep the question mark next to the name, even on wide rows.
RowLayout {
    id: label
    property alias text: title.text
    property alias font: title.font
    property alias help: explanation.help
    property alias helpName: explanation.objectName
    Layout.fillWidth: true
    Layout.minimumWidth: 0
    spacing: 4
    Text {
        id: title
        Layout.fillWidth: true
        Layout.maximumWidth: Math.ceil(implicitWidth) + 1
        Layout.preferredWidth: Layout.maximumWidth
        Layout.minimumWidth: 0
        color: Theme.settingsInk
        font.family: Theme.fontFamily
        font.pixelSize: Theme.settingsBodySize()
        wrapMode: Text.Wrap
        textFormat: Text.PlainText
    }
    HelpButton {
        id: explanation
        visible: help.length > 0
        Accessible.name: title.text + " · " + I18n.t("帮助")
    }
    Item { Layout.fillWidth: true; Layout.preferredWidth: 0 }
}
