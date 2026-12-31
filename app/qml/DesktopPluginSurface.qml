import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Window
FocusScope {
    id: root
    objectName: "desktopPluginSurface"
    clip: true
    property var manager: backend.desktopPlugins
    property bool live: true
    readonly property var page: manager.page
    property string loadedUrl: ""
    property int loadedRevision: -1
    property string loadedPageId: ""
    property string uiLoadError: ""
    property string webLoadError: ""
    property bool webEverLive: false
    property string webActivePageId: ""
    property int reloadTicket: 0
    readonly property bool isHtmlPage: !root.page.builtin && root.page.pageType === "html"
    readonly property string effectiveError: root.page.error || (root.isHtmlPage
        ? (root.webLoadError || (webContent.status === Loader.Error ? I18n.t("网页组件加载失败，请检查内置网页视图设置。") : ""))
        : (root.uiLoadError || (content.status === Loader.Error ? I18n.t("插件页面加载失败，请检查 QML 文件") : "")))

    function persistDrafts() {
        if (!root.manager) return
        if (root.page.id === "global-agents" && content.item
                && typeof content.item.persistDraft === "function")
            content.item.persistDraft()
        else if (root.page.id === "global-agents")
            root.manager.flushGlobalAgentDrafts()
    }

    QtObject {
        id: themeTokens
        readonly property string base: Theme.base
        readonly property bool dark: Theme.dark
        readonly property string fontFamily: Theme.fontFamily
        readonly property string monoFont: Theme.monoFont
        readonly property real fontScale: Theme.fontScale
        readonly property bool lineIcons: Theme.lineIcons
        readonly property var colors: bridge.colors
        function font(size) { return Theme.font(size, true) }
        function icon(size) { return Theme.icon(size) }
        function control(size) { return Theme.control(size) }
    }

    QtObject {
        id: bridge
        readonly property var session: root.manager.session
        readonly property var config: root.page.config || ({})
        readonly property var colors: ({
            bg: Theme.bg, surface: Theme.surface, sidebar: Theme.sidebar, userBubble: Theme.userBubble,
            ink: Theme.ink, muted: Theme.muted, iconMuted: Theme.iconMuted, line: Theme.line, hover: Theme.hover,
            accent: Theme.accent, accentBg: Theme.accentBg, selectionBg: Theme.selectionBg,
            selectionText: Theme.selectionText, button: Theme.button, buttonText: Theme.buttonText,
            danger: Theme.danger, success: Theme.success, warning: Theme.warning, info: Theme.info,
            tintBlue: Theme.tintBlue, tintSage: Theme.tintSage, tintViolet: Theme.tintViolet,
            dark: Theme.dark
        })
        readonly property var theme: themeTokens
        readonly property bool lineIcons: Theme.lineIcons
        function extensionIcon(name) { return Theme.activeIcons["extension-" + name] || "" }
        readonly property real scale: Theme.fontScale
        readonly property string language: I18n.language
        readonly property string revealPath: root.page.selection || ""
        readonly property string petAssistantSettingsTarget: root.page.id === "global-agents" ? root.page.selection || "" : ""
        readonly property bool active: root.live
        readonly property int uiRevision: Number(root.page.uiRevision || 0)
        readonly property bool hotReload: !!root.page.hotReload
        readonly property string pageType: root.page.pageType || "qml"
        readonly property var hostCapabilities: root.manager.hostServices.capabilities
        readonly property var conversation: root.manager.agentConversation
        readonly property Component conversationComponent: conversationRenderer
        readonly property Component contextUsageComponent: usageRenderer
        function openConversation(id) { return root.manager.selectConversation(id) }
        function takePetAssistantSettings() { return root.manager.takePetAssistantSettings() }
        readonly property Component chatMessageComponent: chatMessageRenderer
        readonly property Component queuedMessagesComponent: queueRenderer
        signal response(string request, var value)
        signal hostResponse(string request, var value)
        signal configSaved(string request, var value)
        signal event(string topic, var data)
        function call(method,args) { return root.manager.call(method,JSON.stringify(args || {})) }
        function requestHost(operation,args) { return root.manager.requestHost(operation,JSON.stringify(args || {})) }
        function saveConfig(value) { return root.manager.saveConfig(root.page.id,JSON.stringify(value)) }
        function copyText(text) { backend.copy(text) }
        function assetUrl(relativePath) { return root.page.id ? root.manager.assetUrl(root.page.id, String(relativePath || "")) : "" }
        function reload() { return !root.page.builtin && root.page.id ? root.manager.reloadWidget(root.page.id) : false }
        function downloadAction(action, path) {
            return root.live ? root.manager.downloadAction(action, path) : "请重新打开插件"
        }
        function groupChatAttachments(urls) {
            return root.live ? root.manager.groupChatAttachments(urls ? JSON.stringify(urls) : "") : []
        }
        function globalAgentAttachments(urls) {
            return root.live ? root.manager.globalAgentAttachments(JSON.stringify(urls)) : []
        }
        function globalAgentDraft(identifier) {
            if (!root.manager || !root.page.builtin || root.page.id !== "global-agents") return ({})
            return root.manager.globalAgentDraft(String(identifier || ""))
        }
        function saveGlobalAgentDraft(identifier, value) {
            if (!root.manager || !root.page.builtin || root.page.id !== "global-agents") return false
            return root.manager.saveGlobalAgentDraft(String(identifier || ""), JSON.stringify(value || ({})))
        }
        function flushGlobalAgentDrafts() {
            if (!root.manager || !root.page.builtin || root.page.id !== "global-agents") return false
            return root.manager.flushGlobalAgentDrafts()
        }
        function setPaneComposing(token, composing) {
            if (root.page.builtin && root.page.id === "global-agents" && token === "global_agent"
                    && backend && typeof backend.setPaneComposing === "function")
                backend.setPaneComposing(String(token || ""), !!composing)
        }
        function openSuperAgents() {
            return root.live && root.page.builtin && root.page.id === "im-bot" && root.manager.openPage("global-agents")
        }
        function openAgentProviderSettings() {
            if (root.live && root.page.id === "global-agents" && root.Window.window) root.Window.window.settings(0)
        }
        function openAgentVoiceSettings() {
            if (root.live && root.page.id === "global-agents" && root.Window.window) root.Window.window.openVoiceInputSettings()
        }
    }

    function syncPage() {
        const pageId = root.page.id || ""
        const url = root.page.url || ""
        const rev = Number(root.page.uiRevision || 0)
        const html = root.isHtmlPage
        if (!pageId || !url || html) {
            reloadTimer.stop()
            content.setSource("")
            content.active = false
            root.loadedUrl = ""
            root.loadedPageId = html ? pageId : ""
            root.loadedRevision = html ? rev : -1
            root.uiLoadError = ""
            if (!html || !root.page.webUrl || root.webActivePageId !== pageId) {
                root.webEverLive = false
                root.webLoadError = ""
                root.webActivePageId = html ? pageId : ""
            } else if (webContent.item && root.page.webUrl) {
                const target = root.page.webUrl + "?rev=" + rev
                if (String(webContent.item.url) !== target) {
                    root.webLoadError = ""
                    webContent.item.errorMessage = ""
                    webContent.item.url = target
                }
            }
            return
        }
        root.webEverLive = false
        root.webLoadError = ""
        root.webActivePageId = ""
        if (root.page.builtin) {
            reloadTimer.stop()
            root.uiLoadError = ""
            content.asynchronous = true
            content.active = true
            if (String(content.source) !== url || root.loadedPageId !== pageId) {
                root.loadedUrl = url
                root.loadedPageId = pageId
                root.loadedRevision = rev
                content.setSource(url, {sdk: bridge})
            }
            return
        }
        if (url === root.loadedUrl && rev === root.loadedRevision && pageId === root.loadedPageId) return
        const needsCacheClear = root.loadedUrl !== "" || rev > 0
        root.loadedUrl = url
        root.loadedPageId = pageId
        root.loadedRevision = rev
        root.uiLoadError = ""
        if (!needsCacheClear) {
            const err = root.manager.checkQmlPage(root, pageId, url)
            if (err) {
                root.uiLoadError = err
                content.setSource("")
                content.active = false
                return
            }
            content.asynchronous = false
            content.active = true
            content.setSource(url, {sdk: bridge})
            return
        }
        const ticket = ++root.reloadTicket
        content.setSource("")
        content.active = false
        reloadTimer.targetId = pageId
        reloadTimer.targetUrl = url
        reloadTimer.ticket = ticket
        reloadTimer.restart()
    }

    Timer {
        id: reloadTimer
        interval: 1
        property string targetId: ""
        property string targetUrl: ""
        property int ticket: 0
        onTriggered: {
            if (ticket !== root.reloadTicket || (root.page.id || "") !== targetId || (root.page.url || "") !== targetUrl) return
            root.manager.clearQmlCache(root)
            const err = root.manager.checkQmlPage(root, targetId, targetUrl)
            if (err) {
                root.uiLoadError = err
                return
            }
            root.uiLoadError = ""
            content.asynchronous = false
            content.active = true
            content.setSource(targetUrl, {sdk: bridge})
        }
    }

    Component { id: conversationRenderer; AgentConversationPane {} }
    Component { id: usageRenderer; ContextUsage {} }
    Component { id: chatMessageRenderer; WidgetChatMessage {} }
    Component { id: queueRenderer; QueuedMessages {} }
    Connections {target:root.manager;function onResponse(request,value) {bridge.response(request,value)}function onEvent(topic,data){bridge.event(topic,data)}}
    Connections {target:root.manager;function onHostResponse(widget,request,value) {if (widget===root.page.id) bridge.hostResponse(request,value)}}
    Connections {target:root.manager;function onManaged(request,value) {bridge.configSaved(request,value)}}
    Loader {
        id: content; objectName: "desktopPluginPageLoader"
        anchors { left: parent.left; right: parent.right; top: parent.top; bottom: panelConfirmation.visible ? panelConfirmation.top : parent.bottom }
        asynchronous: true
        enabled: !panelConfirmation.visible
        visible: !root.isHtmlPage && !root.effectiveError
        onStatusChanged: {
            if (status === Loader.Error && !root.page.builtin && root.page.id && !root.uiLoadError) {
                const msg = I18n.t("插件页面加载失败，请检查 QML 文件")
                root.uiLoadError = msg
                root.manager.reportUiError(root.page.id, msg)
            }
        }
        Component.onCompleted: root.syncPage()
        Connections {target:root.manager;function onPageChanged() { root.syncPage() }}
    }
    // WebView2 needs a settled, visible native parent on first load, and once
    // initialized must not be torn down when the pane resizes or overlays open.
    Timer {
        interval: 0
        running: root.isHtmlPage && root.live && !!backend.webviewAvailable && !!root.page.webUrl && !root.page.error && !root.webEverLive
        onTriggered: {
            root.webActivePageId = root.page.id || ""
            root.webEverLive = true
        }
    }
    Loader {
        id: webContent; objectName: "desktopPluginWebLoader"
        anchors { left: parent.left; right: parent.right; top: parent.top; bottom: panelConfirmation.visible ? panelConfirmation.top : parent.bottom }
        active: root.isHtmlPage && !!backend.webviewAvailable && !!root.page.webUrl && root.webEverLive && !root.page.error
        visible: active && root.live && !root.effectiveError
        source: active ? "WebSurface.qml" : ""
        onStatusChanged: {
            if (status === Loader.Error && root.isHtmlPage) {
                root.webLoadError = I18n.t("网页组件加载失败，请检查内置网页视图设置。")
            }
        }
        onLoaded: {
            root.webLoadError = ""
            if (item && root.page.webUrl) {
                item.errorMessage = ""
                item.url = root.page.webUrl + "?rev=" + Number(root.page.uiRevision || 0)
            }
        }
    }
    Connections {
        target: webContent.item
        ignoreUnknownSignals: true
        function onErrorMessageChanged() {
            root.webLoadError = webContent.item ? String(webContent.item.errorMessage || "") : ""
        }
    }
    ColumnLayout {
        anchors.centerIn: parent; width: Math.max(0, parent.width - 48); spacing: 10
        visible: root.isHtmlPage && !root.effectiveError && !backend.webviewAvailable
        Text { font.family: Theme.fontFamily; text: I18n.t("此自定义 Widget 使用 HTML 网页界面，请在常规设置中启用内置网页视图后打开。"); textFormat: Text.PlainText; color: Theme.muted; wrapMode: Text.Wrap; horizontalAlignment: Text.AlignHCenter; Layout.fillWidth: true; font.pixelSize: Theme.font(12, visible) }
    }
    Rectangle {
        id: panelConfirmation; objectName: "widgetPanelConfirmation"
        readonly property var approval: root.manager.hostServices.panelApproval
        visible: approval.widget === root.page.id && approval.id !== undefined
        anchors { left: parent.left; right: parent.right; bottom: parent.bottom }
        height: Math.min(parent.height, confirmationLayout.implicitHeight + 32)
        color: Theme.surface; border.color: Theme.line
        function tr(zh, en) { return I18n.language === "en" ? en : zh }
        function actionText() {
            switch (approval.operation) {
            case "skills.attach": return approval.enabled ? tr("附带到当前聊天", "Attach to this chat") : tr("从当前聊天移除", "Detach from this chat")
            case "skills.default": return approval.enabled ? tr("设为全局默认启用", "Enable global default") : tr("设为全局默认停用", "Disable global default")
            case "skills.reveal": return tr("打开所在文件夹", "Open containing folder")
            case "skills.remove": return tr("卸载整个技能包", "Uninstall the whole skill package")
            case "pi.install": return tr("安装 Pi 技能包", "Install Pi skill package")
            case "skills.import": return tr("导入本地技能", "Import local skills") + (approval.project ? tr(" · 当前项目", " · Current project") : tr(" · 全局", " · Global"))
            case "skills.rename": return tr("重命名整个 Skill 文件夹", "Rename Skill folder")
            case "skills.delete": return tr("删除整个 Skill 文件夹及其内容", "Delete Skill folder and its contents")
            default: return tr("确认操作", "Confirm operation")
            }
        }
        ColumnLayout {
            id: confirmationLayout
            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 16 }
            spacing: 10
            RowLayout {
                Glyph { name: "lock"; width: Theme.icon(16); height: Theme.icon(16) }
                Text { font.family: Theme.fontFamily; text: panelConfirmation.tr("由 Umeko 确认", "Confirm with Umeko"); color: Theme.ink; font.pixelSize: Theme.font(13); font.bold: true }
            }
            Text { font.family: Theme.fontFamily; text: panelConfirmation.actionText(); color: Theme.ink; font.pixelSize: Theme.font(12); wrapMode: Text.Wrap; Layout.fillWidth: true }
            Text { font.family: Theme.fontFamily; text: panelConfirmation.approval.name || ""; textFormat: Text.PlainText; color: Theme.muted; font.pixelSize: Theme.font(11); elide: Text.ElideMiddle; Layout.fillWidth: true }
            Text {
                font.family: Theme.fontFamily
                text: panelConfirmation.approval.operation === "skills.attach" ? panelConfirmation.tr("只改变此聊天可用的技能；已读取的内容不会被清除。", "Changes skills available to this chat. Content already read stays in its history.") : panelConfirmation.approval.operation === "skills.remove" ? panelConfirmation.tr("包内的其他技能和扩展也会一并卸载。", "Other skills and extensions in this package will also be removed.") : panelConfirmation.tr("此操作由宿主执行。", "Umeko will perform this operation.")
                color: Theme.muted; font.pixelSize: Theme.font(11); wrapMode: Text.Wrap; Layout.fillWidth: true
            }
            RowLayout {
                Layout.alignment: Qt.AlignRight
                ActionButton { objectName: "widgetPanelDeny"; text: panelConfirmation.tr("取消", "Cancel"); onClicked: root.manager.hostServices.respondApproval(false) }
                ActionButton { objectName: "widgetPanelAllow"; text: panelConfirmation.tr("确认", "Confirm"); primary: true; onClicked: root.manager.hostServices.respondApproval(true) }
            }
        }
    }
    Rectangle {
        id: errorCard; objectName: "desktopPluginErrorCard"
        anchors.centerIn: parent
        width: Math.min(440, Math.max(0, parent.width - 36))
        implicitHeight: Math.min(Math.max(120, parent.height - 40), errorCardLayout.implicitHeight + 32)
        height: implicitHeight
        radius: 12; color: Theme.bg; border.color: Theme.danger
        visible: !!root.effectiveError
        ColumnLayout {
            id: errorCardLayout
            anchors { fill: parent; margins: 16 }
            spacing: 10
            RowLayout {
                Layout.fillWidth: true; spacing: 8
                Glyph { name: "alert-triangle"; color: Theme.danger; width: Theme.icon(16); height: width }
                Text { font.family: Theme.fontFamily; text: I18n.t("Widget 加载失败"); color: Theme.ink; font.pixelSize: Theme.font(13, visible); font.weight: Font.DemiBold; Layout.fillWidth: true }
            }
            ScrollView {
                Layout.fillWidth: true
                Layout.maximumHeight: Math.max(72, root.height * 0.45)
                Layout.preferredHeight: Math.min(Layout.maximumHeight, Math.max(44, errorDetailText.implicitHeight + 12))
                clip: true
                contentWidth: availableWidth
                TextEdit {
                    selectionColor: Theme.selectionBg; selectedTextColor: Theme.selectionText
                    id: errorDetailText; objectName: "desktopPluginErrorMessage"
                    width: parent.width
                    text: root.effectiveError
                    textFormat: TextEdit.PlainText
                    readOnly: true; selectByMouse: true; wrapMode: TextEdit.WrapAnywhere
                    color: Theme.ink; font.family: Theme.monoFont; font.pixelSize: Theme.font(11, visible)
                }
            }
            Text {
                visible: !root.page.builtin && !!root.page.hotReload
                font.family: Theme.fontFamily; text: I18n.t("已开启热重载，保存修复后的文件后将自动恢复。"); textFormat: Text.PlainText
                color: Theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true; font.pixelSize: Theme.font(10, visible)
            }
            RowLayout {
                Layout.fillWidth: true; spacing: 8
                Item { Layout.fillWidth: true }
                ActionButton {
                    objectName: "desktopPluginErrorReloadButton"
                    text: I18n.t(root.page.builtin ? "重试" : "重载")
                    glyph: "refresh-cw"
                    onClicked: root.page.builtin ? root.manager.openPage(root.page.id) : root.manager.reloadWidget(root.page.id)
                }
            }
        }
    }
}
