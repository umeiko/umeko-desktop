import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Column {
    id: root
    property bool expanded: true
    property string kind: ""
    signal routeChanged()
    readonly property var categories: [
        {id: "vision", detail: I18n.t("识别图片和视频中的内容"), label: I18n.t("图像与视频理解")},
        {id: "audioUnderstanding", detail: I18n.t("分析录音中的声音和语义"), label: I18n.t("音频理解")},
        {id: "decision", detail: I18n.t("配置用于快速判断的模型"), label: I18n.t("快速决策")},
        {id: "embedding", detail: I18n.t("将文本转换为检索向量"), label: I18n.t("嵌入模型")},
        {id: "image", detail: I18n.t("根据描述生成图片"), label: I18n.t("图像生成")},
        {id: "speech", detail: I18n.t("将文字转换为语音"), label: I18n.t("语音生成")},
        {id: "transcription", detail: I18n.t("将语音输入转换为文字"), label: I18n.t("语音转写")},
        {id: "video", detail: I18n.t("根据描述生成视频"), label: I18n.t("视频生成")}
    ]
    readonly property var category: categories.find(row => row.id === kind)
    spacing: 16
    onExpandedChanged: if (!expanded) kind = ""
    onKindChanged: routeChanged()

    component MenuRow: ItemDelegate {
        id: row
        required property string label
        required property string detail
        implicitHeight: Math.max(Theme.control(52), rowContent.implicitHeight + Theme.space(18))
        leftPadding: 0; rightPadding: 6
        Accessible.name: label
        Accessible.description: detail
        background: Rectangle {
            color: row.hovered ? Theme.settingsSide : "transparent"
            border.color: row.visualFocus ? Theme.settingsMark : "transparent"
            Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: Theme.settingsLine }
        }
        contentItem: RowLayout {
            id: rowContent
            spacing: 4
            SettingsLabel {
                text: row.label
                help: row.detail
                font.pixelSize: Theme.settingsBodySize()
                font.weight: Font.Medium
            }
            Glyph { name: "chevron-right"; width: Theme.icon(16); height: width; color: Theme.muted }
        }
    }

    Column {
        objectName: "multimodalSettings"
        visible: root.expanded; width: parent.width; spacing: 16
        RowLayout {
            width: parent.width; spacing: 8
            visible: root.kind !== ""
            SettingsAction {
                objectName: "backMultimodalSettings"
                visible: root.kind !== ""
                glyph: "arrow-left"; quiet: true; hint: I18n.t("返回")
                Accessible.name: hint
                onClicked: {
                    if (root.kind === "vision") backend.cancelVisionSetup()
                    root.kind = ""
                }
            }
            Text {
                Layout.fillWidth: true
                text: root.category ? root.category.label : I18n.t("多模态能力")
                color: Theme.ink; font.family: Theme.fontFamily
                font.pixelSize: Theme.settingsBodySize(visible); font.weight: Font.DemiBold
                wrapMode: Text.Wrap
            }
        }
        Column {
            id: categoryList
            visible: root.kind === ""
            width: parent.width
            Repeater {
                model: root.categories
                MenuRow {
                    required property var modelData
                    objectName: "multimodalCategory_" + modelData.id
                    width: categoryList.width
                    label: modelData.label
                    detail: modelData.detail
                    onClicked: root.kind = modelData.id
                }
            }
        }
        Loader {
            width: parent.width; active: root.expanded && root.kind !== ""
            sourceComponent: root.kind === "vision" ? visionPage
                : root.kind === "audioUnderstanding" ? audioUnderstandingPage
                : root.kind ? generationPage : null
        }
    }
    Component { id: visionPage; AuxiliaryVisionSettings {} }
    Component { id: audioUnderstandingPage; AudioUnderstandingSettings {} }
    Component { id: voiceInputSettingsComponent; VoiceInputSettingsCard {} }
    Component {
        id: generationPage
        Column {
            spacing: 16
            GenerationSettingsCard {
                id: defaults
                width: parent.width
                kind: root.kind; title: root.category ? root.category.label : ""
            }
            Loader {
                width: parent.width
                active: root.kind === "transcription"
                visible: active
                sourceComponent: voiceInputSettingsComponent
            }
            GenerationProviders {
                width: parent.width; kind: defaults.kind; accounts: defaults.accounts
            }
            ProviderPluginsSection {
                width: parent.width
                generationKind: defaults.kind
            }
        }
    }
}
