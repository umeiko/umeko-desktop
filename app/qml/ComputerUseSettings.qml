import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Column {
    id: root
    objectName: "computerUseSettings"
    spacing: Theme.space(6)
    readonly property var manager: backend.localCapabilities
    readonly property var asset: manager.displayAssets.find(row => row.id === "umeko-cua")
    readonly property bool ready: !!asset && ["installed", "bundled"].includes(asset.state) && !!asset.paths?.entry
    readonly property bool checking: !asset && !manager.rows.length && manager.busy
    readonly property bool unsupported: asset?.state === "unsupported"
    readonly property bool available: !unsupported && !!asset?.source
    readonly property bool allowed: backend.desktopSettings.computerUseEnabled !== false
    readonly property bool operating: ["umeko-cua", "computer-use"].includes(manager.activeAsset)
    readonly property bool installing: ["umeko-cua", "computer-use"].some(
        key => manager.downloads.active === key || manager.downloads.queued.includes(key))
    readonly property bool verifying: operating && manager.activeOperation === "verify"
    property bool requested: false
    Connections {
        target: root.manager
        function onChanged() {
            if (root.manager.activeAsset && !root.operating) root.requested = false
        }
    }
    Component.onCompleted: manager.ensureRefreshed()

    component LabelText: Text {
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        textFormat: Text.PlainText
        font.family: Theme.fontFamily
        font.pixelSize: Theme.settingsMetaSize()
        color: Theme.muted
        wrapMode: Text.Wrap
    }
    component Title: LabelText {
        Layout.fillWidth: false
        font.pixelSize: Theme.settingsBodySize()
        font.weight: Font.Medium
        color: Theme.ink
    }

    SectionCard {
        width: parent.width
        ColumnLayout {
            width: parent.width
            spacing: Theme.space(14)
            RowLayout {
                spacing: 4
                Title { font.pixelSize: Theme.settingsBodySize(); font.weight: Font.DemiBold; text: "Umeko CUA" + (root.asset?.version ? "  ·  " + root.asset.version : "") }
                HelpButton {
                    id: installHelp
                    objectName: "cuaInstallHint"
                    visible: !root.ready && !root.checking && !root.installing && !root.unsupported
                    Accessible.name: "Umeko CUA"
                    help: !root.asset && !!root.manager.error ? I18n.t(root.manager.error)
                        : !root.available ? I18n.t("当前客户端未包含适用于本机的 CUA 安装包，请使用包含该组件的版本。")
                        : root.asset?.state === "incomplete" ? I18n.t("CUA 组件不完整，请重新安装。")
                        : root.asset?.source?.url?.startsWith("https:") ? I18n.t("可重新下载 CUA，或在「管理组件」中恢复随附版本。")
                        : I18n.t("使用前请安装 CUA 组件。安装包已随客户端提供，无需联网下载。")
                }
                Item { Layout.fillWidth: true }
                LabelText {
                    objectName: "cuaStatus"
                    Layout.fillWidth: false
                    color: root.ready ? Theme.accent : Theme.muted
                    text: root.checking ? I18n.t("正在检查 CUA 组件…")
                        : root.verifying ? I18n.t("正在校验 CUA…")
                        : root.installing ? I18n.t("正在安装 CUA…")
                        : root.ready ? I18n.t("已安装")
                        : root.unsupported ? I18n.t("当前平台不支持")
                        : root.asset?.state === "incomplete" ? I18n.t("需要修复")
                        : I18n.t("未安装")
                }
            }
            LabelText {
                visible: installHelp.visible && (!root.available || root.asset?.state === "incomplete")
                text: installHelp.help
                color: Theme.danger
            }
            LabelText {
                visible: !root.manager.busy && ((root.requested && !!root.manager.error)
                    || !!root.manager.downloads.failed["computer-use"] || !!root.manager.downloads.failed["umeko-cua"])
                color: Theme.danger
                text: I18n.t("安装或校验失败，请打开组件管理查看详情。")
            }
            Flow {
                Layout.alignment: Qt.AlignRight
                Layout.maximumWidth: root.width
                spacing: 8
                SettingsAction {
                    objectName: "cuaInstall"
                    primary: true
                    visible: !root.ready && root.available
                    text: I18n.t("安装 CUA")
                    enabled: !root.manager.busy && !root.installing
                    onClicked: {
                        root.requested = true
                        root.manager.perform("download", "computer-use", "")
                    }
                }
                SettingsAction {
                    objectName: "cuaVerify"
                    text: I18n.t("校验")
                    visible: root.ready && !!root.asset?.canVerify
                    enabled: !root.manager.busy
                    onClicked: {
                        root.requested = true
                        root.manager.perform("verify", "umeko-cua", "")
                    }
                }
                SettingsAction {
                    objectName: "cuaRefresh"
                    visible: !root.available && !root.ready && !root.checking
                    enabled: !root.manager.busy
                    text: I18n.t("重新检查")
                    onClicked: root.manager.refresh()
                }
                SettingsAction {
                    objectName: "cuaManage"
                    quiet: true
                    text: I18n.t("管理组件")
                    hint: I18n.t("在本地能力管理中检查 CUA 更新")
                    onClicked: root.Window.window.openLocalCapabilities("computer-use")
                }
            }
        }
    }
    Loader {
        width: parent.width
        active: Qt.platform.os === "osx"
        visible: active
        source: active ? Qt.resolvedUrl("MacComputerUsePermissions.qml") : ""
    }
    SectionCard {
        objectName: "computerAccess"
        width: parent.width
        ColumnLayout {
            width: parent.width
            spacing: 10
            RowLayout {
                Title { text: I18n.t("在新建的本机对话中启用") }
                HelpButton {
                    objectName: "cuaScopeHelp"
                    help: I18n.t("不适用于远程工作区、外部 Pi 或沙箱会话。")
                        + (Qt.platform.os === "linux" ? "\n" + I18n.t("X11 整屏操作需要 GTK 3 和 XTest。Wayland 仅支持无障碍控件。") : "")
                }
                Item { Layout.fillWidth: true }
                Toggle {
                    objectName: "cuaEnabled"
                    Accessible.name: I18n.t("在新建的本机对话中启用")
                    enabled: root.ready
                    checked: root.ready && root.allowed
                    onClicked: {
                        const value = checked
                        checked = Qt.binding(() => root.ready && root.allowed)
                        backend.saveDesktopSettings(JSON.stringify({computerUseEnabled: value}))
                    }
                }
            }
            RowLayout {
                Title { text: I18n.t("默认同意电脑控制") }
                HelpButton {
                    objectName: "cuaApprovalHelp"
                    help: I18n.t("开启后，本机对话和 ACP 会话可直接截图、点击和输入，截图和文字可能发送给模型。关闭时，每个会话首次操作需确认。")
                        + "\n" + I18n.t("操作时可点「停止」撤销本次授权。")
                }
                Item { Layout.fillWidth: true }
                Toggle {
                    objectName: "cuaAutoApprove"
                    Accessible.name: I18n.t("默认同意电脑控制")
                    enabled: root.ready && root.allowed
                    checked: backend.desktopSettings.computerUseAutoApprove === true
                    onClicked: {
                        const value = checked
                        checked = Qt.binding(() => backend.desktopSettings.computerUseAutoApprove === true)
                        backend.saveDesktopSettings(JSON.stringify({computerUseAutoApprove: value}))
                    }
                }
            }
        }
    }
    SectionCard {
        id: browser
        objectName: "browserUseSettings"
        width: parent.width
        readonly property bool allowed: backend.desktopSettings.browserUseEnabled !== false
        readonly property bool readOnly: backend.desktopSettings.browserUseReadOnly === true
        ColumnLayout {
            width: parent.width
            spacing: 10
            RowLayout {
                spacing: 4
                Title { font.pixelSize: Theme.settingsBodySize(); font.weight: Font.DemiBold; text: I18n.t("浏览器操纵") }
                HelpButton {
                    objectName: "browserScopeHelp"
                    help: I18n.t("仅控制 Umeko 内置浏览器，无需安装 CUA 或授予系统权限。")
                        + "\n" + I18n.t("每个会话有独立的标签页。切换会话后，网页操作会在后台继续。")
                        + "\n" + I18n.t("每个会话只需授权一次，重启后仍有效。网页内容可能发送给模型。关闭此功能会撤销所有会话的网页授权。")
                }
                Item { Layout.fillWidth: true }
                LabelText {
                    objectName: "browserUseStatus"
                    Layout.fillWidth: false
                    color: browser.allowed && backend.webviewAvailable ? Theme.accent : Theme.muted
                    text: !browser.allowed ? I18n.t("已关闭")
                        : !backend.webviewAvailable ? I18n.t("未就绪")
                        : browser.readOnly ? I18n.t("只读") : I18n.t("已启用")
                }
                Toggle {
                    objectName: "browserUseEnabled"
                    Accessible.name: I18n.t("浏览器操纵")
                    checked: browser.allowed
                    onClicked: {
                        const value = checked
                        checked = Qt.binding(() => browser.allowed)
                        backend.saveDesktopSettings(JSON.stringify({browserUseEnabled: value}))
                    }
                }
            }
            LabelText {
                objectName: "browserUseHint"
                visible: browser.allowed && (backend.desktopSettings.webDisplay === "external" || !backend.webviewAvailable)
                text: backend.desktopSettings.webDisplay === "external"
                    ? I18n.t("请在「常规」中将「网页打开方式」改为内置网页预览，并重启 Umeko。")
                    : I18n.t("网页预览组件尚未安装或无法加载")
            }
            Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.line }
            RowLayout {
                Title { text: I18n.t("只读模式") }
                HelpButton {
                    objectName: "browserReadOnlyHelp"
                    help: browser.readOnly ? I18n.t("只读时可浏览和滚动，不能操作控件或开启网页诊断。")
                        : I18n.t("会话授权后可点击、填写、选择和按键。网页诊断按需采集，本轮结束自动清空。")
                }
                Item { Layout.fillWidth: true }
                Toggle {
                    objectName: "browserUseReadOnly"
                    Accessible.name: I18n.t("只读模式")
                    enabled: browser.allowed
                    checked: browser.readOnly
                    onClicked: {
                        const value = checked
                        checked = Qt.binding(() => browser.readOnly)
                        backend.saveDesktopSettings(JSON.stringify({browserUseReadOnly: value}))
                    }
                }
            }
        }
    }
}
