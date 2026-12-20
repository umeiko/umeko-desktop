import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Column {
    id: root
    objectName: "auxiliaryVisionSettings"
    readonly property var config: backend.auxiliaryVisionSettings
    readonly property var choices: [{providerId:"", model:"", label:I18n.t("不使用辅助视觉")}].concat(backend.auxiliaryVisionModels)
    readonly property int selectedIndex: Math.max(0, choices.findIndex(row => row.providerId === config.providerId && row.model === config.model))
    readonly property var videoChoices: [{providerId:"", model:"", label:I18n.t("不使用视频理解")}].concat(backend.auxiliaryVideoModels)
    readonly property int videoSelectedIndex: Math.max(0, videoChoices.findIndex(row => row.providerId === (config.videoProviderId || "") && row.model === (config.videoModel || "")))
    onSelectedIndexChanged: Qt.callLater(() => models.sync())
    onVideoSelectedIndexChanged: Qt.callLater(() => videoModels.sync())
    spacing: 18

    SectionCard {
        width: parent.width
        ColumnLayout {
            width: parent.width; spacing: 14
            RowLayout {
                Layout.fillWidth: true
                Text { text: I18n.t("默认模型"); font.family: Theme.fontFamily; font.pixelSize: Theme.font(13); color: Theme.ink; Layout.fillWidth: true; wrapMode: Text.Wrap }
                HelpButton { help: I18n.t("主模型不支持图片时，使用这里选择的模型识图。支持图片的主模型仍直接接收原图。图片会发送给所选供应商。") }
            }
            Picker {
                id: models; objectName: "auxiliaryVisionModel"; Layout.fillWidth: true
                model: root.choices.map(row => row.label)
                function sync() { currentIndex = root.selectedIndex }
                Component.onCompleted: Qt.callLater(sync)
                onModelChanged: Qt.callLater(sync)
                Connections { target: backend; function onChanged() { Qt.callLater(models.sync) } }
                onActivated: index => backend.saveAuxiliaryVision(JSON.stringify({providerId:root.choices[index].providerId, model:root.choices[index].model}))
            }
        }
    }
    SectionCard {
        width: parent.width
        ColumnLayout {
            width: parent.width; spacing: 22
            RowLayout {
                Layout.fillWidth: true; spacing: 8; enabled: root.selectedIndex > 0
                Text { text: I18n.t("自动分析附图"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13); wrapMode: Text.Wrap; Layout.fillWidth: true }
                HelpButton { help: I18n.t("自动分析附图并将观察结果加入本轮上下文，聊天原图仍保留。关闭后，Agent 可以按需调用识图工具。") }
                Toggle { objectName: "auxiliaryVisionAutomatic"; checked: root.config.autoAnalyze
                    onClicked: { const value = checked; checked = Qt.binding(() => root.config.autoAnalyze); backend.saveAuxiliaryVision(JSON.stringify({autoAnalyze:value})) } }
            }
            RowLayout {
                Layout.fillWidth: true; spacing: 8; enabled: root.selectedIndex > 0
                Text { text: I18n.t("启用识图工具"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13); wrapMode: Text.Wrap; Layout.fillWidth: true }
                HelpButton { help: I18n.t("将识图工具归入 Umeko Desktop 工具包，允许 Agent 针对图片细节追问。工具也遵循会话的工具开关。") }
                Text { objectName: "auxiliaryVisionToolName"; text: "analyze_image"; color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11, visible) }
                Toggle { objectName: "auxiliaryVisionTool"; checked: root.config.toolEnabled
                    onClicked: { const value = checked; checked = Qt.binding(() => root.config.toolEnabled); backend.saveAuxiliaryVision(JSON.stringify({toolEnabled:value})) } }
            }
        }
    }
    SectionCard {
        width: parent.width
        ColumnLayout {
            width: parent.width; spacing: 14
            RowLayout {
                Layout.fillWidth: true
                Text { text: I18n.t("视频理解模型"); font.family: Theme.fontFamily; font.pixelSize: Theme.font(13); color: Theme.ink; Layout.fillWidth: true; wrapMode: Text.Wrap }
                HelpButton { help: I18n.t("选择支持原生视频输入的全模态模型（如 Gemini 4 / GPT-6.3 Astra）用于理解本地视频画面与音轨。") }
            }
            Picker {
                id: videoModels; objectName: "auxiliaryVideoModel"; Layout.fillWidth: true
                model: root.videoChoices.map(row => row.label)
                function sync() { currentIndex = root.videoSelectedIndex }
                Component.onCompleted: Qt.callLater(sync)
                onModelChanged: Qt.callLater(sync)
                Connections { target: backend; function onChanged() { Qt.callLater(videoModels.sync) } }
                onActivated: index => backend.saveAuxiliaryVision(JSON.stringify({videoProviderId:root.videoChoices[index].providerId, videoModel:root.videoChoices[index].model}))
            }
            RowLayout {
                Layout.fillWidth: true; spacing: 8; enabled: root.videoSelectedIndex > 0
                Text { text: I18n.t("启用视频理解工具"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13); wrapMode: Text.Wrap; Layout.fillWidth: true }
                HelpButton { help: I18n.t("允许 Agent 调用 analyze_video 工具分析本地视频文件。工具遵循会话的工具开关。") }
                Text { objectName: "auxiliaryVideoToolName"; text: "analyze_video"; color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11, visible) }
                Toggle { objectName: "auxiliaryVideoTool"; checked: root.config.videoToolEnabled !== false
                    onClicked: { const value = checked; checked = Qt.binding(() => root.config.videoToolEnabled !== false); backend.saveAuxiliaryVision(JSON.stringify({videoToolEnabled:value})) } }
            }
        }
    }
}
