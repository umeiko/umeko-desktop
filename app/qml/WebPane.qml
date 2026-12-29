import QtQuick
import QtQuick.Controls

Rectangle {
    id: pane
    objectName: "webPane"
    property bool opened: false
    property bool blocked: false
    property bool resizing: false
    property bool passiveResizing: false
    property bool deferContentLayout: false
    readonly property string pageUrl: browser?.current?.location || ""
    property string pageTitle: ""
    readonly property var backTarget: mode === "web" ? browser?.current?.origin : previewConversation
    property string mode: "web"
    readonly property bool subagentInputFocused: !!agentSurface.item && agentSurface.item.inputFocused
    signal sideConfigureProvider()
    signal sideConfigureVoiceInput()
    signal studyAttachFile(string path)
    readonly property bool sideInputFocused: !!sideSurface.item && sideSurface.item.inputFocused
    readonly property bool pluginInputFocused: !!pluginSurface.item && pluginSurface.item.activeFocus
                                               || !!databaseSurface.item && databaseSurface.item.activeFocus
                                               || !!studySurface.item && studySurface.item.activeFocus
    onVisibleChanged: if (!visible && pluginSurface.item
                         && typeof pluginSurface.item.persistDrafts === "function")
        pluginSurface.item.persistDrafts()
    property string documentPath: ""
    property bool replyFile: false
    // A remote preview is a local copy of a server file: show where it came from.
    // Read again on every (re)load: a newer copy of the same server file replaces the
    // copy in place (#477) and may be cut differently.
    readonly property var documentSource: {
        void backend.documentPreview.state
        return documentPath ? backend.desktopPlugins.remotePreview(documentPath) : ({})
    }
    // The copy shown here stays out of the remote cache cleanup until the pane closes or shows another file.
    readonly property string heldCopy: opened && mode === "document" ? documentPath : ""
    onHeldCopyChanged: backend.desktopPlugins.holdPreviewCopy("webPane", heldCopy)
    property string previewWidget: ""
    property var previewConversation: null
    property real preferredWidth: 480
    required property real minimumPaneWidth
    required property real maximumPaneWidth
    // A browser tool override never replaces the user's shared panel width.
    readonly property real browserWidth: browser?.requestedWidth ?? 0
    onResizingChanged: if (resizing && browser) browser.requestedWidth = 0
    onModeChanged: if (mode !== "web" && browser) browser.opened = false
    onOpenedChanged: if (!opened && browser) browser.opened = false
    property real dragWidth: 0
    property real contentWidth: 480
    Component.onCompleted: {
        contentWidth = preferredWidth
        ensureBrowser(backend.browserControl)
    }
    Binding on contentWidth {
        value: pane.resizing && pane.opened ? pane.dragWidth : pane.preferredWidth
        when: !pane.deferContentLayout
        restoreMode: Binding.RestoreNone
    }
    readonly property real animatedWidth: resizing && opened ? dragWidth : Math.max(0, motion.value.width - 1)
    readonly property bool moving: motion.moving && !resizing && !passiveResizing
    readonly property bool live: opened && !moving && !blocked && visible
    onPreferredWidthChanged: if (opened && passiveResizing) motion.snap()
    width: animatedWidth
    visible: animatedWidth > 0.5
    color: Theme.surface
    clip: true
    function previewOrigin(conversation) {
        if (mode === "study") return {mode: "study"}
        if (mode === "side" && conversation === backend.sideChat.conversation) return {mode: "side"}
        if (mode === "subagent" && conversation === backend.subagents.conversation) return {mode: "subagent", id: backend.subagents.selected.id}
        return null
    }
    function openBrowser() {
        if (backend.desktopPlugins.page.id !== "web-browser") backend.desktopPlugins.closePage()
        if (mode === "subagent") backend.subagents.closeView()
        if (mode === "side") backend.sideChat.closeView()
        if (mode === "document") backend.documentPreview.cancel()
        previewWidget = ""; previewConversation = null
        if (!browser) ensureBrowser(backend.browserControl)
        mode = "web"; opened = true
        browser.opened = true
    }
    function submit(url, title, conversation) {
        const clean = backend.normalizeWebUrl(url)
        if (!backend.webviewAvailable || !clean) return
        const origin = previewOrigin(conversation)
        openBrowser()
        browser.submit(clean, title || "", origin)
    }
    function showDocument(item, sourceWidget, conversation) {
        const source = sourceWidget && backend.desktopPlugins.page.id === sourceWidget ? sourceWidget : ""
        previewWidget = source
        previewConversation = previewOrigin(conversation)
        if (!source) backend.desktopPlugins.closePage()
        if (mode === "subagent") backend.subagents.closeView()
        if (mode === "side") backend.sideChat.closeView()
        replyFile = !!item.replyFile
        documentPath = item.path; pageTitle = item.title || item.name || item.path.split(/[\\/]/).pop()
        mode = "document"; opened = true
        if (replyFile) backend.documentPreview.load(documentPath, item.kind, item.replyWorkspace)
        else backend.documentPreview.load(documentPath, item.kind || "file")
    }
    function returnFromDocument() {
        const source = previewWidget
        const agent = backTarget
        previewConversation = null
        if (agent?.mode === "side") backend.sideChat.open()
        else if (agent?.mode === "subagent" && agent.id) backend.subagents.open(agent.id)
        else if (agent?.mode === "study" && backend.cowork.study.instanceId) showStudyBuddy()
        else if (source && backend.desktopPlugins.page.id === source) { backend.documentPreview.cancel(); mode = source === "database" ? "database" : "plugin"; previewWidget = "" }
        else dismiss()
    }
    function showSubagent() { previewWidget = ""; previewConversation = null; backend.desktopPlugins.closePage(); backend.documentPreview.cancel(); if (mode === "side") backend.sideChat.closeView(); mode = "subagent"; opened = true }
    function showPlugin() {
        if (backend.desktopPlugins.page.id === "global-agents") backend.cancelDraftComposition()
        if (backend.desktopPlugins.page.id === "database" && backend.desktopPlugins.page.builtin) {
            previewWidget = ""; previewConversation = null
            if (mode === "subagent") backend.subagents.closeView()
            if (mode === "side") backend.sideChat.closeView()
            backend.documentPreview.cancel()
            mode = "database"; opened = true
            return
        }
        if (backend.desktopPlugins.page.id === "web-browser" && backend.desktopPlugins.page.builtin) {
            openBrowser()
            if (!browser.current) browser.addTab()
            else browser.focusAddress()
            return
        }
        previewWidget = ""; previewConversation = null; if (mode === "subagent") backend.subagents.closeView(); if (mode === "side") backend.sideChat.closeView(); backend.documentPreview.cancel(); mode = "plugin"; opened = true
    }
    function showStudyBuddy() {
        if (opened && mode === "study") return
        backend.desktopPlugins.closePage()
        if (mode === "subagent") backend.subagents.closeView()
        if (mode === "side") backend.sideChat.closeView()
        backend.documentPreview.cancel()
        previewWidget = ""; previewConversation = null
        mode = "study"; opened = true
    }
    // Side questions replace any other pane content; a subagent keeps running
    // and can be opened again from its usual entry.
    function focusSideInput() { if (mode === "side" && opened && sideSurface.item) sideSurface.item.focusInput() }
    function showSide() {
        backend.cancelDraftComposition()
        previewWidget = ""; previewConversation = null
        backend.desktopPlugins.closePage()
        backend.documentPreview.cancel()
        if (mode === "subagent") backend.subagents.closeView()
        mode = "side"; opened = true
    }
    Connections {
        target: backend
        function onPaneDismissReady() { pane.dismiss() }
    }
    function dismiss() {
        if (backend.deferPaneDismiss()) return
        previewWidget = ""
        previewConversation = null
        if (pluginSurface.item) pluginSurface.item.persistDrafts()
        backend.desktopPlugins.closePage()
        backend.documentPreview.cancel()
        if (mode === "side") backend.sideChat.closeView()
        if (mode === "subagent") backend.subagents.closeView()
        opened = false
    }
    function snapWidth() { motion.snap() }
    function snapWidthTo(targetWidth) { motion.snapTo(Qt.rect(0, 0, Math.max(0, targetWidth) + 1, 1)) }
    function startWidthMotion() { motion.moving = true }
    PidMotion { id: motion; objectName: "webPaneMotion"; targetRect: Qt.rect(0, 0, pane.opened ? pane.preferredWidth + 1 : 1, 1) }
    Rectangle { width: 1; height: parent.height; color: Theme.line }
    Item {
        id: heading
        visible: pane.mode !== "subagent" && pane.mode !== "side" && pane.mode !== "study" && pane.mode !== "database"
        width: parent.width; height: Theme.control(pane.mode === "plugin" ? 35 : 44)
        WidgetIcon {objectName:"webPaneWidgetIcon";visible:pane.mode==="plugin" && !backToStudy.visible;plugin:backend.desktopPlugins.page;x:16;anchors.verticalCenter:parent.verticalCenter;width:Theme.icon(15);height:width}
        ActionButton { id: backToStudy; objectName:"backPluginToStudyButton";visible:pane.mode==="plugin" && !!backend.cowork.study.instanceId;x:8;anchors.verticalCenter:parent.verticalCenter;width:Theme.control(70);height:Theme.control(30);quiet:true;glyph:"arrow-left";text:I18n.t("返回");hint:I18n.t("返回协同办公侧栏");onClicked:pane.showStudyBuddy() }
        ActionButton { id: previewBack; objectName:"backDocumentPreviewButton";visible:pane.mode==="document" || (pane.mode!=="plugin" && !!pane.backTarget);x:8;anchors.verticalCenter:parent.verticalCenter;width:Theme.control(70);height:Theme.control(30);quiet:true;glyph:"arrow-left";text:I18n.t("返回");hint:I18n.t(pane.backTarget ? "返回" : pane.previewWidget ? "返回 Widget" : "收起预览");onClicked:pane.returnFromDocument() }
        Glyph {visible:pane.mode==="document";x:previewBack.visible?Theme.control(88):16;anchors.verticalCenter:parent.verticalCenter;name:backend.documentPreview.state.kind==="code"?"code":"file";width:Theme.icon(15);height:width}
        readonly property bool customPluginActive: pane.mode === "plugin" && !!backend.desktopPlugins.page.id && !backend.desktopPlugins.page.builtin
        Text { objectName:"webPaneTitle"; visible: pane.mode !== "web";font.family: Theme.fontFamily; x: previewBack.visible?Theme.control(112):backToStudy.visible?Theme.control(86):16+Theme.icon(15)+9; width: Math.max(0, parent.width - x - (heading.customPluginActive ? Theme.control(92) : Theme.control(28)) - 20); anchors.verticalCenter: parent.verticalCenter; textFormat: Text.PlainText; text: pane.mode === "plugin" ? I18n.widgetText(backend.desktopPlugins.page, backend.desktopPlugins.page.title || "") : pane.pageTitle || pane.pageUrl; elide: Text.ElideRight; color: Theme.ink; font.pixelSize: Theme.font(11, visible) }
        ActionButton {
            id: widgetHotReloadButton; objectName: "widgetPaneHotReloadButton"
            visible: heading.customPluginActive
            enabled: !backend.desktopPlugins.busy
            anchors.right: widgetReloadButton.left; anchors.rightMargin: 2; anchors.verticalCenter: parent.verticalCenter
            width: Theme.control(28); height: width; quiet: true; glyph: "spark"
            background: Rectangle { radius: 7; color: backend.desktopPlugins.page.hotReload ? Theme.accentBg : widgetHotReloadButton.interactionHovered ? Theme.hover : "transparent" }
            hint: I18n.t(backend.desktopPlugins.page.hotReload ? "关闭热重载监听" : "开启热重载监听")
            onClicked: backend.desktopPlugins.setHotReload(backend.desktopPlugins.page.id, !backend.desktopPlugins.page.hotReload)
        }
        ActionButton {
            id: widgetReloadButton; objectName: "widgetPaneReloadButton"
            visible: heading.customPluginActive
            enabled: !backend.desktopPlugins.busy
            anchors.right: closeWebPaneButton.left; anchors.rightMargin: 2; anchors.verticalCenter: parent.verticalCenter
            width: Theme.control(28); height: width; quiet: true; glyph: "refresh-cw"
            hint: I18n.t("重载自定义 Widget")
            onClicked: backend.desktopPlugins.reloadWidget(backend.desktopPlugins.page.id)
        }
        ActionButton { id: closeWebPaneButton; objectName: "closeWebPaneButton"; anchors.right: parent.right; anchors.rightMargin: 10; anchors.verticalCenter: parent.verticalCenter; width: Theme.control(28); height: width; quiet: true; glyph: "x"; hint: I18n.t("关闭预览"); onClicked: pane.dismiss() }
    }
    // Native WebViews need a mapped child surface for capture and WebView2
    // input. Keep active background pages beyond the window's right edge,
    // in the same Qt scene. Idle pages retain their DOM without painting.
    Item {
        id: parking
        parent: pane.parent
        x: parent.width + 32
        height: pane.height
        enabled: false
    }
    property var browsers: ({})
    property Item browser: null
    function ensureBrowser(channel) {
        const key = channel.sessionKey
        const selected = key === backend.conversationToken
        if (!browsers[key]) {
            browsers[key] = browserFactory.createObject(selected ? pane : parking, {channel})
        }
        if (selected) browser = browsers[key]
    }
    function parkBrowser() {
        if (!browser) return
        const old = browser
        old.focus = false
        old.parent = parking
        browser = null
        if (!old.opened && !old.controlActive) {
            delete browsers[old.channel.sessionKey]
            old.destroy()
        }
    }
    function restoreBrowser() {
        const saved = browsers[backend.conversationToken]
        if (!saved) return
        browser = saved
        if (saved.opened) {
            openBrowser()
            snapWidth()
        }
        saved.parent = pane
    }
    Connections {
        target: backend.browserSessions
        function onHostRequested(channel) { pane.ensureBrowser(channel) }
        function onReleased(key) {
            const item = pane.browsers[key]
            if (!item) return
            if (item === pane.browser) { pane.dismiss(); pane.browser = null }
            item.opened = false
            delete pane.browsers[key]
            item.destroy()
        }
    }
    Component {
        id: browserFactory
        WebBrowser {
            sidePane: pane
            presented: parent === pane
            width: presented ? pane.width : Math.max(pane.minimumPaneWidth, Math.min(pane.maximumPaneWidth,
                        requestedWidth < 0 ? pane.maximumPaneWidth : requestedWidth || pane.defaultWidth))
            height: pane.height
            visible: presented ? pane.mode === "web" : opened && controlActive
            live: presented ? pane.live && pane.mode === "web" : opened && controlActive
            headerHeight: Theme.control(44)
            leftInset: presented && previewBack.visible ? previewBack.x + previewBack.width + 4 : 9
            onCloseRequested: if (presented) pane.dismiss()
            onControlOpenRequested: {
                if (presented) pane.openBrowser()
                else opened = true
            }
        }
    }
    Item {
        id: viewSwitch; x: 16; y: heading.height; width: parent.width-32
        height: visible ? Theme.control(39) : 0
        visible: pane.mode === "document" && ["markdown","html"].includes(backend.documentPreview.state.fileType || "")
        Row { spacing: 3; anchors.verticalCenter: parent.verticalCenter
            Repeater {
                model: ["source","rendered"]
                ActionButton {
                    required property string modelData
                    objectName: "documentMode_" + modelData
                    readonly property bool selected: backend.documentPreview.state.mode === modelData
                    text: modelData === "source" ? I18n.t("源码") : backend.documentPreview.state.fileType === "html" ? I18n.t("网页") : I18n.t("渲染")
                    width: Theme.control(70); height: Theme.control(29); quiet: true
                    enabled: modelData === "source" || backend.documentPreview.state.fileType !== "html" || !!backend.documentPreview.state.renderable
                    hint: !enabled ? I18n.t(backend.documentPreview.state.renderNote || "") : ""
                    background: Rectangle { radius: 7; color: parent.selected ? Theme.accentBg : parent.interactionHovered ? Theme.hover : "transparent" }
                    onClicked: backend.documentPreview.setMode(backend.documentPreview.state.fileType,modelData)
                    Accessible.role: Accessible.RadioButton; Accessible.checked: selected
                }
            }
        }
    }
    Item {
        id: fileToolbar; x: 12; y: heading.height + viewSwitch.height; width: parent.width - 24; height: pane.mode === "document" ? Theme.control(36) : 0; visible: pane.mode === "document"
        Text { objectName: "documentPreviewPath"; font.family: Theme.fontFamily; anchors.left: parent.left; anchors.right: truncatedNote.visible ? truncatedNote.left : fileActions.left; anchors.rightMargin: truncatedNote.visible ? 6 : 0; anchors.verticalCenter: parent.verticalCenter; text: pane.documentSource.display || pane.documentPath; textFormat: Text.PlainText; elide: Text.ElideMiddle; color: Theme.muted; font.pixelSize: Theme.font(10, visible) }
        Text {
            id: truncatedNote; objectName: "documentPreviewTruncated"
            anchors.right: fileActions.left; anchors.rightMargin: visible ? 6 : 0; anchors.verticalCenter: parent.verticalCenter
            visible: !!pane.documentSource.truncated
            text: I18n.t("预览只显示了文件的前 %1").arg(pane.documentSource.shown || ""); textFormat: Text.PlainText; color: Theme.danger
            font.family: Theme.fontFamily; font.pixelSize: Theme.font(10, visible)
        }
        Row {
            id: fileActions; anchors.right: parent.right; spacing: 2
            ActionButton { objectName: "copyDocumentPreviewButton"; glyph: "copy"; quiet: true; width: Theme.control(30); height: Theme.control(30); enabled: !backend.documentPreview.state.busy && !backend.documentPreview.state.error; hint: I18n.t("复制预览内容"); onClicked: backend.documentPreview.copyAll() }
            ActionButton {
                objectName: "openDocumentFileButton"; glyph: "external-link"; quiet: true
                width: Theme.control(30); height: Theme.control(30); hint: I18n.t("打开完整文件")
                // A reply may point to an executable script. Keep it in the source viewer.
                visible: !pane.replyFile
                enabled: !pane.replyFile
                onClicked: if (!pane.replyFile) backend.desktopPlugins.openPreviewFile(pane.documentPath)
            }
        }
    }
    Rectangle { x: 1; y: heading.height; width: parent.width - 1; height: 1; color: Theme.line; visible: heading.visible && pane.mode !== "web" }
    Loader {
        id: documentSurface; objectName: "documentSurfaceLoader"
        x: 1; y: fileToolbar.y + fileToolbar.height + 1
        width: Math.max(0, pane.contentWidth - 1); height: parent.height - y
        active: pane.opened && pane.mode === "document"; visible: !pane.blocked
        source: active ? "DocumentSurface.qml" : ""
        onLoaded: item.browserAllowed = Qt.binding(function() { return pane.live })
    }
    Loader {
        id: pluginSurface; objectName: "desktopPluginSurfaceLoader"
        x: 1; y: heading.height; width: Math.max(0,pane.contentWidth-1); height: parent.height-y
        active: pane.opened && (pane.mode === "plugin" || pane.mode === "document" && !!pane.previewWidget && pane.previewWidget !== "database")
        visible: pane.mode === "plugin"
        source: active ? "DesktopPluginSurface.qml" : ""
        onLoaded: item.live = Qt.binding(function() { return pane.live && pane.mode === "plugin" })
    }
    Loader {
        id: databaseSurface; objectName: "databaseSurfaceLoader"
        x: 1; y: 0; width: Math.max(0, pane.contentWidth - 1); height: parent.height
        active: pane.opened && (pane.mode === "database" || (pane.mode === "document" && pane.previewWidget === "database"))
        visible: pane.mode === "database"
        source: !active ? "" : backend.database.installed === false ? "DatabaseSetupPane.qml" : "DatabasePane.qml"
        onLoaded: item.live = Qt.binding(function() { return pane.live && pane.mode === "database" })
    }
    Connections {
        target: databaseSurface.item
        function onOpenSettingsRequested() { window.openDatabaseSettings() }
        function onPreviewDocument(file) { pane.showDocument(file, "database") }
        function onClosed() {
            if (backend.database.analysisPanel) window.studySidebarExpanded = false
            pane.dismiss()
        }
    }
    Connections { target: backend.desktopPlugins; function onDismissed() { if (pane.mode === "plugin" || pane.mode === "database" || pane.mode === "web") pane.opened = false } }
    Loader {
        id: studySurface
        x: 1; y: 0; width: Math.max(0, pane.contentWidth - 1); height: parent.height
        active: pane.opened && pane.mode === "study"
        source: active ? "StudyBuddyPane.qml" : ""
        onLoaded: item.browserAllowed = Qt.binding(function() { return pane.live })
    }
    Connections {
        target: studySurface.item
        function onAttachFileRequested(path) { pane.studyAttachFile(path) }
    }
    Loader {
        id: agentSurface; objectName: "subagentSurfaceLoader"
        x: 1; y: 0; width: Math.max(0,pane.contentWidth-1); height: parent.height
        active: pane.opened && pane.mode === "subagent"
        source: active ? "SubagentPane.qml" : ""
    }
    Connections { target: agentSurface.item; function onClosed() { pane.dismiss() }
        function onConfigureProvider() { pane.sideConfigureProvider() }
        function onConfigureVoiceInput() { pane.sideConfigureVoiceInput() }
    }
    Loader {
        id: sideSurface; objectName: "sideSurfaceLoader"
        x: 1; y: 0; width: Math.max(0,pane.contentWidth-1); height: parent.height
        active: pane.opened && pane.mode === "side"
        source: active ? "SidePane.qml" : ""
    }
    Connections {
        target: sideSurface.item
        function onClosed() { pane.dismiss() }
        function onConfigureProvider() { pane.sideConfigureProvider() }
        function onConfigureVoiceInput() { pane.sideConfigureVoiceInput() }
    }
    Connections {
        target: backend.sideChat
        function onChanged() { if (pane.opened && pane.mode === "side" && !backend.sideChat.state.available) pane.dismiss() }
    }
}
