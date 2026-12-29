import QtQuick
import QtQuick.Layouts

RowLayout {
    id: root
    spacing: 3
    property string modelName: ""
    property bool visionEnabled: false
    property bool automatic: true
    readonly property bool suggested: backend.visionSuggestion(modelName).vision
    signal edited(bool value, bool automatic)

    ModelSwitch {
        objectName: root.objectName + "_checkbox"
        text: I18n.t("图片输入")
        checked: root.automatic ? root.suggested : root.visionEnabled
        onToggled: root.edited(checked, false)
    }
    HelpButton {
        help: I18n.t("按模型 ID 判断能否发送图片，未识别时默认关闭。手动切换后会保留你的选择，点击还原图标可重新跟随模型。")
    }
    Item {
        implicitWidth: reset.implicitWidth
        implicitHeight: reset.implicitHeight
        RestoreAutomatic {
            id: reset
            objectName: root.objectName + "_reset"
            visible: !root.automatic
            hint: root.suggested ? I18n.t("恢复自动识别（开启图片输入）") : I18n.t("恢复自动识别（关闭图片输入）")
            onClicked: root.edited(root.suggested, true)
        }
    }
}
