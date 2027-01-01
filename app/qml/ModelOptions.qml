import QtQuick
import QtQuick.Layouts

GridLayout {
    id: root
    required property string prefix
    property string providerId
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
            font.pixelSize: Theme.settingsBodySize()
        }
        HelpButton { help: I18n.t("自动优先使用供应商提供的上下文长度；未提供时按原始模型名匹配，未知名称使用 128000 token。输入整数、256K 或 1M 可自定义；K=1024，M=1048576。供应商上限为只读信息，可在模型映射中刷新。") }
        ContextWindowField {
            objectName: root.prefix + "Context_" + root.row.index
            Layout.preferredWidth: Theme.control(190)
            Layout.minimumWidth: Theme.control(156)
            Layout.maximumWidth: Theme.control(190)
            modelName: root.row.upstream
            providerId: root.row.upstream.trim() === root.row.savedUpstream ? root.providerId : ""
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
    Flow {
        Layout.fillWidth: true
        spacing: 14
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
        RowLayout {
            id: audioField
            visible: !root.embeddingOnly
            spacing: 3
            readonly property bool suggested: backend.audioInputSuggestion(root.row.upstream).audioInput
            readonly property bool automatic: root.row.audioInputAuto !== false
            ModelSwitch {
                objectName: root.prefix + "AudioInput_" + root.row.index + "_checkbox"
                text: I18n.t("音频输入")
                checked: audioField.automatic ? audioField.suggested : root.row.audioInputValue === true
                onToggled: {
                    root.fieldEdited("audioInputValue", checked)
                    root.fieldEdited("audioInputAuto", false)
                }
            }
            RestoreAutomatic {
                visible: !audioField.automatic
                hint: audioField.suggested ? I18n.t("恢复自动识别（开启音频输入）") : I18n.t("恢复自动识别（关闭音频输入）")
                onClicked: {
                    root.fieldEdited("audioInputValue", audioField.suggested)
                    root.fieldEdited("audioInputAuto", true)
                }
            }
        }
        RowLayout {
            id: videoField
            visible: !root.embeddingOnly
            spacing: 3
            readonly property bool suggested: backend.videoInputSuggestion(root.row.upstream).videoInput
            readonly property bool automatic: root.row.videoInputAuto !== false
            ModelSwitch {
                objectName: root.prefix + "VideoInput_" + root.row.index + "_checkbox"
                text: I18n.t("视频输入")
                checked: videoField.automatic ? videoField.suggested : root.row.videoInputValue === true
                onToggled: {
                    root.fieldEdited("videoInputValue", checked)
                    root.fieldEdited("videoInputAuto", false)
                }
            }
            RestoreAutomatic {
                visible: !videoField.automatic
                hint: videoField.suggested ? I18n.t("恢复自动识别（开启视频输入）") : I18n.t("恢复自动识别（关闭视频输入）")
                onClicked: {
                    root.fieldEdited("videoInputValue", videoField.suggested)
                    root.fieldEdited("videoInputAuto", true)
                }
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
