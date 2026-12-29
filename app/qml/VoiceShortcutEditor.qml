import QtQuick
import QtQuick.Layouts

RowLayout {
    id: root
    spacing: 4
    readonly property bool recording: keyButton.recordingVoiceShortcut
    readonly property bool hasError: keyButton.shortcutError.length > 0
    readonly property string recordingHint: hasError ? keyButton.shortcutError
        : I18n.t("单独按下并松开右 Ctrl 或右 Alt，也可按组合键或功能键。按 Esc 取消。")
    ActionButton {
        id: keyButton
        objectName: "voiceShortcutButton"
        property bool recordingVoiceShortcut: false
        property int pendingKey: 0
        property string pendingModifier: ""
        property string shortcutError: ""
        onRecordingVoiceShortcutChanged: {
            pendingKey = 0
            pendingModifier = ""
            shortcutError = ""
        }
        text: !root.recording ? backend.voiceInput.shortcutLabel
            : pendingModifier === "RightCtrl" ? "Right Ctrl"
            : pendingModifier === "RightAlt" ? (Qt.platform.os === "osx" ? "Right Option" : "Right Alt")
            : I18n.t("请按快捷键…")
        glyph: root.recording ? "" : "edit"
        primary: root.recording
        hint: root.recording ? I18n.t("按 Esc 取消") : I18n.t("修改按住说话快捷键")
        Accessible.name: I18n.t("修改按住说话快捷键") + " " + text
        Accessible.description: root.recording ? root.recordingHint : ""
        onClicked: {
            forceActiveFocus()
            recordingVoiceShortcut = !recordingVoiceShortcut
        }
        onActiveFocusChanged: if (!activeFocus) recordingVoiceShortcut = false
        onVisibleChanged: if (!visible) recordingVoiceShortcut = false
    }
    ActionButton {
        objectName: "voiceShortcutReset"
        visible: backend.desktopSettings.voiceInputShortcut !== "RightAlt"
        glyph: "refresh"
        quiet: true
        text: I18n.t(Qt.platform.os === "osx" ? "恢复右 Option" : "恢复右 Alt")
        Accessible.name: text
        onClicked: {
            if (backend.saveDesktopSettings(JSON.stringify({voiceInputShortcut: "RightAlt"})))
                keyButton.recordingVoiceShortcut = false
        }
    }
}
