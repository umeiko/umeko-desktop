import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: root
    property string scope: "global"
    property string globalDraft: ""
    property string projectDraft: ""
    property string globalSaved: ""
    property string projectSaved: ""
    property string loadedContext: ""
    readonly property string agentDirectory: UiSettings.agent.agentDir
    readonly property string contextKey: JSON.stringify([agentDirectory, backend.workspacePath])
    readonly property bool dirty: globalDraft !== globalSaved || projectDraft !== projectSaved || editor.text !== (scope === "global" ? globalSaved : projectSaved)
    readonly property var servers: visible ? (backend.agentResources.mcp || []) : []
    // A remote project's configuration is the server's .pi/mcp.json, read off the UI thread.
    readonly property var remoteConfig: backend.remoteProjectConfig
    readonly property bool remoteProject: remoteConfig.remote
    property string projectRequest: ""
    property bool projectLoading: false
    property string projectError: ""
    readonly property bool projectBlocked: scope === "project" && (projectLoading || projectError !== "")
    spacing: 14
    function load() {
        globalDraft = backend.readMcp("global")
        globalSaved = globalDraft
        projectError = ""
        if (backend.workspacePath && remoteProject) {
            projectDraft = ""
            projectSaved = ""
            projectLoading = true
            projectRequest = remoteConfig.loadMcp()
        } else {
            projectRequest = ""
            projectLoading = false
            projectDraft = backend.workspacePath ? backend.readMcp("project") : '{\n  "mcpServers": {}\n}'
            projectSaved = projectDraft
        }
        loadedContext = contextKey
        editor.text = scope === "global" ? globalDraft : projectDraft
    }
    Connections {
        target: root.remoteConfig
        function onMcpLoaded(requestId, sessionKey, value) {
            if (requestId === "" || requestId !== root.projectRequest) return
            root.projectRequest = ""
            root.projectLoading = false
            if (value.ok) {
                root.projectDraft = value.text
                root.projectSaved = value.text
            } else root.projectError = value.error || ""
            if (root.scope === "project") editor.text = root.projectDraft
        }
        function onMcpSaved(requestId, sessionKey, value) {
            if (value.ok && root.scope === "project") { root.projectDraft = editor.text; root.projectSaved = editor.text }
        }
    }
    function changeScope(value) {
        if (scope === "global") globalDraft = editor.text; else projectDraft = editor.text
        scope = value
        editor.text = scope === "global" ? globalDraft : projectDraft
    }
    Component.onCompleted: load()
    onVisibleChanged: if (visible && (loadedContext !== contextKey || !dirty)) load()
    RowLayout {
        Layout.fillWidth: true
        SettingsAction { objectName: "mcpGlobalTab"; text: I18n.t("全局"); quiet: root.scope !== "global"; onClicked: root.changeScope("global") }
        SettingsAction { objectName: "mcpProjectTab"; text: I18n.t("当前项目"); quiet: root.scope !== "project"; enabled: backend.workspacePath !== ""; onClicked: root.changeScope("project") }
        HelpButton { help: I18n.t('直接粘贴 Pi 原生 JSON，例如 {"mcpServers":{"tools":{"command":"node","args":["server.mjs"]}}}。支持 stdio 与 Streamable HTTP；同名项目配置优先于全局配置。保存后由 Pi 原生校验并重新连接。环境变量使用 ${NAME}。') }
        Item { Layout.fillWidth: true }
        SettingsAction { objectName: "mcpSaveButton"; text: root.scope === "project" && root.remoteProject ? I18n.t("保存到服务器") : I18n.t("保存并连接"); primary: true; enabled: !backend.mcpSaving && !root.projectBlocked; onClicked: backend.saveMcp(root.scope, editor.text) }
    }
    Text { objectName: "mcpConfigPathLabel"; font.family: Theme.fontFamily; Layout.fillWidth: true; text: backend.mcpConfigPath(root.scope, backend.workspacePath); color: Theme.muted; font.pixelSize: Theme.settingsMetaSize(visible); elide: Text.ElideMiddle }
    Text {
        objectName: "mcpRemoteNote"; font.family: Theme.fontFamily; Layout.fillWidth: true; wrapMode: Text.Wrap
        visible: root.scope === "project" && root.remoteProject
        text: root.projectLoading ? I18n.t("正在读取服务器上的配置…")
              : root.projectError ? I18n.t("无法读取服务器上的 MCP 配置：") + root.projectError
              : I18n.t("服务器项目里配置的 MCP 服务器不会在这台电脑上启动；保存会写入服务器上的文件。")
        color: root.projectError ? Theme.danger : Theme.muted; font.pixelSize: Theme.settingsMetaSize(visible)
    }
    InlineScrollView {
        objectName: "mcpEditorScroll"
        Layout.fillWidth: true; Layout.preferredHeight: 230; clip: true
        TextArea {
            id: editor; objectName: "mcpJsonEditor"
            textFormat: TextEdit.PlainText; color: Theme.ink; font.family: "Consolas"; font.pixelSize: Theme.settingsBodySize(visible)
            selectByMouse: true; wrapMode: TextEdit.NoWrap; padding: 14; readOnly: root.projectBlocked
            placeholderText: root.scope === "project" && root.projectLoading ? I18n.t("正在读取服务器上的配置…") : I18n.t("粘贴 MCP JSON")
            background: Rectangle { radius: 8; color: Theme.bg; border.color: Theme.line }
        }
    }
    Repeater {
        model: root.servers
        ColumnLayout {
            required property var modelData
            Layout.fillWidth: true; spacing: 7
            RowLayout {
                Layout.fillWidth: true
                Text { font.family: Theme.fontFamily; text: modelData.name; color: Theme.ink; font.pixelSize: Theme.settingsBodySize(visible); font.weight: Font.Medium }
                Text { font.family: Theme.fontFamily; text: modelData.scope === "project" ? I18n.t("项目") : I18n.t("全局"); color: Theme.muted; font.pixelSize: Theme.settingsMetaSize(visible) }
                Text { font.family: Theme.fontFamily; Layout.fillWidth: true; text: modelData.remote ? I18n.t("服务器项目配置，不在本机启动") : modelData.state; color: Theme.muted; font.pixelSize: Theme.settingsMetaSize(visible); elide: Text.ElideRight }
                SettingsAction { text: I18n.t("重新连接"); glyph: "refresh"; quiet: true; enabled: !backend.busy; onClicked: backend.reconnectMcp(modelData.name) }
            }
            Repeater {
                model: modelData.tools
                Text { required property var modelData; Layout.fillWidth: true; text: modelData.name; color: Theme.muted; font.family: "Consolas"; font.pixelSize: Theme.settingsMetaSize(visible); elide: Text.ElideRight }
            }
        }
    }
    Text { font.family: Theme.fontFamily; visible: !root.servers.length; text: I18n.t("暂无 MCP 服务器"); color: Theme.muted; font.pixelSize: Theme.settingsMetaSize(visible) }
}
