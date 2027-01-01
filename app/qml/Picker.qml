import QtQuick
import QtQuick.Controls
ComboBox {
    id: control
    property bool plainText: false
    Accessible.onPressAction: {
        if (popup.visible) popup.close()
        else popup.open()
    }
    implicitHeight: Math.max(40, font.pixelSize + 20)
    font.family: Theme.fontFamily
    font.pixelSize: Theme.font(12, visible)
    palette.text: Theme.ink
    palette.buttonText: Theme.ink
    palette.base: Theme.surface
    palette.mid: Theme.line
    palette.window: Theme.surface
    palette.highlight: Theme.accentBg
    palette.highlightedText: Theme.ink
    leftPadding: 12; rightPadding: Theme.control(30)
    background: Rectangle { color: control.palette.base; border.color: control.activeFocus ? Theme.accent : control.palette.mid; radius: 8 }
    contentItem: Text { textFormat: control.plainText ? Text.PlainText : Text.AutoText; text: control.displayText; color: Theme.ink; verticalAlignment: Text.AlignVCenter; elide: Text.ElideRight; font: control.font }
    indicator: Glyph { name: "chevron-down"; width: Theme.icon(14); height: Theme.icon(14); x: control.width - width - 9; y: (control.height - height) / 2 }
    popup: Popup {
        y: control.height + 4; width: control.width; padding: 5
        implicitHeight: Math.min(280, contentItem.implicitHeight + 10)
        background: Rectangle { color: control.palette.base; border.color: control.palette.mid; radius: 8 }
        contentItem: ListView {
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            implicitHeight: contentHeight
            model: control.popup.visible ? control.delegateModel : null
            currentIndex: control.highlightedIndex
            ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
        }
    }
    delegate: ItemDelegate {
        id: pickerDelegate
        readonly property string itemText: {
            const role = control.textRole
            let raw
            if (role) {
                if (typeof modelData === "object" && modelData !== null && modelData[role] !== undefined) {
                    raw = modelData[role]
                } else if (typeof model !== "undefined" && model !== null && model[role] !== undefined) {
                    raw = model[role]
                } else if (typeof modelData === "string" || typeof modelData === "number") {
                    raw = modelData
                } else {
                    raw = ""
                }
            } else {
                raw = modelData
            }
            return raw === undefined || raw === null ? "" : String(raw)
        }
        width: control.width - 10; height: Math.max(36, font.pixelSize + 14)
        text: itemText
        font.family: Theme.fontFamily
        font.pixelSize: control.font.pixelSize
        Accessible.name: text
        Accessible.onPressAction: clicked()
        contentItem: Text {
            textFormat: control.plainText ? Text.PlainText : Text.AutoText
            text: pickerDelegate.itemText
            color: Theme.ink
            font: pickerDelegate.font
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
        }
        background: Rectangle { radius: 5; color: pickerDelegate.highlighted ? Theme.accentBg : "transparent" }
        highlighted: control.highlightedIndex === index
    }
}
