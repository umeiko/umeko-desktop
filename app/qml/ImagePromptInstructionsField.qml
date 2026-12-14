import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    spacing: 6
    property alias text: editor.text
    property alias inputName: editor.objectName

    Text {
        text: I18n.t("提示词说明")
        color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12, visible)
    }
    ScrollView {
        Layout.fillWidth: true
        Layout.preferredHeight: Theme.control(100)
        clip: true
        ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
        background: Rectangle { color: Theme.surface; radius: 8; border.color: editor.activeFocus ? Theme.accent : Theme.line }
        TextArea {
            id: editor
            placeholderText: I18n.t("可选，填写提示词模板或使用说明")
            Accessible.name: I18n.t("提示词说明")
            color: Theme.ink; placeholderTextColor: Theme.muted
            selectionColor: Theme.selectionBg; selectedTextColor: Theme.selectionText
            font.family: Theme.fontFamily; font.pixelSize: Theme.font(12, visible)
            textFormat: TextEdit.PlainText
            wrapMode: TextEdit.Wrap; selectByMouse: true; padding: 10
            background: null
        }
    }
}
