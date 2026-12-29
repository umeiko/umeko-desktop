import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs

Rectangle {
    id: root
    property alias text: input.text
    readonly property alias inputFocused: input.activeFocus
    readonly property alias inputMethodComposing: input.inputMethodComposing
    readonly property alias preeditText: input.preeditText
    property string inputObjectName
    property string attachObjectName
    property string sendObjectName
    property string usageObjectName
    property string modelObjectName
    property string voiceDestination
    property string placeholder
    property string sendHint: I18n.t("发送")
    property string stopHint: I18n.t("停止生成")
    property bool canSend: true
    property bool canPrioritizeQueued: false
    property bool running: false
    property bool stoppable: running
    property bool showCompaction: true
    property var usageController: null
    property var selectedModel: null
    property bool modelChooserVisible: false
    property var attachments: []
    property string imeToken: ""
    property alias editor: input
    // Programmatic restoration must be silent so an old pane cannot publish
    // its snapshot into the newly selected scope.
    property bool restoringDraft: false
    property bool navigationPending: false
    property bool canClaimFocus: true
    property bool focusWhenVisible: false
    onVisibleChanged: {
        if (visible && focusWhenVisible) {
            focusWhenVisible = false
            focusInput(false, true)
        }
    }
    property string boundScopeKey: ""
    signal draftSnapshotEdited(var snapshot)
    signal sendRequested(string value, bool priority)
    signal stopRequested()
    signal filesRequested(var urls)
    signal removeAttachmentRequested(string id)
    signal modelRequested()
    signal voiceSetupRequested()
    readonly property bool voiceActive: voiceButton.activeHere
    readonly property string voiceStatus: voiceButton.statusText
    readonly property real attachmentHeight: attachments.length ? Theme.control(45) + attachmentBar.height - Theme.control(36) : 0
    readonly property real footerGap: 8
    readonly property bool stacked: sendControls.x - modelControls.x - footerGap
        < (modelButton.visible ? modelButton.x + modelButton.minimumWidth : modelControls.implicitWidth)
    readonly property bool uploadingAttachments: attachments.some(item => !!item.uploading)
    readonly property bool hasDraft: voiceActive || input.text.trim().length > 0 || attachments.length > 0
    readonly property bool canSubmit: canSend && !uploadingAttachments && hasDraft && !voiceButton.sendPending
    readonly property bool showStop: root.stoppable && !(root.canSend && root.hasDraft)
    implicitHeight: Theme.control(118) + attachmentHeight + (stacked ? sendControls.height + footerGap : 0)
    height: implicitHeight
    radius: 14
    color: Theme.bg
    border.color: input.activeFocus ? Qt.alpha(Theme.accent, 0.5) : Theme.line

    // Session promotion changes only the identity of this editor. Keep the
    // live text, selection and IME composition untouched while updating both
    // the wrapper and the DraftEditor used by VoiceInputButton.
    function rebindScopeKey(newKey) {
        const next = newKey === undefined || newKey === null ? "" : String(newKey)
        root.boundScopeKey = next
        input.rebindScopeKey(next)
    }

    function focusInput(atEnd, userIntent) {
        if (userIntent !== true || !root.canClaimFocus) return
        if (!visible) { focusWhenVisible = true; return }
        input.canClaimFocus = true
        if (input.claimFocus(Qt.OtherFocusReason) && atEnd) input.cursorPosition = input.text.length
    }
    function restoreDraftSnapshot(snapshot) {
        if (!snapshot || input.inputMethodComposing || input.preeditText.length) return
        root.restoringDraft = true
        root.boundScopeKey = snapshot.scopeKey || ""
        const text = snapshot.text ?? snapshot.draft ?? ""
        const cursor = snapshot.cursorPosition >= 0 ? snapshot.cursorPosition : text.length
        const start = snapshot.selectionStart >= 0 ? snapshot.selectionStart : cursor
        const end = snapshot.selectionEnd >= 0 ? snapshot.selectionEnd : cursor
        input.applySnapshot({text: text, scopeKey: root.boundScopeKey,
            generation: snapshot.generation || 0, cursor: cursor,
            anchor: start === cursor ? end : start, scrollY: snapshot.composerScrollY || 0})
        root.restoringDraft = false
    }
    function captureDraft() {
        const value = input.snapshot()
        return { text: input.text, cursorPosition: input.cursorPosition,
            selectionStart: input.selectionStart, selectionEnd: input.selectionEnd,
            composerScrollY: value.scrollY, scopeKey: root.boundScopeKey }
    }
    function applyDraft(snapshot) {
        restoreDraftSnapshot(snapshot || ({}))
    }
    function prepareForNavigation() {
        root.navigationPending = true
        if (input.activeFocus && input.inputMethodComposing) {
            try { Qt.inputMethod.commit() } catch (error) {}
        }
        if (!root.restoringDraft) root.draftSnapshotEdited(root.captureDraft())
    }
    function submit(priority) {
        if ((canSubmit || (priority && canPrioritizeQueued)) && !input.inputMethodComposing && !input.preeditText.length
                && !voiceButton.deferSend(priority))
            sendRequested(input.text, !!priority)
    }

    FileDialog {
        id: files
        title: I18n.t("添加文件")
        fileMode: FileDialog.OpenFiles
        onAccepted: root.filesRequested(selectedFiles.map(url => url.toString()))
    }
    Shortcut {
        sequence: "Ctrl+S"
        enabled: input.activeFocus && (root.canSubmit || root.canPrioritizeQueued)
        onActivated: root.submit(true)
    }
    ComposerAttachments {
        id: attachmentBar
        objectName: root.objectName + "Attachments"
        x: 12; y: 9; width: parent.width - 24; height: implicitHeight
        visible: items.length > 0
        items: root.attachments
        onRemoveRequested: id => root.removeAttachmentRequested(id)
    }
    ScrollView {
        id: editorScroll
        x: 14; y: 11 + root.attachmentHeight; width: parent.width - 28
        height: Theme.control(118) - 58
        contentWidth: availableWidth
        ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
        ChatInput {
            id: input
            objectName: root.inputObjectName
            scrollView: editorScroll
            pasteFiles: () => {
                const paste = backend.pastePaneAttachments()
                if (paste.urls.length) root.filesRequested(paste.urls)
                return paste.handled
            }
            Keys.onPressed: event => {
                if (event.matches(StandardKey.Paste) && input.pasteFiles()) event.accepted = true
            }
            font.family: Theme.fontFamily
            font.pixelSize: Theme.font(12, visible)
            color: Theme.ink
            placeholderTextColor: Theme.muted
            placeholderText: root.placeholder
            selectByMouse: true
            wrapMode: TextArea.Wrap
            background: null
            padding: 0
            onSubmitted: root.submit(false)
            onTextChanged: if (!root.restoringDraft) root.draftSnapshotEdited(root.captureDraft())
            onCursorPositionChanged: if (!root.restoringDraft) root.draftSnapshotEdited(root.captureDraft())
            onSelectionStartChanged: if (!root.restoringDraft) root.draftSnapshotEdited(root.captureDraft())
            onSelectionEndChanged: if (!root.restoringDraft) root.draftSnapshotEdited(root.captureDraft())
        }
    }
    Connections {
        target: editorScroll.contentItem
        function onContentYChanged() {
            if (!root.restoringDraft && !input.applyingScroll && input.visible)
                root.draftSnapshotEdited(root.captureDraft())
        }
    }
    Connections {
        target: (typeof backend !== "undefined" && backend) ? backend : null
        function onCommitComposerRequested() {
            if ((root.imeToken || root.voiceDestination === "global") && input.activeFocus && input.inputMethodComposing)
                try { Qt.inputMethod.commit() } catch (error) {}
        }
    }
    Connections {
        target: input
        function notifyPaneComposition() {
            if (root.imeToken && typeof backend !== "undefined" && backend
                    && typeof backend.setPaneComposing === "function")
                backend.setPaneComposing(root.imeToken, !!input.inputMethodComposing || !!input.preeditText.length)
        }
        function onInputMethodComposingChanged() { notifyPaneComposition() }
        function onPreeditTextChanged() { notifyPaneComposition() }
    }
    Row {
        id: sendControls
        objectName: root.voiceDestination + "SendControls"
        anchors.right: parent.right; anchors.rightMargin: 10
        anchors.bottom: parent.bottom; anchors.bottomMargin: 9
        spacing: 8
        VoiceInputButton {
            id: voiceButton
            editor: input
            destination: root.voiceDestination
            onSendReady: priority => root.submit(priority)
            setupLabel: I18n.t("语音转写")
            onSetupRequested: root.voiceSetupRequested()
        }
        ActionButton {
            objectName: "paneSecondaryStopButton"
            visible: root.stoppable && !root.showStop
            width: sendButton.width; height: sendButton.height
            quiet: true; glyph: "stop"
            hint: root.stopHint
            Accessible.name: hint
            onClicked: root.stopRequested()
        }
        ActionButton {
            id: sendButton
            objectName: root.sendObjectName
            primary: true
            width: Theme.control(32); height: width
            glyph: root.showStop ? "stop" : "arrow-up"
            enabled: root.showStop || root.canSubmit
            hint: root.showStop ? root.stopHint : root.sendHint
            Accessible.name: hint
            onClicked: { if (root.showStop) root.stopRequested(); else root.submit(false) }
        }
    }
    Row {
        id: modelControls
        objectName: root.voiceDestination + "ModelControls"
        x: 9
        anchors.bottom: parent.bottom
        anchors.bottomMargin: 9 + (root.stacked ? sendControls.height + root.footerGap : 0)
        spacing: 5
        ActionButton {
            objectName: root.attachObjectName
            quiet: true
            glyph: "plus"; hint: I18n.t("添加文件")
            width: Theme.control(30); height: Theme.control(31)
            onClicked: files.open()
        }
        ContextUsage {
            objectName: root.usageObjectName
            visible: root.usageController !== null
            controller: root.usageController || backend
            showCompaction: root.showCompaction
        }
        ModelSelectorButton {
            id: modelButton
            objectName: root.modelObjectName
            visible: root.selectedModel !== null
            sideModel: root.selectedModel
            chooserVisible: root.modelChooserVisible
            readonly property real modelBudget: (root.stacked ? root.width - 10 : sendControls.x - root.footerGap)
                - modelControls.x - x
            compact: modelBudget < Theme.control(128)
            width: Math.max(0, Math.min(naturalWidth, modelBudget))
            onClicked: root.modelRequested()
        }
    }
    readonly property alias modelAnchor: modelButton
}
