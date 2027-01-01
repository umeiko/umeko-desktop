import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Column {
    id: root
    objectName: "hookSettings"
    width: parent ? parent.width : 0
    spacing: Theme.space(12)
    property var view: ({hooks: [], files: []})
    property var pendingHook: null
    property string error: ""
    property bool sourcesExpanded: false
    readonly property bool sourceError: view.files.some(file => !!file.error)
    readonly property bool compact: width < Theme.control(580)
    readonly property var triggers: [
        { event: "SessionStart", label: I18n.t("会话开始时") },
        { event: "UserPromptSubmit", label: I18n.t("提交消息时") },
        { event: "PreToolUse", label: I18n.t("工具调用前") },
        { event: "PostToolUse", label: I18n.t("工具调用后") },
        { event: "Stop", label: I18n.t("回复结束时") },
        { event: "PreCompact", label: I18n.t("上下文压缩前") },
        { event: "SessionEnd", label: I18n.t("会话结束时") }
    ]

    function eventLabel(event) {
        return triggers.find(item => item.event === event)?.label || event
    }
    function sourceLabel(source) {
        if (source === "workspace") return I18n.t("当前工作区")
        if (source === "user") return I18n.t("个人配置")
        return source.replace(/^widget:/, "Widget · ").replace(/^pi:/, "Pi · ")
    }
    function shellLabel(hook) {
        return hook.shell === "powershell" ? "PowerShell" : "Bash"
    }
    function timeoutLabel(hook) {
        if (typeof hook.timeout === "number") return String(hook.timeout) + "s"
        if (hook.event === "UserPromptSubmit") return "30s"
        if (hook.event === "SessionEnd") return "1.5s"
        return "60s"
    }
    function refresh() {
        error = ""
        view = backend.hooksView()
        if (sourceError) sourcesExpanded = true
    }
    function manage(action, hook) {
        const result = backend.manageHook(action, hook?.source || "", hook?.id || "", hook?.digest || "")
        if (action !== "open") refresh()
        error = result
    }
    function requestEnable(hook) {
        pendingHook = hook
        approvalDialog.open()
    }
    Component.onCompleted: refresh()

    component LabelText: Text {
        textFormat: Text.PlainText
        color: Theme.ink
        font.family: Theme.fontFamily
        font.pixelSize: Theme.settingsBodySize(visible)
        wrapMode: Text.Wrap
        Layout.fillWidth: true
    }
    component Caption: LabelText {
        font.pixelSize: Theme.settingsMetaSize(visible)
    }
    component Rule: Rectangle {
        width: parent.width
        height: 1
        color: Theme.settingsLine
    }
    component SolidAction: SettingsAction {
        primary: !destructive
        implicitHeight: Theme.control(34)
    }
    RowLayout {
        width: parent.width
        spacing: Theme.space(6)
        LabelText {
            objectName: "eventHooksTitle"
            Layout.fillWidth: false
            text: I18n.t("事件钩子")
            font.pixelSize: Theme.settingsTitleSize(visible)
            font.weight: Font.DemiBold
        }
        HelpButton {
            objectName: "eventHooksHelp"
            Accessible.name: I18n.t("事件钩子")
            help: I18n.t("在会话开始、调用工具或回复结束时，自动运行你审核过的命令。")
                  + "\n\n" + I18n.t("比如，编辑文件后自动格式化代码。你也可以在对话中让助手起草钩子。")
                  + "\n\n" + I18n.t("钩子在工作区执行。助手只能起草或修改停用的钩子，启用前请检查来源、完整命令和脚本。")
        }
        Item { Layout.fillWidth: true }
        SettingsAction {
            objectName: "disableAllHooksButton"
            text: I18n.t("全部禁用")
            visible: !!root.view.hasApprovals
            quiet: true
            destructive: true
            onClicked: { root.pendingHook = null; confirmDialog.open() }
        }
        SettingsAction {
            objectName: "refreshHooksButton"
            glyph: "refresh"
            quiet: true
            glyphColor: Theme.ink
            hint: I18n.t("刷新钩子")
            Accessible.name: hint
            onClicked: root.refresh()
        }
        SettingsAction {
            objectName: "hookSourcesButton"
            visible: !!root.view.files.length
            glyph: "file-json"
            text: root.compact ? "" : I18n.t("配置来源")
            quiet: true
            textColor: root.sourceError ? Theme.danger : Theme.ink
            glyphColor: textColor
            hint: root.sourceError ? I18n.t("配置读取失败，请检查下方文件") : root.compact ? I18n.t("配置来源") : ""
            Accessible.name: I18n.t("配置来源")
            checkable: true
            checked: root.sourcesExpanded
            onClicked: root.sourcesExpanded = checked
            background: Rectangle {
                radius: Theme.control(6)
                color: Qt.alpha(Theme.ink, parent.checked ? 0.08 : parent.hovered ? 0.05 : 0)
            }
        }
        SolidAction {
            objectName: "addHookButton"
            glyph: "plus"
            text: I18n.t("新建钩子")
            onClicked: draftDialog.open()
        }
    }
    LabelText {
        objectName: "hookNotice"
        width: parent.width
        visible: !!text
        text: root.error
        color: Theme.danger
    }
    Column {
        width: parent.width
        visible: root.sourcesExpanded
        Rule {}
        Repeater {
            model: root.view.files
            delegate: RowLayout {
                required property var modelData
                width: root.width
                spacing: Theme.space(8)
                ColumnLayout {
                    Layout.fillWidth: true
                    Layout.margins: Theme.space(12)
                    LabelText { text: root.sourceLabel(modelData.source); font.weight: Font.DemiBold }
                    LabelText {
                        text: modelData.path || ""
                        elide: Text.ElideMiddle
                        wrapMode: Text.NoWrap
                        HoverHandler { id: pathHover }
                        HoverTip { active: pathHover.hovered && parent.truncated; text: parent.text }
                    }
                    LabelText {
                        objectName: "hookSourceError_" + modelData.source
                        text: modelData.error || ""
                        color: Theme.danger
                        visible: !!text
                    }
                }
                SettingsAction {
                    glyph: "copy"
                    quiet: true
                    hint: I18n.t("复制路径")
                    Accessible.name: hint
                    onClicked: backend.copy(modelData.path)
                }
                SettingsAction {
                    glyph: "external-link"
                    quiet: true
                    text: root.compact ? "" : I18n.t("打开配置")
                    hint: I18n.t("打开配置文件")
                    Accessible.name: hint
                    onClicked: root.manage("open", modelData)
                }
            }
        }
    }

    Column {
        width: parent.width
        Rule {}
        Repeater {
            model: root.triggers
            delegate: Column {
                id: eventGroup
                required property var modelData
                required property int index
                width: root.width
                readonly property var rules: root.view.hooks.filter(hook => hook.event === eventGroup.modelData.event)
                AbstractButton {
                    id: quickAdd
                    objectName: "newHook_" + eventGroup.modelData.event
                    width: parent.width
                    height: Math.max(Theme.control(58), contentItem.implicitHeight + 12)
                    horizontalPadding: Theme.space(4)
                    hoverEnabled: true
                    text: eventGroup.modelData.label
                    Accessible.name: I18n.t("新建钩子") + " · " + text
                    Accessible.description: eventGroup.modelData.event
                    onClicked: {
                        trigger.currentIndex = eventGroup.index
                        draftDialog.open()
                    }
                    HoverHandler { cursorShape: Qt.PointingHandCursor }
                    background: Rectangle {
                        color: Qt.alpha(Theme.ink, quickAdd.down ? 0.08 : quickAdd.hovered || quickAdd.visualFocus ? 0.04 : 0)
                    }
                    contentItem: RowLayout {
                        spacing: Theme.space(14)
                        LabelText {
                            text: quickAdd.text
                            Layout.preferredWidth: Theme.control(150)
                            Layout.fillWidth: !eventCode.visible
                            font.pixelSize: Theme.settingsBodySize(visible)
                            font.weight: Font.Medium
                        }
                        Caption {
                            id: eventCode
                            visible: !root.compact && (quickAdd.hovered || quickAdd.visualFocus)
                            text: eventGroup.modelData.event
                            color: Theme.settingsMuted
                            font.family: Theme.monoFont
                        }
                        Caption {
                            Layout.fillWidth: false
                            visible: eventGroup.rules.length > 0
                            text: I18n.t("已启用") + "  " + eventGroup.rules.filter(rule => rule.enabled).length
                                  + " / " + eventGroup.rules.length
                            color: Theme.settingsMuted
                        }
                        Caption {
                            Layout.fillWidth: false
                            visible: !root.compact && (quickAdd.hovered || quickAdd.visualFocus)
                            text: I18n.t("新建钩子")
                        }
                        Glyph { name: "plus"; width: Theme.icon(16); height: width; color: Theme.ink }
                    }
                }
                Repeater {
                    model: eventGroup.rules
                    delegate: HookRow {}
                }
                Rule {}
            }
        }
    }

    component HookDetails: ColumnLayout {
        required property var hook
        spacing: Theme.space(8)
        Repeater {
            model: !hook ? [] : [
                [I18n.t("来源"), root.sourceLabel(hook.source) + "  /  " + hook.id],
                [I18n.t("工作区"), hook.workspace],
                [I18n.t("事件"), root.eventLabel(hook.event) + "  (" + hook.event + ")"],
                ["Shell", root.shellLabel(hook) + "   ·   " + I18n.t("超时") + " " + root.timeoutLabel(hook)],
                [I18n.t("工具"), hook.tool],
                [I18n.t("路径"), hook.path],
                [I18n.t("匹配"), hook.subagents ? I18n.t("包含子智能体") : ""],
                [I18n.t("声明脚本"), hook.scripts?.join("\n")]
            ].filter(row => !!row[1])
            delegate: RowLayout {
                required property var modelData
                Layout.fillWidth: true
                Caption {
                    Layout.alignment: Qt.AlignTop
                    Layout.fillWidth: false
                    Layout.preferredWidth: Theme.control(88)
                    text: modelData[0]
                }
                LabelText { text: modelData[1] }
            }
        }
        Caption { text: I18n.t("命令") }
        LabelText {
            padding: Theme.space(12)
            text: hook?.command || ""
            font.family: Theme.monoFont
            Rectangle {
                z: -1
                anchors.fill: parent
                color: Theme.hover
                radius: Theme.controlRadius
            }
        }
    }

    component HookRow: Column {
        id: row
        required property var modelData
        property bool expanded: false
        readonly property var hook: modelData
        objectName: "hookCard_" + hook.id
        width: root.width
        leftPadding: Theme.space(12)
        bottomPadding: Theme.space(12)
        spacing: Theme.space(8)
        RowLayout {
            width: parent.width - parent.leftPadding
            spacing: Theme.space(10)
            Rectangle {
                implicitWidth: Theme.icon(7); implicitHeight: implicitWidth
                radius: width / 2
                color: row.hook.enabled ? Theme.success : "transparent"
                border.color: row.hook.enabled ? Theme.success : Theme.iconMuted
                Accessible.name: row.hook.enabled ? I18n.t("已启用") : I18n.t("未启用")
            }
            LabelText {
                text: row.hook.id
                font.weight: Font.DemiBold
                font.pixelSize: Theme.settingsBodySize(visible)
                elide: Text.ElideRight
                wrapMode: Text.NoWrap
            }
            LabelText {
                objectName: "hookTimeout_" + row.hook.id
                color: Theme.settingsMuted
                font.pixelSize: Theme.settingsBodySize()
                visible: !root.compact
                Layout.fillWidth: false
                Layout.maximumWidth: row.width * 0.38
                text: [root.sourceLabel(row.hook.source), root.shellLabel(row.hook), root.timeoutLabel(row.hook)].join("  ·  ")
                elide: Text.ElideMiddle
                wrapMode: Text.NoWrap
            }
            SettingsAction {
                objectName: "hookEnabled_" + row.hook.id
                text: row.hook.enabled ? I18n.t("禁用") : I18n.t("审核并启用")
                onClicked: row.hook.enabled ? root.manage("disable", row.hook) : root.requestEnable(row.hook)
            }
            SettingsAction {
                objectName: "hookDetails_" + row.hook.id
                glyph: row.expanded ? "chevron-down" : "chevron-right"
                hint: row.expanded ? I18n.t("收起详情") : I18n.t("查看详情")
                Accessible.name: hint
                quiet: true
                onClicked: row.expanded = !row.expanded
            }
        }
        LabelText {
            width: parent.width - parent.leftPadding
            visible: !!row.hook.lastRun
            text: I18n.t("最近运行") + "  " + (row.hook.lastRun?.message || row.hook.lastRun?.status || "")
            color: ["error", "failed"].includes(row.hook.lastRun?.status) ? Theme.danger : Theme.ink
            elide: Text.ElideRight
            maximumLineCount: row.expanded ? 100 : 1
        }
        Loader {
            width: parent.width - parent.leftPadding
            active: row.expanded
            visible: active
            sourceComponent: HookDetails { hook: row.hook }
        }
        RowLayout {
            width: parent.width - parent.leftPadding
            visible: row.expanded
            SettingsAction {
                text: I18n.t("打开配置")
                glyph: "external-link"
                quiet: true
                onClicked: root.manage("open", row.hook)
            }
            Item { Layout.fillWidth: true }
            SettingsAction {
                visible: ["user", "workspace"].includes(row.hook.source)
                objectName: "hookRemove_" + row.hook.id
                glyph: "trash"
                text: I18n.t("删除")
                destructive: true
                quiet: true
                onClicked: { root.pendingHook = row.hook; confirmDialog.open() }
            }
        }
    }

    component HookDialog: Dialog {
        id: popup
        property string helpText: ""
        property string actionText
        property bool destructive: false
        property bool canSubmit: true
        signal submit()
        modal: true
        focus: true
        closePolicy: Popup.CloseOnEscape
        anchors.centerIn: Overlay.overlay
        width: Math.min(Theme.control(540), Overlay.overlay.width - 36)
        height: Math.min(implicitHeight, Overlay.overlay.height - 48)
        padding: Theme.space(24)
        verticalPadding: Theme.space(16)
        background: Rectangle { color: Theme.surface; border.color: Theme.line; radius: Theme.cardRadius }
        Overlay.modal: Rectangle { color: "#57000000" }
        header: RowLayout {
            LabelText {
                Layout.fillWidth: false
                Layout.leftMargin: popup.padding
                Layout.topMargin: popup.padding
                text: popup.title
                font.pixelSize: Theme.settingsTitleSize(visible)
                font.weight: Font.DemiBold
            }
            HelpButton {
                Layout.topMargin: popup.padding
                visible: !!popup.helpText
                Accessible.name: popup.title
                help: popup.helpText
            }
            Item { Layout.fillWidth: true }
        }
        footer: RowLayout {
            spacing: Theme.space(8)
            Item { Layout.fillWidth: true }
            SettingsAction {
                text: I18n.t("取消")
                quiet: true
                Layout.bottomMargin: popup.padding
                onClicked: popup.reject()
            }
            SolidAction {
                objectName: popup.objectName + "Submit"
                text: popup.actionText
                destructive: popup.destructive
                enabled: popup.canSubmit
                Layout.rightMargin: popup.padding
                Layout.bottomMargin: popup.padding
                onClicked: popup.submit()
            }
        }
    }

    HookDialog {
        id: draftDialog
        objectName: "hookDraftDialog"
        title: I18n.t("新建钩子")
        actionText: I18n.t("保存草稿")
        helpText: I18n.t("新建的钩子默认停用，审核并启用后才会运行。")
        readonly property string selectedEvent: root.triggers[trigger.currentIndex]?.event || ""
        readonly property bool toolEvent: ["PreToolUse", "PostToolUse"].includes(selectedEvent)
        readonly property string source: scope.currentIndex === 0 ? "workspace" : "user"
        readonly property string validation: {
            const name = identifier.text.trim()
            if (!name) return ""
            if (!/^[A-Za-z0-9_-]{1,64}$/.test(name)) return I18n.t("标识只能使用英文字母、数字、下划线和短横线，最多 64 个字符。")
            if (root.view.hooks.some(hook => hook.source === source && hook.id === name))
                return I18n.t("此配置中已有同名钩子，请换一个标识。")
            return ""
        }
        canSubmit: !!selectedEvent && !validation && !!identifier.text.trim() && !!command.text.trim()
        onOpened: identifier.forceActiveFocus()
        onClosed: {
            identifier.clear()
            command.clear()
            matcher.clear()
            trigger.currentIndex = 0
            scope.currentIndex = 0
            shell.currentIndex = 0
            draftError.text = ""
        }
        onSubmit: {
            const config = { id: identifier.text.trim(), event: selectedEvent,
                             type: "command", shell: shell.currentIndex === 0 ? "bash" : "powershell",
                             command: command.text }
            if (toolEvent && matcher.text.trim()) config.tool = matcher.text.trim()
            draftError.text = backend.createHook(source, config)
            if (!draftError.text) {
                accept()
                root.refresh()
            }
        }
        contentItem: ScrollView {
            id: draftScroll
            clip: true
            contentWidth: availableWidth
            ColumnLayout {
                width: draftScroll.availableWidth
                spacing: Theme.space(8)
                RowLayout {
                    LabelText { text: I18n.t("钩子标识"); Layout.fillWidth: false }
                    HelpButton {
                        Accessible.name: I18n.t("钩子标识")
                        help: I18n.t("标识只能使用英文字母、数字、下划线和短横线，最多 64 个字符。") + "\n" + I18n.t("例如 check-project")
                    }
                }
                SettingsField {
                    id: identifier
                    objectName: "hookDraftId"
                    Layout.fillWidth: true
                }
                Caption { text: draftDialog.validation; color: Theme.danger; visible: !!text }
                GridLayout {
                    Layout.fillWidth: true
                    Layout.topMargin: Theme.space(6)
                    columns: 2
                    uniformCellWidths: true
                    columnSpacing: Theme.space(14)
                    rowSpacing: Theme.space(8)
                    LabelText { text: I18n.t("触发时机") }
                    LabelText { text: I18n.t("保存位置") }
                    SettingsPicker { id: trigger; objectName: "hookDraftTrigger"; Layout.fillWidth: true; model: root.triggers.map(item => item.label) }
                    SettingsPicker { id: scope; Layout.fillWidth: true; model: [I18n.t("当前工作区"), I18n.t("个人配置")] }
                }
                RowLayout {
                    visible: draftDialog.toolEvent
                    LabelText { text: I18n.t("工具名称匹配（可选）"); Layout.fillWidth: false }
                    HelpButton {
                        Accessible.name: I18n.t("工具名称匹配（可选）")
                        help: I18n.t("正则表达式，例如 ^(edit|write)$，留空匹配所有工具")
                    }
                }
                SettingsField {
                    id: matcher
                    objectName: "hookDraftTool"
                    visible: draftDialog.toolEvent
                    Layout.fillWidth: true
                }
                RowLayout {
                    Layout.fillWidth: true
                    Layout.topMargin: Theme.space(6)
                    LabelText { text: I18n.t("命令") }
                    SettingsPicker { id: shell; Layout.preferredWidth: Theme.control(144); model: ["Bash", "PowerShell"] }
                }
                ScrollView {
                    Layout.fillWidth: true
                    Layout.preferredHeight: Theme.control(105)
                    clip: true
                    TextArea {
                        id: command
                        objectName: "hookDraftCommand"
                        textFormat: TextEdit.PlainText
                        selectByMouse: true
                        wrapMode: TextEdit.Wrap
                        font.family: Theme.monoFont
                        font.pixelSize: Theme.settingsBodySize(visible)
                        color: Theme.ink
                        padding: Theme.space(12)
                        background: Rectangle {
                            color: Theme.surface
                            radius: Theme.controlRadius
                            border.color: command.activeFocus ? Theme.accent : Theme.line
                        }
                    }
                }
                Caption { id: draftError; objectName: "hookDraftError"; visible: !!text; color: Theme.danger }
            }
        }
    }

    HookDialog {
        id: approvalDialog
        objectName: "hookApprovalDialog"
        title: I18n.t("审核并启用事件钩子")
        actionText: I18n.t("确认启用")
        canSubmit: !!root.pendingHook
        onSubmit: accept()
        onAccepted: root.manage("enable", root.pendingHook)
        onClosed: root.pendingHook = null
        contentItem: ScrollView {
            id: reviewScroll
            contentWidth: availableWidth
            clip: true
            ColumnLayout {
                width: reviewScroll.availableWidth
                spacing: Theme.space(14)
                LabelText {
                    text: I18n.t("启用后会执行以下完整命令。请确认来源、工作区、Shell 和声明脚本均可信。")
                    color: Theme.danger
                }
                Loader {
                    Layout.fillWidth: true
                    active: !!root.pendingHook && approvalDialog.visible
                    sourceComponent: HookDetails { hook: root.pendingHook }
                }
            }
        }
    }
    HookDialog {
        id: confirmDialog
        objectName: "hookConfirmDialog"
        title: root.pendingHook ? I18n.t("删除钩子") : I18n.t("禁用所有工作区的钩子")
        actionText: root.pendingHook ? I18n.t("删除") : I18n.t("全部禁用")
        destructive: true
        onSubmit: accept()
        onAccepted: root.manage(root.pendingHook ? "remove" : "disableAll", root.pendingHook)
        onClosed: root.pendingHook = null
        contentItem: LabelText {
            text: root.pendingHook
                  ? I18n.t("将从配置文件中删除此钩子，无法撤销。") + "\n\n" + root.sourceLabel(root.pendingHook.source) + "  /  " + root.pendingHook.id
                  : I18n.t("所有工作区的钩子都将停用。配置文件会保留，再次启用时需要重新审核。")
        }
    }
}
