import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "ReasoningLevels.js" as Reasoning

Item {
    id: root
    property bool launchMode: false
    readonly property bool modelConfigured: !!backend.config.selectedModel || backend.modelGroupSelected
    signal configureProvider()
    signal chooseCapability()
    readonly property Item modelAnchor: modelButton
    readonly property int queueOffset: queued.height
    readonly property var attachmentItems: backend ? backend.attachments : []
    height: (launchMode ? 116 : 157) + footer.height - 33 + (attachmentItems.length ? Theme.control(48) : 0) + queueOffset
    signal openModels()
    signal chooseFiles()
    signal messageSent()
    property bool slashDismissed: false
    readonly property bool slashVisible: !launchMode && prompt.activeFocus && !prompt.inputMethodComposing && /^\//.test(prompt.text) && !slashDismissed
    function chooseSlash(entry) {
        if (entry.group === "命令") {
            setText(entry.command + " ")
            slashDismissed = true
        } else if (backend.slashCommands.choose(entry.id)) {
            setText("")
        }
    }
    function focusInput() { prompt.forceActiveFocus() }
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
    Connections { target: backend; function onEditorText(text) { root.setText(text) } }
    Connections { target: backend; function onViewChanged() { root.slashDismissed = false } }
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
                    }
                }
                onSubmitted: if (root.slashVisible) slashMenu.chooseSelection(); else root.sendMessage()
            }
        }
        Item {
            id: footer; objectName: "composerToolbar"
            x: 14; width: parent.width - 28; anchors.bottom: parent.bottom; anchors.bottomMargin: 12
            readonly property real gap: 8
            readonly property real minimumModelWidth: root.launchMode ? 0 : Theme.control(96)
            // In a narrow split pane, reserve the indicators' space before sizing the three buttons.
            readonly property real utilityButtonWidth: root.launchMode ? Theme.control(31)
                : Math.min(Theme.control(31), Math.max(0, (width - utilityIcons.fixedWidth) / 3))
            readonly property bool permissionTextVisible: width >= utilityIcons.naturalWidth + permissionMetrics.advanceWidth + Theme.icon(17) + 36 + minimumModelWidth + sendButton.width + gap * 3
            // The permission-label threshold uses natural spacing, avoiding a binding loop.
            readonly property real utilityGap: root.launchMode ? 0
                : Math.min(5, Math.max(0, (width - utilityIcons.controlsWidth - permissionButton.width) / utilityIcons.gapCount))
            readonly property bool stacked: width < utilityRow.implicitWidth + minimumModelWidth + sendButton.width + gap * 2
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
            ActionButton {
                visible: !root.launchMode
                id: modelButton; objectName: "modelSelector"; quiet: true; height: Theme.control(31)
                x: footer.stacked ? 0 : utilityRow.implicitWidth + footer.gap
                y: footer.height - Theme.control(33) + (Theme.control(33) - height) / 2
                width: Math.max(0, Math.min(Theme.control(350), naturalWidth, footer.width - x - trailingRow.width - footer.gap))
                readonly property bool useDshModels: backend.sessionBackend === "dsh" && backend.dshOwnConfig === true
                readonly property string providerName: { if (useDshModels) return I18n.t(backend.dshProviderName); if (backend.modelGroupSelected) return I18n.t("模型组"); const p = backend.config.providers.find(p => p.id === backend.config.selectedProvider); return p ? p.name : I18n.t("选择供应商") }
                readonly property string modelName: useDshModels ? I18n.t(backend.dshModelName) : backend.modelGroupSelected ? "" : backend.config.selectedModel
                readonly property string effort: !backend.modelGroupSelected && backend.reasoningEffort !== "off"
                    ? "· " + (!useDshModels && Reasoning.isSwitchOnly(backend.reasoningFormat)
                        ? I18n.reasoningLabel("开启") : Reasoning.label(backend.reasoningEffort)) : ""
                readonly property real naturalWidth: providerMetrics.advanceWidth + (modelName.length ? slashMetrics.advanceWidth + Math.min(modelMetrics.advanceWidth, Theme.control(135)) + 14 : 0) + (effort.length ? effortMetrics.advanceWidth + 7 : 0) + Theme.icon(12) + 27
                readonly property real namesWidth: Math.max(0, width - 20 - Theme.icon(12) - 7 - (effortBadge.visible ? effortMetrics.advanceWidth + 7 : 0))
                readonly property bool showProvider: !modelName.length || namesWidth >= Math.min(providerMetrics.advanceWidth, Theme.control(48)) + Math.min(modelMetrics.advanceWidth, Theme.control(90)) + slashMetrics.advanceWidth + 14
                readonly property real providerWidth: Math.min(providerMetrics.advanceWidth, modelName.length ? Math.max(Math.min(providerMetrics.advanceWidth, Theme.control(48)), namesWidth - Math.min(modelMetrics.advanceWidth, Theme.control(135)) - slashMetrics.advanceWidth - 14) : namesWidth)
                hint: (backend.sessionBackend === "dsh" ? "DeepSeek Harness · " : "") + providerName + (modelName.length ? " / " + modelName : "") + (effort.length ? " " + effort : "")
                Accessible.name: hint
                TextMetrics { renderType: Text.QtRendering; id: providerMetrics; text: modelButton.providerName; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11) }
                TextMetrics { renderType: Text.QtRendering; id: modelMetrics; text: modelButton.modelName; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11) }
                TextMetrics { renderType: Text.QtRendering; id: slashMetrics; text: "/"; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11) }
                TextMetrics { renderType: Text.QtRendering; id: effortMetrics; text: modelButton.effort; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11) }
                onClicked: root.openModels()
                contentItem: Item { clip: true; Row {
                    id: modelRow; objectName: "composerModelLabels"; spacing: 7; anchors.verticalCenter: parent.verticalCenter; x: 10
                    Text { id: providerText; objectName: "composerProviderName"; visible: modelButton.showProvider; width: modelButton.providerWidth; text: modelButton.providerName; textFormat: Text.PlainText; elide: Text.ElideRight; color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11); anchors.verticalCenter: parent.verticalCenter }
                    Text { visible: providerText.visible && modelButton.modelName.length > 0; width: slashMetrics.advanceWidth; text: "/"; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11); color: Theme.muted; anchors.verticalCenter: parent.verticalCenter }
                    Text { objectName: "composerModelName"; visible: modelButton.modelName.length > 0; width: Math.min(modelMetrics.advanceWidth, Math.max(0, modelButton.namesWidth - (providerText.visible ? providerText.width + slashMetrics.advanceWidth + 14 : 0))); text: modelButton.modelName; textFormat: Text.PlainText; elide: Text.ElideRight; color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11); anchors.verticalCenter: parent.verticalCenter }
                    Text { id: effortBadge; objectName: "reasoningEffortBadge"; width: effortMetrics.advanceWidth; visible: modelButton.effort.length > 0 && modelButton.width >= effortMetrics.advanceWidth + Theme.icon(12) + Theme.control(36) + 34; text: modelButton.effort; color: Theme.accent; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11); anchors.verticalCenter: parent.verticalCenter }
                    Glyph { objectName: "composerModelChevron"; name: "chevron-down"; width: Theme.icon(12); height: Theme.icon(12); anchors.verticalCenter: parent.verticalCenter }
                } }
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
                TaskStatus { id: taskStatus; objectName: "composerTaskStatus"; status: backend.turnStatus; compact: true; width: Theme.icon(13) + 6 + taskMetrics.advanceWidth; visible: state.length > 0 && footer.trailingBudget >= sendButton.width + width + 13; anchors.verticalCenter: parent.verticalCenter }
                Text {
                    id: statusText; objectName: "composerStatus"
                    readonly property real availableWidth: footer.trailingBudget - sendButton.width
                        - (taskStatus.visible ? taskStatus.width + trailingRow.spacing : 0) - trailingRow.spacing
                    text: backend.compacting ? I18n.t(backend.toolStatus)
                        : backend.loading ? I18n.t(backend.toolStatus || "正在加载 Pi") : ""
                    visible: text.length > 0 && availableWidth >= statusMetrics.advanceWidth
                    font.family: Theme.fontFamily; font.pixelSize: Theme.font(10)
                    color: Theme.muted; anchors.verticalCenter: parent.verticalCenter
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
