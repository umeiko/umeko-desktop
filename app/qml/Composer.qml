import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Item {
    id: root
    property bool launchMode: false
    readonly property bool modelConfigured: !!backend.config.selectedModel || backend.modelGroupSelected
    readonly property bool backgroundJobDetailsVisible: backgroundJobs.detailsVisible
    signal configureProvider()
    signal chooseCapability()
    readonly property Item modelAnchor: modelButton
    readonly property int queueOffset: queued.height
    readonly property var attachmentItems: backend ? backend.attachments : []
    readonly property var dictation: backend.voiceInput || null
    height: (launchMode ? 116 : 157) + footer.height - 33 + livePreview.height
        + (attachmentItems.length ? Theme.control(48) : 0) + queueOffset
    signal openModels()
    signal chooseFiles()
    signal messageSent()
    property bool slashDismissed: false
    readonly property bool slashVisible: !launchMode && prompt.activeFocus && !prompt.inputMethodComposing && /^\//.test(prompt.text) && !slashDismissed
    readonly property bool canRecallPrompt: visible && enabled && !launchMode && prompt.activeFocus
        && !prompt.inputMethodComposing && prompt.text.length === 0 && attachmentItems.length === 0
    function chooseSlash(entry) {
        if (entry.group === "命令") {
            setText(entry.command + " ")
            slashDismissed = true
        } else if (backend.slashCommands.choose(entry.id)) {
            setText("")
        }
    }
    function focusInput() { prompt.forceActiveFocus() }
    function closeBackgroundJobDetails() { backgroundJobs.closeDetails() }
    function setText(value) { prompt.text = value; prompt.forceActiveFocus(); prompt.cursorPosition = value.length }
    function sendMessage(steering) {
        if (backend.kernelBusy || backend.loading) return
        if (launchMode) {
            if (!prompt.text.trim().length && !backend.attachments.length) return
            if (!modelConfigured) { configureProvider(); return }
            if (backend.cowork.launch(prompt.text)) messageSent()
            return
        }
        if (/^\//.test(prompt.text)) {
            if (backend.slashCommands.execute(prompt.text)) setText("")
            return
        }
        if (!steering && !prompt.text.trim().length && !backend.attachments.length) return
        const accepted = steering ? backend.steer(prompt.text) : backend.send(prompt.text)
        if (accepted) messageSent()
    }
    Connections {
        target: backend
        function onEditorText(text) { root.setText(text) }
        function onUserPromptRecalled(text) {
            if (root.canRecallPrompt) root.setText(text)
        }
    }
    Connections { target: backend; function onViewChanged() { root.slashDismissed = false } }
    Connections {
        target: root.dictation
        enabled: root.visible && !root.launchMode
        function onRecognized(text) {
            const position = prompt.cursorPosition
            const prefix = position > 0 && !/\s$/.test(prompt.text.slice(0, position)) ? " " : ""
            const suffix = position < prompt.text.length && !/^\s/.test(prompt.text.slice(position)) ? " " : ""
            prompt.insert(position, prefix + text + suffix)
            prompt.cursorPosition = position + prefix.length + text.length
            root.focusInput()
        }
    }
    onVisibleChanged: if (!visible && !launchMode && dictation) dictation.cancel()
    onSlashVisibleChanged: if (slashVisible) backend.slashCommands.refresh()
    CompactCommandMenu {
        id: slashMenu
        z: 20; width: parent.width
        anchors.bottom: parent.top; anchors.bottomMargin: 8
        // Track y explicitly: mapToItem() alone does not notify when the
        // bottom-anchored composer moves after its first layout pass.
        maximumHeight: Math.min(Theme.control(360), Math.max(Theme.control(66), root.y + root.parent.mapToItem(null, 0, 0).y - 90))
        visible: root.slashVisible
        entries: backend.slashCommands.entries
        query: prompt.text
        onChosen: entry => root.chooseSlash(entry)
    }
    QueuedMessages {
        id: queued
        width: parent.width
        primaryActionVisible: backend.sessionBackend !== "dsh"
        messageHoverHint: primaryActionVisible ? I18n.t("Ctrl+S直接插入") : ""
    }
    Rectangle { x: 0; y: root.queueOffset + 6; width: parent.width; height: parent.height - root.queueOffset; radius: 17; color: "#090f0a"; opacity: Theme.dark ? 0.1 : 0.035 }
    Rectangle {
        x: 0; y: root.queueOffset; width: parent.width; height: parent.height - root.queueOffset; radius: 15; color: Theme.surface
        border.color: prompt.activeFocus && (Theme.yanami || Theme.base === "white") ? Theme.accent : prompt.activeFocus ? (Theme.dark ? "#59735e" : "#b3c3b0") : Theme.line
        Behavior on border.color { ColorAnimation { duration: 180 } }
        ComposerAttachments {
            x: 16; y: 12; width: parent.width - 32; height: implicitHeight; visible: items.length > 0
            items: root.attachmentItems
            onRemoveRequested: id => backend.removeAttachment(id)
        }
        ScrollView {
            id: editorScroll
            x: 20; y: root.attachmentItems.length ? Theme.control(48) + 15 : 15; width: parent.width - 40; height: root.launchMode ? 40 : 82; clip: true
            ChatInput {
                id: prompt; objectName: "promptInput"
                color: Theme.ink; placeholderTextColor: Theme.muted
                placeholderText: root.launchMode ? (backend.language === "en" ? "Describe the task or drop in a file" : "描述你要做的事，也可以直接拖入文件")
                    : backend.cowork.active && backend.messageCount > 0 ? (backend.language === "en" ? "Add instructions…" : "继续补充要求…")
                    : backend.config.workspace ? I18n.t("在 ") + backend.workspaceName + I18n.t(" 项目下开展工作") : I18n.t("输入任务…")
                wrapMode: TextArea.Wrap; selectByMouse: true
                padding: 0; topPadding: 3; font.pixelSize: Theme.font(13, visible)
                font.family: Theme.fontFamily
                background: null
                onTextChanged: { root.slashDismissed = false; backend.setDraft(text) }
                Keys.onPressed: event => {
                    if (event.matches(StandardKey.Paste) && backend.pasteAttachments()) event.accepted = true
                    else if (root.slashVisible && !inputMethodComposing) {
                        if (event.key === Qt.Key_Up || event.key === Qt.Key_Down) {
                            slashMenu.moveSelection(event.key === Qt.Key_Up ? -1 : 1); event.accepted = true
                        } else if (event.key === Qt.Key_Tab) {
                            slashMenu.chooseSelection(); event.accepted = true
                        } else if (event.key === Qt.Key_Escape) {
                            root.slashDismissed = true; event.accepted = true
                        }
                    } else if (event.key === Qt.Key_Up && event.modifiers === Qt.NoModifier
                               && root.canRecallPrompt) {
                        backend.recallLastUserPrompt()
                        event.accepted = true
                    }
                }
                // "/btw <question>" sends the side question instead of picking a menu row.
                onSubmitted: if (root.slashVisible && !/^\/(btw|side)\s+\S/.test(text)) slashMenu.chooseSelection(); else root.sendMessage()
            }
        }
        Rectangle {
            id: livePreview
            objectName: "composerLiveTranscription"
            readonly property string text: root.dictation ? root.dictation.liveText : ""
            visible: !root.launchMode && text.length > 0
            x: editorScroll.x; y: editorScroll.y + editorScroll.height
            width: editorScroll.width; height: visible ? Theme.control(26) : 0
            radius: 6; color: Theme.accentBg
            Text {
                anchors.fill: parent; anchors.leftMargin: 8; anchors.rightMargin: 8
                text: livePreview.text; textFormat: Text.PlainText
                verticalAlignment: Text.AlignVCenter; elide: Text.ElideLeft
                color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12, visible)
            }
        }
        Item {
            id: footer; objectName: "composerToolbar"
            x: 14; width: parent.width - 28; anchors.bottom: parent.bottom; anchors.bottomMargin: 12
            readonly property real gap: 8
            readonly property bool compactControls: width < Theme.control(330)
            readonly property real minimumModelWidth: root.launchMode ? 0 : compactControls ? modelButton.naturalWidth : Theme.control(96)
            // In a narrow split pane, reserve the indicators' space before sizing the three buttons.
            readonly property real utilityButtonWidth: root.launchMode ? Theme.control(31)
                : Math.min(Theme.control(31), Math.max(0, (width - utilityIcons.fixedWidth) / 3))
            readonly property real sendWidth: sendButton.width + (microphone.visible ? microphone.width + trailingRow.spacing : 0)
            readonly property bool permissionTextVisible: !compactControls && width >= utilityIcons.naturalWidth + permissionMetrics.advanceWidth + Theme.icon(17) + 36 + minimumModelWidth + sendWidth + gap * 3
            // The permission-label threshold uses natural spacing, avoiding a binding loop.
            readonly property real utilityGap: root.launchMode ? 0
                : Math.min(5, Math.max(0, (width - utilityIcons.controlsWidth - permissionButton.width) / utilityIcons.gapCount))
            readonly property bool stacked: width < utilityRow.implicitWidth + minimumModelWidth + sendWidth + gap * 2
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
                    ContextUsage { id: contextIndicator; visible: !root.launchMode }
                    BackgroundJobs { id: backgroundJobs; available: !root.launchMode }
                }
                ActionButton {
                    visible: !root.launchMode;
                    id: permissionButton; objectName: "composerPermissionStatus"
                    glyph: "lock"; quiet: true; height: Theme.control(31)
                    readonly property string fullText: backend.sessionBackend === "dsh" ? I18n.t("单次审批") : (backend.config.agent.toolPermissionMode === "ask" ? I18n.t("询问") : I18n.t("自动")) + (backend.dangerousAllowed ? " · " + I18n.t("本会话已授权") : "")
                    text: footer.permissionTextVisible ? fullText : ""
                    width: footer.permissionTextVisible ? implicitWidth : footer.utilityButtonWidth
                    Accessible.name: fullText
                    hint: fullText + "\n" + (backend.dangerousAllowed ? I18n.t("本会话已允许全部危险操作，可在菜单中撤销。") : I18n.t("工具执行权限"))
                    onClicked: permissionMenu.openAt(Qt.point(0, -permissionMenu.implicitHeight - 8))
                    FloatingMenu {
                        id: permissionMenu; objectName: "composerPermissionMenu"
                        parent: permissionButton
                        onHeightChanged: if (visible) {
                            requestedPosition = Qt.point(0, -height - 8)
                            y = requestedPosition.y
                            Qt.callLater(fitToWindow)
                        }
                        ContextAction { visible: backend.sessionBackend !== "dsh"; text: I18n.t("自动"); glyph: backend.config.agent.toolPermissionMode === "auto" ? "check" : ""; onTriggered: backend.setToolPermissionMode("auto") }
                        ContextAction { visible: backend.sessionBackend !== "dsh"; text: I18n.t("询问"); glyph: backend.config.agent.toolPermissionMode === "ask" ? "check" : ""; onTriggered: backend.setToolPermissionMode("ask") }
                        ContextAction { visible: backend.sessionBackend === "dsh"; text: I18n.t("仅支持本次允许或拒绝"); enabled: false }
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
                width: Math.max(0, Math.min(implicitWidth, footer.width - x - sendButton.width - 14))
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
                anchors.right: parent.right; anchors.bottom: parent.bottom; spacing: 13
                TaskStatus { id: taskStatus; objectName: "composerTaskStatus"; status: backend.turnStatus; compact: true; width: Theme.icon(13) + 6 + taskMetrics.advanceWidth; visible: state.length > 0 && footer.trailingBudget >= footer.sendWidth + width + trailingRow.spacing; anchors.verticalCenter: parent.verticalCenter }
                Text {
                    id: statusText; objectName: "composerStatus"
                    readonly property real availableWidth: footer.trailingBudget - footer.sendWidth
                        - (taskStatus.visible ? taskStatus.width + trailingRow.spacing : 0) - trailingRow.spacing
                    text: backend.compacting ? I18n.t(backend.toolStatus)
                        : backend.loading ? I18n.t(backend.toolStatus || "正在加载 Pi") : ""
                    visible: text.length > 0 && availableWidth >= statusMetrics.advanceWidth
                    font.family: Theme.fontFamily; font.pixelSize: Theme.font(10)
                    color: Theme.muted; anchors.verticalCenter: parent.verticalCenter
                }
                ActionButton {
                    id: microphone
                    objectName: "composerMicrophone"
                    readonly property string phase: root.dictation ? root.dictation.phase : "idle"
                    visible: !root.launchMode && !!root.dictation && backend.multimodalPreferences.transcription.voiceInputEnabled
                    enabled: phase === "idle" || phase === "recording"
                    width: Theme.control(33); height: width
                    glyph: phase === "recording" ? "stop" : phase === "transcribing" ? "" : "microphone"
                    quiet: true; destructive: phase === "recording"
                    hint: phase === "recording" ? I18n.t("结束语音输入")
                        : phase === "transcribing" ? I18n.t("正在识别语音…") : I18n.t("开始语音输入")
                    Accessible.name: hint
                    onClicked: root.dictation.toggle()
                    BusyIndicator {
                        anchors.centerIn: parent
                        width: Theme.icon(19); height: width
                        running: microphone.phase === "transcribing"
                        visible: running
                    }
                }
                Rectangle {
                    id: sendButton; objectName: "sendButton"
                    readonly property bool stopAction: backend.running
                    readonly property bool disabled: backend.loading || backend.kernelBusy || (!stopAction && !prompt.text.trim().length && !backend.attachments.length)
                    Accessible.role: Accessible.Button
                    Accessible.name: backend.running ? I18n.t("停止当前会话任务") : I18n.t("发送消息")
                    Accessible.onPressAction: { if (!disabled) { if (backend.running) backend.stop(); else root.sendMessage(false) } }
                    width: Theme.control(33); height: Theme.control(33); radius: Theme.control(11)
                    color: !disabled ? Theme.button : Theme.accentBg
                    opacity: disabled ? 0.5 : 1
                    Behavior on color { ColorAnimation { duration: 150 } }
                    scale: sendArea.pressed ? 0.92 : 1
                    Behavior on scale { NumberAnimation { duration: 100 } }
                    Glyph { objectName: "sendGlyph"; color: parent.disabled ? Theme.muted : Theme.buttonText; anchors.centerIn: parent; name: backend.running ? "stop" : prompt.text.trim().length > 0 && !backend.loading ? (Theme.dark ? "arrow-up" : "send") : "arrow-up"; width: Theme.icon(17); height: Theme.icon(17) }
                    MouseArea { id: sendArea; objectName: "sendArea"; anchors.fill: parent; enabled: !parent.disabled; hoverEnabled: true; cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor; onClicked: { if (backend.running) backend.stop(); else root.sendMessage(false) } }
                    HoverTip { active: sendArea.containsMouse; text: sendButton.Accessible.name }
                }
            }
        }
    }
}
