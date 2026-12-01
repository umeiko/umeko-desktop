import QtQuick
import QtQuick.Controls

// Side questions for the current session. The structure follows SubagentPane:
// header, AgentConversationPane, activity line and composer.
Rectangle {
    id: root
    objectName: "sidePane"
    color: Theme.surface
    clip: true
    readonly property var side: backend.sideChat.state
    readonly property bool inputFocused: prompt.activeFocus
    signal closed()
    function focusInput() { prompt.forceActiveFocus(); prompt.cursorPosition = prompt.text.length }
    function statusText(status) { return I18n.t(({running: "主任务运行中", approval: "主任务等待审批", idle: "主任务空闲"})[status] || "主任务空闲") }
    function tokens(row) { return row && row.input !== undefined ? I18n.t("输入 %1 · 缓存 %2 · 输出 %3").replace("%1", row.input).replace("%2", row.cacheRead || 0).replace("%3", row.output || 0) : "" }
    Item {
        id: header; width: parent.width; height: Theme.control(64)
        Glyph { x: Theme.control(16); anchors.verticalCenter: parent.verticalCenter; name: "chat"; width: Theme.icon(17); height: width }
        Column { x: Theme.control(16) + Theme.icon(17) + 10; width: Math.max(0, parent.width - x - Theme.control(80)); anchors.verticalCenter: parent.verticalCenter; spacing: 5
            Text { objectName: "sidePaneTitle"; Accessible.role: Accessible.StaticText; Accessible.name: text; font.family: Theme.fontFamily; width: parent.width; text: I18n.t("旁问") + " · " + root.statusText(root.side.mainStatus); textFormat: Text.PlainText; elide: Text.ElideRight; color: Theme.ink; font.pixelSize: Theme.font(12, visible) }
            Text { objectName: "sidePaneUsage"; Accessible.role: Accessible.StaticText; Accessible.name: text; font.family: Theme.fontFamily; width: parent.width; visible: text.length > 0
                text: root.side.totals && root.side.totals.session ? I18n.t("本会话累计：") + root.tokens(root.side.totals.session) + "\n" + I18n.t("其中旁问：") + root.tokens(root.side.totals.side) : ""
                textFormat: Text.PlainText; elide: Text.ElideRight; color: Theme.muted; font.pixelSize: Theme.font(10, visible); maximumLineCount: 2; wrapMode: Text.NoWrap }
        }
        ActionButton { objectName: "clearSideChatButton"; anchors.right: closeButton.left; anchors.rightMargin: 4; anchors.verticalCenter: parent.verticalCenter; width: Theme.control(29); height: width; quiet: true; glyph: "trash"; enabled: root.side.count > 0; hint: I18n.t("清空旁问记录"); onClicked: backend.sideChat.clear() }
        ActionButton { id: closeButton; objectName: "closeSidePaneButton"; anchors.right: parent.right; anchors.rightMargin: 10; anchors.verticalCenter: parent.verticalCenter; width: Theme.control(29); height: width; quiet: true; glyph: "x"; hint: I18n.t("收起旁问（回答会继续）"); onClicked: root.closed() }
    }
    Rectangle { anchors.top: header.bottom; width: parent.width; height: 1; color: Theme.line }
    AgentConversationPane {
        id: chat
        anchors.top: header.bottom; anchors.topMargin: 14; anchors.bottom: activity.top; anchors.bottomMargin: 10
        anchors.left: parent.left; anchors.right: parent.right
        controller: backend.sideChat.conversation
        viewName: "sideConversation"; messagePrefix: "side"
        assistantName: I18n.t("旁问")
        // The footer otherwise reads "finished" whenever nothing runs, as in SubagentPane.
        turnStatusOverride: root.side.last === "cancelled" || root.side.last === "interrupted" ? ({state: "stopped"})
            : root.side.last === "error" ? ({state: "failed"}) : null
    }
    Item {
        anchors.fill: chat; visible: root.side.count === 0
        Text { anchors.centerIn: parent; width: parent.width - 48; font.family: Theme.fontFamily; text: I18n.t("就当前会话提一个问题。回答不写入主对话，也不打断正在进行的任务。"); color: Theme.muted; font.pixelSize: Theme.font(12, visible); wrapMode: Text.Wrap; horizontalAlignment: Text.AlignHCenter }
    }
    Text {
        id: activity; objectName: "sideActivity"; Accessible.role: Accessible.StaticText; Accessible.name: text; x: 20; width: Math.max(0, parent.width - 40); anchors.bottom: composer.top; anchors.bottomMargin: 8
        font.family: Theme.fontFamily; textFormat: Text.PlainText; maximumLineCount: 1; elide: Text.ElideRight; color: Theme.muted; font.pixelSize: Theme.font(10, visible)
        text: root.side.retry && root.side.retry.attempt ? I18n.t("正在重新连接（第 %1/%2 次）").replace("%1", root.side.retry.attempt).replace("%2", root.side.retry.maxAttempts)
            : root.side.running ? I18n.t("正在回答…") + (root.side.queued ? " · " + I18n.t("还有 %1 条在等待").replace("%1", root.side.queued) : "") : ""
    }
    Rectangle {
        id: composer; objectName: "sideComposer"; x: 16; width: parent.width - 32; height: Theme.control(118); anchors.bottom: parent.bottom; anchors.bottomMargin: 18
        radius: 14; color: Theme.bg; border.color: prompt.activeFocus ? Qt.alpha(Theme.accent, 0.5) : Theme.line
        function send() {
            if (prompt.inputMethodComposing || !prompt.text.trim().length) return
            if (backend.sideChat.ask(prompt.text)) { prompt.text = ""; chat.view.followTail = true }
        }
        ScrollView { x: 14; y: 11; width: parent.width - 28; height: parent.height - 58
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
            anchors.right: parent.right; anchors.rightMargin: 10; anchors.bottom: parent.bottom; anchors.bottomMargin: 9; spacing: 8
            ActionButton { objectName: "stopSideQuestionButton"; visible: root.side.running; quiet: true; width: Theme.control(31); height: width; glyph: "stop"; hint: I18n.t("停止这条旁问"); onClicked: backend.sideChat.cancel() }
            ActionButton { objectName: "sendSideQuestionButton"; primary: true; width: Theme.control(32); height: width; glyph: "arrow-up"; enabled: prompt.text.trim().length > 0; hint: I18n.t("发送旁问"); onClicked: composer.send() }
        }
        Text { font.family: Theme.fontFamily; x: 14; anchors.bottom: parent.bottom; anchors.bottomMargin: 17; width: Math.max(0, parent.width - x - 100); visible: Theme.fontScale <= 1.25; text: I18n.t("回答不进入主对话 · Ctrl+; 收起"); elide: Text.ElideRight; color: Theme.muted; font.pixelSize: Theme.font(10, visible) }
    }
    Connections { target: backend.sideChat
        function onFocusRequested() { prompt.text = backend.sideChat.state.draft || ""; root.focusInput() }
    }
}
