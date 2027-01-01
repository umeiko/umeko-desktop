import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: root
    property var models: []
    property var catalog: ({})
    property var edits: ({})
    readonly property var savedEdits: {
        const result = Object.create(null)
        for (const model of models)
            if (Array.isArray(edits[model])) result[model] = edits[model]
        return result
    }
    property string editingId: ""
    readonly property string modelId: models[modelPicker.currentIndex] || ""
    readonly property var voices: {
        const rows = edits[modelId] || catalog[modelId]
        return rows && typeof rows.length === "number" ? rows : []
    }
    readonly property string enteredId: voiceId.text.trim()
    readonly property bool canAdd: !!modelId && !!enteredId && (!!editingId || voices.length < 100)
        && !voices.some(voice => voice.id === enteredId && voice.id !== editingId)
    spacing: 8

    function load() {
        edits = ({})
        modelPicker.currentIndex = 0
        clearEntry()
    }

    function clearEntry() {
        editingId = ""
        if (voiceId) voiceId.clear()
        if (voiceName) voiceName.clear()
    }

    function changeVoices(rows) {
        edits = Object.assign(Object.create(null), edits, {[modelId]: rows})
        clearEntry()
    }

    function applyEntry() {
        if (!canAdd) return
        const entry = {id: enteredId, name: voiceName.text.trim() || enteredId.slice(0, 80)}
        const previous = voices.find(voice => voice.id === editingId)
        if (previous && entry.name === previous.name && previous.nameZh)
            entry.nameZh = previous.nameZh
        changeVoices(previous ? voices.map(voice => voice.id === editingId ? entry : voice) : voices.concat([entry]))
    }

    onModelIdChanged: clearEntry()
    Text {
        text: I18n.t("音色"); color: Theme.ink
        font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(visible); font.weight: Font.DemiBold
    }
    SettingsPicker {
        id: modelPicker; objectName: "speechVoiceModel"
        Layout.fillWidth: true; visible: root.models.length > 1
        plainText: true; model: root.models
        Accessible.name: I18n.t("模型")
    }
    Repeater {
        model: root.voices
        RowLayout {
            id: row
            required property var modelData
            required property int index
            readonly property string voiceLabel: (I18n.language === "zh" ? modelData.nameZh : modelData.name) || modelData.name || modelData.id
            Layout.fillWidth: true; spacing: 6
            ColumnLayout {
                Layout.fillWidth: true; spacing: 2
                Text {
                    Layout.fillWidth: true; text: row.voiceLabel
                    textFormat: Text.PlainText; elide: Text.ElideRight
                    font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(visible); color: Theme.ink
                }
                Text {
                    Layout.fillWidth: true; text: modelData.id; visible: text !== row.voiceLabel
                    textFormat: Text.PlainText; elide: Text.ElideRight
                    font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize(visible); color: Theme.muted
                }
            }
            SettingsAction {
                objectName: "editSpeechVoice_" + index
                glyph: "edit"; quiet: true; hint: I18n.t("编辑音色")
                Accessible.name: hint
                onClicked: {
                    root.editingId = modelData.id
                    voiceId.text = modelData.id
                    voiceName.text = modelData.name
                    voiceName.forceActiveFocus()
                }
            }
            SettingsAction {
                objectName: "removeSpeechVoice_" + index
                glyph: "trash"; quiet: true; hint: I18n.t("移除音色")
                Accessible.name: hint
                onClicked: root.changeVoices(root.voices.filter(voice => voice.id !== modelData.id))
            }
        }
    }
    RowLayout {
        Layout.fillWidth: true; spacing: 8
        InputField {
            id: voiceId; objectName: "newSpeechVoiceId"
            Layout.fillWidth: true; Layout.preferredWidth: 110; maximumLength: 200
            placeholderText: I18n.t("音色 ID"); Accessible.name: placeholderText
            onAccepted: root.applyEntry()
        }
        InputField {
            id: voiceName; objectName: "newSpeechVoiceName"
            Layout.fillWidth: true; Layout.preferredWidth: 110; maximumLength: 80
            placeholderText: I18n.t("音色名称"); Accessible.name: placeholderText
            onAccepted: root.applyEntry()
        }
        SettingsAction {
            objectName: "addSpeechVoice"
            text: I18n.t(root.editingId ? "应用修改" : "添加音色")
            glyph: root.editingId ? "check" : "plus"
            enabled: root.canAdd; onClicked: root.applyEntry()
        }
        SettingsAction {
            visible: !!root.editingId; quiet: true
            glyph: "x"; hint: I18n.t("取消"); Accessible.name: hint
            onClicked: root.clearEntry()
        }
    }
}
