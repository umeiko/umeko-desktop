import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Column {
    id: root
    property string query: ""
    readonly property var resources: visible ? backend.agentResources : ({})
    function sandboxErrorText(state) {
        const error = state.error || ""
        if (!error) return ""
        const english = I18n.language === "en"
        if (error === "git-bash-storage-unwritable") {
            const directory = String(state.errorPath || "")
            return english
                ? "Umeko could not write Git Bash files to “" + directory + "”. It will keep retrying automatically."
                : "Umeko 无法将 Git Bash 文件写入“" + directory + "”。程序会继续自动重试。"
        }
        if (error === "git-bash-archive-missing") {
            return english
                ? "The sandbox Git Bash component is unavailable for this build. Use PowerShell."
                : "当前构建没有可用的沙箱 Git Bash 组件。可以使用 PowerShell。"
        }
        if (error === "git-bash-archive-invalid") {
            return english
                ? "The sandbox Git Bash archive is damaged. Use PowerShell or try again."
                : "沙箱 Git Bash 组件已损坏。可以使用 PowerShell 或重试。"
        }
        if (error === "git-bash-download-failed") {
            return english
                ? "Could not download sandbox Git Bash. Check your network and retry, or use PowerShell."
                : "沙箱 Git Bash 下载失败。请检查网络后重试，或直接使用 PowerShell。"
        }
        const knownErrors = [
            "Windows 沙箱组件缺失。请重新安装完整的 Windows 版本。",
            "未完成管理员级隔离安装。请在 Windows 提示中允许安装，或稍后重试。",
            "无法保存沙箱设置。请检查用户数据目录是否可写，然后重试。",
            "另一个 Agent 正在执行任务。请等任务结束后再开启沙箱。"
        ]
        if (knownErrors.indexOf(error) >= 0) return I18n.t(error)
        return english
            ? "Umeko could not prepare the Windows sandbox. It will keep retrying automatically."
            : "Umeko 暂时无法准备 Windows 沙箱，程序会继续自动重试。"
    }
    spacing: 12
    SectionCard {
        objectName: "toolPermissionSettings"
        width: parent.width
        ColumnLayout {
            id: permissions
            width: parent.width; spacing: 12
            readonly property var sandbox: backend.windowsSandbox.state
            RowLayout {
                Layout.fillWidth: true
                SettingsLabel {
                    text: I18n.t("工具执行权限")
                    font.weight: Font.Medium
                    helpName: "toolPermissionHelp"
                    help: I18n.t("每次询问") + "\n" + I18n.t("每次执行命令、编辑或写入文件前询问；读取和搜索直接执行。切换立即保存并生效。")
                        + "\n\n" + I18n.t("全自动") + "\n" + I18n.t("工具自动执行，仅七类高风险操作需要确认。切换立即保存并生效。")
                }
                SettingsPicker {
                    objectName: "toolPermissionPicker"
                    Layout.preferredWidth: Math.min(Theme.control(172), permissions.width * .52)
                    Layout.minimumWidth: 0
                    Accessible.name: I18n.t("工具执行权限")
                    model: [I18n.t("每次询问"), I18n.t("全自动")]
                    currentIndex: UiSettings.agent.toolPermissionMode === "ask" ? 0 : 1
                    onActivated: index => {
                        if (index !== 0 && index !== 1) return
                        backend.setToolPermissionMode(index === 0 ? "ask" : "auto")
                        currentIndex = Qt.binding(() => UiSettings.agent.toolPermissionMode === "ask" ? 0 : 1)
                    }
                }
            }
            RowLayout {
                Layout.fillWidth: true
                Text {
                    Layout.fillWidth: true
                    text: I18n.t("为智能体自动创建 Git 工作树")
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.settingsBodySize()
                    wrapMode: Text.Wrap
                    color: Theme.settingsInk
                }
                Toggle {
                    objectName: "automaticWorktreesSwitch"
                    Accessible.name: I18n.t("为智能体自动创建 Git 工作树")
                    checked: UiSettings.agent.automaticWorktrees === true
                    onToggled: backend.setAutomaticWorktrees(checked)
                }
            }
            RowLayout {
                visible: permissions.sandbox.supported
                Layout.fillWidth: true; spacing: 12
                ColumnLayout {
                    Layout.fillWidth: true; spacing: 4
                    Text {
                        Layout.fillWidth: true; wrapMode: Text.Wrap
                        font.family: Theme.fontFamily; color: Theme.ink; font.pixelSize: Theme.settingsBodySize(visible)
                        text: I18n.t("Windows 命令沙箱")
                    }
                    Text {
                        objectName: "windowsSandboxLevel"
                        Layout.fillWidth: true; wrapMode: Text.Wrap
                        font.family: Theme.fontFamily; color: Theme.muted; font.pixelSize: Theme.settingsMetaSize(visible)
                        text: I18n.t(permissions.sandbox.level === "elevated" ? "管理员级隔离" : permissions.sandbox.level === "non-elevated" ? "标准用户隔离" : "沙箱已关闭")
                    }
                }
                Toggle {
                    objectName: "windowsSandboxEnabled"
                    checked: permissions.sandbox.enabled
                    enabled: !permissions.sandbox.busy
                    Accessible.name: I18n.t("Windows 命令沙箱")
                    onClicked: {
                        const value = checked
                        checked = Qt.binding(function() { return permissions.sandbox.enabled })
                        backend.windowsSandbox.setEnabled(value)
                    }
                }
            }
            RowLayout {
                visible: permissions.sandbox.supported
                Layout.fillWidth: true; spacing: 12
                Text {
                    Layout.fillWidth: true
                    wrapMode: Text.Wrap
                    font.family: Theme.fontFamily; color: Theme.ink; font.pixelSize: Theme.settingsBodySize(visible)
                    text: I18n.t("允许命令联网")
                }
                Toggle {
                    objectName: "windowsSandboxAllowNetwork"
                    checked: permissions.sandbox.allowNetwork
                    enabled: permissions.sandbox.enabled && !permissions.sandbox.busy
                    Accessible.name: I18n.t("允许命令联网")
                    onClicked: {
                        const value = checked
                        checked = Qt.binding(function() { return permissions.sandbox.allowNetwork })
                        backend.windowsSandbox.setAllowNetwork(value)
                    }
                }
            }
            RowLayout {
                visible: permissions.sandbox.supported && !permissions.sandbox.elevatedReady
                Layout.fillWidth: true; spacing: 12
                Item { Layout.fillWidth: true }
                Text {
                    objectName: "windowsSandboxNetworkHint"
                    Layout.preferredWidth: implicitWidth; Layout.maximumWidth: permissions.width * 0.62
                    wrapMode: Text.Wrap
                    text: permissions.sandbox.enabled && !permissions.sandbox.allowNetwork
                        ? I18n.t("禁止联网需要先安装管理员级隔离") : ""
                    font.family: Theme.fontFamily; color: Theme.muted; font.pixelSize: Theme.settingsMetaSize(visible)
                }
                SettingsAction {
                    objectName: "windowsSandboxSetup"
                    text: I18n.t("安装管理员级隔离")
                    enabled: !permissions.sandbox.busy && !permissions.sandbox.elevatedReady
                    onClicked: backend.windowsSandbox.setup()
                }
            }
            ColumnLayout {
                visible: permissions.sandbox.supported && permissions.sandbox.busy
                Layout.fillWidth: true; spacing: 8
                Text {
                    objectName: "windowsSandboxStatus"
                    Layout.fillWidth: true; wrapMode: Text.Wrap
                    text: permissions.sandbox.preparing
                        ? I18n.t("正在解压 Git Bash…") + " " + Math.round(permissions.sandbox.progress || 0) + "%"
                        : I18n.t("正在准备 Windows 沙箱…")
                    font.family: Theme.fontFamily; color: Theme.muted; font.pixelSize: Theme.settingsMetaSize(visible)
                }
                ProgressBar {
                    objectName: "windowsSandboxProgress"
                    Layout.fillWidth: true
                    visible: permissions.sandbox.preparing
                    from: 0; to: 100; value: permissions.sandbox.progress || 0
                }
            }
            Text {
                objectName: "windowsSandboxError"
                Layout.fillWidth: true; wrapMode: Text.Wrap
                visible: permissions.sandbox.supported && text.length > 0
                font.family: Theme.fontFamily; color: Theme.danger; font.pixelSize: Theme.settingsMetaSize(visible)
                textFormat: Text.PlainText
                text: root.sandboxErrorText(permissions.sandbox)
            }
        }
    }
    SettingsFold { objectName: "piFold_context"; width: parent.width; title: I18n.t("上下文"); nested: true; query: root.query; searchTerms: I18n.t("自动压缩 compaction 重新加载 运行设置 自定义指令 提示词 instructions token 回答 上限")
    SectionCard {
        width: parent.width
        ColumnLayout {
            width: parent.width; spacing: 18
            RowLayout {
                Layout.fillWidth: true
                Text { font.family: Theme.fontFamily; text: I18n.t("上下文与运行配置"); color: Theme.ink; font.pixelSize: Theme.settingsBodySize(visible); font.weight: Font.DemiBold }
                HelpButton { help: I18n.t("默认启用全部 Pi 内置工具、codemode、tool_search 和可直接调用的扩展工具。MCP 与按需扩展工具通过原生发现和调用入口使用，明确隐藏或禁用的配置仍生效。支持原生 Agent 循环、Skills 和 JSONL 会话。工具使用当前用户权限；工作目录并非文件系统沙箱。Pi 主会话模型由供应商设置统一管理；联网扩展按其功能正常访问网络。") }
                Item { Layout.fillWidth: true }
                SettingsAction { objectName: "reloadPiButton"; text: I18n.t("重新加载"); glyph: "refresh"; enabled: !backend.busy && !backend.piManagement.busy; onClicked: backend.refreshAgent() }
            }
            RowLayout {
                Layout.fillWidth: true
                Text { font.family: Theme.fontFamily; text: I18n.t("自动压缩上下文"); color: Theme.ink; font.pixelSize: Theme.settingsBodySize(visible) }
                HelpButton { help: I18n.t("由 Pi 原生设置决定压缩时机和上下文保留。也可点击输入框底部的上下文用量圆环手动压缩，使用当前配置的供应商。") }
                Item { Layout.fillWidth: true }
                Toggle { id: compaction; objectName: "piAutoCompaction"; checked: UiSettings.agent.autoCompaction }
            }
        }
    }
    SectionCard {
        objectName: "piRuntimeSettings"
        width: parent.width
        ColumnLayout {
            width: parent.width; spacing: 16
            RowLayout {
                Text { font.family: Theme.fontFamily; text: I18n.t("运行设置"); color: Theme.ink; font.pixelSize: Theme.settingsBodySize(visible); font.weight: Font.DemiBold }
                HelpButton { help: I18n.t("设置附加到 Pi 原生系统提示词，不替换其编码能力和工具说明。回答上限为每次模型请求的最大 token 数。保存后重新加载生效。") }
                Item { Layout.fillWidth: true }
                Text { font.family: Theme.fontFamily; text: I18n.t("回答上限"); color: Theme.muted; font.pixelSize: Theme.settingsBodySize(visible) }
                SettingsField { id: tokens; Layout.preferredWidth: 100; text: UiSettings.agent.maxTokens; validator: IntValidator { bottom:256; top:32768 } }
            }
            InlineScrollView {
                objectName: "agentInstructionsScroll"; Layout.fillWidth: true; Layout.preferredHeight: 120; clip: true
                TextArea { font.family: Theme.fontFamily; id: instructions; objectName: "agentInstructions"; text: UiSettings.agent.instructions; placeholderText: I18n.t("自定义指令"); color: Theme.ink; placeholderTextColor: Theme.muted; font.pixelSize: Theme.settingsBodySize(visible); wrapMode: TextArea.Wrap; padding: 13; selectByMouse: true
                    background: Rectangle { radius: 8; color: Theme.bg; border.color: Theme.line }
                }
            }

        }
    }
    }
    SettingsFold { objectName: "piFold_paths"; width: parent.width; title: I18n.t("资源路径"); nested: true; query: root.query; searchTerms: I18n.t("Skills 扩展 路径 agentDir 配置目录")
    SectionCard {
        width: parent.width
        ColumnLayout {
            width: parent.width; spacing: 18
            RowLayout {
                Layout.fillWidth: true
                Text { font.family: Theme.fontFamily; text: I18n.t("资源路径"); color: Theme.ink; font.pixelSize: Theme.settingsBodySize(visible); font.weight: Font.DemiBold }
                HelpButton { help: I18n.t("沿用 Pi 的 agent 目录和工作目录下的 .pi 配置，支持原生 Skills、扩展、提示模板、工具和事件钩子。选择工作目录后会加载其配置。扩展的确认、选择和输入窗口会显示在这里；依赖终端自定义组件的界面需在 Pi 终端使用。扩展不能另行注册模型供应商。") }
                Item { Layout.fillWidth: true }
                SettingsAction { text: I18n.t("打开目录"); glyph: "folder"; onClicked: backend.openPiFolder("") }
            }
            Text { font.family: Theme.fontFamily; text: I18n.t("Pi 配置目录"); color: Theme.ink; font.pixelSize: Theme.settingsBodySize(visible) }
            SettingsField { id: agentDir; objectName: "piAgentDir"; Layout.fillWidth: true; text: UiSettings.agent.agentDir; placeholderText: I18n.t("默认 ~/.pi/agent") }
            Repeater {
                model: [{kind:"skills",label:"Skills",items:root.resources.skills || []}]
                ColumnLayout {
                    required property var modelData
                    Layout.fillWidth: true; spacing: 9
                    RowLayout {
                        Layout.fillWidth: true
                        Text { font.family: Theme.fontFamily; text: modelData.label; color: Theme.ink; font.pixelSize: Theme.settingsBodySize(visible) }
                        Text { font.family: Theme.fontFamily; text: modelData.items.length; color: Theme.muted; font.pixelSize: Theme.settingsMetaSize(visible) }
                        Item { Layout.fillWidth: true }
                        SettingsAction { text: I18n.t("打开文件夹"); quiet: true; onClicked: backend.openPiFolder(modelData.kind) }
                    }
                    Repeater {
                        model: modelData.items
                        RowLayout {
                            required property var modelData
                            Layout.fillWidth: true
                            Text { font.family: Theme.fontFamily; text: modelData.name; color: Theme.ink; font.pixelSize: Theme.settingsBodySize(visible); Layout.preferredWidth: 160; elide: Text.ElideRight }
                            Text { font.family: Theme.fontFamily; text: modelData.path; color: Theme.muted; font.pixelSize: Theme.settingsMetaSize(visible); Layout.fillWidth: true; elide: Text.ElideMiddle }
                        }
                    }
                }
            }
            Text { font.family: Theme.fontFamily; text: I18n.t("额外 Skills 路径"); color: Theme.ink; font.pixelSize: Theme.settingsBodySize(visible) }
            SettingsField { id: skillPaths; Layout.fillWidth: true; text: UiSettings.agent.skillPaths.join(";"); placeholderText: I18n.t("多个路径用分号分隔") }
            Text { font.family: Theme.fontFamily; text: I18n.t("额外扩展路径"); color: Theme.ink; font.pixelSize: Theme.settingsBodySize(visible) }
            SettingsField { id: extensionPaths; Layout.fillWidth: true; text: UiSettings.agent.extensionPaths.join(";"); placeholderText: I18n.t("多个路径用分号分隔") }
            Repeater {
                model: root.resources.diagnostics || []
                Text { font.family: Theme.fontFamily; required property var modelData; Layout.fillWidth: true; text: modelData.message || ""; color: Theme.danger; font.pixelSize: Theme.settingsMetaSize(visible); wrapMode: Text.Wrap }
            }
        }
    }
    }
    SettingsAction { objectName: "saveAgentButton"; anchors.right: parent.right; text: I18n.t("保存设置"); primary: true; onClicked: backend.saveAgent(JSON.stringify({maxTokens:Number(tokens.text),instructions:instructions.text,autoCompaction:compaction.checked,agentDir:agentDir.text,skillPaths:skillPaths.text.split(";"),extensionPaths:extensionPaths.text.split(";")})) }
}
