import QtQuick

// A compact preference value with a full-width hit target for its popup.
SettingsPicker {
    id: picker
    hoverEnabled: true
    leftPadding: 6
    rightPadding: Theme.icon(22)
    contentItem: Text {
        text: picker.displayText
        textFormat: Text.PlainText
        font: picker.font
        horizontalAlignment: Text.AlignRight
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideRight
        color: picker.hovered || picker.popup.visible ? Theme.settingsInk : Theme.settingsMuted
    }
    indicator: Glyph {
        x: picker.width - width - 2
        y: (picker.height - height) / 2
        name: "chevron-right"
        width: Theme.icon(14)
        height: width
        color: Theme.settingsMuted
    }
    background: Rectangle {
        radius: Theme.radius(6)
        color: picker.hovered || picker.popup.visible ? Qt.alpha(Theme.settingsInk, 0.05) : "transparent"
        border.color: picker.visualFocus ? Theme.settingsMark : "transparent"
    }
    HoverHandler { cursorShape: Qt.PointingHandCursor }
}
