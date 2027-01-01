import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Popup {
    id: root
    required property var field
    readonly property var info: field.details
    readonly property var discovery: field.discovery
    readonly property string pid: field.providerId
    readonly property string upstream: field.modelName.trim()
    readonly property var reported: info.reported || ({})
    readonly property var actual: info.actual || ({})
    readonly property double date: Math.max(info.reportedAt || 0, info.observedAt || 0, info.verifiedAt || 0)
    property int budget: 8192
    property bool confirm: false
    objectName: "contextProbePopup"
    parent: Overlay.overlay
    anchors.centerIn: parent
    width: Math.min(Theme.control(516), parent ? parent.width - 36 : 516)
    padding: Theme.control(22)
    modal: true
    focus: true
    background: Rectangle { color: Theme.surface; border.color: Theme.line; radius: 16 }
    Overlay.modal: Rectangle { color: "#55000000" }
    function describe(values) {
        const parts = []
        if (values.window) parts.push(I18n.t("总窗口 %1").arg(values.window))
        if (values.input) parts.push(I18n.t("最大输入 %1").arg(values.input))
        return parts.join("  ·  ")
    }
    function statusText() {
        switch (info.status) {
        case "running": return I18n.t("正在探测，可随时取消。")
        case "busy": return I18n.t("当前有任务正在运行，请稍后重试。")
        case "timeout": return I18n.t("探测超时，已保留原值。")
        case "unknown": return I18n.t("接口未提供上限，已保留原值。")
        case "failed": return I18n.t("查询失败，请检查连接、鉴权和模型 ID。已保留原值。")
        case "saveFailed": return I18n.t("保存失败，已保留原值。")
        case "uncertain": return I18n.t("首尾标记或用量不符，输入可能被截断。")
        case "uncounted": return I18n.t("接口未提供输入用量，无法验证。")
        case "cancelled": return I18n.t("已取消，已保留原值。")
        case "clear": return I18n.t("探测记录已清除。")
        default: return ""
        }
    }
    component LabelText: Text {
        color: Theme.muted
        font.family: Theme.fontFamily
        font.pixelSize: Theme.settingsBodySize()
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
        Layout.fillWidth: true
    }
    contentItem: ColumnLayout {
        spacing: Theme.control(12)
        RowLayout {
            LabelText {
                text: I18n.t("上下文长度探测")
                font.bold: true
                font.pixelSize: Theme.settingsTitleSize()
                color: Theme.ink
            }
            SettingsAction { glyph: "x"; quiet: true; hint: I18n.t("关闭"); onClicked: root.close() }
        }
        LabelText { text: root.upstream; maximumLineCount: 2; elide: Text.ElideMiddle }
        Rectangle {
            Layout.fillWidth: true
            implicitHeight: summary.implicitHeight + Theme.control(28)
            radius: 10
            color: Theme.accentBg
            ColumnLayout {
                id: summary
                anchors.fill: parent
                anchors.margins: Theme.control(14)
                spacing: 6
                LabelText {
                    text: (field.automatic ? I18n.t("自动") : I18n.t("手动设置")) + "  ·  "
                        + (field.automatic ? field.automaticTokens : field.customText) + " tokens"
                    color: Theme.ink
                    font.bold: true
                    font.pixelSize: Theme.settingsBodySize()
                }
                LabelText {
                    visible: !!root.date || !root.info.limit
                    text: root.date ? I18n.t("更新于 %1").arg(Qt.formatDateTime(new Date(root.date * 1000), "yyyy-MM-dd hh:mm")) : field.source
                }
                LabelText {
                    visible: !!root.describe(root.reported)
                    text: (root.info.source === "instance" ? I18n.t("运行中实例") : I18n.t("供应商上报")) + "    " + root.describe(root.reported)
                }
                LabelText {
                    visible: !!root.describe(root.actual)
                    text: I18n.t("实际限制") + "    " + root.describe(root.actual)
                }
                LabelText {
                    visible: !!root.info.verified
                    text: I18n.t("已验证至少可输入 %1 tokens").arg(root.info.verified || 0)
                }
                LabelText {
                    visible: !root.info.limit
                    text: I18n.t("上限未知，估算和实测下界仅供参考。")
                }
            }
        }
        LabelText {
            visible: field.exceeds || !!root.info.conflict
            color: Theme.danger
            text: field.exceeds ? I18n.t("手填值超过探测上限，仍将保留你的设置。")
                                : I18n.t("多次结果不一致，自动模式保留较低限制。")
        }
        LabelText {
            objectName: "contextProbeStatus"
            visible: text.length > 0
            text: root.statusText()
            color: Theme.ink
        }
        RowLayout {
            Layout.fillWidth: true
            SettingsAction {
                objectName: "contextProbeRefresh"
                text: I18n.t("重新探测")
                enabled: !root.info.busy
                onClicked: { root.confirm = false; root.discovery.refresh(root.pid, root.upstream) }
            }
            SettingsAction {
                visible: !field.automatic
                text: I18n.t("恢复自动")
                quiet: true
                onClicked: { field.edited(field.automaticTokens.toString(), true); root.close() }
            }
            Item { Layout.fillWidth: true }
            SettingsAction {
                text: I18n.t("清除记录")
                quiet: true
                enabled: !root.info.busy && (!!root.info.limit || !!root.info.verified)
                onClicked: { root.confirm = false; root.discovery.clear(root.pid, root.upstream) }
            }
        }
        Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.line }
        LabelText { text: I18n.t("深度探测"); font.bold: true; color: Theme.ink; font.pixelSize: Theme.settingsBodySize() }
        LabelText {
            text: I18n.t("重新探测只查询模型资料。深度探测会发送一次合成文本，不含聊天记录和工具，可能产生费用。")
        }
        RowLayout {
            spacing: 6
            Repeater {
                model: [8192, 32768, 131072, 524288, 1048576]
                SettingsAction {
                    required property int modelData
                    Layout.fillWidth: true
                    Layout.preferredWidth: 1
                    text: modelData === 1048576 ? "1M" : (modelData / 1024) + "K"
                    primary: modelData === root.budget
                    enabled: !root.info.busy
                    onClicked: { root.confirm = false; root.budget = modelData }
                }
            }
        }
        LabelText {
            visible: root.confirm
            text: I18n.t("预计输入约 %1 tokens，输出最多请求 64 tokens。实际用量和费用以供应商为准。").arg(root.budget)
        }
        RowLayout {
            Item { Layout.fillWidth: true }
            SettingsAction {
                visible: root.confirm || root.info.busy
                objectName: "contextProbeCancel"
                text: I18n.t("取消")
                quiet: true
                onClicked: {
                    if (root.info.busy) root.discovery.cancel(root.pid, root.upstream)
                    root.confirm = false
                }
            }
            SettingsAction {
                visible: !root.info.busy
                objectName: "contextProbeStart"
                primary: true
                text: root.confirm ? I18n.t("确认发送") : I18n.t("开始实测")
                onClicked: {
                    if (root.confirm) root.discovery.probe(root.pid, root.upstream, root.budget)
                    root.confirm = !root.confirm
                }
            }
        }
    }
}
