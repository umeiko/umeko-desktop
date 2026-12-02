import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Window

// Side questions for the current session. The structure follows SubagentPane:
// header, AgentConversationPane, activity line and composer.
Rectangle {
    id: root
    objectName: "sidePane"
    color: Theme.surface
    clip: true
    readonly property var side: backend.sideChat.state
    readonly property bool inputFocused: prompt.activeFocus
    readonly property var attachments: side.attachments || []
    signal closed()
    signal configureProvider()
    function focusInput() { prompt.forceActiveFocus(); prompt.cursorPosition = prompt.text.length }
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
    FileDialog {
        id: files; title: I18n.t("添加文件"); fileMode: FileDialog.OpenFiles
        onAccepted: root.acceptChatFiles(selectedFiles.map(url => url.toString()))
    }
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
    Shortcut { sequence: "Ctrl+S"; enabled: prompt.activeFocus && root.side.available; onActivated: composer.send(true) }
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
        text: root.side.running ? I18n.t("正在回答…") : ""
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
        messageHoverHint: I18n.t("Ctrl+S直接插入")
    }
    Rectangle {
        id: composer; objectName: "sideComposer"; x: 16; width: parent.width - 32; height: Theme.control(118) + attachmentHeight; anchors.bottom: parent.bottom; anchors.bottomMargin: 18
        radius: 14; color: Theme.bg; border.color: prompt.activeFocus ? Qt.alpha(Theme.accent, 0.5) : Theme.line
        readonly property real attachmentHeight: root.attachments.length ? Theme.control(45) : 0
        function send(priority) {
            if (prompt.inputMethodComposing) return
            const accepted = priority ? backend.sideChat.steer(prompt.text) : backend.sideChat.ask(prompt.text)
            if (accepted) { prompt.text = ""; root.focusInput(); chat.view.followTail = true }
        }
        ComposerAttachments {
            objectName: "sideComposerAttachments"
            x: 12; y: 9; width: parent.width - 24; height: implicitHeight
            visible: items.length > 0
            items: root.attachments
            onRemoveRequested: id => backend.sideChat.removeAttachment(id)
        }
        ScrollView { x: 14; y: 11 + composer.attachmentHeight; width: parent.width - 28; height: Theme.control(118) - 58
            ChatInput {
                id: prompt; objectName: "sidePromptInput"; font.family: Theme.fontFamily
                text: root.side.draft || ""; selectByMouse: true; wrapMode: TextArea.Wrap
                color: Theme.ink; placeholderTextColor: Theme.muted; font.pixelSize: Theme.font(12, visible)
                placeholderText: I18n.t("问一个问题，不打断主任务…"); background: null; padding: 0
                onTextChanged: backend.sideChat.setDraft(text)
                onSubmitted: composer.send()
            }
        }
        Row {
            id: sendControls
            anchors.right: parent.right; anchors.rightMargin: 10; anchors.bottom: parent.bottom; anchors.bottomMargin: 9; spacing: 8
            ActionButton { objectName: "stopSideQuestionButton"; visible: root.side.running || root.side.queued > 0; quiet: true; width: Theme.control(31); height: width; glyph: "stop"; hint: I18n.t("停止生成"); onClicked: backend.sideChat.cancel() }
            ActionButton { objectName: "sendSideQuestionButton"; primary: true; width: Theme.control(32); height: width; glyph: root.side.running ? "queue" : "arrow-up"; enabled: prompt.text.trim().length > 0 || root.attachments.length > 0; hint: root.side.running ? I18n.t("Enter 加入队列 · Ctrl+S 优先") : I18n.t("发送"); onClicked: composer.send(false) }
        }
        Row {
            id: modelControls
            x: 9; anchors.bottom: parent.bottom; anchors.bottomMargin: 9; spacing: 5
            ActionButton {
                objectName: "attachSideFilesButton"; quiet: true; glyph: "plus"
                width: Theme.control(30); height: Theme.control(31)
                hint: I18n.t("添加文件"); onClicked: files.open()
            }
            ContextUsage { objectName: "sideContextUsage"; controller: backend.sideChat; showCompaction: false }
            ModelSelectorButton {
                id: sideModelButton
                objectName: "sideModelSelector"
                sideModel: root.side.model
                readonly property real modelBudget: sendControls.x - modelControls.x - x - 8
                compact: modelBudget < Theme.control(128)
                width: Math.max(0, Math.min(naturalWidth, modelBudget))
                onClicked: sideModelPopup.toggle()
            }
        }
    }
    ModelPopup {
        id: sideModelPopup
        objectName: "sideModelPopup"
        parent: sideModelButton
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
        function onFocusRequested() { prompt.text = backend.sideChat.state.draft || ""; root.focusInput() }
    }
}
