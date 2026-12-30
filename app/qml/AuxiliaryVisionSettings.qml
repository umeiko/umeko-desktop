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
    spacing: 18

    SectionCard {
        width: parent.width
        ColumnLayout {
            width: parent.width; spacing: 14
            RowLayout {
                Layout.fillWidth: true
                Text { text: I18n.t("辅助视觉模型"); font.family: Theme.fontFamily; font.pixelSize: Theme.font(13); color: Theme.ink; Layout.fillWidth: true; wrapMode: Text.Wrap }
                Text { objectName: "auxiliaryVisionToolName"; text: "analyze_image"; color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11, visible) }
                HelpButton { help: I18n.t("支持视觉的主模型直接接收附图。只有 Agent 调用 analyze_image 时，图片和问题才会发送给所选辅助模型。") }
            }
            Picker {
                id: models; objectName: "auxiliaryVisionModel"; Layout.fillWidth: true
                model: root.choices.map(row => row.label)
                function sync() { currentIndex = root.selectedIndex }
                Connections { target: root; function onSelectedIndexChanged() { Qt.callLater(models.sync) } }
                Component.onCompleted: Qt.callLater(sync)
                onModelChanged: Qt.callLater(sync)
                Connections { target: backend; function onChanged() { Qt.callLater(models.sync) } }
                onActivated: index => backend.saveAuxiliaryVision(JSON.stringify({providerId:root.choices[index].providerId, model:root.choices[index].model}))
            }
            Text {
                Layout.fillWidth: true
                visible: root.choices.length === 1
                text: I18n.t("请先在「模型与供应商」中添加支持图片的模型，再回到这里选择。")
                color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12, visible)
                wrapMode: Text.Wrap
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
                Text { objectName: "auxiliaryVideoToolName"; text: "analyze_video"; color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11, visible) }
                HelpButton { help: I18n.t("选择支持原生视频输入的全模态模型（如 Gemini 4 / GPT-6.3 Astra）用于理解本地视频画面与音轨。") }
            }
            Picker {
                id: videoModels; objectName: "auxiliaryVideoModel"; Layout.fillWidth: true
                model: root.videoChoices.map(row => row.label)
                function sync() { currentIndex = root.videoSelectedIndex }
                Connections { target: root; function onVideoSelectedIndexChanged() { Qt.callLater(videoModels.sync) } }
                Component.onCompleted: Qt.callLater(sync)
                onModelChanged: Qt.callLater(sync)
                Connections { target: backend; function onChanged() { Qt.callLater(videoModels.sync) } }
                onActivated: index => backend.saveAuxiliaryVision(JSON.stringify({videoProviderId:root.videoChoices[index].providerId, videoModel:root.videoChoices[index].model}))
            }
        }
    }
}
