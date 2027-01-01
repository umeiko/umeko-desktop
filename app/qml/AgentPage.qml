import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Column {
    id: root
    // "tools" -> Permissions, context, MCP, Skills & tool catalog (tab 3)
    // "kernel" -> Pi kernel version, npm network, session cache & terminal recovery (tab 4)
    property string section: "tools"
    property bool toolsOpen: false
    property real availableHeight: 600
    signal navigated()
    readonly property bool isTools: section === "tools"
    readonly property bool isKernel: section === "kernel"

    function openFold(foldName) {
        toolsOpen = false
        if (isTools) search.clear()
        if (!foldName) return
        Qt.callLater(() => {
            const container = isTools ? toolsBody : kernelBody
            const kids = container.children || []
            for (let i = 0; i < kids.length; i++) {
                if (kids[i].objectName === foldName && kids[i].expanded !== undefined) {
                    kids[i].expanded = true
                    break
                }
            }
        })
    }

    onVisibleChanged: {
        if (visible) backend.piManagement.scan()
        else toolsOpen = false
    }
    onToolsOpenChanged: navigated()
    spacing: Theme.space(10)

    // --- TOOLS & PERMISSIONS (tab 3) ---
    Column {
        id: toolsBody
        width: parent.width
        visible: root.isTools && !root.toolsOpen
        spacing: Theme.space(10)
        readonly property bool searching: visible && search.text.trim().length > 0
        readonly property string resourceSearchText: searching ? JSON.stringify(backend.agentResources) : ""
        readonly property string extensionSearchText: searching ? JSON.stringify(backend.piManagement.extensions) : ""

        SettingsField {
            id: search
            implicitHeight: Theme.control(36)
            objectName: "piSettingsSearch"
            width: parent.width
            placeholderText: I18n.t("筛选权限、MCP、Skills 与运行配置…")
        }

        SettingsFold {
            objectName: "piFold_runtime"
            width: parent.width
            title: I18n.t("权限、上下文与资源")
            expanded: true
            query: search.text
            searchTerms: I18n.t("权限 询问 全自动 沙箱 sandbox 工作树 上下文 自动压缩 compaction 资源 路径 Skills 提示词 自定义指令 instructions token 回答 上限 运行 ") + [UiSettings.agent.agentDir, UiSettings.agent.instructions, ...(UiSettings.agent.skillPaths || []), ...(UiSettings.agent.extensionPaths || [])].join(" ")
            AgentSettings { width: parent.width; query: search.text }
        }

        SettingsFold {
            objectName: "piFold_extensions"
            width: parent.width
            title: I18n.t("MCP 与扩展工具")
            expanded: true
            query: search.text
            searchTerms: I18n.t("安装 Skills MCP 服务器 builtin extensions 工具 资源 ") + toolsBody.extensionSearchText + toolsBody.resourceSearchText
            SettingsFold {
                objectName: "piFold_mcp"
                width: parent.width
                title: I18n.t("MCP 服务器")
                nested: true
                query: search.text
                searchTerms: I18n.t("builtin:mcp 全局 项目 配置服务器 JSON")
                McpSettings { width: parent.width }
            }
            SettingsFold {
                objectName: "piFold_tools"
                width: parent.width
                title: I18n.t("工具与资源")
                nested: true
                query: search.text
                searchTerms: I18n.t("原生 工具 Skills 提示模板 命令 资源 ") + toolsBody.resourceSearchText
                SectionCard {
                    width: parent.width
                    SettingsAction {
                        objectName: "openToolCatalogButton"
                        text: I18n.t("查看工具与资源")
                        glyph: "layers"
                        enabled: !backend.piManagement.busy && !backend.kernelBusy
                        onClicked: root.toolsOpen = true
                    }
                }
            }
        }

        PluginSessionModels {
            width: parent.width
            visible: profiles.length > 0 && !toolsBody.searching
        }
    }

    // --- TOOL CATALOG SUB-VIEW ---
    Column {
        width: parent.width
        visible: root.isTools && root.toolsOpen
        spacing: 14
        RowLayout {
            width: parent.width
            spacing: 8
            SettingsAction { objectName: "backToPiButton"; text: I18n.t("权限与工具"); glyph: "arrow-left"; quiet: true; onClicked: root.toolsOpen = false }
            Glyph { name: "chevron-right"; width: Theme.icon(13); height: Theme.icon(13) }
            Text { font.family: Theme.fontFamily; text: I18n.t("工具与资源"); color: Theme.ink; font.pixelSize: Theme.settingsBodySize(visible); font.weight: Font.Medium }
            Item { Layout.fillWidth: true }
        }
        ToolCatalog { width: parent.width; height: Math.max(360, root.availableHeight - 64) }
    }

    // --- KERNEL & ADVANCED (tab 4) ---
    Column {
        id: kernelBody
        width: parent.width
        visible: root.isKernel
        spacing: Theme.space(10)

        RowLayout {
            width: parent.width
            spacing: 8
            Text {
                font.family: Theme.fontFamily
                text: "Pi Coding Agent"
                color: Theme.ink
                font.pixelSize: Theme.settingsBodySize(visible)
                font.weight: Font.DemiBold
            }
            Text {
                font.family: Theme.fontFamily
                text: "v" + backend.kernelVersion
                color: Theme.muted
                font.pixelSize: Theme.settingsMetaSize(visible)
            }
            Item { Layout.fillWidth: true }
            SettingsAction { text: "GitHub"; glyph: "external-link"; quiet: true; onClicked: backend.openPiGithub() }
        }

        SettingsFold {
            objectName: "piFold_kernel"
            width: parent.width
            title: I18n.t("内核与连接")
            expanded: true
            searchTerms: I18n.t("版本 更新 version kernel npm 镜像 网络 证书 registry CA npmrc ")
            SettingsFold {
                objectName: "piFold_version"
                width: parent.width
                title: I18n.t("版本与更新")
                nested: true
                expanded: true
                PiVersionCard { width: parent.width }
            }
            SettingsFold {
                objectName: "piFold_npm"
                width: parent.width
                title: I18n.t("npm 与网络")
                nested: true
                PiNpmSettings { width: parent.width }
            }
        }

        SettingsFold {
            objectName: "piFold_sessionCache"
            width: parent.width
            title: I18n.t("会话缓存")
            searchTerms: I18n.t("会话缓存 后台 空闲 内存 session cache memory ")
            SessionCacheSettings { width: parent.width }
        }

        SettingsFold {
            objectName: "piFold_management"
            width: parent.width
            title: I18n.t("管理与恢复")
            searchTerms: I18n.t("终端 terminal 恢复出厂 备份 reset 恢复模式")
            SettingsFold {
                objectName: "piFold_recovery"
                width: parent.width
                title: I18n.t("终端与恢复")
                nested: true
                PiKernelManagement { width: parent.width }
            }
        }
    }
}
