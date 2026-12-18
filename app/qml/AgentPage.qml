import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Column {
    id: root
    property bool piOpen: false
    property bool toolsOpen: false
    property bool pluginsOpen: false
    property bool desktopOpen: false
    property bool databaseOpen: false
    property bool requestHeadersOpen: false
    property real availableHeight: 600
    signal navigated()
    function openPlugins(identifier, importZip) { piOpen = false; desktopOpen = false; databaseOpen = false; pluginsOpen = true; if(identifier)pluginManager.selectedId=identifier; if(importZip)Qt.callLater(()=>pluginManager.openImport()) }
    function openDatabaseSettings() { piOpen = false; pluginsOpen = false; desktopOpen = false; databaseOpen = true }
    spacing: 18
    onPiOpenChanged: { if (!piOpen) toolsOpen = false; else { pluginsOpen = false; desktopOpen = false; databaseOpen = false; backend.piManagement.scan() }; navigated() }
    onToolsOpenChanged: navigated()
    onPluginsOpenChanged: navigated()
    onDesktopOpenChanged: { requestHeadersOpen = false; if (desktopOpen) { piOpen = false; pluginsOpen = false; databaseOpen = false }; navigated() }
    onDatabaseOpenChanged: { requestHeadersOpen = false; if (databaseOpen) { piOpen = false; pluginsOpen = false; desktopOpen = false }; navigated() }
    onRequestHeadersOpenChanged: navigated()
    onVisibleChanged: if (!visible) { piOpen = false; pluginsOpen = false; desktopOpen = false; databaseOpen = false }
    Button {
        id: piCard
        objectName: "openPiSettingsButton"
        width: parent.width; implicitHeight: Theme.control(96); visible: !root.piOpen && !root.pluginsOpen && !root.desktopOpen && !root.databaseOpen
        padding: 20; hoverEnabled: true
        Accessible.name: I18n.t("配置 Pi Coding Agent")
        HoverHandler { cursorShape: Qt.PointingHandCursor }
        background: Rectangle { radius: 12; color: piCard.hovered ? Theme.hover : Theme.surface; border.color: piCard.activeFocus ? Theme.accent : Theme.line }
        contentItem: Item {
            Rectangle {
                id: piIcon
                width: Theme.icon(48); height: Theme.icon(48); radius: 10; color: Theme.accentBg
                anchors.left: parent.left; anchors.verticalCenter: parent.verticalCenter
                Image { anchors.fill: parent; source: "../icons/pi.svg"; sourceSize: Qt.size(96,96) }
            }
            Column {
                anchors.left: piIcon.right; anchors.leftMargin: 16
                anchors.right: piAction.left; anchors.rightMargin: 24
                anchors.verticalCenter: parent.verticalCenter; spacing: 7
                Row { spacing: 10
                    Text { font.family: Theme.fontFamily; text: "Pi Coding Agent"; color: Theme.ink; font.pixelSize: Theme.font(16, visible); font.weight: Font.DemiBold }
                    Text { font.family: Theme.fontFamily; text: "v" + backend.kernelVersion; color: Theme.muted; font.pixelSize: Theme.font(11, visible); anchors.verticalCenter: parent.verticalCenter }
                }
                Text { font.family: Theme.fontFamily; width: parent.width; text: I18n.t("能力、扩展、MCP 与运行配置"); color: Theme.muted; font.pixelSize: Theme.font(12, visible); elide: Text.ElideRight }
            }
            Row {
                id: piAction; spacing: 7
                anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                Text { font.family: Theme.fontFamily; text: I18n.t("配置"); color: Theme.accent; font.pixelSize: Theme.font(12, visible) }
                Glyph { name: "chevron-right"; width: Theme.icon(14); height: Theme.icon(14); anchors.verticalCenter: parent.verticalCenter }
            }
        }
        onClicked: root.piOpen = true
    }
    Button {
        id: pluginsCard
        objectName: "openDesktopPluginsButton"
        width: parent.width; implicitHeight: Theme.control(72); visible: !root.piOpen && !root.pluginsOpen && !root.desktopOpen && !root.databaseOpen
        padding: 20; hoverEnabled: true
        Accessible.name: I18n.t("Widgets")
        HoverHandler { cursorShape: Qt.PointingHandCursor }
        background: Rectangle { radius: 12; color: pluginsCard.hovered ? Theme.hover : Theme.surface; border.color: pluginsCard.activeFocus ? Theme.accent : Theme.line }
        contentItem: RowLayout {
            spacing: 16
            Item {
                Layout.preferredWidth: Theme.icon(48); Layout.preferredHeight: Theme.icon(40)
                Rectangle {
                    anchors.centerIn: parent; width: Theme.icon(38); height: width; radius: width * .3
                    color: Theme.lineIcons ? Theme.accentBg : "transparent"
                    StyledIcon {
                        objectName: "pluginManagerArtwork"
                        anchors.centerIn: parent
                        assetName: "widget-manager"
                        width: useColor ? parent.width : Math.round(parent.width * .58)
                        height: width
                        tint: Theme.accent
                    }
                }
            }
            Text { font.family: Theme.fontFamily; text: I18n.t("Widgets"); color: Theme.ink; font.pixelSize: Theme.font(16, visible); font.weight: Font.DemiBold; Layout.fillWidth: true }
            Glyph { name: "chevron-right"; Layout.preferredWidth: Theme.icon(16); Layout.preferredHeight: Theme.icon(16); color: Theme.muted }
        }
        onClicked: root.openPlugins()
    }
    Button {
        id: desktopCard
        objectName: "openUmekoDesktopSettingsButton"
        width: parent.width; implicitHeight: Theme.control(72); visible: !root.piOpen && !root.pluginsOpen && !root.desktopOpen && !root.databaseOpen
        padding: 20; hoverEnabled: true
        Accessible.name: "Umeko Desktop"
        HoverHandler { cursorShape: Qt.PointingHandCursor }
        background: Rectangle { radius: 12; color: desktopCard.hovered ? Theme.hover : Theme.surface; border.color: desktopCard.activeFocus ? Theme.accent : Theme.line }
        contentItem: RowLayout {
            spacing: 16
            Item {
                Layout.preferredWidth: Theme.icon(48); Layout.preferredHeight: Theme.icon(40)
                CharacterArt {
                    objectName: "umekoDesktopSettingsArtwork"
                    anchors.centerIn: parent; width: Theme.icon(42); height: width
                    fallbackSource: "../icons/app.png"
                    artwork: Character.personalityEnabled ? fallbackSource : Character.asset("avatarSmile", fallbackSource)
                    sourceSize: Qt.size(256,256)
                    fillMode: Image.PreserveAspectFit; mipmap: true
                }
            }
            Text { font.family: Theme.fontFamily; text: "Umeko Desktop"; color: Theme.ink; font.pixelSize: Theme.font(16); font.weight: Font.DemiBold; Layout.fillWidth: true }
            Glyph { name: "chevron-right"; width: Theme.icon(16); height: Theme.icon(16); color: Theme.muted }
        }
        onClicked: root.desktopOpen = true
    }
    Button {
        id: databaseCard
        objectName: "openDatabaseSettingsButton"
        width: parent.width; implicitHeight: Theme.control(72); visible: !root.piOpen && !root.pluginsOpen && !root.desktopOpen && !root.databaseOpen
        padding: 20; hoverEnabled: true
        Accessible.name: I18n.t("Database")
        HoverHandler { cursorShape: Qt.PointingHandCursor }
        background: Rectangle { radius: 12; color: databaseCard.hovered ? Theme.hover : Theme.surface; border.color: databaseCard.activeFocus ? Theme.accent : Theme.line }
        contentItem: RowLayout {
            spacing: 16
            Item { Layout.preferredWidth: Theme.icon(48); Layout.preferredHeight: Theme.icon(40)
                WidgetIcon { anchors.centerIn: parent; plugin: ({builtin:true,id:"database",name:"Database"}); color: Theme.accent; width: Theme.icon(30); height: width }
            }
            ColumnLayout { Layout.fillWidth: true; spacing: 4
                Text { text: I18n.t("Database"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(16); font.weight: Font.DemiBold }
                Text { Layout.fillWidth: true; text: backend.database?.supported === false ? I18n.t("仅支持 Windows x64") : backend.database?.installed ? (backend.database.defaultEnabled ? I18n.t("已启用 · 全局 %1 / 项目 %2 个数据源").arg(backend.database.globalSourceCount || 0).arg(backend.database.projectSourceCount || 0) : I18n.t("已安装 · 默认关闭")) : I18n.t("本地数据引擎与表格问答"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); elide: Text.ElideRight }
            }
            Glyph { name: "chevron-right"; Layout.preferredWidth: Theme.icon(16); Layout.preferredHeight: Theme.icon(16); color: Theme.muted }
        }
        onClicked: root.openDatabaseSettings()
    }
    PluginSessionModels {
        width: parent.width; visible: profiles.length > 0 && !root.piOpen && !root.pluginsOpen && !root.desktopOpen && !root.databaseOpen
    }
    Column {
        width: parent.width; visible: root.desktopOpen && !root.requestHeadersOpen; spacing: 14
        RowLayout {
            width: parent.width; spacing: 8
            ActionButton { objectName: "backFromUmekoDesktopButton"; text: "Agent"; glyph: "arrow-left"; quiet: true; onClicked: root.desktopOpen = false }
            Glyph { name: "chevron-right"; width: Theme.icon(13); height: Theme.icon(13) }
            Text { font.family: Theme.fontFamily; text: "Umeko Desktop"; color: Theme.ink; font.pixelSize: Theme.font(14); font.weight: Font.Medium }
            Item { Layout.fillWidth: true }
        }
        DesktopSettings { width: parent.width; onRequestHeadersRequested: root.requestHeadersOpen = true }
    }
    Column {
        objectName: "databaseSettingsPage"
        width: parent.width; visible: root.databaseOpen; spacing: 14
        RowLayout { width: parent.width; spacing: 8
            ActionButton { objectName: "backFromDatabaseButton"; text: "Agent"; glyph: "arrow-left"; quiet: true; onClicked: root.databaseOpen = false }
            Glyph { name: "chevron-right"; width: Theme.icon(13); height: Theme.icon(13) }
            Text { text: I18n.t("Database"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(14); font.weight: Font.Medium }
            Item { Layout.fillWidth: true }
        }
        Loader { width: parent.width; active: root.databaseOpen; source: active ? "DatabaseSettings.qml" : "" }
    }
    Column {
        objectName: "customRequestsPage"
        width: parent.width; visible: root.desktopOpen && root.requestHeadersOpen; spacing: 14
        RowLayout {
            width: parent.width; spacing: 8
            ActionButton { objectName: "backFromRequestHeaders"; text: "Umeko Desktop"; glyph: "arrow-left"; quiet: true; onClicked: root.requestHeadersOpen = false }
            Glyph { name: "chevron-right"; width: Theme.icon(13); height: Theme.icon(13) }
            Text { Layout.fillWidth: true; text: I18n.t("自定义请求"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(14); font.weight: Font.Medium; elide: Text.ElideRight }
        }
        RequestHeadersSettings { width: parent.width }
    }
    Column {
        width: parent.width; visible: root.pluginsOpen; spacing: 14
        RowLayout {
            id: widgetBreadcrumb
            width: parent.width; spacing: 8
            ActionButton { objectName: "backFromDesktopPluginsButton"; text: "Agent"; glyph: "arrow-left"; quiet: true; onClicked: root.pluginsOpen = false }
            Glyph { name: "chevron-right"; width: Theme.icon(13); height: Theme.icon(13) }
            Text { font.family: Theme.fontFamily; text: I18n.t("Widgets"); color: Theme.ink; font.pixelSize: Theme.font(14, visible); font.weight: Font.Medium }
            Item { Layout.fillWidth: true }
        }
        DesktopPluginsPage {
            id: pluginManager
            width: parent.width
            height: Math.max(0, root.availableHeight - widgetBreadcrumb.height - parent.spacing)
        }
    }
    Column {
        id: piSettingsBody
        width: parent.width; visible: root.piOpen && !root.toolsOpen; spacing: 18
        // The settings page is preloaded. Only marshal the catalog when the
        // visible Pi page is actually searching it.
        readonly property bool searching: visible && search.text.trim().length > 0
        readonly property string resourceSearchText: searching ? JSON.stringify(backend.agentResources) : ""
        readonly property string extensionSearchText: searching ? JSON.stringify(backend.piManagement.extensions) : ""
        RowLayout { width: parent.width; spacing: 8
            ActionButton { objectName: "backToAgentButton"; text: "Agent"; glyph: "arrow-left"; quiet: true; onClicked: root.piOpen = false }
            Glyph { name: "chevron-right"; width: Theme.icon(13); height: Theme.icon(13) }
            Text { font.family: Theme.fontFamily; text: I18n.t("Pi 配置"); color: Theme.ink; font.pixelSize: Theme.font(14, visible); font.weight: Font.Medium }
            Item { Layout.fillWidth: true }
            ActionButton { text: "GitHub"; glyph: "external-link"; quiet: true; onClicked: backend.openPiGithub() }
        }
        InputField { id: search; objectName: "piSettingsSearch"; width: parent.width; placeholderText: I18n.t("搜索 Pi 配置、工具、扩展…") }
        SettingsFold {
            objectName: "piFold_kernel"; width: parent.width; title: I18n.t("内核与连接"); expanded: true; query: search.text
            searchTerms: I18n.t("版本 更新 version kernel npm 镜像 网络 证书 registry CA npmrc ") + JSON.stringify(backend.piManagement.npmConfig)
            SettingsFold { objectName: "piFold_version"; width: parent.width; title: I18n.t("版本与更新"); nested: true; expanded: true; query: search.text; searchTerms: I18n.t("version kernel 内核 升级"); PiVersionCard { width: parent.width } }
            SettingsFold { objectName: "piFold_npm"; width: parent.width; title: I18n.t("npm 与网络"); nested: true; query: search.text; searchTerms: I18n.t("镜像 源 证书 registry CA npmrc 连接 ") + JSON.stringify(backend.piManagement.npmConfig); PiNpmSettings { width: parent.width } }
        }
        SettingsFold {
            objectName: "piFold_extensions"; width: parent.width; title: I18n.t("扩展与工具"); query: search.text
            searchTerms: I18n.t("安装 Skills MCP 服务器 builtin extensions 工具 资源 ") + piSettingsBody.extensionSearchText + piSettingsBody.resourceSearchText
            SettingsFold { objectName: "piFold_mcp"; width: parent.width; title: I18n.t("MCP 服务器"); nested: true; query: search.text; searchTerms: I18n.t("builtin:mcp 全局 项目 配置服务器 JSON"); McpSettings { width: parent.width } }
            SettingsFold { objectName: "piFold_tools"; width: parent.width; title: I18n.t("工具与资源"); nested: true; query: search.text; searchTerms: I18n.t("原生 工具 Skills 提示模板 命令 资源 ") + piSettingsBody.resourceSearchText
                SectionCard { width: parent.width; ActionButton { objectName: "openToolCatalogButton"; text: I18n.t("查看工具与资源"); glyph: "layers"; enabled: !backend.piManagement.busy && !backend.kernelBusy; onClicked: root.toolsOpen = true } }
            }
        }
        SettingsFold {
            objectName: "piFold_runtime"; width: parent.width; title: I18n.t("运行与资源"); query: search.text
            searchTerms: I18n.t("上下文 自动压缩 compaction 资源 路径 Skills 提示词 自定义指令 instructions token 回答 上限 运行 ") + I18n.t("会话缓存 后台 空闲 内存 session cache memory ") + [backend.config.agent.agentDir, backend.config.agent.instructions, ...(backend.config.agent.skillPaths || []), ...(backend.config.agent.extensionPaths || [])].join(" ")
            AgentSettings { width: parent.width; query: search.text; enabled: !backend.busy; opacity: enabled ? 1 : 0.6 }
            SettingsFold {
                objectName: "piFold_sessionCache"; width: parent.width; title: I18n.t("会话缓存"); nested: true; query: search.text
                searchTerms: I18n.t("会话缓存 后台 空闲 内存 session cache memory ")
                SessionCacheSettings { width: parent.width }
            }
        }
        SettingsFold {
            objectName: "piFold_management"; width: parent.width; title: I18n.t("管理与恢复"); query: search.text; searchTerms: I18n.t("终端 terminal 恢复出厂 备份 reset 恢复模式")
            SettingsFold { objectName: "piFold_recovery"; width: parent.width; title: I18n.t("终端与恢复"); nested: true; query: search.text; searchTerms: I18n.t("管理 terminal 恢复出厂 备份 reset 恢复模式"); PiKernelManagement { width: parent.width } }
        }

    }
    Column {
        width: parent.width; visible: root.piOpen && root.toolsOpen; spacing: 14
        RowLayout {
            width: parent.width; spacing: 8
            ActionButton { objectName: "backToPiButton"; text: I18n.t("Pi 配置"); glyph: "arrow-left"; quiet: true; onClicked: root.toolsOpen = false }
            Glyph { name: "chevron-right"; width: Theme.icon(13); height: Theme.icon(13) }
            Text { font.family: Theme.fontFamily; text: I18n.t("工具与资源"); color: Theme.ink; font.pixelSize: Theme.font(14, visible); font.weight: Font.Medium }
            Item { Layout.fillWidth: true }
        }
        ToolCatalog { width: parent.width; height: Math.max(360, root.availableHeight - 64) }
    }
}
