import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

SectionCard {
    id: root
    objectName: "voiceInputSettingsCard"
    readonly property var saved: backend.multimodalPreferences.transcription
    readonly property bool hasModel: !!(saved && saved.providerId && saved.model)
    readonly property bool voiceInputEnabled: !!(saved && saved.voiceInputEnabled)
    readonly property string microphoneId: (saved && saved.microphoneId) || ""
    readonly property var correctionChoices: [
        {providerId: "", model: "", label: I18n.t("不纠错")}
    ].concat(backend.transcriptionCorrectionModels)
    readonly property int correctionIndex: Math.max(0, correctionChoices.findIndex(
        row => row.providerId === (saved?.correctionProviderId || "") && row.model === (saved?.correctionModel || "")))
    readonly property var microphoneChoices: {
        if (!backend || !backend.voiceInput) return []
        const rows = (backend.voiceInput.audioInputDevices || []).slice()
        if (microphoneId && !rows.some(row => row.id === microphoneId))
            rows.push({id: microphoneId, label: I18n.t("已保存的麦克风（未连接）")})
        return rows
    }

    function syncMicPicker() {
        if (!microphonePicker || !microphoneChoices) return
        microphonePicker.currentIndex = Math.max(0, microphoneChoices.findIndex(row => row.id === microphoneId))
    }

    function syncCorrectionPicker() {
        if (correctionPicker) correctionPicker.currentIndex = root.correctionIndex
    }

    Component.onCompleted: {
        if (backend && backend.voiceInput) backend.voiceInput.refreshAudioDevices()
        Qt.callLater(syncMicPicker)
        Qt.callLater(syncCorrectionPicker)
    }
    Component.onDestruction: {
        if (backend && backend.voiceInput) backend.voiceInput.stopMicTest()
    }
    onVisibleChanged: {
        if (!backend || !backend.voiceInput) return
        if (visible) {
            backend.voiceInput.refreshAudioDevices()
            Qt.callLater(syncMicPicker)
        } else {
            backend.voiceInput.stopMicTest()
        }
    }
    onMicrophoneIdChanged: Qt.callLater(syncMicPicker)
    onCorrectionIndexChanged: Qt.callLater(syncCorrectionPicker)

    ColumnLayout {
        width: parent.width; spacing: 12

        RowLayout {
            Layout.fillWidth: true; spacing: 10
            ColumnLayout {
                Layout.fillWidth: true; spacing: 4
                Text {
                    text: I18n.t("启用语音输入"); color: Theme.ink
                    font.family: Theme.fontFamily; font.pixelSize: Theme.font(14, visible); font.weight: Font.DemiBold
                }
                Text {
                    Layout.fillWidth: true
                    text: root.hasModel
                        ? I18n.t("再点一次麦克风可停止录音并保留草稿。直接点发送会等转写和纠错完成。")
                        : I18n.t("请先在上方选择并保存语音转写模型，再开启语音输入。")
                    color: Theme.muted; wrapMode: Text.Wrap
                    font.family: Theme.fontFamily; font.pixelSize: Theme.font(11, visible)
                }
            }
            Toggle {
                id: voiceInputToggle
                objectName: "transcriptionVoiceInputToggle"
                enabled: root.hasModel
                checked: root.voiceInputEnabled
                Accessible.name: I18n.t("启用语音输入")
                onClicked: {
                    const next = checked
                    checked = Qt.binding(() => root.voiceInputEnabled)
                    backend.saveMultimodalSettings(JSON.stringify({transcription: {voiceInputEnabled: next}}))
                }
            }
        }

        RowLayout {
            Layout.fillWidth: true; spacing: 10
            ColumnLayout {
                Layout.fillWidth: true; spacing: 4
                Text {
                    text: I18n.t("按住说话"); color: Theme.ink
                    font.family: Theme.fontFamily; font.pixelSize: Theme.font(13, visible)
                }
                Text {
                    Layout.fillWidth: true
                    objectName: "voiceShortcutHint"
                    textFormat: Text.PlainText
                    text: voiceKeys.recording ? voiceKeys.recordingHint
                        : I18n.t("在聊天页按住快捷键说话，松开结束。")
                    color: voiceKeys.hasError ? Theme.danger : Theme.muted; wrapMode: Text.Wrap
                    font.family: Theme.fontFamily; font.pixelSize: Theme.font(11, visible)
                }
            }
            VoiceShortcutEditor { id: voiceKeys }
        }

        Rectangle {
            Layout.fillWidth: true; Layout.topMargin: 2; Layout.bottomMargin: 2
            height: 1; color: Theme.line
        }

        Text {
            text: I18n.t("麦克风与测试"); color: Theme.ink
            font.family: Theme.fontFamily; font.pixelSize: Theme.font(14, visible); font.weight: Font.DemiBold
        }

        RowLayout {
            Layout.fillWidth: true; spacing: 8
            Picker {
                id: microphonePicker
                objectName: "transcriptionMicrophonePicker"
                Layout.fillWidth: true
                plainText: true
                model: root.microphoneChoices.map(row => row.label)
                onModelChanged: Qt.callLater(root.syncMicPicker)
                onActivated: index => {
                    const choice = root.microphoneChoices[index]
                    if (!choice) return
                    backend.saveMultimodalSettings(JSON.stringify({transcription: {microphoneId: choice.id}}))
                    if (backend.voiceInput && backend.voiceInput.testingMic) {
                        backend.voiceInput.stopMicTest()
                        backend.voiceInput.toggleMicTest(choice.id)
                    }
                }
                Accessible.name: I18n.t("麦克风")
            }
            ActionButton {
                objectName: "transcriptionRefreshMics"
                text: I18n.t("刷新")
                quiet: true
                onClicked: if (backend && backend.voiceInput) backend.voiceInput.refreshAudioDevices()
            }
        }

        RowLayout {
            Layout.fillWidth: true; spacing: 10
            ActionButton {
                id: micTestButton
                objectName: "transcriptionMicTestButton"
                readonly property bool testing: !!backend && !!backend.voiceInput && backend.voiceInput.testingMic
                text: testing ? I18n.t("停止测试") : I18n.t("测试麦克风")
                destructive: testing
                onClicked: if (backend && backend.voiceInput) backend.voiceInput.toggleMicTest(root.microphoneId)
            }
            Rectangle {
                id: micLevelTrack
                objectName: "transcriptionMicLevelBar"
                Layout.fillWidth: true
                height: 10
                radius: 5
                color: Theme.accentBg
                border.width: 1
                border.color: Theme.line
                clip: true
                Rectangle {
                    height: parent.height
                    radius: parent.radius
                    width: Math.max(0, Math.min(parent.width, parent.width * (backend && backend.voiceInput ? backend.voiceInput.testLevel : 0)))
                    color: backend && backend.voiceInput && backend.voiceInput.testLevel > 0.75 ? "#dc2626" : "#16a34a"
                    Behavior on width { NumberAnimation { duration: 70 } }
                }
            }
        }

        Text {
            objectName: "transcriptionMicTestStatus"
            Layout.fillWidth: true
            visible: !!backend && !!backend.voiceInput && backend.voiceInput.testStatus.length > 0
            text: backend && backend.voiceInput ? I18n.t(backend.voiceInput.testStatus) : ""
            color: Theme.muted; wrapMode: Text.Wrap
            font.family: Theme.fontFamily; font.pixelSize: Theme.font(11, visible)
        }

        Rectangle {
            Layout.fillWidth: true; Layout.topMargin: 2; Layout.bottomMargin: 2
            height: 1; color: Theme.line
        }
        Text {
            text: I18n.t("文本纠错"); color: Theme.ink
            font.family: Theme.fontFamily; font.pixelSize: Theme.font(14, visible); font.weight: Font.DemiBold
        }
        Picker {
            id: correctionPicker
            objectName: "transcriptionCorrectionModel"
            Layout.fillWidth: true
            plainText: true
            model: root.correctionChoices.map(row => row.label)
            onModelChanged: Qt.callLater(root.syncCorrectionPicker)
            onActivated: index => {
                const choice = root.correctionChoices[index]
                if (!choice) return
                backend.saveMultimodalSettings(JSON.stringify({transcription: {
                    correctionProviderId: choice.providerId, correctionModel: choice.model
                }}))
                Qt.callLater(root.syncCorrectionPicker)
            }
            Accessible.name: I18n.t("文本纠错")
        }
        Text {
            Layout.fillWidth: true
            text: I18n.t("使用聊天模型纠正转写结果。修改后从下次录音生效。")
            color: Theme.muted; wrapMode: Text.Wrap
            font.family: Theme.fontFamily; font.pixelSize: Theme.font(11, visible)
        }
    }
}
