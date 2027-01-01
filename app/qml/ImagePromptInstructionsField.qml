import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    spacing: 6
    property alias text: editor.text
    property alias inputName: editor.objectName

    SettingsLabel {
        text: I18n.t("提示词说明")
        help: I18n.t("模型首次调用 image_gen 时会先读取说明。")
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
            font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(visible)
            textFormat: TextEdit.PlainText
            wrapMode: TextEdit.Wrap; selectByMouse: true; padding: 10
            background: null
        }
    }
}
