import QtQuick
import QtQuick.Controls
import QtQuick.Window

Rectangle {
    id: root
    objectName: "subagentPane"
    color: Theme.surface
    property var agent: backend.subagents.selected
    property var contextState: backend.subagents.context
    property bool restoringDraft: false
    readonly property bool running: agent.status === "running"
    readonly property bool inputFocused: composer.inputFocused
    readonly property var attachments: root.contextState.attachments || []
    clip: true
    signal closed()
    signal configureVoiceInput()
    signal configureProvider()
    readonly property var agentModel: backend.subagents.modelSelection
    readonly property string agentId: agent.id || ""
    onAgentIdChanged: { modelPopup.close(); Qt.callLater(root.restoreComposer) }
    Component.onCompleted: Qt.callLater(root.restoreComposer)
    function focusInput() { composer.focusInput(false, true) }
    Connections {
        target: backend
        function onChildDraftScopeChanged() {
            composer.rebindScopeKey(backend.subagents.context.scopeKey || "")
        }
    }
    function restoreComposer() {
        if (composer && typeof composer.applyDraft === "function") composer.applyDraft(backend.subagents.context)
    }
    function acceptChatFiles(urls) {
        const accepted = backend.subagents.addAttachments(JSON.stringify(urls))
        if (accepted) {
            backend.activateChatWindow()
            if (root.Window.window) { root.Window.window.raise(); root.Window.window.requestActivate() }
            focusInput(); dropFocus.restart()
        }
        return accepted
    }
    Timer { id: dropFocus; interval: 80; onTriggered: { backend.activateChatWindow(); root.focusInput() } }
    function statusLabel(status) { return I18n.t(({running:"运行中",queued:"排队中",completed:"已完成",error:"出错",stopped:"已停止",aborted:"已中断"})[status] || "子代理") }
    Item {
        id: header; width: parent.width; height: Theme.control(76)
        SubagentAvatar { x: Theme.control(16); anchors.verticalCenter: parent.verticalCenter; width: Theme.icon(41); height: width; slot: root.agent.avatarSlot || 0; character: root.agent.character || "" }
        Column { x: Theme.control(68); width: Math.max(0,parent.width-x-Theme.control(100)); anchors.verticalCenter: parent.verticalCenter; spacing: 6
            Text { font.family: Theme.fontFamily; width: parent.width; text: (root.agent.name || I18n.t("子代理")) + " · " + root.statusLabel(root.agent.status); textFormat: Text.PlainText; maximumLineCount: 1; wrapMode: Text.NoWrap; color: Theme.ink; font.pixelSize: Theme.font(12, visible); elide: Text.ElideRight }
            Text { font.family: Theme.fontFamily; objectName: "subagentHeaderSummary"; width: parent.width; text: String(root.agent.task || root.agent.type || "").replace(/\s+/g," "); maximumLineCount: 1; wrapMode: Text.NoWrap; textFormat: Text.PlainText; color: Theme.muted; font.pixelSize: Theme.font(10, visible); elide: Text.ElideRight }
        }
        ActionButton { objectName: "closeSubagentPaneButton"; anchors.right: parent.right; anchors.rightMargin: 10; anchors.verticalCenter: parent.verticalCenter; width: Theme.control(29); height: width; quiet: true; glyph: "x"; hint: I18n.t("关闭子代理对话"); onClicked: root.closed() }
    }
    Rectangle { anchors.top: header.bottom; width: parent.width; height: 1; color: Theme.line }
    readonly property int roleSlot: Math.max(0, Math.min(3, root.agent.avatarSlot || 0))
    readonly property var characterPack: Character.personalityEnabled ? Character.subagentPack(root.agent.character) : undefined
    readonly property var conversation: chat.view
    readonly property var selection: chat.selection
    AgentConversationPane {
        id: chat
        anchors.top: header.bottom; anchors.topMargin: 18; anchors.bottom: activity.top; anchors.bottomMargin: 12
        anchors.left: parent.left; anchors.right: parent.right
        controller: backend.subagents.conversation
        turnStatusOverride: root.agent.status === "queued" ? ({state: ""}) : root.agent.status === "stopped" || root.agent.status === "aborted" ? ({state: "stopped"}) : null
        viewName: "subagentConversation"; messagePrefix: "subagent"
        assistantName: root.agent.name || I18n.t("子代理")
        roleSlot: root.roleSlot
        portrait: root.characterPack?.portrait || Character.roleAsset(root.roleSlot, "avatar", "../icons/subagents/" + ["lemon-yakishio","chika-komari","kaju-nukumizu","yumeko-shikiya"][root.roleSlot] + "-catch.png")
        replyPortrait: root.characterPack?.replyPortrait || Character.roleAsset(root.roleSlot, "avatar", "../icons/subagents/" + ["lemon-yakishio","chika-komari","kaju-nukumizu","yumeko-shikiya"][root.roleSlot] + ".png")
    }
    Item {
        id: empty
        anchors.fill: chat
        property bool elapsed: false
        visible: !!root.contextState.error || (conversation.count === 0 && (!root.contextState.loading || elapsed))
        Timer {
            id: loadingDelay
            interval: 150
            onTriggered: empty.elapsed = true
        }
        Connections {
            target: backend.subagents
            function onRequested() { empty.elapsed = false; loadingDelay.restart() }
        }
        Column { anchors.centerIn: parent; width: parent.width-48; spacing: 15
            ActivitySpinner { anchors.horizontalCenter: parent.horizontalCenter; width: 20; height: 20; visible: root.contextState.loading }
            Text { font.family: Theme.fontFamily; width: parent.width; text: root.contextState.error || (root.contextState.loading ? I18n.t("正在加载子代理上下文…") : root.running ? I18n.t("子代理已开始工作…") : I18n.t("发送消息继续这个子代理的工作")); color: Theme.muted; font.pixelSize: Theme.font(12, visible); wrapMode: Text.WrapAnywhere; horizontalAlignment: Text.AlignHCenter }
        }
    }
    Text { font.family: Theme.fontFamily;
        id: activity; objectName: "subagentAdmissionActivity"; x: 20; width: Math.max(0,parent.width-40); anchors.bottom: queued.top; anchors.bottomMargin: 10
        text: composer.voiceActive ? composer.voiceStatus : root.agent.status === "queued" ? I18n.t(root.agent.activity || "排队中") : root.running ? (root.agent.activity || I18n.t("正在工作")) + " · " + I18n.t("调用工具 %1 次").replace("%1",root.agent.toolUses || 0) : root.contextState.truncated ? I18n.t("当前显示最近的对话内容") : ""
        visible: !retry.activeRetry
        textFormat: Text.PlainText; maximumLineCount: 1; wrapMode: Text.NoWrap; elide: Text.ElideRight; color: Theme.muted; font.pixelSize: Theme.font(10, visible)
    }
    NetworkRetry {
        id: retry; objectName: "subagentNetworkRetry"; x: activity.x; width: activity.width
        anchors.bottom: activity.bottom
        retryState: root.contextState.retry || ({})
    }
    QueuedMessages {
        id: queued; objectName: "subagentQueuedMessages"
        controller: backend.subagents; objectPrefix: "subagent_"
        messageHoverHint: I18n.t("Ctrl+S 立即发送")
        x: composer.x; width: composer.width; anchors.bottom: composer.top
        heightLimit: Math.max(Theme.control(32),Math.min(Theme.control(170),root.height-header.height-composer.height-Theme.control(150)))
    }
    PaneChatComposer {
        id: composer; objectName: "subagentComposer"
        x: 16; width: parent.width - 32; anchors.bottom: parent.bottom; anchors.bottomMargin: 18
        inputObjectName: "subagentPromptInput"
        attachObjectName: "addSubagentAttachmentButton"
        sendObjectName: "sendSubagentButton"
        usageObjectName: "subagentContextUsage"
        modelObjectName: "subagentModelSelector"
        voiceDestination: "subagent"
        imeToken: "subagent"
        placeholder: root.running ? I18n.t("向这个子代理发送指引…") : I18n.t("发送消息，从当前上下文继续…")
        sendHint: I18n.t("继续子代理")
        stopHint: I18n.t("停止这个子代理")
        onDraftSnapshotEdited: snapshot => { if (!root.restoringDraft) backend.subagents.setDraftSnapshot(snapshot) }
        canSend: !root.agent.recoveredDraft && !root.contextState.loading && !root.contextState.pending && root.agent.status !== "queued"
        canPrioritizeQueued: canSend && backend.subagents.queuedMessages.length > 0
        running: root.running
        stoppable: !!root.agent.active
        usageController: backend.subagents.conversation
        selectedModel: root.agentId ? root.agentModel : null
        modelChooserVisible: modelPopup.visible
        onModelRequested: modelPopup.toggle()
        attachments: root.attachments
        onFilesRequested: urls => root.acceptChatFiles(urls)
        onRemoveAttachmentRequested: id => backend.subagents.removeAttachment(id)
        onVoiceSetupRequested: root.configureVoiceInput()
        onStopRequested: backend.subagents.stop()
        onSendRequested: (value, priority) => {
            const accepted = priority ? backend.subagents.steer(value) : backend.subagents.send(value)
            if (accepted) root.focusInput()
        }
    }
    ModelPopup {
        id: modelPopup
        objectName: "subagentModelPopup"
        parent: composer.modelAnchor
        scopedModel: root.agentModel
        allowModelGroup: false
        heightLimit: root.height - 72
        onModelRequested: (provider, alias) => backend.subagents.selectModel(provider, alias)
        onEffortRequested: effort => backend.subagents.setReasoningEffort(effort)
        onConfigure: root.configureProvider()
        onDismissed: if (!desiredOpen && root.visible) Qt.callLater(root.focusInput)
    }
    Connections { target: backend.subagents
        function onMessageSent(id) {
            if (id !== root.agent.id) return
            Qt.callLater(root.restoreComposer)
        }
        function onDraftRestored(id) {
            if (id !== root.agent.id) return
            root.restoreComposer()
            root.focusInput()
        }
        function onRequested() { selection.clear(); root.restoreComposer() }
    }
    ChatFileDrop {
        anchors.fill: parent; z: 70; chatWindow: root
        objectName: "subagentFileDropArea"; overlayName: "subagentFileDropOverlay"; mascotName: "subagentFileCatchMascot"
        mascotSource: root.characterPack?.portrait || Character.roleAsset(root.agent.avatarSlot || 0, "catch", "../icons/subagents/" + ["lemon-yakishio","chika-komari","kaju-nukumizu","yumeko-shikiya"][root.agent.avatarSlot || 0] + "-catch.png")
        promptText: Character.roleLine(root.agent.avatarSlot || 0, "fileDrop", Character.scene("files.drop", ""))
    }
}
