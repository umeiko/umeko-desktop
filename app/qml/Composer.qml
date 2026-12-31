import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Item {
    id: root
    property bool launchMode: false
    readonly property bool modelConfigured: !!backend.modelSelection.model || backend.modelGroupSelected || backend.activeExternalPi === true
    readonly property bool backgroundJobDetailsVisible: backgroundJobs.detailsVisible
    signal configureProvider()
    signal chooseCapability()
    signal setupVoiceInput()
    readonly property Item modelAnchor: modelButton
    readonly property alias contextMenu: contextIndicator
    readonly property int queueOffset: queued.height + deferred.height
    readonly property var attachmentItems: backend ? backend.attachments : []
    // Local files attached in a remote project are uploaded first; send waits.
    readonly property bool uploadingAttachments: !!backend?.selectionAttachmentBusy || attachmentItems.some(item => !!item.uploading || !!item.indexing)
    // One row of attachments adds Theme.control(48); wrapped rows add their extra height.
    readonly property real attachmentOffset: attachmentItems.length ? Theme.control(48) + attachmentBar.height - Theme.control(36) : 0
    height: (launchMode ? 116 : 157) + footer.height - 33 + attachmentOffset + queueOffset
    signal openModels()
    property bool modelChooserVisible: false
    signal chooseFiles()
    signal messageSent()
    property bool slashDismissed: false
    // A nested POSIX path is ordinary prompt text, including when submitted with Enter.
    readonly property bool slashInput: /^\//.test(prompt.text) && !/^\/[^\s/]+\//.test(prompt.text)
    readonly property bool slashVisible: !launchMode && !voiceButton.activeHere && prompt.activeFocus && !prompt.inputMethodComposing && slashInput && !slashDismissed
        && !/^\/batch\s+\S/.test(prompt.text)
    readonly property bool buildingCoworker: backend.cowork.builderMode
    readonly property bool acceptsStarter: !launchMode && !buildingCoworker && visible && enabled
        && !backend.running && !backend.loading && !backend.kernelBusy && !voiceButton.activeHere
        && !prompt.length && !prompt.inputMethodComposing && !prompt.preeditText
        && !attachmentItems.length && !queueOffset && !modelChooserVisible
    function sendStarter(text) {
        if (!acceptsStarter || prompt.inputMethodComposing || prompt.preeditText.length
                || !backend.cowork.activeRole || backend.messageCount || !text) return
        if (!modelConfigured) {
            setText(text)
            openModels()
            return
        }
        if (backend.send(text)) messageSent()
        focusInput()
    }
    readonly property bool wantsSuggestion: visible && enabled && !launchMode && !buildingCoworker && !backend.running
        && !backend.loading && !backend.kernelBusy && !attachmentItems.length && !prompt.text.length
        && !voiceButton.activeHere
        && !prompt.inputMethodComposing && backend.desktopSettings.composerSuggestions === true
    readonly property string suggestedQuestion: wantsSuggestion ? backend.composerAssist.suggestion : ""
    property var historyItems: []
    property int historyIndex: -1
    property string historyDraft: ""
    property bool recallingHistory: false
    onWantsSuggestionChanged: backend.composerAssist.setSuggestionWanted(wantsSuggestion)
    Component.onCompleted: {
        prompt.restoreFromBackend()
        backend.composerAssist.setSuggestionWanted(wantsSuggestion)
    }
    function resetHistory() {
        historyItems = []
        historyIndex = -1
        historyDraft = ""
    }
    function recallHistory(direction) {
        if (launchMode || voiceButton.activeHere
                || prompt.selectionStart !== prompt.selectionEnd) return false
        if (historyIndex === -1) {
            if (direction > 0 || prompt.cursorRectangle.y > prompt.positionToRectangle(0).y + 1)
                return false
            historyItems = backend.composerAssist.history
            if (historyItems.length === 0) return false
            historyDraft = prompt.text
        }
        const next = Math.min(historyItems.length - 1, historyIndex - direction)
        recallingHistory = true
        setText(next < 0 ? historyDraft : historyItems[next])
        recallingHistory = false
        historyIndex = next
        if (next < 0) resetHistory()
        return true
    }
    function chooseSlash(entry) {
        if (prompt.inputMethodComposing || prompt.preeditText.length) return
        if (entry.group === "命令") {
            setText(entry.command + " ")
            slashDismissed = true
        } else if (backend.slashCommands.choose(entry.id)) {
            setText("")
        }
    }
    property bool focusAllowed: true
    function focusInput(userIntent) {
        if (!focusAllowed || userIntent === false || !root.visible || !root.enabled) return false
        const win = root.Window.window
        if (!win || !win.active || win.activeFocusItem && win.activeFocusItem !== prompt
                && (win.activeFocusItem.cursorPosition !== undefined
                    || win.activeFocusItem.inputMethodComposing)) return false
        prompt.canClaimFocus = true
        return prompt.claimFocus(Qt.OtherFocusReason)
    }
    function closeBackgroundJobDetails() { backgroundJobs.closeDetails() }
    function setText(value, claimFocus) {
        if (prompt.inputMethodComposing || prompt.preeditText.length) return
        prompt.restoringDraft = true
        prompt.text = value
        prompt.cursorPosition = value.length
        prompt.selectionAnchor = value.length
        prompt.restoringDraft = false
        if (claimFocus !== false) focusInput(true)
        prompt.publishDraft()
    }
    function sendMessage(steering) {
        // Buttons and programmatic shortcuts can run while a native IME still
        // owns the editor.  Never turn preedit text into a message implicitly.
        if (prompt.inputMethodComposing || prompt.preeditText.length) return
        if (backend.kernelBusy || (launchMode && backend.loading)) return
        if (voiceButton.deferSend(steering)) return
        if (launchMode) {
            if (!prompt.text.trim().length && !backend.attachments.length) return
            if (!modelConfigured) { configureProvider(); return }
            if (backend.cowork.launch(prompt.text)) messageSent()
            return
        }
        if (slashInput) {
            if (backend.loading) return
            if (backend.slashCommands.execute(prompt.text)) setText("")
            return
        }
        const text = !steering && root.suggestedQuestion ? root.suggestedQuestion : prompt.text
        if (!steering && !text.trim().length && !backend.attachments.length) return
        const accepted = steering ? backend.steer(text) : backend.send(text)
        if (accepted) messageSent()
    }
    Connections {
        target: prompt
        function onDraftEdited() {
            if (!prompt.restoringDraft && !voiceButton.writing) prompt.publishDraft()
        }
    }
    Connections {
        target: backend
        function onEditorText(text) {
            root.resetHistory()
            if (!prompt.backendSnapshot()) root.setText(text, false)
        }
    }
    Connections { target: backend; function onViewChanged() { root.slashDismissed = false; root.resetHistory() } }
    onSlashVisibleChanged: if (slashVisible) backend.slashCommands.refresh()
    CompactCommandMenu {
        id: slashMenu
        z: 20; width: parent.width
        anchors.bottom: parent.top; anchors.bottomMargin: 8
        // Track y explicitly: mapToItem() alone does not notify when the
        // bottom-anchored composer moves after its first layout pass.
        maximumHeight: Math.min(Theme.control(360), Math.max(Theme.control(66), root.y + root.parent.mapToItem(null, 0, 0).y - 90))
        visible: root.slashVisible
        entries: root.slashVisible ? backend.slashCommands.entries : []
        loading: backend.slashCommands.loading
        query: prompt.text
        onChosen: entry => root.chooseSlash(entry)
    }
    Loader {
        id: deferred
        readonly property var request: backend?.deferredApproval || ({})
        active: !root.launchMode && !!request.id
        width: parent.width
        height: active ? Theme.control(44) : 0
        sourceComponent: Item {
            Rectangle {
                width: parent.width
                height: parent.height - Theme.control(6)
                color: Theme.accentBg
                radius: Theme.control(10)
                RowLayout {
                    anchors.fill: parent
                    anchors.leftMargin: Theme.control(12)
                    anchors.rightMargin: Theme.control(5)
                    spacing: Theme.control(6)
                    Glyph { name: "clock"; color: Theme.muted; Layout.preferredWidth: Theme.icon(15); Layout.preferredHeight: Theme.icon(15) }
                    Text {
                        objectName: "deferredApprovalSummary"
                        Layout.fillWidth: true; Layout.minimumWidth: 0
                        text: deferred.request.visionSetup ? I18n.t("等待配置超时，本次未识图")
                            : deferred.request.reviewKey ? I18n.t("等待确认超时，本次已跳过")
                            : I18n.t("等待审批超时，%1 未执行").arg(deferred.request.approvalTool || "")
                        textFormat: Text.PlainText; elide: Text.ElideRight
                        font.family: Theme.fontFamily; font.pixelSize: Theme.font(13, visible); color: Theme.ink
                    }
                    ActionButton {
                        objectName: "reviewDeferredApproval"
                        quiet: true
                        text: deferred.request.visionSetup ? I18n.t("去设置") : I18n.t("查看审批")
                        onClicked: backend.reviewDeferredApproval(deferred.request.id, true)
                    }
                    ActionButton {
                        objectName: "dismissDeferredApproval"
                        quiet: true; glyph: "x"; hint: I18n.t("忽略"); Accessible.name: hint
                        implicitWidth: Theme.control(30); implicitHeight: implicitWidth
                        onClicked: backend.reviewDeferredApproval(deferred.request.id, false)
                    }
                }
            }
        }
    }
    QueuedMessages {
        id: queued
        y: deferred.height
        width: parent.width
        messageHoverHint: I18n.t("Ctrl+S 立即发送")
    }
    Rectangle { x: 0; y: root.queueOffset + 6; width: parent.width; height: parent.height - root.queueOffset; radius: 17; color: "#090f0a"; opacity: Theme.dark ? 0.1 : 0.035 }
    Rectangle {
        x: 0; y: root.queueOffset; width: parent.width; height: parent.height - root.queueOffset; radius: 15; color: Theme.surface
        border.color: prompt.activeFocus && (Theme.yanami || Theme.base === "white") ? Theme.accent : prompt.activeFocus ? (Theme.dark ? "#59735e" : "#b3c3b0") : Theme.line
        Behavior on border.color { ColorAnimation { duration: 180 } }
        ComposerAttachments {
            id: attachmentBar; objectName: "composerAttachments"
            x: 16; y: 12; width: parent.width - 32; height: implicitHeight; visible: items.length > 0
            items: root.attachmentItems
            onRemoveRequested: id => backend.removeAttachment(id)
        }
        // Only the margins are hit here. The editor handles selection and IME clicks.
        MouseArea {
            x: 1; y: root.attachmentItems.length ? promptScroll.y - 3 : 1
            width: parent.width - 2; height: footer.y - y
            cursorShape: Qt.IBeamCursor
            onPressed: {
                prompt.focusFromPress()
                Qt.callLater(prompt.refreshCaret)
            }
        }
        ScrollView {
            id: promptScroll; objectName: "promptScroll"
            x: 20; y: root.attachmentOffset + 15; width: parent.width - 40; height: root.launchMode ? 40 : 82; clip: true
            contentWidth: availableWidth
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
            ChatInput {
                id: prompt; objectName: "promptInput"
                scrollView: promptScroll
                bindControllerSignals: true
                pasteClipboardAttachments: true
                color: Theme.ink; placeholderTextColor: Theme.muted
                placeholderText: root.suggestedQuestion ? ""
                    : root.buildingCoworker ? (backend.language === "en" ? "Describe how to change this Coworker…" : "搭建模式 · 描述你想添加的动作、表单或角色要求…")
                    : root.launchMode ? (backend.language === "en" ? "Describe the task or drop in a file" : "描述你要做的事，也可以直接拖入文件")
                    : backend.cowork.active && backend.messageCount > 0 ? (backend.language === "en" ? "Add instructions…" : "继续补充要求…")
                    : backend.workspacePath ? I18n.t("在 ") + backend.workspaceName + I18n.t(" 项目下开展工作") : I18n.t("输入任务…")
                wrapMode: TextArea.Wrap; selectByMouse: true
                padding: 0; topPadding: 3; font.pixelSize: Theme.font(13, visible)
                font.family: Theme.fontFamily
                background: null
                // Basic's built-in placeholder is single-line and contributes its
                // unwrapped implicit width to the ScrollView, even when elided.
                implicitHeight: Math.max(contentHeight, suggestion.implicitHeight) + topPadding + bottomPadding
                Text {
                    id: suggestion; objectName: "promptSuggestion"
                    x: prompt.leftPadding; y: prompt.topPadding
                    width: Math.max(0, prompt.width - prompt.leftPadding - prompt.rightPadding)
                    visible: text.length > 0 && !prompt.length && !prompt.preeditText
                    text: root.suggestedQuestion
                    textFormat: Text.PlainText; wrapMode: Text.Wrap
                    font: prompt.font; renderType: prompt.renderType
                    color: prompt.placeholderTextColor
                }
                onTextChanged: {
                    if (!root.recallingHistory && !voiceButton.writing) root.resetHistory()
                    root.slashDismissed = false
                }
                Keys.onPressed: event => {
                    if (event.matches(StandardKey.Paste) && prompt.pasteFiles()) event.accepted = true
                    else if (inputMethodComposing) return
                    else if (root.slashVisible) {
                        if (event.key === Qt.Key_Up || event.key === Qt.Key_Down) {
                            slashMenu.moveSelection(event.key === Qt.Key_Up ? -1 : 1); event.accepted = true
                        } else if (event.key === Qt.Key_Tab) {
                            slashMenu.chooseSelection(); event.accepted = true
                        } else if (event.key === Qt.Key_Escape) {
                            root.slashDismissed = true; event.accepted = true
                        }
                    } else if (event.modifiers === Qt.NoModifier) {
                        if (event.key === Qt.Key_Tab && root.suggestedQuestion) {
                            root.setText(root.suggestedQuestion)
                            event.accepted = true
                        } else if (event.key === Qt.Key_Up || event.key === Qt.Key_Down) {
                            event.accepted = root.recallHistory(event.key === Qt.Key_Up ? -1 : 1)
                        }
                    }
                }
                // "/btw <question>" sends the side question instead of picking a menu row.
                onSubmitted: if (root.slashVisible && !/^\/(btw|side)\s+\S/.test(text)) slashMenu.chooseSelection(); else root.sendMessage()
            }
        }
        Item {
            id: footer; objectName: "composerToolbar"
            x: 14; width: parent.width - 28; anchors.bottom: parent.bottom; anchors.bottomMargin: 12
            readonly property real gap: 8
            readonly property bool compactControls: width < Theme.control(330)
            readonly property real minimumModelWidth: root.launchMode ? 0 : compactControls ? modelButton.minimumWidth : Theme.control(96)
            // In a narrow split pane, reserve the indicators' space before sizing the three buttons.
            readonly property real utilityButtonWidth: root.launchMode ? Theme.control(31)
                : Math.min(Theme.control(31), Math.max(0, (width - utilityIcons.fixedWidth) / 3))
            readonly property real actionWidth: sendButton.width + (secondaryStopButton.visible ? secondaryStopButton.width + trailingRow.spacing : 0)
            readonly property real voiceReserve: voiceButton.visible ? voiceButton.width + trailingRow.spacing : 0
            readonly property bool permissionTextVisible: !compactControls && width >= utilityIcons.naturalWidth + permissionMetrics.advanceWidth + Theme.icon(17) + 36 + minimumModelWidth + footer.actionWidth + voiceReserve + gap * 3
            // The permission-label threshold uses natural spacing, avoiding a binding loop.
            readonly property real utilityGap: root.launchMode ? 0
                : Math.min(5, Math.max(0, (width - utilityIcons.controlsWidth - permissionButton.width) / utilityIcons.gapCount))
            readonly property bool stacked: width < utilityRow.implicitWidth + minimumModelWidth + footer.actionWidth + voiceReserve + gap * 2
            readonly property real trailingBudget: width - (stacked ? 0 : utilityRow.implicitWidth + gap) - minimumModelWidth - gap
            height: Theme.control(33) * (stacked ? 2 : 1) + (stacked ? gap : 0)
            // Advance widths match Row layout; glyph ink bounds vary by font/platform.
            TextMetrics { renderType: Text.QtRendering; id: permissionMetrics; text: permissionButton.fullText; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12) }
            TextMetrics { renderType: Text.QtRendering; id: statusMetrics; text: statusText.text; font: statusText.font }
            TextMetrics { renderType: Text.QtRendering; id: taskMetrics; text: taskStatus.text; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10) }
            Row {
                id: utilityRow; objectName: "composerUtilityControls"; spacing: footer.utilityGap
                y: (Theme.control(33) - height) / 2
                Row {
                    id: utilityIcons; objectName: "composerUtilityIcons"; spacing: footer.utilityGap
                    readonly property int gapCount: backgroundJobs.visible ? 5 : 4
                    readonly property real fixedWidth: root.launchMode ? 0 : utilityDivider.width + contextIndicator.width
                        + (backgroundJobs.visible ? backgroundJobs.width : 0)
                    readonly property real controlsWidth: attachButton.width + (root.launchMode ? 0 : directoryButton.width) + fixedWidth
                    readonly property real naturalWidth: controlsWidth + (root.launchMode ? 0 : (gapCount - 1) * 5)
                    ActionButton { id: attachButton; objectName: "attachFilesButton"; glyph: "plus"; quiet: true; width: footer.utilityButtonWidth; height: Theme.control(31); hint: I18n.t("添加文件"); onClicked: root.chooseFiles() }
                    ActionButton { id: directoryButton; objectName: "openChatDirectoryButton"; visible: !root.launchMode; glyph: "folder"; quiet: true; width: footer.utilityButtonWidth; height: Theme.control(31); hint: I18n.t("在文件管理器中打开当前目录"); onClicked: backend.openChatDirectory() }
                    Rectangle { id: utilityDivider; visible: !root.launchMode; width: 1; height: 15; color: Theme.line; anchors.verticalCenter: parent.verticalCenter }
                    ContextUsage {
                        id: contextIndicator; visible: !root.launchMode
                        compactionModel: backend.compactionModel
                        onConfigureProvider: root.configureProvider()
                    }
                    BackgroundJobs { id: backgroundJobs; available: !root.launchMode }
                }
                ActionButton {
                    visible: !root.launchMode;
                    id: permissionButton; objectName: "composerPermissionStatus"
                    glyph: "lock"; quiet: true; height: Theme.control(31)
                    readonly property string fullText: (UiSettings.agent.toolPermissionMode === "ask" ? I18n.t("询问") : I18n.t("自动")) + (backend.dangerousAllowed ? " · " + I18n.t("本会话已授权") : "")
                    text: footer.permissionTextVisible ? fullText : ""
                    width: footer.permissionTextVisible ? implicitWidth : footer.utilityButtonWidth
                    Accessible.name: fullText
                    hint: fullText + "\n" + (backend.dangerousAllowed ? I18n.t("本会话已允许全部危险操作，可在菜单中撤销。") : I18n.t("工具执行权限"))
                    onClicked: {
                        if (permissionMenu.visible) permissionMenu.close()
                        else permissionMenu.openAt(Qt.point(0, -permissionMenu.implicitHeight - 8))
                    }
                    FloatingMenu {
                        id: permissionMenu; objectName: "composerPermissionMenu"
                        parent: permissionButton
                        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutsideParent
                        onHeightChanged: if (visible) {
                            requestedPosition = Qt.point(0, -height - 8)
                            y = requestedPosition.y
                            Qt.callLater(fitToWindow)
                        }
                        ContextAction { text: I18n.t("自动"); glyph: UiSettings.agent.toolPermissionMode === "auto" ? "check" : ""; onTriggered: backend.setToolPermissionMode("auto") }
                        ContextAction { text: I18n.t("询问"); glyph: UiSettings.agent.toolPermissionMode === "ask" ? "check" : ""; onTriggered: backend.setToolPermissionMode("ask") }
                        MenuSeparator { visible: backend.dangerousAllowed; height: visible ? implicitHeight : 0 }
                        ContextAction {
                            objectName: "revokeDangerousApproval"
                            text: I18n.t("撤销本会话授权"); visible: backend.dangerousAllowed
                            onTriggered: backend.revokeDangerousApproval()
                        }
                    }
                }
            }
            ActionButton {
                objectName: "coworkCapabilityChoice"
                visible: root.launchMode
                x: utilityRow.implicitWidth + 8; y: footer.height - height
                width: Math.max(0, Math.min(implicitWidth, footer.width - x - footer.actionWidth - 14))
                height: Theme.control(33); glyph: "sliders"; quiet: true
                text: {
                    const id = backend.cowork.launchType
                    const capability = backend.cowork.catalog.find(item => item.id === id)
                    if (!root.modelConfigured) return backend.language === "en" ? "Configure models" : "配置模型"
                    return capability ? capability.name : ""
                }
                hint: text || (backend.language === "en" ? "Choose capability (Ctrl+K)" : "选择能力（Ctrl+K）")
                onClicked: root.modelConfigured ? root.chooseCapability() : root.configureProvider()
            }
            ModelSelectorButton {
                chooserVisible: root.modelChooserVisible
                id: modelButton
                visible: !root.launchMode
                compact: footer.compactControls
                x: footer.stacked ? 0 : utilityRow.implicitWidth + footer.gap
                y: footer.height - Theme.control(33) + (Theme.control(33) - height) / 2
                width: Math.max(0, Math.min(Theme.control(350), naturalWidth, footer.width - x - trailingRow.width - footer.gap))
                onClicked: root.openModels()
            }
            Text {
                id: modelSwitchHint; objectName: "modelSwitchHint"
                visible: backend.modelSelectionPending === true
                x: modelButton.x; y: modelButton.y - implicitHeight - 3
                width: Math.max(0, footer.width - x - trailingRow.width - footer.gap)
                text: I18n.t("本轮结束后使用"); textFormat: Text.PlainText; elide: Text.ElideRight
                color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10, visible)
            }
            Row {
                id: trailingRow; objectName: "composerSendControls"
                anchors.right: parent.right; anchors.bottom: parent.bottom; spacing: 10
                // Read tool details only while hovering. Session setup can run
                // without starting a turn, so hide the previous receipt then.
                readonly property string activity: {
                    if (!taskStatus.hovered && !statusHover.hovered) return ""
                    const info = backend.composerActivity
                    if (!info?.hint) return ""
                    return I18n.t(info.hint) + (info.tools?.length ? " · " + info.tools.join(", ") : "")
                }
                TaskStatus {
                    id: taskStatus; objectName: "composerTaskStatus"
                    status: backend.turnStatus; compact: true
                    showHoverDetails: true
                    activityHint: live && !status.waitingSubagent ? trailingRow.activity : ""
                    width: Theme.icon(13) + 6 + taskMetrics.advanceWidth
                    visible: state.length > 0 && (live || (!backend.loading && !backend.compacting))
                        && footer.trailingBudget >= footer.actionWidth + footer.voiceReserve + width + 10
                    anchors.verticalCenter: parent.verticalCenter
                }
                Text {
                    id: statusText; objectName: "composerStatus"
                    readonly property real availableWidth: footer.trailingBudget - footer.actionWidth - footer.voiceReserve
                        - (taskStatus.visible ? taskStatus.width + trailingRow.spacing : 0) - trailingRow.spacing
                    text: voiceButton.activeHere ? voiceButton.statusText
                        : taskStatus.state === "stopping" ? ""
                        : backend.compacting ? I18n.t(backend.toolStatus)
                        : backend.loading ? I18n.t(backend.toolStatus || "正在加载 Pi") : ""
                    visible: text.length > 0 && availableWidth >= Math.min(Theme.control(42), statusMetrics.advanceWidth)
                    width: Math.max(0, Math.min(availableWidth, Math.ceil(statusMetrics.advanceWidth)))
                    elide: Text.ElideRight; textFormat: Text.PlainText
                    font.family: Theme.fontFamily; font.pixelSize: Theme.font(10)
                    color: voiceButton.listening ? "#dc2626" : Theme.muted
                    anchors.verticalCenter: parent.verticalCenter
                    HoverHandler { id: statusHover }
                    HoverTip {
                        objectName: "composerActivityTip"
                        active: statusHover.hovered
                        heading: !voiceButton.activeHere && trailingRow.activity ? statusText.text : ""
                        text: voiceButton.activeHere ? statusText.text : trailingRow.activity || statusText.text
                    }
                }
                VoiceInputButton {
                    id: voiceButton
                    composerEnabled: !root.launchMode
                    editor: prompt
                    onSendReady: priority => root.sendMessage(priority)
                    onSetupRequested: root.setupVoiceInput()
                }
                ActionButton {
                    id: secondaryStopButton; objectName: "secondaryStopButton"
                    visible: backend.running && sendButton.hasDraft
                    enabled: backend.running && !backend.kernelBusy
                    width: sendButton.width; height: sendButton.height
                    quiet: true; glyph: "stop"
                    hint: sendButton.stopHint
                    Accessible.name: hint
                    onClicked: backend.stop()
                }
                Rectangle {
                    id: sendButton; objectName: "sendButton"
                    readonly property bool hasDraft: voiceButton.activeHere || prompt.text.trim().length > 0 || backend.attachments.length > 0
                    readonly property bool stopAction: backend.running && !hasDraft
                    readonly property bool disabled: backend.kernelBusy || voiceButton.sendPending || (!stopAction && root.launchMode && backend.loading) || (!stopAction && root.slashInput && backend.loading) || (!stopAction && root.uploadingAttachments) || (!stopAction && !hasDraft && !root.suggestedQuestion)
                    readonly property string stopHint: backend.subagents.activeCount
                        ? I18n.t("仅停止主智能体，子智能体将继续运行") : I18n.t("停止当前会话任务")
                    function activate() {
                        if (disabled) return
                        if (stopAction) backend.stop()
                        else root.sendMessage(false)
                    }
                    Accessible.role: Accessible.Button
                    Accessible.name: stopAction ? stopHint : I18n.t("发送消息")
                    Accessible.onPressAction: activate()
                    width: Theme.control(33); height: Theme.control(33); radius: Theme.control(11)
                    color: !disabled ? Theme.button : Theme.accentBg
                    opacity: disabled ? 0.5 : 1
                    Behavior on color { ColorAnimation { duration: 150 } }
                    scale: sendArea.pressed ? 0.92 : 1
                    Behavior on scale { NumberAnimation { duration: 100 } }
                    Glyph { objectName: "sendGlyph"; color: parent.disabled ? Theme.iconMuted : Theme.buttonText; semanticTint: true; anchors.centerIn: parent; name: sendButton.stopAction ? "stop" : "send"; width: Theme.icon(17); height: Theme.icon(17) }
                    MouseArea { id: sendArea; objectName: "sendArea"; anchors.fill: parent; enabled: !parent.disabled; hoverEnabled: true; cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor; onClicked: sendButton.activate() }
                    HoverTip { active: sendArea.containsMouse; text: sendButton.Accessible.name }
                }
            }
        }
    }
}
