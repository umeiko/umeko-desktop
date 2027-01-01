import QtQuick
import QtQuick.Layouts
import QtQuick.Controls

RowLayout {
    id: root
    spacing: 4
    readonly property bool recording: keyButton.recordingVoiceShortcut
    readonly property bool hasError: keyButton.shortcutError.length > 0
    readonly property string recordingHint: hasError ? keyButton.shortcutError
        : Qt.platform.os === "osx" ? I18n.t("单独按下并松开右 Ctrl 或右 Option，也可按组合键或功能键。按 Esc 取消。")
        : I18n.t("单独按下并松开右 Ctrl 或右 Alt，也可按组合键或功能键。按 Esc 取消。")
    SettingsAction {
        objectName: "voiceShortcutReset"
        visible: backend.desktopSettings.voiceInputShortcut !== "RightAlt"
        glyph: "refresh"
        quiet: true
        implicitWidth: Theme.control(30)
        hint: I18n.t(Qt.platform.os === "osx" ? "恢复右 Option" : "恢复右 Alt")
        Accessible.name: hint
        onClicked: {
            if (backend.saveDesktopSettings(JSON.stringify({voiceInputShortcut: "RightAlt"})))
                keyButton.recordingVoiceShortcut = false
        }
    }
    AbstractButton {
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
        // Keep the full hit target without making this key taller than read-only shortcuts.
        hoverEnabled: true
        verticalPadding: Theme.control(5)
        implicitWidth: implicitContentWidth
        implicitHeight: implicitContentHeight + topPadding + bottomPadding
        contentItem: ShortcutKeyCap {
            objectName: "voiceShortcutKeyCap"
            label: keyButton.text
            highlighted: keyButton.hovered || keyButton.visualFocus
            recording: root.recording
            invalid: root.hasError
        }
        HoverHandler { cursorShape: Qt.PointingHandCursor }
        HoverTip {
            active: keyButton.hovered && !root.recording && !keyButton.down
            text: I18n.t("修改按住说话快捷键")
        }
        Accessible.name: I18n.t("修改按住说话快捷键") + " " + text
        Accessible.description: root.recording ? root.recordingHint : ""
        onClicked: {
            forceActiveFocus()
            recordingVoiceShortcut = !recordingVoiceShortcut
        }
        onActiveFocusChanged: if (!activeFocus) recordingVoiceShortcut = false
        onVisibleChanged: if (!visible) recordingVoiceShortcut = false
    }
}
