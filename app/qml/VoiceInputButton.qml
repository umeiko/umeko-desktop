import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Rectangle {
    id: control
    objectName: control.name("VoiceInputButton")
    required property Item editor
    property bool composerEnabled: true
    property string destination: "main"
    property string setupLabel: I18n.t("让 Umeko 帮你部署")
    signal setupRequested()
    signal sendReady(bool priority)
    readonly property bool sendPending: draft.sendPending
    readonly property var voice: backend ? backend.voiceInput : null
    readonly property bool editorAvailable: composerEnabled && !!editor && editor.visible
    readonly property bool available: visible && !!voice && voice.enabled
    readonly property bool activeHere: !!voice && voice.active && voice.destination === destination
    readonly property bool busyElsewhere: !!voice && voice.active && !activeHere
    readonly property bool listening: activeHere && voice.listening
    readonly property bool processing: activeHere && voice.processing
    readonly property string statusText: !activeHere ? "" : !sendPending ? I18n.t(voice.statusText)
        : draft.utteranceId ? I18n.t("纠错后发送…") : I18n.t("转写后发送…")
    readonly property alias writing: draft.writing
    visible: editorAvailable && !!voice && backend.desktopSettings.showVoiceInputButton !== false

    function name(suffix) {
        return destination === "main" ? suffix[0].toLowerCase() + suffix.slice(1) : destination + suffix
    }

    function deferSend(priority) {
        if (!activeHere) return false
        if (!draft.sendPending) {
            draft.sendPending = true
            draft.priority = !!priority
            if (listening) voice.finishCapture()
        }
        return true
    }

    function activate() {
        if (!visible || processing || busyElsewhere) return
        if (available) voice.toggleClick(destination)
        else if (voiceSetupPopup.opened) voiceSetupPopup.close()
        else voiceSetupPopup.open()
    }
    onAvailableChanged: if (available) voiceSetupPopup.close()
    onVisibleChanged: if (!visible) voiceSetupPopup.close()
    onEditorAvailableChanged: if (!editorAvailable && voice) voice.cancelDestination(destination)

    QtObject {
        id: draft
        property string scope: ""
        property int generation: 0
        property string original: ""
        property string prefix: ""
        property string suffix: ""
        property string applied: ""
        property string utteranceId: ""
        property int selectionStart: 0
        property int selectionEnd: 0
        property bool capturing: false
        property bool writing: false
        property bool sendPending: false
        property bool priority: false

        function replace(text, cursor) {
            if (!control.editor || control.editor.text !== applied
                    || (control.editor.boundScopeKey || "") !== scope
                    || (control.editor.bindingGeneration || 0) !== generation
                    || control.editor.inputMethodComposing || control.editor.preeditText) return
            applied = text
            writing = true
            control.editor.text = text
            control.editor.cursorPosition = cursor
            writing = false
            if (control.editor.publishDraft) control.editor.publishDraft()
        }

        function apply(text) { replace(prefix + text + suffix, prefix.length + text.length) }
    }
    Connections {
        target: control.editor
        function onTextChanged() {
            if (draft.writing) return
            draft.utteranceId = ""
            draft.sendPending = false
        }
    }
    Connections {
        target: control.voice
        function onSessionStarted() {
            if (control.voice.destination !== control.destination || !control.editorAvailable) return
            const editor = control.editor
            if (editor.inputMethodComposing || editor.preeditText) return
            draft.scope = editor.boundScopeKey || ""
            draft.generation = editor.bindingGeneration || 0
            draft.selectionStart = Math.min(editor.selectionStart, editor.selectionEnd)
            draft.selectionEnd = Math.max(editor.selectionStart, editor.selectionEnd)
            draft.original = editor.text
            draft.applied = editor.text
            draft.prefix = editor.text.slice(0, draft.selectionStart)
            draft.suffix = editor.text.slice(draft.selectionEnd)
            draft.utteranceId = ""
            draft.capturing = true
            draft.sendPending = false
            if (editor.canClaimFocus !== undefined) editor.canClaimFocus = true
            if (editor.claimFocus) editor.claimFocus(Qt.OtherFocusReason)
        }
        function onLiveTextUpdated(text) {
            if (draft.capturing) draft.apply(text)
        }
        function onFinalTextReady(text, utteranceId) {
            if (!draft.capturing) return
            draft.capturing = false
            draft.utteranceId = utteranceId
            if (text) draft.apply(text)
            else draft.replace(draft.original, draft.selectionEnd)
        }
        function onCorrectedTextReady(text, utteranceId) {
            if (control.editorAvailable && utteranceId && utteranceId === draft.utteranceId) draft.apply(text)
        }
        function onTranscriptionFinished(utteranceId, ready) {
            const submit = ready && draft.sendPending && utteranceId === draft.utteranceId
                && control.editorAvailable && control.editor.text === draft.applied
            draft.sendPending = false
            draft.utteranceId = ""
            if (submit) control.sendReady(draft.priority)
        }
        function onSessionCancelled() {
            draft.sendPending = false
            draft.utteranceId = ""
            if (!draft.capturing) return
            draft.capturing = false
            if (!control.editor || control.editor.text !== draft.applied) return
            draft.replace(draft.original, draft.selectionEnd)
            control.editor.select(draft.selectionStart, draft.selectionEnd)
        }
    }
    Accessible.role: Accessible.Button
    Accessible.name: !available ? I18n.t("语音输入引擎当前不可用")
        : listening ? I18n.t("停止语音输入") : processing ? I18n.t("正在完成转写…")
        : I18n.t("语音输入（点击开始或停止，也可按住 %1 说话）").arg(voice.shortcutLabel)
    Accessible.onPressAction: activate()
    width: Theme.control(33); height: Theme.control(33); radius: Theme.control(11)
    color: listening ? Theme.danger : voiceArea.containsMouse ? Theme.hover : Theme.accentBg
    border.width: listening ? 0 : 1
    border.color: Theme.line
    opacity: processing || busyElsewhere ? 0.6 : 1
    Behavior on color { ColorAnimation { duration: 150 } }
    scale: voiceArea.pressed ? 0.92 : listening ? (1.0 + Math.min(0.08, control.voice.audioLevel * 0.08)) : 1
    Behavior on scale { NumberAnimation { duration: 90 } }
    Glyph {
        objectName: control.name("VoiceGlyph")
        anchors.centerIn: parent
        name: control.listening ? "stop" : "mic"
        color: control.listening ? (Theme.dark ? Theme.buttonText : "#ffffff") : control.available ? Theme.ink : Theme.iconMuted
        width: Theme.icon(17); height: Theme.icon(17)
    }
    Rectangle {
        objectName: control.name("VoiceUnavailableBadge")
        visible: !control.available
        anchors.right: parent.right; anchors.bottom: parent.bottom
        anchors.margins: Theme.control(3)
        width: Theme.icon(11); height: width; radius: width / 2
        color: Theme.surface; border.color: Theme.muted
        Rectangle {
            anchors.centerIn: parent
            width: parent.width - 3; height: 1
            rotation: -45; color: Theme.muted
        }
    }
    MouseArea {
        id: voiceArea; objectName: control.name("VoiceInputArea")
        anchors.fill: parent; enabled: !control.processing && !control.busyElsewhere
        hoverEnabled: true
        cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
        onClicked: control.activate()
    }
    HoverTip { active: voiceArea.containsMouse && control.available; text: control.Accessible.name }
    Popup {
        id: voiceSetupPopup; objectName: control.name("VoiceSetupPopup")
        x: control.width - width; y: -height - 8
        margins: 12; padding: 12; focus: true
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutsideParent
        background: Rectangle { radius: 10; color: Theme.surface; border.color: Theme.line }
        contentItem: ColumnLayout {
            spacing: 10
            Text {
                text: I18n.t("语音输入引擎当前不可用")
                color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13)
            }
            ActionButton {
                objectName: control.destination === "main" ? "openVoiceSetup" : control.name("VoiceSettings")
                text: control.setupLabel
                primary: true
                onClicked: {
                    voiceSetupPopup.close()
                    control.setupRequested()
                }
            }
        }
    }
}
