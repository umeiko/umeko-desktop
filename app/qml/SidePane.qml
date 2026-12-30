import QtQuick
import QtQuick.Controls
import QtQuick.Window

// Side questions for the current session. The structure follows SubagentPane:
// header, AgentConversationPane, activity line and composer.
Rectangle {
    id: root
    objectName: "sidePane"
    color: Theme.surface
    clip: true
    readonly property var side: backend.sideChat.state
    property bool restoringDraft: false
    readonly property bool inputFocused: composer.inputFocused
    readonly property var attachments: side.attachments || []
    signal closed()
    signal configureProvider()
    signal configureVoiceInput()
    function focusInput() { composer.focusInput(false, true) }
    Connections {
        target: backend
        function onChildDraftScopeChanged() {
            composer.rebindScopeKey(backend.sideChat.state.scopeKey || "")
        }
    }
    onSideChanged: if (side.loadFailed === true && composer) restoreComposer()
    function restoreComposer() {
        if (composer && typeof composer.applyDraft === "function") composer.applyDraft(backend.sideChat.state)
    }
    Component.onCompleted: Qt.callLater(root.restoreComposer)
    function acceptChatFiles(urls) {
        if (!backend.sideChat.addAttachments(JSON.stringify(urls))) return false
        backend.activateChatWindow()
        if (root.Window.window) {
            root.Window.window.raise()
            root.Window.window.requestActivate()
        }
        root.focusInput()
        dropFocus.restart()
        return true
    }
    Timer { id: dropFocus; interval: 80; onTriggered: { backend.activateChatWindow(); root.focusInput() } }
    Item {
        id: header; width: parent.width; height: Theme.control(48)
        Text {
            objectName: "sidePaneTitle"
            Accessible.role: Accessible.StaticText
            Accessible.name: text
            anchors.left: parent.left; anchors.leftMargin: 16; anchors.right: clearButton.left; anchors.rightMargin: 8
            anchors.verticalCenter: parent.verticalCenter
            text: I18n.t("侧边聊天")
            textFormat: Text.PlainText; elide: Text.ElideRight
            color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12, visible)
        }
        ActionButton { id: clearButton; objectName: "clearSideChatButton"; anchors.right: closeButton.left; anchors.rightMargin: 4; anchors.verticalCenter: parent.verticalCenter; width: Theme.control(29); height: width; quiet: true; glyph: "trash"; enabled: root.side.count > 0; hint: I18n.t("清空侧边聊天记录"); onClicked: backend.sideChat.clear() }
        ActionButton { id: closeButton; objectName: "closeSidePaneButton"; anchors.right: parent.right; anchors.rightMargin: 10; anchors.verticalCenter: parent.verticalCenter; width: Theme.control(29); height: width; quiet: true; glyph: "x"; hint: I18n.t("收起侧边聊天（回答会继续）"); onClicked: root.closed() }
    }
    Rectangle { anchors.top: header.bottom; width: parent.width; height: 1; color: Theme.line }
    AgentConversationPane {
        id: chat
        anchors.top: header.bottom; anchors.topMargin: 14; anchors.bottom: activity.top; anchors.bottomMargin: 10
        anchors.left: parent.left; anchors.right: parent.right
        controller: backend.sideChat.conversation
        viewName: "sideConversation"; messagePrefix: "side"
        assistantName: "umeko"
        // The footer otherwise reads "finished" whenever nothing runs, as in SubagentPane.
        turnStatusOverride: root.side.last === "cancelled" || root.side.last === "interrupted" ? ({state: "stopped"})
            : root.side.last === "error" ? ({state: "failed"}) : null
    }
    Item {
        anchors.fill: chat; visible: root.side.count === 0
        Text { anchors.centerIn: parent; width: parent.width - 48; font.family: Theme.fontFamily; text: I18n.t("就当前会话提一个问题。回答不写入主对话，也不打断正在进行的任务。"); color: Theme.muted; font.pixelSize: Theme.font(12, visible); wrapMode: Text.Wrap; horizontalAlignment: Text.AlignHCenter }
    }
    Text {
        id: activity; objectName: "sideActivity"; Accessible.role: Accessible.StaticText; Accessible.name: text; x: 20; width: Math.max(0, parent.width - 40); anchors.bottom: queued.top; anchors.bottomMargin: 8
        font.family: Theme.fontFamily; textFormat: Text.PlainText; maximumLineCount: 1; elide: Text.ElideRight; color: Theme.muted; font.pixelSize: Theme.font(10, visible)
        visible: !retry.activeRetry
        text: composer.voiceActive ? composer.voiceStatus : root.side.running ? I18n.t("正在回答…") : ""
    }
    NetworkRetry {
        id: retry; objectName: "sideNetworkRetry"; x: activity.x; width: activity.width
        anchors.bottom: activity.bottom
        retryState: root.side.retry || ({})
    }
    QueuedMessages {
        id: queued; objectName: "sideQueuedMessages"
        controller: backend.sideChat; objectPrefix: "side_"
        x: composer.x; width: composer.width; anchors.bottom: composer.top
        heightLimit: Math.max(Theme.control(32), Math.min(Theme.control(170), root.height - header.height - composer.height - Theme.control(150)))
        messageHoverHint: I18n.t("Ctrl+S 立即发送")
    }
    PaneChatComposer {
        id: composer; objectName: "sideComposer"
        x: 16; width: parent.width - 32; anchors.bottom: parent.bottom; anchors.bottomMargin: 18
        inputObjectName: "sidePromptInput"
        attachObjectName: "attachSideFilesButton"
        sendObjectName: "sendSideQuestionButton"
        usageObjectName: "sideContextUsage"
        modelObjectName: "sideModelSelector"
        voiceDestination: "side"
        imeToken: "side"
        placeholder: I18n.t("问一个问题，不打断主任务…")
        onDraftSnapshotEdited: snapshot => { if (!root.restoringDraft) backend.sideChat.setDraftSnapshot(snapshot) }
        canSend: root.side.available && !root.side.loadFailed
        canPrioritizeQueued: canSend && root.side.queued > 0
        running: root.side.running
        stoppable: running || root.side.queued > 0
        usageController: backend.sideChat
        showCompaction: false
        selectedModel: root.side.model || null
        modelChooserVisible: sideModelPopup.visible
        attachments: root.attachments
        onFilesRequested: urls => root.acceptChatFiles(urls)
        onRemoveAttachmentRequested: id => backend.sideChat.removeAttachment(id)
        onVoiceSetupRequested: root.configureVoiceInput()
        onModelRequested: sideModelPopup.toggle()
        onStopRequested: backend.sideChat.cancel()
        onSendRequested: (value, priority) => {
            const accepted = priority ? backend.sideChat.steer(value) : backend.sideChat.ask(value)
            if (accepted) { text = ""; root.focusInput(); chat.view.followTail = true }
        }
    }
    ModelPopup {
        id: sideModelPopup
        objectName: "sideModelPopup"
        parent: composer.modelAnchor
        sideChat: backend.sideChat
        heightLimit: root.height - 72
        onConfigure: root.configureProvider()
        onDismissed: if (!desiredOpen && root.visible) Qt.callLater(root.focusInput)
    }
    ChatFileDrop {
        anchors.fill: parent; z: 70; chatWindow: root
        objectName: "sideChatFileDropArea"; overlayName: "sideChatFileDropOverlay"; mascotName: "sideChatFileCatchMascot"
        enabled: root.side.available
    }
    Connections { target: backend.sideChat
        function onFocusRequested() { root.restoreComposer(); root.focusInput() }
    }
}
