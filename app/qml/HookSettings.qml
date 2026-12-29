import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Column {
    id: root
    objectName: "hookSettings"
    width: parent ? parent.width : 0
    spacing: 16
    property var view: ({hooks: [], files: []})
    property var pendingHook: null
    property var pendingSwitch: null
    property string notice: ""

    function timeoutLabel(hook) {
        if (hook && typeof hook.timeout === "number") return String(hook.timeout) + "s"
        if (hook && hook.event === "UserPromptSubmit") return "30s"
        if (hook && hook.event === "SessionEnd") return "1.5s"
        return "60s"
    }

    function refresh() {
        if (typeof backend !== "undefined" && backend.hooksView) {
            const result = backend.hooksView()
            if (result) view = result
        }
    }
    function manage(action, hook, control) {
        if (typeof backend === "undefined" || !backend.manageHook) return
        const source = hook ? String(hook.source || "") : ""
        const identifier = hook ? String(hook.id || "") : ""
        const digest = hook ? String(hook.digest || "") : ""
        const message = backend.manageHook(String(action || ""), source, identifier, digest)
        notice = message || (action === "remove" ? I18n.t("钩子已删除") : I18n.t("钩子设置已更新"))
        if (control && action === "enable" && message) control.checked = false
        refresh()
    }
    function requestEnable(hook, control) {
        pendingHook = hook
        pendingSwitch = control
        approvalDialog.open()
    }
    Component.onCompleted: refresh()

    SectionCard {
        width: parent.width
        ColumnLayout {
            width: parent.width
            spacing: 10
            RowLayout {
                Layout.fillWidth: true
                SettingsIcon { name: "settings" }
                ColumnLayout {
                    Layout.fillWidth: true
                    Text { objectName: "eventHooksTitle"; text: I18n.t("事件钩子"); textFormat: Text.PlainText; color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(15, visible); font.weight: Font.DemiBold }
                    Text { objectName: "eventHooksDescription"; Layout.fillWidth: true; text: I18n.t("在工具调用、回复收尾和会话生命周期中运行你审核过的命令"); textFormat: Text.PlainText; color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11, visible); wrapMode: Text.Wrap }
                }
                ActionButton { objectName: "refreshHooksButton"; glyph: "refresh"; text: I18n.t("刷新钩子"); quiet: true; onClicked: root.refresh() }
                ActionButton { objectName: "disableAllHooksButton"; glyph: "stop"; text: I18n.t("全部禁用"); quiet: true; enabled: true; onClicked: root.manage("disableAll", null) }
            }
            Rectangle { Layout.fillWidth: true; height: 1; color: Theme.line }
            Text { objectName: "eventHooksSafetyLabel"; Layout.fillWidth: true; text: I18n.t("安全提示：模型只能起草或修改停用的钩子。启用前请逐条检查完整命令、脚本和来源，钩子会在你的工作区中执行。"); textFormat: Text.PlainText; color: Theme.danger; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11, visible); wrapMode: Text.Wrap }
            Text { objectName: "hookNotice"; Layout.fillWidth: true; visible: root.notice.length > 0; text: root.notice; textFormat: Text.PlainText; color: Theme.accent; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11, visible); wrapMode: Text.Wrap }
        }
    }

    SectionCard {
        width: parent.width
        visible: root.view.files && root.view.files.length > 0
        ColumnLayout {
            width: parent.width
            Text { text: I18n.t("配置来源"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13, visible); font.weight: Font.DemiBold }
            Repeater {
                model: root.view.files || []
                delegate: RowLayout {
                    required property var modelData
                    Layout.fillWidth: true
                    Text { Layout.fillWidth: true; text: String(modelData.source || ""); textFormat: Text.PlainText; color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11, visible); elide: Text.ElideMiddle }
                    ColumnLayout {
                        Layout.preferredWidth: 260
                        Text { Layout.fillWidth: true; text: String(modelData.path || ""); textFormat: Text.PlainText; color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10, visible); elide: Text.ElideMiddle; visible: !!modelData.path }
                        Text { objectName: "hookSourceError_" + String(modelData.source || ""); Layout.fillWidth: true; text: String(modelData.error || ""); textFormat: Text.PlainText; color: Theme.danger; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10, visible); wrapMode: Text.Wrap; visible: !!modelData.error }
                    }
                    ActionButton { visible: !!modelData.path; glyph: "external-link"; quiet: true; hint: I18n.t("打开配置文件"); onClicked: root.manage("open", modelData) }
                }
            }
        }
    }

    Text { objectName: "hooksEmptyState"; width: parent.width; visible: !root.view.hooks || root.view.hooks.length === 0; text: I18n.t("暂无事件钩子。可以让模型用 umeko_desktop 起草，审核后再启用。"); textFormat: Text.PlainText; color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12, visible); wrapMode: Text.Wrap; horizontalAlignment: Text.AlignHCenter; topPadding: 18; bottomPadding: 18 }

    Repeater {
        model: root.view.hooks || []
        delegate: SectionCard {
            required property var modelData
            width: root.width
            objectName: "hookCard_" + modelData.id
            ColumnLayout {
                width: parent.width
                spacing: 9
                RowLayout {
                    Layout.fillWidth: true; spacing: 8
                    Text { text: String(modelData.id || I18n.t("未命名钩子")); textFormat: Text.PlainText; color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13, visible); font.weight: Font.DemiBold; elide: Text.ElideRight; Layout.fillWidth: true }
                    Text { text: String(modelData.event || ""); textFormat: Text.PlainText; color: Theme.accent; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11, visible) }
                    Text { text: String(modelData.source || ""); textFormat: Text.PlainText; color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10, visible); elide: Text.ElideMiddle; Layout.maximumWidth: 220 }
                    Switch { id: enabledSwitch; objectName: "hookEnabled_" + String(modelData.id || ""); checked: !!modelData.enabled; onToggled: checked ? root.requestEnable(modelData, enabledSwitch) : root.manage("disable", modelData, enabledSwitch) }
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 14
                    Text { text: I18n.t("类型") + "  " + String(modelData.type || "command"); textFormat: Text.PlainText; color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10, visible) }
                    Text { text: I18n.t("Shell") + "  " + String(modelData.shell || "bash"); textFormat: Text.PlainText; color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10, visible) }
                    Text { objectName: "hookTimeout_" + String(modelData.id || ""); text: I18n.t("超时") + "  " + root.timeoutLabel(modelData); textFormat: Text.PlainText; color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10, visible) }
                    Text { Layout.fillWidth: true; text: modelData.lastRun ? (I18n.t("最近运行") + "  " + String(modelData.lastRun.message || modelData.lastRun.status || "")) : ""; textFormat: Text.PlainText; color: modelData.lastRun && ["error", "failed"].includes(modelData.lastRun.status) ? Theme.danger : Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10, visible); elide: Text.ElideRight }
                }
                Text { Layout.fillWidth: true; text: I18n.t("工作区") + "  " + String(modelData.workspace || ""); textFormat: Text.PlainText; color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10, visible); elide: Text.ElideMiddle }
                Text { Layout.fillWidth: true; text: I18n.t("命令"); textFormat: Text.PlainText; color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10, visible) }
                Rectangle { Layout.fillWidth: true; implicitHeight: commandText.implicitHeight + 16; color: Theme.dark ? Qt.rgba(0,0,0,0.22) : Qt.rgba(0,0,0,0.045); radius: 6
                    Text { id: commandText; anchors { left: parent.left; right: parent.right; top: parent.top; margins: 8 } text: String(modelData.command || ""); color: Theme.ink; font.family: Theme.monoFont; font.pixelSize: Theme.font(11, visible); wrapMode: Text.Wrap; textFormat: Text.PlainText }
                }
                Text { Layout.fillWidth: true; visible: !!(modelData.tool || modelData.path || modelData.subagents); text: I18n.t("匹配") + "  " + (modelData.tool ? I18n.t("工具") + ": " + String(modelData.tool) + "  " : "") + (modelData.path ? I18n.t("路径") + ": " + String(modelData.path) + "  " : "") + (modelData.subagents ? I18n.t("包含子智能体") : ""); textFormat: Text.PlainText; color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10, visible); wrapMode: Text.Wrap }
                Text { Layout.fillWidth: true; visible: !!(modelData.scripts && modelData.scripts.length); text: I18n.t("声明脚本") + "  " + (modelData.scripts || []).map(item => String(item)).join("\n"); textFormat: Text.PlainText; color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10, visible); wrapMode: Text.Wrap }
                RowLayout {
                    Layout.fillWidth: true
                    Item { Layout.fillWidth: true }
                    ActionButton { text: I18n.t("打开配置"); glyph: "external-link"; quiet: true; onClicked: root.manage("open", modelData) }
                    ActionButton { objectName: "removeHook_" + String(modelData.id || ""); visible: ["user", "workspace"].includes(modelData.source); text: I18n.t("删除"); glyph: "trash"; destructive: true; quiet: true; onClicked: root.manage("remove", modelData) }
                }
            }
        }
    }

    Dialog {
        id: approvalDialog
        objectName: "hookApprovalDialog"
        modal: true
        focus: true
        width: Math.min(Theme.control(720), root.width - 24)
        height: Math.min(Theme.control(600), Overlay.overlay ? Overlay.overlay.height - 48 : Theme.control(600))
        anchors.centerIn: Overlay.overlay
        title: I18n.t("审核并启用事件钩子")
        standardButtons: Dialog.Cancel | Dialog.Ok
        onAccepted: { if (root.pendingHook) root.manage("enable", root.pendingHook, root.pendingSwitch); root.pendingHook = null; root.pendingSwitch = null }
        onRejected: {
            if (root.pendingSwitch) root.pendingSwitch.checked = false
            root.pendingHook = null
            root.pendingSwitch = null
        }
        contentItem: ColumnLayout {
            spacing: 10
            Text { Layout.fillWidth: true; text: I18n.t("启用后会执行以下完整命令。请确认来源、工作区、Shell 和声明脚本均可信。"); textFormat: Text.PlainText; color: Theme.danger; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11, visible); wrapMode: Text.Wrap }
            ScrollView {
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                ColumnLayout {
                    width: parent.width
                    Text {
                        Layout.fillWidth: true
                        text: root.pendingHook ? [
                            I18n.t("来源") + "  " + root.pendingHook.source + " / " + root.pendingHook.id,
                            I18n.t("工作区") + "  " + root.pendingHook.workspace,
                            I18n.t("事件") + "  " + root.pendingHook.event,
                            I18n.t("Shell") + "  " + root.pendingHook.shell,
                            I18n.t("超时") + "  " + root.timeoutLabel(root.pendingHook),
                            root.pendingHook.tool ? I18n.t("工具") + "  " + root.pendingHook.tool : "",
                            root.pendingHook.path ? I18n.t("路径") + "  " + root.pendingHook.path : "",
                            root.pendingHook.subagents ? I18n.t("包含子智能体") : ""
                        ].filter(Boolean).join("\n") : ""
                        color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10, visible)
                        wrapMode: Text.Wrap; textFormat: Text.PlainText
                    }
                    Rectangle { Layout.fillWidth: true; implicitHeight: approvalCommand.implicitHeight + 16; color: Theme.dark ? Qt.rgba(0,0,0,0.26) : Qt.rgba(0,0,0,0.05); radius: 6
                        Text { id: approvalCommand; anchors { left: parent.left; right: parent.right; top: parent.top; margins: 8 } text: root.pendingHook ? String(root.pendingHook.command || "") + ((root.pendingHook.scripts || []).length ? "\n\n" + I18n.t("声明脚本") + "\n" + (root.pendingHook.scripts || []).map(item => String(item)).join("\n") : "") : ""; color: Theme.ink; font.family: Theme.monoFont; font.pixelSize: Theme.font(11, visible); wrapMode: Text.Wrap; textFormat: Text.PlainText }
                    }
                }
            }
        }
    }
}
