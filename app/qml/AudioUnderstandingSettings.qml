import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Column {
    id: root
    objectName: "audioUnderstandingSettings"
    readonly property var config: backend.multimodalPreferences.audioUnderstanding || ({providerId: "", model: "", autoAnalyze: false, toolEnabled: true})
    readonly property var choices: [{providerId: "", model: "", label: I18n.t("不使用音频理解")}].concat(backend.auxiliaryAudioModels)
    readonly property int selectedIndex: Math.max(0, choices.findIndex(row => row.providerId === config.providerId && row.model === config.model))
    onSelectedIndexChanged: Qt.callLater(() => models.sync())
    spacing: 18

    SectionCard {
        width: parent.width
        ColumnLayout {
            width: parent.width; spacing: 14
            RowLayout {
                Layout.fillWidth: true
                Text {
                    text: I18n.t("默认音频理解模型")
                    font.family: Theme.fontFamily; font.pixelSize: Theme.font(13); color: Theme.ink
                    Layout.fillWidth: true; wrapMode: Text.Wrap
                }
                HelpButton {
                    help: I18n.t("选择支持原生音频输入的全模态模型（如 Gemini 4 / GPT-6.3 Astra）用于理解语气、情绪、音乐、发言意图与非语音声音，区别于纯语音转文字（ASR）。")
                }
            }
            Picker {
                id: models; objectName: "audioUnderstandingModel"; Layout.fillWidth: true
                model: root.choices.map(row => row.label)
                function sync() { currentIndex = root.selectedIndex }
                Component.onCompleted: Qt.callLater(sync)
                onModelChanged: Qt.callLater(sync)
                Connections { target: backend; function onChanged() { Qt.callLater(models.sync) } }
                onActivated: index => backend.saveMultimodalSettings(JSON.stringify({
                    audioUnderstanding: {providerId: root.choices[index].providerId, model: root.choices[index].model}
                }))
            }
            Text {
                visible: backend.auxiliaryAudioModels.length === 0
                Layout.fillWidth: true
                text: I18n.t("当前没有已启用「音频输入」的聊天模型。请在「模型与供应商」中为全模态模型开启音频输入。")
                color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11, visible)
                wrapMode: Text.Wrap
            }
        }
    }
    SectionCard {
        width: parent.width
        ColumnLayout {
            width: parent.width; spacing: 22
            RowLayout {
                Layout.fillWidth: true; spacing: 8; enabled: root.selectedIndex > 0
                Text {
                    text: I18n.t("启用音频理解工具")
                    color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13)
                    wrapMode: Text.Wrap; Layout.fillWidth: true
                }
                HelpButton {
                    help: I18n.t("允许主模型调用 analyze_audio 工具分析本地音频文件的内容、语气、音乐与多说话人细节。")
                }
                Text {
                    objectName: "audioUnderstandingToolName"
                    text: "analyze_audio"
                    color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11, visible)
                }
                Toggle {
                    objectName: "audioUnderstandingTool"
                    checked: root.config.toolEnabled !== false
                    onClicked: {
                        const value = checked
                        checked = Qt.binding(() => root.config.toolEnabled !== false)
                        backend.saveMultimodalSettings(JSON.stringify({audioUnderstanding: {toolEnabled: value}}))
                    }
                }
            }
            RowLayout {
                Layout.fillWidth: true; spacing: 8; enabled: root.selectedIndex > 0
                Text {
                    text: I18n.t("自动分析附带音频")
                    color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13)
                    wrapMode: Text.Wrap; Layout.fillWidth: true
                }
                HelpButton {
                    help: I18n.t("主模型不支持原生音频输入时，自动用所选模型分析随消息附带的音频。")
                }
                Toggle {
                    objectName: "audioUnderstandingAutomatic"
                    checked: root.config.autoAnalyze === true
                    onClicked: {
                        const value = checked
                        checked = Qt.binding(() => root.config.autoAnalyze === true)
                        backend.saveMultimodalSettings(JSON.stringify({audioUnderstanding: {autoAnalyze: value}}))
                    }
                }
            }
        }
    }
}
