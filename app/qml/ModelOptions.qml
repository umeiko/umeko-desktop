import QtQuick
import QtQuick.Layouts

GridLayout {
    id: root
    required property string prefix
    required property var row
    property bool embeddingOnly: false
    signal fieldEdited(string name, var value)

    Layout.fillWidth: true
    Layout.minimumWidth: 0
    columns: width >= Theme.control(640) ? 2 : 1
    columnSpacing: 16
    rowSpacing: 6

    RowLayout {
        visible: !root.embeddingOnly
        Layout.fillWidth: true
        spacing: 5
        Text {
            text: I18n.t("上下文长度")
            color: Theme.ink
            font.family: Theme.fontFamily
            font.pixelSize: Theme.font(12)
        }
        HelpButton { help: I18n.t("自动优先使用供应商提供的上下文长度；未提供时按原始模型名匹配，未知名称使用 128000 token。输入整数、256K 或 1M 可自定义；K=1024，M=1048576。供应商上限为只读信息，可在模型映射中刷新。") }
        ContextWindowField {
            objectName: root.prefix + "Context_" + root.row.index
            Layout.preferredWidth: Theme.control(190)
            Layout.minimumWidth: Theme.control(156)
            Layout.maximumWidth: Theme.control(190)
            modelName: root.row.upstream
            customText: root.row.contextWindowText
            automatic: root.row.contextWindowAuto
            providerTokens: root.row.upstream.trim() === root.row.savedUpstream ? root.row.providerContextWindow : 0
            onEdited: (value, automatic) => {
                root.fieldEdited("contextWindowText", value)
                root.fieldEdited("contextWindowAuto", automatic)
            }
        }
        Item { Layout.fillWidth: true }
    }
    RowLayout {
        spacing: 16
        VisionField {
            objectName: root.prefix + "Vision_" + root.row.index
            visible: !root.embeddingOnly
            modelName: root.row.upstream
            visionEnabled: root.row.visionValue
            automatic: root.row.visionAuto
            onEdited: (value, automatic) => {
                root.fieldEdited("visionValue", value)
                root.fieldEdited("visionAuto", automatic)
            }
        }
        ModelSwitch {
            objectName: root.prefix + "ModelHidden_" + root.row.index
            text: I18n.t("隐藏模型")
            checked: root.row.hiddenModel
            onToggled: root.fieldEdited("hiddenModel", checked)
        }
    }
}
