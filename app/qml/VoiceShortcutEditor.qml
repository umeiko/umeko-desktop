import QtQuick
import QtQuick.Layouts

RowLayout {
    id: root
    spacing: 4
    readonly property bool recording: keyButton.recordingVoiceShortcut
    ActionButton {
        id: keyButton
        objectName: "voiceShortcutButton"
        property bool recordingVoiceShortcut: false
        text: root.recording ? I18n.t("请按快捷键…") : backend.voiceInput.shortcutLabel
        glyph: root.recording ? "" : "edit"
        primary: root.recording
        hint: root.recording ? I18n.t("按 Esc 取消") : I18n.t("修改按住说话快捷键")
        Accessible.name: I18n.t("修改按住说话快捷键") + " " + text
        onClicked: {
            forceActiveFocus()
            recordingVoiceShortcut = !recordingVoiceShortcut
        }
        onActiveFocusChanged: if (!activeFocus) recordingVoiceShortcut = false
        onVisibleChanged: if (!visible) recordingVoiceShortcut = false
    }
    ActionButton {
        objectName: "voiceShortcutReset"
        visible: !root.recording && backend.desktopSettings.voiceInputShortcut !== "RightAlt"
        glyph: "refresh"
        quiet: true
        hint: I18n.t("恢复默认")
        Accessible.name: hint
        onClicked: backend.saveDesktopSettings(JSON.stringify({voiceInputShortcut: "RightAlt"}))
    }
}
