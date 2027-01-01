import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Dialogs
import QtQuick.Window
import "coworkTone.js" as CoworkTone
import "sidebarTime.js" as SidebarTime

ApplicationWindow {
    id: window
    objectName: "mainWindow"
    readonly property bool paneResizing: sidebarResizeHandle.resizing || webResizeHandle.resizing
    property bool resizeLayoutHold: false
    Timer {
        id: resizeLayoutTimer
        interval: 64
        onTriggered: window.resizeLayoutHold = false
    }
    function deferResizeLayout() {
        resizeLayoutHold = true
        resizeLayoutTimer.restart()
    }
    onPaneResizingChanged: {
        if (!paneResizing) {
            resizeLayoutTimer.stop()
            resizeLayoutHold = false
        }
    }
    readonly property var appWindow: window
    readonly property var scheduledSessions: backend.desktopPlugins.scheduledSessions
    readonly property var scheduledSessionDetails: backend.desktopPlugins.scheduledSessionDetails
    property double sidebarNowMs: Date.now()
    Timer {
        id: sidebarElapsedClock
        objectName: "sidebarElapsedClock"
        interval: 30000
        repeat: true
        running: window.visible && window.visibility !== Window.Minimized
                 && !window.sidebarLayoutCollapsed && !window.searchVisible
        onTriggered: window.sidebarNowMs = Date.now()
    }
    onVisibilityChanged: if (window.visible && window.visibility !== Window.Minimized) sidebarNowMs = Date.now()
    onSidebarLayoutCollapsedChanged: if (!sidebarLayoutCollapsed) sidebarNowMs = Date.now()
    onSearchVisibleChanged: if (!searchVisible) sidebarNowMs = Date.now()
    readonly property real chatWallpaperAspect: Math.max(1, chatPage.width - (page === "chat" ? 0 : webPane.animatedWidth)) / Math.max(1, chatPage.height)
    property bool wallpaperDialogVisible: false
    readonly property var sharedRequestInspector: requestInspector
    readonly property var conversation: conversationHost.currentPane ? conversationHost.currentPane.view : emptyConversation
    readonly property bool chatWheelScrolling: !!conversationHost.currentPane && conversation.scrollDirection !== 0
    onChatWheelScrollingChanged: backend.sessionPreview.setWheelScrolling(chatWheelScrolling)
    readonly property var chatSelection: conversationHost.currentPane ? conversationHost.currentPane.selection : selectionHandle
    ListView { id: emptyConversation; visible: false; property bool followTail: true; property bool restoring: false }
    // A handle acquired before the first pane exists follows the active pane.
    // Keep editors and pointer handling local to each retained conversation.
    Item {
        id: selectionHandle
        readonly property var target: conversationHost.currentPane?.selection ?? null
        objectName: target ? "" : "chatSelection"
        readonly property bool dragging: !!target?.dragging
        readonly property bool hasSelection: !!target?.hasSelection
        readonly property bool selectionFocused: !!target?.selectionFocused
        property var anchor: null
        property var cursor: null
        property bool syncing: false
        function syncFromPane() {
            syncing = true
            anchor = target?.anchor ?? null
            cursor = target?.cursor ?? null
            syncing = false
        }
        onTargetChanged: syncFromPane()
        Connections {
            target: selectionHandle.target
            function onAnchorChanged() { selectionHandle.syncFromPane() }
            function onCursorChanged() { selectionHandle.syncFromPane() }
        }
        onAnchorChanged: if (!syncing && target) target.anchor = anchor
        onCursorChanged: if (!syncing && target) target.cursor = cursor
        onActiveFocusChanged: if (activeFocus && target) target.forceActiveFocus()
        function refresh() { target?.refresh() }
        function clear() { target?.clear() }
        function selectAll() { target?.selectAll() }
        function copy() { target?.copy() }
    }
    width: 1320; height: 860
    minimumWidth: 1060; minimumHeight: 700
    visible: !backend.loginStartup.background
    title: "Umeko"
    font.family: Theme.fontFamily
    color: Theme.bg
    readonly property bool macChromeLayout: Qt.platform.os === "osx"
    readonly property int titleBarHeight: Math.max(38, Theme.control(38))
    flags: Qt.Window | Qt.FramelessWindowHint
    // Formula images follow the reply text colour, font and screen scale.
    readonly property var mathStyle: [String(Theme.ink), Theme.fontFamily, Theme.font(13), Screen.devicePixelRatio]
    onMathStyleChanged: mathRenderer.setStyle(mathStyle[0], mathStyle[1], mathStyle[2], mathStyle[3])
    property string page: "chat"
    readonly property var settingsPage: settingsLoader.item
    property bool settingsVisited: false
    property bool settingsPreload: false
    property bool firstFrameNotified: false
    onFrameSwapped: {
        // A layout tick can precede the first presented frame. Wait for
        // the swap after reveal before letting indexing compete with it.
        if (conversationHost.historyGeneration >= 0) {
            const generation = conversationHost.historyGeneration
            conversationHost.historyGeneration = -1
            Qt.callLater(backend.recentHistory.frameReady, generation)
        }
        if (!firstFrameNotified) {
            firstFrameNotified = true
            backend.notifyFirstFrameRendered()
        }
    }
    property bool searchVisible: false
    property bool searchFocusPending: false
    property int searchHighlightRow: -1
    function openConversationSearch() {
        if (backend.cowork.active && page === "chat") {
            dropFocusTimer.stop()
            if (coworkLauncher.visible) coworkLauncher.close()
            else coworkLauncher.open()
            return
        }
        cancelSidebarSelection(); page = "chat"; searchVisible = true; searchFocusPending = true
    }
    function closeConversationSearch(clear) {
        if (clear) searchPane.reset()
        searchVisible = false
        searchFocusPending = false
        composer.focusInput()
    }
    onActiveChanged: if (!active && searchVisible) closeConversationSearch(false)
    Timer { id: searchHighlightTimer; interval: 2000; onTriggered: window.searchHighlightRow = -1 }
    Timer { interval: 16; repeat: true; running: window.searchVisible && window.searchFocusPending
        onTriggered: if (!sidebarWidthMotion.moving) { searchPane.focusSearch(); window.searchFocusPending = false } }
    Connections { target: backend.chatSearch
        id: searchJumps
        property var pendingJump: null
        // A newly selected host attaches its ListView on a frame boundary.
        // Wait for that attachment and initial layout before navigating away
        // from the bottom; a callLater can still run while its count is zero.
        property var jumpWaiter: FrameAnimation {
            running: searchJumps.pendingJump !== null
            onTriggered: searchJumps.finishJump()
        }
        function finishJump() {
            const pending = pendingJump
            if (!pending) return
            if (backend.conversationToken !== pending.key
                    || backend.messageModel.openGeneration !== pending.generation) {
                pendingJump = null
                return
            }
            const pane = conversationHost.currentPane
            if (!pane || pane.viewKey !== pending.key || !pane.renderReady
                    || pane.concealed || pane.view.restoring
                    || conversationHost.pendingGeneration >= 0)
                return
            pendingJump = null
            pane.view.jumpToMessage(pending.row)
            window.searchHighlightRow = pending.row
            searchHighlightTimer.restart()
        }
        function onJumpReady(row, entryId) {
            window.page = "chat"; window.searchVisible = false
            chatCover.cancel()
            if (row >= 0 && !backend.cowork.active)
                Qt.callLater(sessionList.revealSearchResult, backend.activeSession)
            pendingJump = row >= 0 ? {row: row, key: backend.conversationToken,
                                      generation: backend.messageModel.openGeneration} : null
        }
    }
    Loader {
        id:petWindowLoader;objectName:"desktopPetWindowLoader"
        active:backend.desktopPlugins.pet.visible
        sourceComponent:Component { DesktopPetWindow { pet:backend.desktopPlugins.pet; hostResizing:window.paneResizing } }
    }
    Loader {
        id: petReminderWindowLoader; objectName: "desktopPetReminderWindowLoader"
        function openReminders() {
            if (item) item.present()
            else setSource(Qt.resolvedUrl("DesktopPetReminderWindow.qml"), { pet: backend.desktopPlugins.pet })
        }
    }
    Loader {
        id: petSoulWindowLoader; objectName: "desktopPetSoulWindowLoader"
        function openSoul() {
            if (item) item.present()
            else setSource(Qt.resolvedUrl("DesktopPetSoulWindow.qml"), { pet: backend.desktopPlugins.pet })
        }
    }
    Loader {
        id: skinCatalogDialogLoader
        function openScope(scope) {
            if (!item) source = Qt.resolvedUrl("SkinCatalogDialog.qml")
            if (item) item.openScope(scope)
        }
    }
    Connections {
        target:backend.desktopPlugins.pet
        function onSkinCatalogRequested(scope) {
            skinCatalogDialogLoader.openScope(scope)
        }
        function onRemindersRequested() {
            petReminderWindowLoader.openReminders()
        }
        function onPersonaManagerRequested() {
            petSoulWindowLoader.openSoul()
        }
        function onRestoreRequested() { window.showNormal();window.raise();window.requestActivate() }
        function onAssistantSettingsRequested() {
            onRestoreRequested()
            backend.desktopPlugins.openPetAssistantSettings()
        }
        function onSettingsRequested() {
            window.showNormal();window.raise();window.requestActivate()
            window.settingsTab=8;window.page="settings"
        }
    }
    // Qt Quick popups and their dimmers share the overlay. The native
    // WebView is a separate child window and needs explicit cutouts.
    function webOcclusions(view) {
        const overlay = Overlay.overlay
        if (!overlay || !view.parent || !view.parent.visible) return []
        const rects = []
        function add(item) {
            if (!item || !item.visible || item === sidebarMenus || item.width <= 0 || item.height <= 0) return
            const point = view.mapFromItem(item.parent, item.x, item.y)
            if (point.x < view.width && point.y < view.height &&
                    point.x + item.width > 0 && point.y + item.height > 0)
                rects.push(Qt.rect(point.x, point.y, item.width, item.height))
        }
        for (const layer of overlay.visibleChildren) add(layer)
        add(toast)
        return rects
    }
    readonly property bool mediaOverlayActive: imageViewer.visible || videoViewer.visible || chatDrop.containsDrag
    property int settingsTab: 0
    onSettingsTabChanged: settingsLoader.pendingAction = null
    property string notification: ""
    property string avatarChatKey: String(Math.random())
    signal cancelSessionDrag()
    property var draggedSession: null
    property rect sidebarDragRect: Qt.rect(0, 0, 0, 0)
    property color sessionDragColor: "transparent"
    // Dragging a sidebar project folder reorders it instead of starting a
    // session transfer, so it uses plain pointer tracking and one write on drop.
    property string draggingProjectId: ""
    property bool draggingProjectPinned: false
    property bool draggingProjectRemote: false
    property string projectDropBeforeId: ""
    property real projectDropLine: -1
    property bool projectDropValid: false
    property real projectDragY: -1
    property real projectDragStartScroll: 0
    function projectDropSlot(y) {
        const rows = sessionList.sidebarRows
        let top = sessionList.originY, matched = false, groupEnd = -1
        for (let i = 0; i < rows.length; ++i) {
            const row = rows[i], height = sessionList.rowHeight(row)
            if (row.kind === "project") {
                // A folder of the other pinned or local/remote group after the
                // matched ones closes the insertion range for this drag.
                if (matched && groupEnd < 0) groupEnd = top
                if ((row.pinned === true) === draggingProjectPinned && (row.isRemote === true) === draggingProjectRemote) {
                    if (y < top + height / 2) return { before: row.id, y: top }
                    matched = true
                    groupEnd = -1
                }
            }
            top += height + sessionList.spacing
        }
        if (!matched) return null
        return { before: "", y: groupEnd >= 0 ? groupEnd : top - sessionList.spacing }
    }
    function updateProjectDrag(viewportY) {
        projectDragY = viewportY
        const slot = projectDropSlot(sessionList.contentY + viewportY)
        projectDropBeforeId = slot ? slot.before : ""
        projectDropValid = !!slot && slot.before !== draggingProjectId
        projectDropLine = projectDropValid ? slot.y : -1
    }
    function finishProjectDrag(source, before, commit) {
        // Persist before clearing the drag: both steps mutate the sidebar model
        // and may recycle the delegate that handled this gesture.
        if (commit && source) backend.moveProject(source, before)
        endProjectDrag()
    }
    function endProjectDrag() {
        draggingProjectId = ""
        draggingProjectPinned = false
        draggingProjectRemote = false
        projectDropBeforeId = ""
        projectDropLine = -1
        projectDropValid = false
        projectDragY = -1
        projectDragStartScroll = 0
    }
    property string pendingSidebarId: ""
    property string pendingSidebarKind: ""
    property string pendingSidebarTitle: ""
    property int sidebarToken: 0
    property bool sidebarPrepared: false
    property var pendingSidebarProject: null
    readonly property bool sidebarSwitching: pendingSidebarId.length > 0
    function cancelSidebarSelection() {
        sidebarToken++; pendingSidebarId = ""; pendingSidebarProject = null
        backend.sessionPreview.cancel(); chatCover.cancel()
    }
    function inviteDraggedSession(identifier) {
        if (!backend.sessionGroup.candidates.some(candidate => candidate.id === identifier)) return false
        if (!groupPageOpen) showSessionGroup()
        Qt.callLater(() => workspaceGroupLoader.item?.inviteSession(identifier))
        return true
    }
    function showSessionGroup() {
        cancelSidebarSelection()
        modelPopup.close()
        subagentMatrix.close()
        backend.sessionGroup.refreshMembers()
        workspaceGroupLoader.visited = true
        page = "sessionGroup"
    }
    property bool revealPickedSession: false
    function openAttachedSession(item) {
        const row = backend.attachedSessionTarget(item.sessionId || "")
        if (!row.id) {
            backend.toast("原会话不可用，无法跳转")
            return
        }
        window.selectSidebar(row, null, true)
    }
    function selectSidebar(row, anchor, reveal) {
        if (row.kind === "projectMore") {
            if (anchor) sessionPicker.showAt(anchor.mapToItem(Overlay.overlay, anchor.width + 19, anchor.height / 2), row.ownerId, row.title)
            return
        }
        if (row.kind === "coworkType") {
            backend.cowork.toggleType(row.typeId)
            return
        }
        if (row.kind === "coworkMore") {
            backend.cowork.toggleGroupExpanded(row.typeId)
            return
        }
        if (row.kind === "coworkDraft") {
            cancelSidebarSelection()
            page = "chat"
            backend.cowork.openDraft(row.instanceId)
            return
        }
        if (row.selected && !sidebarSwitching && (row.kind === "session" || !backend.activeSession)) {
            if (row.kind === "project" && !backend.openProject(row.id)) showProjectRecovery(row, false)
            else window.page = "chat"
            return
        }
        backend.cancelDraftComposition()
        sidebarToken++
        revealPickedSession = !!reveal
        pendingSidebarKind = row.kind; pendingSidebarTitle = row.title; pendingSidebarId = row.id
        pendingSidebarProject = row.kind === "project" ? row : null
        sidebarPrepared = false
        window.page = "chat"
        // Warm panes already contain their controls and text layouts.
        const cached = backend.cachedConversationToken(row.id)
        if (cached && conversationHost.canReusePane(cached, backend.cachedConversationModel(cached),
                                                     backend.conversationBodyEpoch(cached), false)) chatCover.cancel()
        else chatCover.begin()
        if (pendingSidebarKind === "project") {
            backend.sessionPreview.cancel()
            sidebarPrepared = true
            Qt.callLater(window.commitSidebarSelection)
        } else {
            // Start the background read on selection. Committing the view
            // stays queued so later selections can supersede this one.
            backend.sessionPreview.prepare(pendingSidebarId, sidebarToken)
        }
    }
    function commitSidebarSelection() {
        if (!sidebarSwitching || !sidebarPrepared) return
        const token = sidebarToken
        const project = pendingSidebarProject
        const ok = project ? backend.openProject(pendingSidebarId) : backend.sessionPreview.activate(token)
        if (token !== sidebarToken) return
        if (!ok && !project && backend.sessionPreview.reloading(token)) {
            sidebarPrepared = false
            chatCover.begin()
            return
        }
        pendingSidebarId = ""
        pendingSidebarProject = null
        if (ok && revealPickedSession) {
            backend.revealActiveSession()
            Qt.callLater(sessionList.revealSearchResult, backend.activeSession)
        }
        if (!ok && project) {
            chatCover.cancel()
            showProjectRecovery(project, false)
            return
        }
        if (!ok) { window.notification = I18n.t("暂时无法打开所选聊天，请重试"); toastTimer.restart() }
        // A retained conversation was never covered; it appears directly.
        if (chatCover.loading) chatCover.contentReady()
    }
    Connections {
        target: backend.sessionPreview
        function onReady(token, ok) {
            if (token !== window.sidebarToken || !window.sidebarSwitching) return
            if (ok) {
                window.sidebarPrepared = true
                // Cached panes are already warm and have no cover; commit right
                // away instead of waiting for another render tick under basic loop.
                if (!chatCover.loading) window.commitSidebarSelection()
                else Qt.callLater(window.commitSidebarSelection)
            }
            else { window.pendingSidebarId = ""; chatCover.cancel() }
        }
    }
    Timer {
        id: recentTranscriptPrefetch
        interval: 900
        onTriggered: backend.sessionPreview.prefetchRecent()
    }
    Connections {
        target: backend
        function onJobDone(name, result) {
            if (name === "index" && result.ok)
                recentTranscriptPrefetch.restart()
        }
    }
    property real webPreferredWidth: 0
    readonly property real webMinimumWidth: 320
    readonly property real chatMinimumWidth: 320
    readonly property bool groupPageOpen: page === "sessionGroup"
    onGroupPageOpenChanged: if (!groupPageOpen) webPane.dismiss()
    readonly property bool previewSidebarCollapsed: webPane.opened && (page === "chat" || groupPageOpen) && width - Math.min(sidebarPreferredWidth, sidebarMaximumWidth) < chatMinimumWidth + webMinimumWidth
    // Settings has its own navigation. Temporary toggles here must not change
    // the saved chat layout or reset the session list's scroll position.
    property bool settingsSidebarExpanded: false
    readonly property bool sidebarLayoutCollapsed: page === "settings" ? !settingsSidebarExpanded
        : !searchVisible && (sidebarCollapsed || previewSidebarCollapsed)
    readonly property real webMaximumWidth: Math.max(webMinimumWidth, mainArea.width - chatMinimumWidth)
    function showChatWidthLimitHint() {
        const text = Character.scene("layout.tooNarrow", "")
        if (welcome.visible) { welcomeMascot.say(text); return }
        const row = conversation.itemAtIndex(conversation.count-1)
        const mascot = row ? row.replyMascot : null
        if (mascot && mascot.visible) {
            const point = mascot.mapToItem(conversation,0,0)
            if (point.y >= 0 && point.y+mascot.height <= conversation.height) { mascot.say(text); return }
        }
        widthLimitMascot.say(text)
    }
    property real sidebarPreferredWidth: backend.sidebarWidth
    property bool sidebarCollapsed: backend.sidebarCollapsed
    readonly property real sidebarMinimumWidth: 200
    readonly property real sidebarCollapseThreshold: 140
    readonly property real sidebarMaximumWidth: Math.min(480, width - 760)
    property bool sidebarCollapseHintPending: false
    function showSidebarCollapseHint() {
        if (!sidebarCollapseHintPending || !sidebarLayoutCollapsed || sidebarWidthMotion.moving) return
        sidebarCollapseHintPending = false
        sidebarToggle.flashCollapseHint()
    }
    function saveSidebarLayout() {
        backend.saveSidebarLayout(Math.round(sidebarPreferredWidth), sidebarCollapsed)
        sidebarPreferredWidth = backend.sidebarWidth
        sidebarCollapsed = backend.sidebarCollapsed
    }
    function toggleSidebar() {
        sidebarCollapseHintPending = false; sidebarToggle.stopCollapseHint()
        if (page === "settings") {
            settingsSidebarExpanded = !settingsSidebarExpanded
            return
        }
        sidebarCollapsed = !sidebarCollapsed; saveSidebarLayout()
    }
    function settings(tab) {
        settingsLoader.pendingAction = null
        settingsTab = tab === 2 ? 1 : tab
        page = "settings"
    }
    function runSettingsAction(action) {
        settingsLoader.pendingAction = action
        if (settingsPage) Qt.callLater(settingsLoader.applyPendingAction)
    }
    function openVoiceInputSettings() { settings(13); runSettingsAction(page => page.openTranscriptionSettings()) }
    property bool pendingExternalIrodori: false
    function openSpeechSettings(externalIrodori) {
        settings(13)
        runSettingsAction(page => {
            page.openSpeechSettings()
            pendingExternalIrodori = !!externalIrodori
        })
    }
    function openDatabaseChat() {
        // groupPageOpen is derived from page.
        window.page = "chat"
        if (!backend.database.sessionSupported || backend.historyOnly || !backend.desktopPlugins.openPage("database")) {
            backend.toast("当前会话暂不支持本地数据库，已切回对话页面。")
            return false
        }
        backend.database.viewRequested("library", "")
        return true
    }
    function openDatabaseSettings() { settings(15) }
    readonly property bool localCapabilitiesVisible: !!capabilitiesDialog.item?.visible
    function openLocalCapabilities(packageId) {
        backend.localCapabilities.ensureRefreshed()
        capabilitiesDialog.packageId = packageId
        if (capabilitiesDialog.item) capabilitiesDialog.showPackage()
        else capabilitiesDialog.active = true
    }
    Loader {
        id: capabilitiesDialog
        property string packageId: ""
        active: false
        source: active ? Qt.resolvedUrl("LocalCapabilitiesDialog.qml") : ""
        function showPackage() {
            item.packageId = packageId
            item.open()
        }
        onLoaded: showPackage()
    }
    function finishProviderWelcome(focusChat) {
        if (!backend.dismissProviderWelcome()) return
        welcomeOverlay.finished = true
        if (focusChat) composer.focusInput()
    }
    function openWorkbenches() {
        if (!backend.desktopSettings.workbenchEnabled) return
        closeConversationSearch(false)
        cancelSidebarSelection()
        modelPopup.close()
        subagentMatrix.close()
        if (backend.cowork.active) backend.cowork.leave()
        page = "workbench"
    }
    Connections {
        target: backend.workbenches
        function onLaunched() {
            window.page = "chat"
            Qt.callLater(window.focusWorkArea)
        }
        function onReviewRequested() { workbenchReview.active = true }
        function onChanged() {
            if (window.page === "workbench" && !backend.desktopSettings.workbenchEnabled)
                window.page = "chat"
        }
    }
    Loader {
        id: workbenchReview
        active: false
        source: "WorkbenchReview.qml"
        onLoaded: {
            item.closed.connect(() => { workbenchReview.active = false })
            item.open()
        }
    }
    function openCowork() {
        closeConversationSearch(false)
        cancelSidebarSelection()
        modelPopup.close()
        subagentMatrix.close()
        page = "chat"
        backend.cowork.toggle()
        Qt.callLater(window.focusWorkArea)
    }
    function editCoworkType(id, folder, createInstance) {
        coworkEditorLoader.pendingFolder = folder || ""
        coworkEditorLoader.createInstanceAfterSave = !!createInstance
        coworkEditorLoader.ensureLoaded()
        coworkEditorLoader.item.begin(id)
    }
    function createCoworker(source, folder) {
        coworkSessionLoader.ensureLoaded()
        coworkSessionLoader.item.beginInstance(source || "", folder || "", "", "create")
    }
    function manageCoworker(id, action) {
        coworkSessionLoader.ensureLoaded()
        coworkSessionLoader.item.beginInstance("", "", id, action)
    }
    readonly property bool coworkFeatureView: backend.cowork.sidebarView !== "time"
    // The plus button of a feature row, the Cowork launcher's capabilities and
    // the feature menu all start a conversation the same way.
    function startFeatureSession(typeId, point) {
        cancelSidebarSelection()
        const result = backend.cowork.startFeatureSession(typeId)
        if (result === "choose") {
            sidebarMenus.chooseInstance(typeId, point || sidebarMenus.mapFromItem(coworkSessions, 24, 0))
            return
        }
        if (result !== "started") return
        searchVisible = false
        page = "chat"
        Qt.callLater(window.focusWorkArea)
    }
    function startInstanceSession(instanceId) {
        cancelSidebarSelection()
        searchVisible = false
        page = "chat"
        backend.cowork.newTask(instanceId, "")
        Qt.callLater(window.focusWorkArea)
    }
    function openCoworkContentSearch(query) {
        dropFocusTimer.stop()
        if (coworkLauncher.visible) coworkLauncher.close()
        cancelSidebarSelection(); page = "chat"
        searchPane.openFromLauncher(query || "")
        searchVisible = true; searchFocusPending = true
    }
    readonly property bool coworkEmpty: backend.cowork.active && !backend.cowork.activeRole
    readonly property bool canRenameActiveSession: window.page === "chat"
        && !window.groupPageOpen
        && !window.coworkEmpty
        && !window.sidebarSwitching
        && !backend.historyOnly
        && !backend.cowork.builderMode
        && !backend.sessionFiles.busy
        && backend.activeSession.length > 0
    function openActiveSessionRename() {
        if (!canRenameActiveSession) return
        sidebarMenus.renameSession(backend.activeSession, backend.sessionTitle)
    }
    readonly property bool studyBuddyActive: !!backend.cowork.study.instanceId
    property string studySidebarInstance: ""
    property bool studySidebarExpanded: true
    readonly property bool analysisDatabaseActive: !!backend.database.analysisPanel
    onAnalysisDatabaseActiveChanged: Qt.callLater(syncAnalysisPane)
    function syncAnalysisPane() {
        // Let the toggle finish before replacing its pane. Leave previews and collapsed panes alone.
        if (page !== "chat" || !studySidebarExpanded || !webPane.opened
                || backend.cowork.study.workspaceType !== "data") return
        if (webPane.mode === (analysisDatabaseActive ? "study" : "database")) showCoworkSidebar()
    }
    function showCoworkSidebar() {
        if (backend.database.analysisPanel && backend.desktopPlugins.openPage("database")) {
            if (!webPane.opened || webPane.mode !== "database") webPane.showPlugin()
            return
        }
        webPane.showStudyBuddy()
    }
    function syncStudySidebar() {
        const instance = backend.cowork.study.instanceId
        if (studySidebarInstance !== instance) {
            studySidebarInstance = instance
            studySidebarExpanded = true
        }
        if (instance && studySidebarExpanded && page === "chat") showCoworkSidebar()
    }
    function focusWorkArea() {
        // Open search or a sidebar menu keeps the keyboard focus, for example
        // the instance chooser a launcher capability opens.
        if (searchVisible || sidebarMenus.menuOpen || sessionPicker.visible) return
        if (page !== "chat" || coworkSessionLoader.item?.visible || coworkEditorLoader.item?.visible) return
        if (coworkEmpty) coworkHomeLoader.item?.forceActiveFocus()
        else composer.focusInput()
    }
    function startChat() {
        cancelSidebarSelection()
        if (backend.cowork.active) {
            searchVisible = false
            page = "chat"
            backend.cowork.showOverview()
            Qt.callLater(window.focusWorkArea)
        } else {
            workspacePicker.openForConversation()
        }
    }
    function startProjectChat(row) {
        cancelSidebarSelection()
        if (backend.openProject(row.id, true)) showOpenedProject(true)
        else showProjectRecovery(row, true)
    }
    function startExternalProjectChat(row) {
        cancelSidebarSelection()
        if (!row) return
        if (backend.newExternalPiSessionIn(row.path || "")) showOpenedProject(true)
    }
    function showProjectRecovery(row, newSession) {
        if (row.isRemote) {
            window.notification = I18n.t("工作目录不存在")
            toastTimer.restart()
        } else {
            sidebarMenus.recoverProject(row, newSession)
        }
    }
    function showOpenedProject(newSession) {
        searchVisible = false
        page = "chat"
        if (newSession) Qt.callLater(composer.focusInput)
    }
    function focusChatInput() {
        if (window.visibility === Window.Minimized) window.showNormal()
        window.raise(); window.requestActivate(); composer.focusInput(); dropFocusTimer.restart()
    }
    function acceptChatFiles(urls) { const accepted = backend.addAttachments(JSON.stringify(urls)); if (accepted) { modelPopup.close(); focusChatInput() }; return accepted }
    function attachChatFile(path) { backend.attachChatboxFile(path); imageViewer.close(); focusChatInput() }
    function attachChatUrl(url) { backend.attachChatboxUrl(url); focusChatInput() }
    function previewChatWeb(item, conversation) {
        const url = backend.normalizeWebUrl(item.url || item.path || "")
        if (!url) return
        const title = item.title || item.name || ""
        if (conversation && backend.desktopSettings.webDisplay === "embedded" && backend.webviewAvailable)
            webPane.submit(url, title, conversation)
        else backend.openWebPreview(url, title)
    }
    function previewChatDocument(item, sourceWidget, conversation) {
        if (!item.replyFile && backend.openExternalHtml(item.path)) return
        if (!groupPageOpen) window.page = "chat"
        webPane.showDocument(item, sourceWidget || "", conversation)
    }
    function showSubagentGroup(agents, anchor) {
        if (subagentMatrix.desiredOpen && subagentMatrix.parent === anchor) { subagentMatrix.close(); return }
        subagentMatrix.agents = agents; subagentMatrix.parent = anchor; subagentMatrix.open()
    }
    // Request id of the server file being fetched for a remote chat item.
    property string remoteOpenRequest: ""
    function previewVideo(item) {
        remoteOpenRequest = ""
        videoViewer.show(item)
    }
    function previewDraftAttachment(item) {
        remoteOpenRequest = ""
        if (item.kind === "web") { previewChatWeb(item); return }
        if (item.source === "remote" && !item.localPath) {
            remoteOpenRequest = backend.remoteFiles.open(item, "draft")
            return
        }
        // Resolve on click only. Draft images have a URL in 'preview', unlike chat media.
        // For a pasted file in a remote workspace the local copy is available
        // even while its upload is in progress. Never treat a server path as local.
        const info = backend.chatboxFileInfo(item.localPath || item.path)
        if (!info.path) { backend.toast("文件已移动或不存在"); return }
        const document = info.kind === "file" && /\.(pdf|xlsx)$/i.test(info.path)
            ? Object.assign({}, info, {kind: info.path.split(".").pop().toLowerCase()}) : info
        if (["markdown", "code", "text", "pdf", "xlsx"].includes(document.kind)) {
            const mode = webPane.opened ? webPane.mode : ""
            const conversation = mode === "side" ? backend.sideChat.conversation
                : mode === "subagent" ? backend.subagents.conversation : null
            previewChatDocument(document, mode === "plugin" ? backend.desktopPlugins.page.id : "", conversation)
        } else if (info.kind === "audio") {
            chatboxAudio.toggle("draft:" + item.id, info.path)
        } else if (info.kind === "file" || (info.kind === "image" && !info.preview)) {
            // A preview click must not launch an executable via the OS file association.
            backend.toast(info.previewNote || "暂不支持预览此附件")
        } else previewChatImage(info)
    }
    function previewChatImage(item, siblings) {
        if (item.kind === "web") { previewChatWeb(item); return }
        // Remote items never fall back to a local file check: a Windows server
        // path can name a different file on this PC. A whole copy already here
        // (serverBytes set by the runtime on delivered items, by remote_chat_files
        // on fetched rows) is shown as is, with its siblings; otherwise the
        // server file is fetched.
        if (backend.remoteFiles && backend.remoteFiles.describe(item).serverPath && !backend.remoteFiles.useCopy(item)) { remoteOpenRequest = backend.remoteFiles.open(item, "preview"); return }
        const info = item.url && item.preview !== undefined ? item : backend.chatboxFileInfo(item.path)
        if (info.kind === "video") { previewVideo(info); return }
        if (["markdown", "code", "text"].includes(info.kind)) { previewChatDocument(info); return }
        if (info.kind === "image" && info.preview) imageViewer.show(info, siblings || [info])
        else backend.openChatboxPath(item.path, false)
    }
    Timer { id: dropFocusTimer; interval: 80; onTriggered: if (!coworkLauncher.visible && !window.coworkEmpty) { backend.activateChatWindow(); composer.focusInput() } }
    readonly property bool conversationVisible: page === "chat" && !coworkEmpty && visible && visibility !== Window.Minimized && active
    Connections {
        target: backend
        function onOpenVisionSettingsRequested() {
            window.settings(13)
            window.runSettingsAction(page => page.openMultimodalCategory("vision"))
        }
        function onApprovalChanged() {
            if (!backend?.pendingApproval?.visionSetup) return
            if (!window.visible || window.visibility === Window.Minimized) window.showNormal()
            window.raise()
            window.requestActivate()
        }
    }
    onPageChanged: {
        settingsLoader.pendingAction = null
        if (page !== "settings") backend.cancelVisionSetup()
        if (videoViewer.visible) videoViewer.close()
        if (page === "settings") {
            settingsSidebarExpanded = false
            searchVisible = false
            searchFocusPending = false
            settingsVisited = true
            backend.ensureSettingsDependenciesReady()
        }
        if (page !== "chat") {
            cancelSidebarSelection()
            webPane.dismiss()
        } else syncStudySidebar()
    }
    onConversationVisibleChanged: backend.setConversationVisible(conversationVisible)
    Component.onCompleted: {
        backend.setConversationVisible(conversationVisible)
        mathRenderer.setStyle(mathStyle[0], mathStyle[1], mathStyle[2], mathStyle[3])
    }
    Shortcut { sequence: "Ctrl+N"; onActivated: window.startChat() }
    Shortcut { sequence: "Ctrl+K"; onActivated: window.openConversationSearch() }
    Shortcut { sequence: "Ctrl+S"; enabled: window.page === "chat" && !window.coworkEmpty && !chatCover.visible && !composer.backgroundJobDetailsVisible && !webPane.subagentInputFocused && !webPane.sideInputFocused && !webPane.pluginInputFocused; onActivated: composer.sendMessage(true) }
    // Claude Desktop opens its side chat with Ctrl+; (code.claude.com/docs/en/desktop).
    Shortcut { objectName: "sideChatShortcut"; sequence: "Ctrl+;"; enabled: window.page === "chat" && !window.coworkEmpty && backend.sideChat.state.available; onActivated: window.toggleSideChat() }
    function toggleSideChat() { if (webPane.opened && webPane.mode === "side") { webPane.dismiss(); composer.focusInput() } else backend.desktopPlugins.openPage("side-chat") }
    readonly property string voiceInputDestination: activeFocusItem?.objectName === "globalAgentInput" ? "global"
        : webPane.sideInputFocused ? "side" : webPane.subagentInputFocused ? "subagent" : "main"
    Shortcut { sequence: "Ctrl+,"; onActivated: window.settings(0) }
    Shortcut { sequence: "Ctrl+B"; onActivated: window.toggleSidebar() }
    Shortcut {
        objectName: "renameSessionShortcut"
        sequence: "F2"
        enabled: window.canRenameActiveSession
            && !window.searchVisible
            && !sidebarMenus.modalOpen
            && !coworkLauncher.visible && !sessionPicker.visible
            && !coworkSessionLoader.item?.visible
            && !coworkEditorLoader.item?.visible
            && !modelPopup.visible
            && !subagentMatrix.visible
            && !workspacePicker.visible
            && !skinCatalogDialogLoader.item?.visible
            && !window.localCapabilitiesVisible
            && !window.wallpaperDialogVisible
            && !window.mediaOverlayActive
            && !chatCover.visible
            && !requestInspector.visible
            && !welcomeOverlay.visible
            && !composer.slashVisible
            && !composer.backgroundJobDetailsVisible
            && !webPane.sideInputFocused
            && !webPane.subagentInputFocused
            && !webPane.pluginInputFocused
            && activeFocusItem?.objectName !== "globalAgentInput"
            && !window.approvalPending
        onActivated: window.openActiveSessionRename()
    }
    Shortcut { sequences: [StandardKey.Copy]; enabled: chatSelection.activeFocus && chatSelection.hasSelection; onActivated: Qt.callLater(chatSelection.copy) }
    Shortcut { sequences: [StandardKey.SelectAll]; enabled: chatSelection.activeFocus; onActivated: chatSelection.selectAll() }
    Shortcut {
        sequence: "Escape"
        enabled: !sessionPicker.visible && !coworkLauncher.visible && !window.wallpaperDialogVisible && !composer.slashVisible && !workspacePicker.visible && !sidebarMenus.renameOpen && !window.approvalPending && !window.mediaOverlayActive
        onActivated: {
            if (window.draggingProjectId) window.endProjectDrag()
            else if (window.draggedSession) window.cancelSessionDrag()
            else if (composer.backgroundJobDetailsVisible) composer.closeBackgroundJobDetails()
            else if (window.searchVisible) window.closeConversationSearch(false)
            else if (workbenchReview.active) workbenchReview.item.close()
            else if (window.page === "workbench") workbenchLoader.item.back()
            else if (window.page === "settings") window.page = "chat"
            else if (composer.contextMenu.menuOpen) composer.contextMenu.back()
            else if (modelPopup.visible) modelPopup.close()
            else if (chatSelection.selectionFocused && chatSelection.hasSelection) chatSelection.clear()
        }
    }
    Connections {
        target: backend.remoteFiles
        // The "reading" toast belongs to the request: hide it once the request ends
        // instead of leaving it for the full toast interval over the opened preview.
        function onLoadingChanged() {
            if (!backend.remoteFiles.loading && window.notification === "正在读取服务器文件…") { window.notification = ""; toastTimer.stop() }
        }
        function onOpened(requestId, info) {
            if (requestId !== window.remoteOpenRequest) return
            window.remoteOpenRequest = ""
            if (["markdown", "code", "text"].includes(info.kind)) window.previewChatDocument(info)
            else if (info.kind === "video") window.previewVideo(info)
            else if (info.kind === "image" && info.preview) imageViewer.show(info, [info])
            else window.remoteOpenRequest = backend.remoteFiles.open(info, "external")
        }
    }
    Connections { target: backend; function onToast(message) { window.notification = message; toastTimer.restart() }
        function onViewAboutToChange() { webPane.parkBrowser() }
        function onViewChanged() {
            if (videoViewer.visible && videoViewer.session !== backend.activeSession) videoViewer.close()
            window.avatarChatKey = String(Math.random())
            const hadWorkspace = webPane.opened && (webPane.mode === "study" || webPane.mode === "database")
            window.syncStudySidebar()
            if ((!window.studyBuddyActive || !window.studySidebarExpanded) && backend.desktopPlugins.page.id !== "global-agents") webPane.dismiss()
            webPane.restoreBrowser()
            // Give the incoming conversation its final width before laying out its rows.
            // Explicit panel toggles still animate.
            if (hadWorkspace !== (webPane.opened && (webPane.mode === "study" || webPane.mode === "database")))
                webPane.snapWidth()
        }
        function onWebRequested(url, title) { if (backend.desktopSettings.webDisplay === "external") backend.openWebPreview(url,title); else {if (!window.groupPageOpen) window.page = "chat"; webPane.submit(url, title)} }
        function onDesktopSettingsChanged() {
            if (backend.desktopSettings.webDisplay !== "external") return
            for (const item of Object.values(webPane.browsers)) item.opened = false
            if (webPane.mode === "web" || webPane.mode === "document" && backend.documentPreview.state.fileType === "html") webPane.dismiss()
        }
        function onDocumentRequested(path, title, kind) { window.previewChatDocument({path:path, title:title, kind:kind}) }
        function onWidgetDocumentRequested(path, title, kind, widget) {
            // Task records keep a remote project's files by server path; preview them from the server.
            if (widget === "task-records" && backend.remoteProjectConfig.previewRecordedFile(path, title)) return
            const info = backend.chatboxFileInfo(path)
            if (info.kind === "video") { window.previewChatImage(info); return }
            if (info.kind === "image") {
                if (info.preview) window.previewChatImage(info)
                else backend.toast(info.previewNote)
                return
            }
            window.previewChatDocument({path, title, kind}, widget)
        }
    }
    Connections { target: backend; function onLayoutChanged() { window.sidebarPreferredWidth = backend.sidebarWidth; window.sidebarCollapsed = backend.sidebarCollapsed } }
    Timer {
        id: toastTimer; objectName: "toastTimer"; interval: 4200
        // Downloading a whole server file or reading one for the preview can take
        // minutes on a slow link; keep its notice until the transfer ends.
        onTriggered: {
            if ((backend.desktopPlugins.serverNotices && backend.desktopPlugins.serverNotices.includes(window.notification))
                    || (window.notification === "正在读取服务器文件…" && backend.remoteFiles && backend.remoteFiles.loading)) restart()
            else window.notification = ""
        }
    }
    Connections { target: backend; function onToastWithdrawn(message) { if (window.notification === message) { toastTimer.stop(); window.notification = "" } } }
    Connections {
        target: backend.desktopPlugins
        // A transfer that ends without a newer message (superseded, or the session
        // changed) takes its notice with it instead of leaving it for a full interval.
        function onServerNoticesChanged() {
            const notice = window.notification
            if ((notice === "正在从服务器下载完整文件…" || notice === "正在读取服务器文件…")
                    && !backend.desktopPlugins.serverNotices.includes(notice)
                    && !(notice === "正在读取服务器文件…" && backend.remoteFiles && backend.remoteFiles.loading)) { window.notification = ""; toastTimer.stop() }
        }
    }
    RequestDetails { id: requestInspector }
    Connections { target: backend; function onRequestDetailsRequested(identifier) { requestInspector.show(identifier) } }
    Loader {
        id: coworkSessionLoader
        function ensureLoaded() {
            if (!item) setSource(Qt.resolvedUrl("CoworkSessionDialog.qml"), { parent: Overlay.overlay, service: backend.cowork })
        }
        function unloadIfClosed() {
            if (item && !item.visible) setSource("")
        }
    }
    Connections {
        target: coworkSessionLoader.item
        function onNewTypeRequested(folder) { window.editCoworkType("", folder, true) }
        function onConfigured() {
            window.page = "chat"
            Qt.callLater(composer.focusInput)
        }
        function onClosed() { Qt.callLater(coworkSessionLoader.unloadIfClosed) }
    }
    Loader {
        id: coworkEditorLoader
        property string pendingFolder: ""
        property bool createInstanceAfterSave: false
        function ensureLoaded() {
            if (!item) setSource(Qt.resolvedUrl("CoworkEditor.qml"), { parent: Overlay.overlay, service: backend.cowork })
        }
        function unloadIfClosed() {
            if (item && !item.visible) setSource("")
        }
    }
    Connections {
        target: coworkEditorLoader.item
        function onSaved(identifier, created) {
            if (created && coworkEditorLoader.createInstanceAfterSave) window.createCoworker(identifier, coworkEditorLoader.pendingFolder)
        }
        function onClosed() { Qt.callLater(coworkEditorLoader.unloadIfClosed) }
    }
    Connections {
        target: backend.cowork
        function onCreateRequested(template, folder) { window.createCoworker(template, folder) }
        function onTaskRequested(identifier) {
            window.cancelSidebarSelection()
            coworkSessionLoader.ensureLoaded()
            coworkSessionLoader.item.begin(identifier)
        }
    }
    SidebarSessionPicker {
        id: sessionPicker
        parent: Overlay.overlay
        nowMs: window.sidebarNowMs
        onChosen: (session, fromRecent) => {
            if (fromRecent && session.projectId && backend.projectRows.some(
                    r => r.kind === "project" && r.id === session.projectId && r.collapsed))
                backend.toggleProject(session.projectId)
            window.selectSidebar(session, null, fromRecent)
            if (fromRecent && !window.sidebarSwitching)
                Qt.callLater(sessionList.revealSearchResult, backend.activeSession)
        }
        Connections {
            target: window
            function onSidebarLayoutCollapsedChanged() { if (window.sidebarLayoutCollapsed) sessionPicker.close() }
            function onSearchVisibleChanged() { if (window.searchVisible) sessionPicker.close() }
            function onPageChanged() { if (sessionPicker.visible) sessionPicker.close() }
        }
        readonly property bool coworkMode: backend.cowork.active
        onCoworkModeChanged: if (visible) close()
    }
    CoworkLauncher {
        id: coworkLauncher
        parent: Overlay.overlay
        service: backend.cowork
        onAbilityChosen: identifier => window.startFeatureSession(identifier, null)
        onContentSearchRequested: query => window.openCoworkContentSearch(query)
        onSessionChosen: row => window.selectSidebar(row)
        onClosed: if (!window.sidebarSwitching) Qt.callLater(window.focusWorkArea)
    }
    FolderDialog { id: folderDialog; title: I18n.t("选择工作目录"); onAccepted: workspacePicker.chooseLocalUrl(selectedFolder.toString()) }
    Loader {
        id: workspacePicker
        visible: !!item?.visible
        function picker() {
            if (!item) setSource("WorkspacePicker.qml", {
                allowRemote: Qt.binding(() => backend.desktopSettings.remoteWorkspaceEnabled === true)
            })
            return item
        }
        function openPicker() { picker().openPicker() }
        function openForConversation() { picker().openForConversation() }
        function chooseLocalUrl(url) { picker().chooseLocalUrl(url) }
    }
    Connections {
        target: workspacePicker.item
        function onBrowseLocalRequested() { folderDialog.open() }
        function onProjectSessionRequested(row) { window.startProjectChat(row) }
        function onWorkspaceSelected() {
            window.searchVisible = false
            window.page = "chat"
            Qt.callLater(composer.focusInput)
        }
    }
    FloatingMenu {
        id: projectRuntimeMenu
        objectName: "projectRuntimeMenu"
        property var targetRow: null
        function openFor(row, anchorItem) {
            targetRow = row
            const pt = anchorItem.mapToItem(window.contentItem, 0, anchorItem.height + 2)
            parent = window.contentItem
            openAt(pt)
        }
        ContextAction {
            objectName: "projectRuntimeBuiltin"
            text: I18n.t("Umeko 原生（默认）")
            glyph: "plus"
            onTriggered: if (projectRuntimeMenu.targetRow) window.startProjectChat(projectRuntimeMenu.targetRow)
        }
        ContextAction {
            objectName: "projectRuntimeExternal"
            text: I18n.t("外部 Pi")
            glyph: "tool-pi"
            onTriggered: if (projectRuntimeMenu.targetRow) window.startExternalProjectChat(projectRuntimeMenu.targetRow)
        }
    }
    FileDialog { id: attachmentDialog; title: I18n.t("添加文件"); fileMode: FileDialog.OpenFiles; onAccepted: window.acceptChatFiles(selectedFiles.map(url => url.toString())) }
    ImagePreview { id: imageViewer }
    Loader {
        id: videoViewer
        visible: !!item?.visible
        readonly property string session: item?.session ?? ""
        function close() { item?.close() }
        function show(info) {
            if (!item) source = "VideoPreview.qml"
            item.show(info)
        }
    }
    onVisibleChanged: {
        if (visible) sidebarNowMs = Date.now()
        else if (videoViewer?.visible) videoViewer.close()
    }

    Rectangle { anchors.fill: parent; color: "transparent"; border.color: Theme.line; z: 30 }
    WindowResizeHandles { anchors.fill: parent; z: 100; targetWindow: window }

    AppInstallDialog { id: installConfirmation; about: backend.appAbout }
    Connections {
        target: backend.appAbout
        function onConfirmationRequired() {
            if (window.page !== "settings" || window.settingsTab !== 6) installConfirmation.open()
        }
    }

    Item {
        id: header
        objectName: "windowTopBar"
        anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
        height: window.titleBarHeight
        z: 20

        readonly property real settingsWidth: window.page === "settings" && settingsLoader.item && window.sidebarLayoutCollapsed ?
            settingsLoader.item.navWidth : 0
        Rectangle { anchors.fill: parent; color: header.settingsWidth ? Theme.settingsBg : Theme.bg }
        Rectangle {
            anchors.left: parent.left; anchors.top: parent.top; anchors.bottom: parent.bottom
            width: header.settingsWidth || sidebar.width; visible: width > 0.5
            color: header.settingsWidth ? Theme.settingsSide : Theme.sidebarFill
            Rectangle { width: 1; anchors.right: parent.right; anchors.top: parent.top; anchors.bottom: parent.bottom; color: Theme.line }
        }
        Rectangle {
            x: header.settingsWidth || (window.macChromeLayout ? sidebar.width : 0)
            width: Math.max(0, parent.width - x)
            anchors.bottom: parent.bottom
            height: 1; color: Theme.line; opacity: 0.7
        }
        TitleBarDrag { objectName: "mainTitleDrag"; anchors.fill: parent; enabled: !chatSelection.dragging; targetWindow: window }

        MacTrafficLights {
            id: macTrafficLights
            objectName: "macTrafficLights"
            visible: window.macChromeLayout
            x: 14
            anchors.verticalCenter: parent.verticalCenter
            activeWindow: window.active
            maximized: window.visibility === Window.FullScreen
            onCloseClicked: window.close()
            onMinimizeClicked: window.showMinimized()
            onMaximizeClicked: window.visibility === Window.FullScreen ? window.showNormal() : window.showFullScreen()
        }

        ActionButton {
            id: sidebarToggle; objectName: "toggleSidebarButton"; glyph: "layout"; quiet: true
            x: window.macChromeLayout ? macTrafficLights.x + macTrafficLights.implicitWidth + 14 : 10
            anchors.verticalCenter: parent.verticalCenter
            width: Theme.control(28); height: Theme.control(28)
            hint: window.sidebarLayoutCollapsed ? I18n.t("展开侧栏（Ctrl+B）") : I18n.t("收起侧栏（Ctrl+B）")
            Accessible.name: window.sidebarLayoutCollapsed ? I18n.t("展开侧栏") : I18n.t("收起侧栏")
            property real collapseHint: 0
            function flashCollapseHint() { collapseHintPulse.restart() }
            function stopCollapseHint() { collapseHintPulse.stop(); collapseHint = 0 }
            background: Rectangle {
                radius: 8
                color: sidebarToggle.interactionHovered ? Theme.hover : Qt.alpha(Theme.accent, sidebarToggle.collapseHint * 0.16)
                border.color: Qt.alpha(Theme.accent, sidebarToggle.collapseHint * 0.55)
            }
            SequentialAnimation {
                id: collapseHintPulse; objectName: "sidebarCollapseHintPulse"; loops: 2
                NumberAnimation { target: sidebarToggle; property: "collapseHint"; from: 0; to: 1; duration: 180; easing.type: Easing.InOutSine }
                NumberAnimation { target: sidebarToggle; property: "collapseHint"; from: 1; to: 0; duration: 260; easing.type: Easing.InOutSine }
                onStopped: sidebarToggle.collapseHint = 0
            }
            onClicked: window.toggleSidebar()
        }

        Row {
            id: headerTitleRow
            clip: true
            width: Math.max(0, workspacePageTitleText.rightEdge - x)
            x: Math.max(sidebarToggle.x + sidebarToggle.width + 10, (header.settingsWidth || sidebar.width) + 16)
            anchors.verticalCenter: parent.verticalCenter
            spacing: 8
            Text {
                id: headerSectionTitle
                font.family: Theme.fontFamily
                text: window.page === "workbench" ? (backend.language === "en" ? "Workbenches" : "工作台") :
                      window.groupPageOpen || window.page === "chat" ? (backend.cowork.active ? (backend.language === "en" ? "Cowork" : "协同办公") : I18n.t("工作空间")) : I18n.t("偏好设置")
                color: coworkHeaderOverview.containsMouse && coworkHeaderOverview.enabled ? Theme.ink : Theme.muted
                font.pixelSize: window.page === "settings" ? Theme.settingsMetaSize(visible) : Theme.font(11, visible)
                anchors.verticalCenter: parent.verticalCenter
                MouseArea {
                    id: coworkHeaderOverview
                    objectName: "coworkHeaderOverview"
                    anchors.fill: parent; anchors.margins: -6
                    enabled: window.page === "chat" && backend.cowork.active && !window.coworkEmpty
                    hoverEnabled: enabled
                    cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
                    onClicked: window.startChat()
                }
            }
            Rectangle {
                id: externalPiHeaderBadge
                objectName: "externalPiHeaderBadge"
                visible: window.page === "chat" && !backend.cowork.active && backend.activeExternalPi
                anchors.verticalCenter: parent.verticalCenter; width: extPiHeaderText.implicitWidth + 14
                height: extPiHeaderText.implicitHeight + 6; radius: 5
                color: Theme.dark ? "#16382f" : "#e6f7f1"
                border.width: 1; border.color: Theme.dark ? "#226552" : "#9ae0c8"
                Text {
                    id: extPiHeaderText; anchors.centerIn: parent
                    text: I18n.t("外部 Pi") + (backend.activeExternalPiVersion ? " · v" + backend.activeExternalPiVersion : "")
                    color: Theme.dark ? "#6ee7b7" : "#047857"
                    font.family: Theme.fontFamily; font.pixelSize: Theme.font(9.5, visible); font.weight: Font.DemiBold
                }
            }
            Text {
                id: headerTitleDivider
                visible: window.page !== "chat" || !window.coworkEmpty
                font.family: Theme.fontFamily; text: "/"; color: Theme.line
                font.pixelSize: window.page === "settings" ? Theme.settingsMetaSize(visible) : Theme.font(12, visible); anchors.verticalCenter: parent.verticalCenter
            }
            TextMetrics {
                id: headerTitleMetrics
                font: workspacePageTitleText.font
                text: workspacePageTitleText.text
            }
            Text {
                id: workspacePageTitleText
                objectName: "workspacePageTitle"
                visible: window.page !== "chat" || !window.coworkEmpty
                font.family: Theme.fontFamily
                textFormat: Text.PlainText
                text: {
                    if (window.groupPageOpen)
                        return (backend.language === "en" ? "Group chat" : "群聊")
                            + "(" + (workspaceGroupLoader.item?.members.length || 0) + ")"
                    if (window.page === "workbench") return workbenchLoader.item?.title || ""
                    if (window.page !== "chat")
                        return [
                            I18n.t("模型与供应商"),
                            I18n.t("API 代理服务"),
                            I18n.t("API 代理服务"),
                            I18n.t("权限与工具"),
                            I18n.t("内核与高级"),
                            I18n.t("外观"),
                            I18n.t("关于与更新"),
                            I18n.t("插件"),
                            I18n.t("桌宠与陪伴"),
                            I18n.t("消息接入"),
                            I18n.t("常规"),
                            I18n.t("本地能力与环境"),
                            I18n.t("快捷键设置"),
                            I18n.t("多模态能力"),
                            I18n.t("长期记忆"),
                            I18n.t("数据库"),
                            I18n.t("电脑操作"),
                            I18n.t("事件钩子")
                        ][window.settingsTab]
                    const title = window.sidebarSwitching ? window.pendingSidebarTitle : backend.sessionTitle
                    return title || I18n.t("新会话")
                }
                color: Theme.ink; font.pixelSize: window.page === "settings" ? Theme.settingsMetaSize(visible) : Theme.font(11, visible)
                readonly property real rightEdge: settingsReturn.visible ? settingsReturn.x - 12
                                                : subagentIndicator.visible ? subagentIndicator.x - 16
                                                : headerUpdateReady.visible ? headerUpdateReady.x - 16
                                                : windowControls.visible ? windowControls.x - 16
                                                : header.width - 16
                readonly property real prefixWidth: headerSectionTitle.implicitWidth
                                                  + (externalPiHeaderBadge.visible ? externalPiHeaderBadge.width + headerTitleRow.spacing : 0)
                                                  + headerTitleDivider.implicitWidth + headerTitleRow.spacing * 2
                readonly property real maxTitleWidth: Math.max(0, Math.min(320, rightEdge - headerTitleRow.x - prefixWidth))
                width: window.canRenameActiveSession ? Math.min(maxTitleWidth, Math.max(Math.min(40, maxTitleWidth), Math.ceil(headerTitleMetrics.advanceWidth) + 2)) : maxTitleWidth
                elide: Text.ElideRight; anchors.verticalCenter: parent.verticalCenter
                MouseArea {
                    id: headerTitleMouse
                    objectName: "headerTitleRenameArea"
                    anchors.fill: parent
                    anchors.topMargin: -4; anchors.bottomMargin: -4
                    enabled: window.canRenameActiveSession
                    hoverEnabled: enabled
                    cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
                    onDoubleClicked: window.openActiveSessionRename()
                }
                HoverTip {
                    active: headerTitleMouse.containsMouse && window.canRenameActiveSession
                    text: I18n.t("双击重命名会话（F2）")
                }
            }
        }

        ActionButton {
            id: settingsReturn
            objectName: "settingsBackButton"
            labelPixelSize: Theme.settingsMetaSize(visible)
            visible: window.page === "settings"
            text: I18n.t("返回会话")
            glyph: "arrow-left"
            quiet: true
            height: parent.height - 4
            anchors.verticalCenter: parent.verticalCenter
            anchors.right: headerUpdateReady.visible ? headerUpdateReady.left : windowControls.visible ? windowControls.left : parent.right
            anchors.rightMargin: 10
            onClicked: if (settingsLoader.item) settingsLoader.item.back()
        }
        Row {
            id: windowControls
            visible: !window.macChromeLayout
            anchors.right: parent.right; anchors.top: parent.top; anchors.bottom: parent.bottom
            spacing: 0
            WindowControlButton { objectName: "minimizeWindowButton"; operation: "minimize"; width: 46; height: parent.height; hint: I18n.t("最小化"); onClicked: window.showMinimized() }
            WindowControlButton { objectName: "maximizeWindowButton"; operation: "maximize"; width: 46; height: parent.height; maximized: window.visibility === Window.Maximized; hint: I18n.t("最大化"); onClicked: window.visibility === Window.Maximized ? window.showNormal() : window.showMaximized() }
            WindowControlButton { objectName: "closeToTrayButton"; operation: "close"; width: 46; height: parent.height; hint: I18n.t("收起到托盘"); onClicked: window.close() }
        }
        ActionButton {
            id: headerUpdateReady
            objectName: "headerUpdateReadyButton"
            readonly property var about: backend.appAbout
            readonly property string phase: about.download.state || ""
            readonly property bool ready: phase === "ready"
            readonly property bool transferring: phase === "downloading" || phase === "verifying" || phase === "preparing"
            readonly property bool starting: ready && about.busy && ["preparing", "prepared", "starting"].includes(about.installation.state)
            visible: ready || transferring || about.release.state === "available"
            text: starting ? I18n.t(about.installation.message || "正在准备更新…")
                  : ready ? I18n.t("重启更新")
                  : phase === "preparing" ? I18n.t("正在准备更新…")
                  : phase === "verifying" ? I18n.t("正在校验更新包…")
                  : transferring ? (about.download.progress || 0) + "%"
                  : about.msiManaged ? I18n.t("查看 MSI 安装包")
                  : phase === "paused" ? I18n.t("继续下载") : I18n.t("下载更新")
            anchors.right: windowControls.visible ? windowControls.left : parent.right
            anchors.rightMargin: windowControls.visible ? 10 : 14
            anchors.verticalCenter: parent.verticalCenter
            implicitHeight: Math.min(header.height - 4, Theme.control(26))
            implicitWidth: headerUpdateRow.implicitWidth + 18
            enabled: !about.busy && !transferring
            opacity: 1
            hint: ready && !starting ? I18n.t("新版本已就绪，重启即可更新") + " " + (about.release.version || "")
                  : phase === "downloading" ? I18n.t("正在后台下载更新") + " " + text : text
            Accessible.name: hint
            background: Rectangle {
                radius: height / 2
                color: headerUpdateReady.down ? Qt.alpha(Theme.accent, 0.24) : headerUpdateReady.interactionHovered ? Qt.alpha(Theme.accent, 0.18) : Theme.accentBg
                border.width: 1
                border.color: Qt.alpha(Theme.accent, 0.45)
            }
            contentItem: Item {
                Row {
                    id: headerUpdateRow
                    anchors.centerIn: parent
                    spacing: 5
                    Glyph {
                        name: headerUpdateReady.ready ? "refresh" : "download"
                        color: Theme.accent
                        width: Theme.icon(13); height: width
                        anchors.verticalCenter: parent.verticalCenter
                        RotationAnimator on rotation {
                            running: headerUpdateReady.starting
                            from: 0; to: 360; duration: 1000; loops: Animation.Infinite
                        }
                    }
                    Text {
                        font.family: Theme.fontFamily
                        text: headerUpdateReady.text
                        color: Theme.accent
                        width: Math.min(implicitWidth, header.width * 0.22)
                        elide: Text.ElideRight
                        font.pixelSize: Theme.font(11, visible)
                        font.weight: Font.DemiBold
                        anchors.verticalCenter: parent.verticalCenter
                    }
                }
            }
            onClicked: {
                if (ready) {
                    if (!about.restartToUpdate()) installConfirmation.open()
                } else {
                    about.downloadUpdate()
                }
            }
        }
        SubagentIndicator {
            id: subagentIndicator
            anchors.right: headerUpdateReady.visible ? headerUpdateReady.left : (windowControls.visible ? windowControls.left : parent.right)
            anchors.rightMargin: headerUpdateReady.visible ? 8 : (windowControls.visible ? 10 : 14)
            anchors.verticalCenter: parent.verticalCenter
            visible: window.page === "chat" && backend.subagents.activeCount > 0
        }
    }

    PidMotion {
        id: sidebarWidthMotion; objectName: "sidebarWidthMotion"
        targetRect: Qt.rect(0, 0, (window.sidebarLayoutCollapsed ? 0 : Math.min(window.sidebarPreferredWidth, window.sidebarMaximumWidth)) + 1, 1)
        onMovingChanged: if (!moving) window.showSidebarCollapseHint()
    }
    Connections {
        target: backend.desktopPlugins
        function onRequested() {
            if (window.page === "settings" && window.settingsTab === 9 && backend.desktopPlugins.page.id === "im-bot") return
            window.page = "chat"; webPane.showPlugin()
        }
        function onInputRequested() { window.focusChatInput() }
        function onImportRequested() { window.settingsTab=7;window.page="settings";window.runSettingsAction(page=>page.openPluginImport()) }
        function onGitImportRequested() { window.settingsTab=7;window.page="settings";window.runSettingsAction(page=>page.openPluginGitImport()) }
    }
    Connections { target: backend.subagents; function onRequested() { window.page = "chat"; webPane.showSubagent() } }
    Connections { target: backend.sideChat; function onRequested() { window.page = "chat"; webPane.showSide() } }
    Rectangle {
        id: sidebar; objectName: "sidebar"
        width: sidebarResizeHandle.resizing ? sidebarResizeHandle.dragWidth : Math.max(0, sidebarWidthMotion.value.width - 1)
        visible: width > 0.5; clip: true
        anchors.top: header.bottom; anchors.bottom: parent.bottom
        color: Theme.sidebarFill
        // Only reveal the list scroll bar while the pointer is in the panel.
        HoverHandler { id: sidebarHover; objectName: "sidebarHover" }
        Rectangle { width: 1; anchors.right: parent.right; height: parent.height; color: Theme.line }
        Item {
            id: sidebarContent
            readonly property int headerActionSize: Math.min(Theme.control(26), 34)
            readonly property int rowActionSize: Math.min(Theme.control(28), 38)
            // Keep content at its expanded width while the outer panel reveals or clips it.
            width: Math.max(window.sidebarMinimumWidth, sidebarResizeHandle.resizing ? sidebarResizeHandle.dragWidth : Math.min(window.sidebarPreferredWidth, window.sidebarMaximumWidth))
            anchors.top: parent.top; anchors.bottom: parent.bottom
            enabled: !window.sidebarLayoutCollapsed && !sidebarWidthMotion.moving
            Item { anchors.fill: parent; visible: !window.searchVisible
            Row {
                id: sidebarActions
                x: 16; y: 10; width: parent.width - 32; height: Math.min(Theme.control(40), 54); spacing: 8
                ActionButton {
                    id: newChatAction
                    objectName: "newChatButton"
                    width: parent.width - sidebarSearchAction.width - parent.spacing
                    height: parent.height
                    text: backend.cowork.active ? I18n.t("协同办公") : I18n.t("新建会话")
                    glyph: backend.cowork.active ? "cowork-workspace" : "plus"; hint: text
                    onClicked: window.startChat()
                    contentItem: Item {
                        Row {
                            x: 10; width: parent.width - 20; spacing: 6; anchors.verticalCenter: parent.verticalCenter
                            Glyph {
                                id: newChatGlyph
                                name: newChatAction.glyph
                                color: newChatAction.interactionHovered ? Theme.accent : Theme.iconMuted
                                width: Math.min(Theme.icon(18), 22); height: width
                                anchors.verticalCenter: parent.verticalCenter
                            }
                            Text { font.family: Theme.fontFamily; width: Math.max(0, parent.width - newChatGlyph.width - parent.spacing); elide: Text.ElideRight; text: newChatAction.text; font.pixelSize: Theme.font(12, visible); color: Theme.ink; anchors.verticalCenter: parent.verticalCenter }
                        }
                    }
                }
                ActionButton {
                    id: sidebarSearchAction
                    objectName: "searchChatsButton"
                    width: Math.min(height, 46); height: parent.height
                    glyph: "search"; hint: I18n.t("搜索") + " Ctrl+K"
                    Accessible.name: I18n.t("搜索会话")
                    onClicked: window.openConversationSearch()
                }
            }
            RowLayout {
                id: sidebarSectionHeader
                x: 16; y: sidebarActions.y + sidebarActions.height + 16; width: parent.width - 32
                height: sidebarContent.headerActionSize; spacing: 5
                Text {
                    objectName: "sidebarSectionLabel"
                    visible: !coworkViewSwitch.visible
                    Layout.fillWidth: true; Layout.minimumWidth: 0; Layout.leftMargin: 7
                    font.family: Theme.fontFamily; font.pixelSize: Theme.font(10, visible)
                    color: Theme.muted; font.letterSpacing: 1; elide: Text.ElideRight
                    text: backend.showArchived ? I18n.t("已归档") : I18n.t("项目")
                }
                Item {
                    // Cowork names its layout in the header and switches it from
                    // a two-item menu; the choice is saved in the settings.
                    id: coworkViewSwitch
                    objectName: "coworkSidebarViewButton"
                    visible: backend.cowork.active && !backend.showArchived
                    Layout.fillWidth: true; Layout.minimumWidth: 0; Layout.fillHeight: true
                    activeFocusOnTab: true
                    Accessible.role: Accessible.ButtonMenu
                    Accessible.name: I18n.t("侧栏排列方式") + " · " + coworkViewLabel.text
                    Keys.onSpacePressed: coworkViewMenu.openBelow()
                    Keys.onReturnPressed: coworkViewMenu.openBelow()
                    Rectangle {
                        x: 0; y: (parent.height - height) / 2
                        width: Math.min(parent.width, coworkViewRow.implicitWidth + 14); height: parent.height
                        radius: 6
                        color: coworkViewMouse.containsMouse || coworkViewMenu.visible ? Theme.hover : "transparent"
                        border.color: coworkViewSwitch.activeFocus ? Theme.accent : "transparent"
                    }
                    Row {
                        id: coworkViewRow
                        x: 7; anchors.verticalCenter: parent.verticalCenter; spacing: 3
                        width: Math.min(implicitWidth, parent.width - 14)
                        Text {
                            id: coworkViewLabel; objectName: "coworkSidebarViewLabel"
                            font.family: Theme.fontFamily; font.pixelSize: Theme.font(10, visible)
                            color: coworkViewMouse.containsMouse ? Theme.ink : Theme.muted; font.letterSpacing: 1
                            text: window.coworkFeatureView ? I18n.t("按功能") : I18n.t("按时间")
                            anchors.verticalCenter: parent.verticalCenter
                        }
                        Glyph {
                            name: "chevron-down"; color: coworkViewLabel.color
                            width: Math.min(Theme.icon(11), 16); height: width
                            anchors.verticalCenter: parent.verticalCenter
                        }
                    }
                    MouseArea {
                        id: coworkViewMouse
                        x: 0; width: Math.min(parent.width, coworkViewRow.implicitWidth + 14); height: parent.height
                        hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                        onClicked: coworkViewMenu.openBelow()
                    }
                    HoverTip { active: coworkViewMouse.containsMouse && !coworkViewMenu.visible; text: I18n.t("侧栏排列方式") }
                    FloatingMenu {
                        id: coworkViewMenu; objectName: "coworkSidebarViewMenu"
                        function openBelow() { openAt(Qt.point(0, coworkViewSwitch.height + 2)) }
                        ContextAction {
                            objectName: "coworkSidebarViewFeature"; text: I18n.t("按功能"); glyph: "layers"
                            checkable: true; checked: window.coworkFeatureView
                            onTriggered: backend.cowork.setSidebarView("feature")
                        }
                        ContextAction {
                            objectName: "coworkSidebarViewTime"; text: I18n.t("按时间"); glyph: "clock"
                            checkable: true; checked: !window.coworkFeatureView
                            onTriggered: backend.cowork.setSidebarView("time")
                        }
                    }
                }
                component SidebarHeaderButton: ActionButton {
                    Layout.preferredWidth: sidebarContent.headerActionSize
                    Layout.preferredHeight: sidebarContent.headerActionSize
                    quiet: true
                    Accessible.name: hint
                }
                SidebarHeaderButton {
                    id: groupShortcut
                    objectName: "workspaceGroupChatButton"
                    visible: !backend.cowork.active
                    glyph: "sidebar-group"
                    glyphColor: window.groupPageOpen ? Theme.accent : interactionHovered ? Theme.ink : Theme.iconMuted
                    hint: window.groupPageOpen ? I18n.t("返回会话")
                                               : backend.language === "en" ? "Group chat" : "群聊"
                    background: Rectangle {
                        radius: 6
                        color: window.groupPageOpen || projectDrop.groupTarget ? Theme.accentBg : parent.hovered ? Theme.hover : "transparent"
                        border.color: projectDrop.groupTarget ? Theme.accent : "transparent"
                    }
                    onClicked: {
                        if (window.groupPageOpen) {
                            window.page = "chat"
                            Qt.callLater(composer.focusInput)
                        } else window.showSessionGroup()
                    }

                }
                SidebarHeaderButton {
                    objectName: "archivedViewButton"
                    glyph: "sidebar-archive"
                    glyphColor: backend.showArchived ? Theme.accent : interactionHovered ? Theme.ink : Theme.iconMuted
                    hint: backend.showArchived ? I18n.t("返回项目") : I18n.t("查看归档会话")
                    onClicked: backend.toggleArchived()
                }
                SidebarHeaderButton {
                    objectName: "openWorkspacePickerButton"
                    visible: !backend.cowork.active
                    glyph: "sidebar-add"
                    hint: I18n.t("打开项目文件夹")
                    onClicked: workspacePicker.openPicker()
                }
            }
            Rectangle {
                objectName: "sidebarHeaderDivider"
                anchors.bottom: sessionList.top; anchors.bottomMargin: 4
                width: sidebarDivider.width; height: 1; color: Theme.line
            }
            // Keep each viewport and its scroll position when switching modes.
            // Only build the Cowork delegates on demand, within the normal ListView buffer.
            // Keep each list's own viewport and bounded delegate cache. A
            // session can enter Cowork directly without ever visiting Home.
            SessionSidebarList {
                id: sessionList
                coworkMode: false
                x: 12; y: sidebarSectionHeader.y + sidebarSectionHeader.height + 9
                width: parent.width - 24; height: Math.max(0, recentSessionsButton.y - y - 9)
            }
            Loader {
                id: coworkSessions
                anchors.fill: sessionList
                readonly property bool currentMode: backend.cowork.active
                property bool visited: false
                onCurrentModeChanged: if (currentMode) visited = true
                active: currentMode || (backend.desktopSettings.coworkEnabled && (visited || coworkHomeLoader.retained))
                asynchronous: !currentMode
                visible: currentMode
                sourceComponent: SessionSidebarList { coworkMode: true }
            }
            component SessionSidebarList: ListView {
                id: sessionList
                required property bool coworkMode
                readonly property bool currentMode: coworkMode === backend.cowork.active
                visible: currentMode
                objectName: currentMode ? "projectList" : ""
                // A full track would crowd the folder controls, so overlay a
                // slim bar on the list's outer edge and only while it overflows.
                ScrollBar.vertical: SidebarScrollBar {
                    objectName: sessionList.currentMode ? "sidebarScrollBar" : ""
                    reveal: sidebarHover.hovered
                    onPressedChanged: if (pressed) wheelMotion.stop()
                }
                acceptedButtons: Qt.NoButton
                spacing: 2; clip: true
                // A wheel "line" here is a session row. Leave pixel scrolling and touch
                // gestures to ListView so they keep their native movement and momentum.
                readonly property int sessionRowHeight: 34
                SidebarWheelHandler {
                    id: wheelMotion
                    view: sessionList
                    rowHeight: sessionList.sessionRowHeight + sessionList.spacing
                }
                onDraggingChanged: if (dragging) wheelMotion.stop()
                onCountChanged: wheelMotion.stop()
                onHeightChanged: wheelMotion.stop()
                onVisibleChanged: if (!visible) wheelMotion.stop()
                // The archive switch is shared by both modes. While this list is hidden, keep its
                // model: assigning another model resets the ListView to the top, which would lose
                // the scroll position that mode switching keeps.
                property bool groupedCowork: backend.showArchived || window.coworkFeatureView
                Binding on groupedCowork { when: sessionList.currentMode; value: backend.showArchived || window.coworkFeatureView; restoreMode: Binding.RestoreNone }
                readonly property var sidebarRows: coworkMode ? (groupedCowork ? backend.cowork.rows : backend.cowork.recent) : backend.projectRows
                model: coworkMode ? (groupedCowork ? backend.cowork.rowsModel : backend.cowork.recentModel) : backend.projectModel
                // Edge auto-scroll moves the dragged row out of the default
                // buffer; grow it so the row keeps ownership of the pointer.
                cacheBuffer: window.draggingProjectId || window.draggedSession
                             ? Math.min(4000, 320 + Math.abs(window.projectDragStartScroll - contentY)) : 320
                readonly property int selectedRow: sidebarRows.findIndex(row => currentMode && window.sidebarSwitching ? row.id === window.pendingSidebarId && row.kind === window.pendingSidebarKind : row.selected && (row.kind === "session" || row.kind === "coworkDraft" || row.kind === "project" && !backend.activeSession))
                readonly property string selectedRowId: sidebarRows[selectedRow]?.id || ""
                function rowHeight(row) {
                    if (row.kind === "project") return row.isRemote === true ? Math.max(44, sidebarContent.rowActionSize + 10) : Math.max(38, sidebarContent.rowActionSize + 4)
                    if (row.kind === "coworkType") return Math.max(32, sidebarContent.rowActionSize + 4)
                    if (row.kind === "projectMore") return Math.max(27, Theme.font(11) + 10)
                    if (row.kind === "label") return 30
                    if (row.studyLabel || row.instanceLabel) return Theme.control(45)
                    return sessionRowHeight
                }
                function syncSelection() {
                    currentIndex = selectedRow
                    sidebarHighlight.updateTarget()
                }
                function revealSearchResult(sessionId) {
                    if (!currentMode || window.sidebarSwitching || selectedRow < 0 || selectedRowId !== sessionId) return
                    forceLayout()
                    positionViewAtIndex(selectedRow, ListView.Contain)
                }
                onModelChanged: Qt.callLater(syncSelection)
                onSidebarRowsChanged: Qt.callLater(syncSelection)
                onSelectedRowChanged: Qt.callLater(syncSelection)
                highlightFollowsCurrentItem: false
                Rectangle {
                    id: sidebarHighlight
                    parent: sessionList.contentItem
                    objectName: sessionList.currentMode ? "sidebarHighlight" : ""
                    property bool positioned: false
                    function updateTarget() {
                        const index = sessionList.selectedRow, rows = sessionList.sidebarRows
                        if (index < 0 || index >= rows.length) return
                        // Variable-height lists estimate originY after a deep jump.
                        // Prefer the laid-out delegate and fall back for offscreen rows.
                        const item = sessionList.itemAtIndex(index)
                        let top = item ? item.y : sessionList.originY
                        if (!item) {
                            for (let i = 0; i < index; ++i) top += sessionList.rowHeight(rows[i]) + sessionList.spacing
                        }
                        const rowHeight = sessionList.rowHeight(rows[index])
                        sidebarHeightMotion.targetRect = Qt.rect(0, 0, 1, rowHeight)
                        sidebarMotion.snapTo(top)
                        sidebarHeightMotion.snap()
                        positioned = true
                    }
                    function scheduleTarget() { Qt.callLater(updateTarget) }
                    Component.onCompleted: scheduleTarget()
                    Connections {
                        target: sessionList
                        function onSpacingChanged() { sidebarHighlight.scheduleTarget() }
                        function onOriginYChanged() { sidebarHighlight.scheduleTarget() }
                        function onCurrentItemChanged() { sidebarHighlight.scheduleTarget() }
                    }
                    Connections {
                        target: sessionList.currentItem
                        function onYChanged() { sidebarHighlight.scheduleTarget() }
                    }
                    Connections {
                        target: sidebarContent
                        function onRowActionSizeChanged() { sidebarHighlight.scheduleTarget() }
                    }
                    width: sessionList.width; height: sidebarHeightMotion.value.height
                    radius: 7; color: Theme.surface
                    visible: positioned && sessionList.selectedRow >= 0 && sessionList.selectedRowId !== window.draggedSession?.id && window.page === "chat"
                    z: -1
                    PidYAnimator { id: sidebarMotion; objectName: "sidebarPidMotion"; target: sidebarHighlight }
                    PidMotion { id: sidebarHeightMotion; targetRect: Qt.rect(0, 0, 1, sessionList.sessionRowHeight) }
                }

                Text { font.family: Theme.fontFamily; visible: sessionList.count === 0 && (!backend.cowork.active || backend.showArchived); x: 17; y: 8; text: backend.showArchived ? I18n.t("暂无归档会话") : I18n.t("暂无项目"); font.pixelSize: Theme.font(11, visible); color: Theme.muted }
                delegate: Item {
                    id: sidebarItem
                    required property var row
                    readonly property var modelData: row
                    readonly property bool coworkType: modelData.kind === "coworkType"
                    readonly property bool project: modelData.kind === "project"
                    readonly property bool projectMore: modelData.kind === "projectMore"
                    readonly property bool coworkMore: modelData.kind === "coworkMore"
                    readonly property bool coworkDraft: modelData.kind === "coworkDraft"
                    // Feature-view conversation rows sit under their feature title
                    // without an icon; the time view keeps the feature icon.
                    readonly property bool coworkGrouped: !!modelData.cowork && !coworkType && sessionList.groupedCowork
                    readonly property var tone: CoworkTone.palette(
                        letterIcon ? CoworkTone.monogramTone(modelData.featureName || modelData.title)
                                   : modelData.tone || "blue", Theme.dark)
                    // The plus and more buttons appear while the pointer or the
                    // keyboard is on the feature row, replacing count and status.
                    // rowHover stays true over the row's own buttons, which take
                    // hover from rowMouse.
                    readonly property bool featureActive: coworkType && (hoverRevealed || featureActions.activeFocus
                                                                         || sidebarMenus.menuTypeId === modelData.typeId)
                    function invokeFeatureAction(button) {
                        // Windows UI Automation can give a hidden button OtherFocusReason
                        // immediately before invoking it. That focus alone is not a reveal.
                        const shown = hoverRevealed || sidebarMenus.menuTypeId === modelData.typeId
                                      || (button.activeFocus && button.focusReason !== Qt.OtherFocusReason)
                        if (!shown && button.activeFocus) sidebarItem.forceActiveFocus()
                        button.activate(shown)
                    }
                    // A tap or a press without an earlier hover reports hover in the
                    // same event as the press, so hover counts only once that event
                    // has been handled. Keyboard focus and an open menu count at once.
                    property bool hoverRevealed: false
                    function syncHoverRevealed() {
                        if (hoverRevealed || !coworkType || !rowHover.hovered) return
                        // Let the visible summary keep its row action when the
                        // pointer enters directly over it. Entering the rest of
                        // the row reveals actions until the pointer leaves it.
                        if (modelData.collapsed && featureTrail.visible) {
                            const point = featureTrail.mapFromItem(sidebarItem, rowHover.point.position)
                            if (point.x >= 0 && point.x < featureTrail.width) return
                        }
                        hoverRevealed = true
                    }
                    // Custom features show their first letter instead of the shared default icon.
                    readonly property bool letterIcon: !!modelData.letter && !coworkGrouped && !coworkMore
                    // "host:path" of a remote project, shared by the badge, hover tip and
                    // screen reader text. Built by concatenation: a "%2" in a server
                    // path must stay as typed.
                    readonly property string remoteHostLabel: project && modelData.isRemote === true
                        ? (modelData.remoteHost || modelData.remoteEnvironment || "") : ""
                    readonly property string remoteLabel: project && modelData.isRemote === true
                        ? remoteHostLabel + ":" + (modelData.remotePath || "") : ""
                    readonly property bool reordering: window.draggingProjectId.length > 0 && window.draggingProjectId === modelData.id && project
                    readonly property int actionCount: project ? (backend.showArchived ? 1 : 2)
                        : coworkType ? (featureActive ? (backend.showArchived ? 2 : 3) : 1) : 0
                    readonly property int actionsWidth: actionCount * sidebarContent.rowActionSize
                        + (coworkType && !featureActive && featureTrail.visible ? featureTrail.width + 6 : 0)
                    readonly property real pinWidth: sidebarPin.visible ? sidebarPin.width + 6 : 0
                    readonly property real externalPiWidth: externalPiBadge.visible ? externalPiBadge.width + 6 : 0
                    readonly property real extraWidth: extraFeatures.active ? extraFeatures.implicitWidth + 6 : 0
                    readonly property bool sessionRow: modelData.kind === "session"
                    readonly property bool showElapsedSlot: sessionRow && !sidebarRowGlyph.visible && !featureLetter.visible
                    readonly property bool alignWithElapsedSlot: (sessionRow || coworkDraft || projectMore) && !sidebarRowGlyph.visible && !featureLetter.visible
                    readonly property int elapsedFontSize: Math.min(Theme.font(9.5, true), 12)
                    readonly property real elapsedSlotWidth: alignWithElapsedSlot ? Math.min(Math.max(30, Math.round(elapsedFontSize * 3.0)), 38) : 0
                    readonly property double runTimestampMs: sessionRow
                        ? (modelData.running && modelData.startedAt > 0 ? modelData.startedAt : (modelData.lastRunAt || 0))
                        : 0
                    readonly property string elapsedLabelText: showElapsedSlot && runTimestampMs > 0
                        ? SidebarTime.formatElapsed(runTimestampMs, window.sidebarNowMs) : ""
                    readonly property string elapsedTooltipText: runTimestampMs > 0
                        ? (modelData.running ? I18n.t("开始运行：") : I18n.t("上次运行：")) + SidebarTime.formatTimestamp(runTimestampMs) : ""
                    readonly property bool elapsedHovered: rowMouse.containsMouse && !rowVisual.lifted && sidebarElapsed.visible
                        && rowMouse.mouseX >= sidebarElapsed.x - 2 && rowMouse.mouseX <= sidebarElapsed.x + sidebarElapsed.width + 2
                        && rowMouse.mouseY >= 0 && rowMouse.mouseY <= sidebarItem.height
                    readonly property bool statusHovered: rowMouse.containsMouse && !rowVisual.lifted && sidebarStatus.visible
                        && rowMouse.mouseX >= sidebarStatus.x - 2 && rowMouse.mouseX <= sidebarStatus.x + sidebarStatus.width + 2
                        && rowMouse.mouseY >= 0 && rowMouse.mouseY <= sidebarItem.height
                    readonly property real externalPiBudget: sidebarItem.width - sidebarRowTitle.x - sidebarItem.pinWidth - sidebarItem.extraWidth
                        - (sidebarStatus.visible ? sidebarStatus.implicitWidth + 18 : 16) - (externalPiBadgeText.implicitWidth + 16)
                    objectName: "sidebarRow_" + modelData.id
                    width: sessionList.width; height: sessionList.rowHeight(modelData)
                    activeFocusOnTab: projectMore
                    Keys.onPressed: event => {
                        if (projectMore && (event.key === Qt.Key_Return || event.key === Qt.Key_Enter || event.key === Qt.Key_Space)) {
                            event.accepted = true
                            window.selectSidebar(modelData, sidebarItem)
                        }
                    }
                    Item {
                        id: rowVisual
                        objectName: "sidebarRowVisual_" + modelData.id
                        readonly property bool lifted: sidebarItem.reordering || modelData.kind === "session" && window.draggedSession?.id === modelData.id
                        parent: lifted ? sidebarDragPreview : sidebarItem
                        anchors.fill: parent
                        Rectangle {
                            id: rowBackground
                            anchors.fill: parent
                            radius: 7
                            border.width: rowVisual.lifted ? 1 : 0
                            border.color: Theme.line
                            color: sidebarItem.reordering ? Theme.sidebar
                                 : rowVisual.lifted ? window.sessionDragColor
                                 : backend.cowork.active && modelData.selected ? Theme.accentBg
                                 : projectDrop.containsDrag && projectDrop.sessionDrop && projectDrop.targetProjectId === modelData.id ? Theme.accentBg
                                 : sidebarItem.projectMore && sidebarItem.activeFocus ? Theme.hover
                                 : (rowMouse.containsMouse || rowHover.hovered) && !(window.sidebarSwitching ? window.pendingSidebarId === modelData.id : modelData.selected) ? Theme.hover : "transparent"
                        }
                        Rectangle {
                            visible: modelData.kind === "label" && modelData.id === "remote-projects"
                            anchors.left: parent.left; anchors.right: parent.right
                            anchors.leftMargin: 12; anchors.rightMargin: 12
                            anchors.top: parent.top; anchors.topMargin: 2
                            height: 1; color: Theme.line; opacity: 0.7
                        }
                        Glyph {
                            id: sidebarRowGlyph; objectName: "sidebarGlyph_" + modelData.id
                            visible: !sidebarItem.coworkGrouped && !sidebarItem.coworkMore && !sidebarItem.letterIcon
                                     && (sidebarItem.coworkType || sidebarItem.project && !modelData.cowork || !!modelData.cowork)
                            name: modelData.glyph || (modelData.cowork ? "chat" : sidebarItem.project && modelData.isRemote === true ? "server" : "folder")
                            sourceName: !visible ? "" : modelData.cowork ? CoworkTone.artwork(modelData.typeId)
                                        : sidebarItem.project ? (modelData.isRemote === true ? "sidebar-remote-folder" : "sidebar-folder") : ""
                            color: Theme.iconMuted
                            softTint: !!modelData.cowork
                            opacity: sidebarItem.coworkType && modelData.empty ? 0.45 : 1
                            x: 15; anchors.verticalCenter: parent.verticalCenter
                            width: Math.min(Theme.icon(16), 24); height: width
                        }
                        Rectangle {
                            // Custom features share one default icon, so their first
                            // character tells them apart, in the feature's colours.
                            id: featureLetter; objectName: "coworkFeatureLetter_" + (sidebarItem.coworkType ? modelData.typeId : modelData.id)
                            visible: sidebarItem.letterIcon
                            x: sidebarRowGlyph.x; anchors.verticalCenter: parent.verticalCenter
                            width: sidebarRowGlyph.width; height: width; radius: 4
                            color: sidebarItem.tone.bg
                            opacity: modelData.empty ? 0.45 : 1
                            Text {
                                anchors.centerIn: parent
                                text: modelData.letter || ""; textFormat: Text.PlainText
                                color: sidebarItem.tone.fg
                                font.family: Theme.fontFamily; font.pixelSize: Theme.font(10, visible); font.weight: Font.DemiBold
                            }
                        }
                        Text {
                            id: sidebarElapsed
                            objectName: "sidebarElapsed_" + modelData.id
                            visible: sidebarItem.elapsedLabelText.length > 0
                            x: 4
                            width: sidebarItem.elapsedSlotWidth
                            clip: true
                            anchors.verticalCenter: sidebarRowTitle.verticalCenter
                            horizontalAlignment: Text.AlignRight
                            text: sidebarItem.elapsedLabelText
                            textFormat: Text.PlainText
                            font.family: Theme.fontFamily
                            font.pixelSize: sidebarItem.elapsedFontSize
                            font.weight: Font.Normal
                            font.features: ({ "tnum": 1 })
                            color: Theme.muted
                            HoverTip {
                                objectName: "sidebarElapsedTip_" + modelData.id
                                active: sidebarItem.elapsedHovered
                                text: sidebarItem.elapsedTooltipText
                            }
                        }
                        Text {
                            id: sidebarRowTitle; objectName: "sidebarTitle_" + modelData.id
                            font.family: Theme.fontFamily
                            x: modelData.kind === "label" ? 17
                               : Math.max(sidebarItem.coworkType || sidebarItem.coworkGrouped || sidebarItem.coworkMore ? 40 : modelData.cowork ? 48 : 42,
                                          sidebarRowGlyph.visible || featureLetter.visible ? sidebarRowGlyph.x + sidebarRowGlyph.width + 6
                                          : sidebarItem.alignWithElapsedSlot ? sidebarElapsed.x + sidebarItem.elapsedSlotWidth + 8 : 0)
                            width: Math.max(0, parent.width - x - sidebarItem.pinWidth - sidebarItem.externalPiWidth - sidebarItem.extraWidth
                                - (sidebarItem.actionsWidth ? sidebarItem.actionsWidth + 8
                                    : sidebarStatus.visible ? sidebarStatus.implicitWidth + 18
                                    : draftMark.visible ? draftMark.implicitWidth + 20 : 16))
                            anchors.verticalCenter: parent.verticalCenter
                            anchors.verticalCenterOffset: modelData.studyLabel || modelData.instanceLabel ? Theme.control(7)
                                : sidebarItem.remoteHostLabel ? -Theme.control(6)
                                : modelData.kind === "label" ? 3 : 0
                            text: modelData.kind === "label" ? I18n.t(modelData.title)
                                  : sidebarItem.projectMore ? I18n.t("查看全部 %1 条").replace("%1", modelData.count)
                                  : sidebarItem.coworkMore ? (modelData.expanded ? I18n.t("收起") : I18n.t("查看全部（%1）").replace("%1", modelData.count))
                                  : modelData.displayTitle || modelData.title
                            elide: Text.ElideRight
                            font.pixelSize: Theme.font(modelData.kind === "label" ? 10 : 11, visible)
                            font.weight: sidebarItem.coworkType ? Font.DemiBold : Font.Normal
                            color: sidebarItem.projectMore && (rowMouse.containsMouse || sidebarItem.activeFocus) ? Theme.accent
                                 : modelData.kind === "label" || sidebarItem.projectMore || sidebarItem.coworkType && modelData.empty ? Theme.muted
                                 : sidebarItem.coworkMore ? Theme.accent : Theme.ink
                        }
                        Loader {
                            active: sidebarItem.projectMore
                            x: sidebarRowTitle.x + Math.min(sidebarRowTitle.implicitWidth, sidebarRowTitle.width) + 4
                            anchors.verticalCenter: parent.verticalCenter
                            sourceComponent: Glyph {
                                name: "chevron-right"; width: Theme.icon(12); height: width; color: sidebarRowTitle.color
                            }
                        }
                        Text {
                            id: sidebarRemoteHostLabel
                            objectName: "sidebarRemoteHost_" + modelData.id
                            visible: sidebarItem.remoteHostLabel !== ""
                            anchors.left: sidebarRowTitle.left; anchors.right: sidebarRowTitle.right
                            anchors.top: sidebarRowTitle.bottom; anchors.topMargin: 1
                            text: sidebarItem.remoteHostLabel; elide: Text.ElideRight; textFormat: Text.PlainText
                            font.family: Theme.fontFamily; font.pixelSize: Theme.font(9.5, visible)
                            color: Theme.muted
                        }
                        Loader {
                            id: extraFeatures
                            active: !!modelData.extraFeatures?.length
                            anchors.left: sidebarRowTitle.right
                            anchors.leftMargin: 6
                            anchors.verticalCenter: sidebarRowTitle.verticalCenter
                            sourceComponent: Text {
                                objectName: "sidebarExtraFeatures_" + modelData.id
                                text: "+" + modelData.extraFeatures.length
                                font.family: Theme.fontFamily; font.pixelSize: Theme.font(10, visible)
                                color: Theme.accent
                            }
                        }
                        Text {
                            objectName: "sidebarLabel_" + modelData.id
                            visible: !!(modelData.studyLabel || modelData.instanceLabel)
                            anchors.left: sidebarRowTitle.left; anchors.right: sidebarRowTitle.right
                            anchors.bottom: sidebarRowTitle.top; anchors.bottomMargin: 2
                            text: modelData.studyLabel || modelData.instanceLabel || ""; elide: Text.ElideRight; textFormat: Text.PlainText
                            font.family: Theme.fontFamily; font.pixelSize: Theme.font(10, visible)
                            color: Theme.muted
                        }
                        Text {
                            id: draftMark; objectName: "coworkDraftMark_" + modelData.id
                            visible: sidebarItem.coworkDraft
                            anchors.right: parent.right; anchors.rightMargin: 10; anchors.verticalCenter: sidebarRowTitle.verticalCenter
                            text: I18n.t("草稿"); textFormat: Text.PlainText
                            font.family: Theme.fontFamily; font.pixelSize: Theme.font(10, visible)
                            color: Theme.muted
                        }
                        Rectangle {
                            id: externalPiBadge; objectName: "externalPiRowBadge_" + modelData.id
                            visible: modelData.kind === "session" && modelData.externalPi === true && !sidebarItem.actionsWidth
                                     && !modelData.running && !modelData.unread && !modelData.waiting
                                     && sidebarItem.externalPiBudget >= sidebarRowTitle.font.pixelSize * 4
                            anchors.right: parent.right
                            anchors.rightMargin: sidebarPin.visible ? sidebarPin.anchors.rightMargin + sidebarPin.width + 6
                                                 : sidebarStatus.visible ? sidebarStatus.implicitWidth + 16 : 10
                            anchors.verticalCenter: sidebarRowTitle.verticalCenter
                            width: externalPiBadgeText.implicitWidth + 10; height: externalPiBadgeText.implicitHeight + 4
                            radius: 4; color: Theme.dark ? "#16382f" : "#e6f7f1"
                            border.width: 1; border.color: Theme.dark ? "#226552" : "#9ae0c8"
                            Text {
                                id: externalPiBadgeText; anchors.centerIn: parent
                                text: I18n.t("外 Pi"); textFormat: Text.PlainText
                                font.family: Theme.fontFamily; font.pixelSize: Theme.font(9); font.weight: Font.DemiBold
                                color: Theme.dark ? "#6ee7b7" : "#047857"
                            }
                        }
                        Item {
                            // A collapsed feature summarises its conversations: running,
                            // then failed, then unread; otherwise it shows their count.
                            id: featureTrail; objectName: "coworkFeatureTrail_" + (modelData.typeId || "")
                            readonly property string summary: modelData.collapsed ? modelData.summary || "" : ""
                            visible: sidebarItem.coworkType && !sidebarItem.featureActive && (summary !== "" || modelData.count > 0)
                            anchors.right: parent.right; anchors.rightMargin: sidebarContent.rowActionSize + 2
                            anchors.verticalCenter: parent.verticalCenter
                            width: summary === "running" || summary === "failed" ? Theme.icon(14) : featureTrailText.implicitWidth
                            height: Theme.icon(14)
                            ActivitySpinner {
                                objectName: "coworkFeatureRunning_" + (modelData.typeId || "")
                                visible: featureTrail.summary === "running"; running: visible && featureTrail.visible
                                anchors.centerIn: parent; width: Theme.icon(13); height: width; color: Theme.accent
                            }
                            Glyph {
                                objectName: "coworkFeatureFailed_" + (modelData.typeId || "")
                                visible: featureTrail.summary === "failed"
                                anchors.centerIn: parent; width: Theme.icon(14); height: width
                                name: "x"; sourceName: "x-bold"; color: Theme.dark ? "#f87171" : "#dc2626"
                            }
                            Text {
                                id: featureTrailText; objectName: "coworkFeatureCount_" + (modelData.typeId || "")
                                visible: featureTrail.summary === "unread" || featureTrail.summary === ""
                                anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                                text: featureTrail.summary === "unread" ? I18n.t("未读") : String(modelData.count || "")
                                color: featureTrail.summary === "unread" ? Theme.accent : Theme.muted
                                font.family: Theme.fontFamily; font.pixelSize: Theme.font(10, visible)
                                font.weight: featureTrail.summary === "unread" ? Font.DemiBold : Font.Normal
                            }
                        }
                        TaskStatus {
                            id: sidebarStatus; objectName: "sessionStatus_" + modelData.id
                            anchors.right: parent.right; anchors.rightMargin: 10; anchors.verticalCenter: parent.verticalCenter
                            scheduled: modelData.kind === "session" && window.scheduledSessions[modelData.id] === true
                            timerInfo: modelData.kind === "session" ? (window.scheduledSessionDetails[modelData.id] || null) : null
                            nowMs: window.sidebarNowMs
                            waitingApproval: modelData.kind === "session" && modelData.waiting === true
                            externalHovered: sidebarItem.statusHovered
                            compact: true
                            boldIcons: true
                            hideUnreadIcon: !!modelData.cowork
                            iconOnly: (!waitingApproval && (state === "finished" || state === "stopped" || failed))
                                      || sidebarRowTitle.x + sidebarRowTitle.font.pixelSize * 4 + sidebarItem.pinWidth + sidebarItem.extraWidth + fullWidth + 20 > sidebarItem.width
                            status: ({
                                state: modelData.kind === "session" ? (modelData.running ? (modelData.outcome === "stopping" ? "stopping" : "running") : modelData.outcome || "") : "",
                                startedAt: modelData.startedAt || 0,
                                elapsed: typeof modelData.lastElapsed === "number" ? modelData.lastElapsed : undefined,
                                waitingSubagent: modelData.waitingSubagent === true
                            })
                            unread: modelData.unread === true && !modelData.running
                        }
                        Glyph {
                            id: sidebarPin
                            anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                            anchors.rightMargin: sidebarItem.actionsWidth ? sidebarItem.actionsWidth + 4
                                                 : sidebarStatus.visible ? sidebarStatus.implicitWidth + 16 : 10
                            width: Math.min(Theme.icon(14), 20); height: width
                            name: "pin"; sourceName: "pin-solid"
                            opacity: 0.65
                            visible: modelData.pinned === true && !modelData.running && !modelData.unread && !modelData.waiting && !rowVisual.lifted && !rowMouse.containsMouse
                        }
                        // Remote project mark: a link glyph on a disc in the row's current
                        // colour, inside the folder's icon box so the title keeps its place.
                        // The disc separates the accent link from the yellow folder.
                        Item {
                            id: sidebarRemoteBadge; objectName: "sidebarRemoteBadge_" + modelData.id
                            visible: sidebarItem.remoteLabel !== "" && sidebarRowGlyph.visible
                            readonly property int ring: Math.max(1, Math.round(sidebarRowGlyph.width / 18))
                            // The row's own fill when it has one; otherwise the moving
                            // selection highlight while it covers this row, else the sidebar.
                            readonly property color ringColor: rowBackground.color.a > 0 ? rowBackground.color
                                : sidebarHighlight.visible && Math.abs(sidebarHighlight.y - sidebarItem.y) < sidebarItem.height / 2 ? Theme.surface
                                : Theme.sidebar
                            width: Math.round(sidebarRowGlyph.width * 2 / 3); height: width
                            x: sidebarRowGlyph.x + sidebarRowGlyph.width - width
                            y: sidebarRowGlyph.y + sidebarRowGlyph.height - height
                            Rectangle { anchors.fill: parent; radius: width / 2; color: sidebarRemoteBadge.ringColor }
                            Glyph {
                                objectName: "sidebarRemoteBadgeLink_" + modelData.id
                                anchors.fill: parent; anchors.margins: sidebarRemoteBadge.ring
                                name: "link-bold"; color: Theme.accent; opacity: 1
                            }
                        }
                    }
                    // Feature rows stay active while the pointer is on their own buttons.
                    HoverHandler {
                        id: rowHover; enabled: sidebarItem.coworkType
                        // A named method: Qt.callLater drops it if the delegate is gone.
                        onHoveredChanged: {
                            if (hovered) Qt.callLater(sidebarItem.syncHoverRevealed)
                            else sidebarItem.hoverRevealed = false
                        }
                        onPointChanged: if (hovered && !sidebarItem.hoverRevealed) Qt.callLater(sidebarItem.syncHoverRevealed)
                    }
                    Component.onDestruction: {
                        if (modelData?.kind === "session" && window.draggedSession?.id === modelData.id) window.draggedSession = null
                    }
                    Item {
                        id: dragProxy
                        // Stay under the pointer while the source list scrolls underneath.
                        parent: window.contentItem
                        width: 1; height: 1
                        property var sessionRow: rowMouse.dragRow
                        Drag.keys: ["umeko-session"]
                        Drag.source: dragProxy
                        Drag.supportedActions: Qt.CopyAction
                        Drag.proposedAction: Qt.CopyAction
                    }
                    MouseArea {
                        id: rowMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: pressed && (draggingSession || draggingProject) ? Qt.ClosedHandCursor : Qt.PointingHandCursor
                        // Drafts and the view-all row have no context actions of their own.
                        acceptedButtons: sidebarItem.coworkDraft || sidebarItem.coworkMore || sidebarItem.projectMore ? Qt.LeftButton : Qt.LeftButton | Qt.RightButton
                        enabled: modelData.kind !== "label"
                        Connections {
                            target: window
                            function onCancelSessionDrag() {
                                if (!rowMouse.draggingSession) return
                                dragProxy.Drag.cancel()
                                window.draggedSession = null
                                rowMouse.dragRow = null
                            }
                        }
                        property var dragRow: null
                        property point pressPoint: Qt.point(0, 0)
                        property bool draggingSession: false
                        property bool draggingProject: false
                        property bool projectDragArmed: false
                        onEntered: if (modelData.kind === "session") backend.sessionPreview.prefetch(modelData.id)
                        onPressed: mouse => {
                            // A fresh press means no previous folder drag may own the
                            // pointer any more; drop any state a lost delegate left.
                            if (window.draggingProjectId) window.endProjectDrag()
                            draggingSession = false
                            draggingProject = false
                            projectDragArmed = false
                            dragRow = null
                            if (mouse.button !== Qt.LeftButton) return
                            if (sidebarItem.project && !backend.cowork.active && !backend.sessionFiles.busy) {
                                pressPoint = Qt.point(mouse.x, mouse.y)
                                projectDragArmed = true
                                return
                            }
                            if (modelData.kind !== "session") return
                            backend.sessionPreview.prefetch(modelData.id)
                            if ((modelData.draggable || (modelData.projectId && !backend.showArchived)) && !backend.cowork.active && !backend.sessionFiles.busy) {
                                dragRow = modelData
                                pressPoint = Qt.point(mouse.x, mouse.y)
                            }
                        }
                        function positionPreview(mouse) {
                            const topLeft = mapToItem(window.contentItem, mouse.x - pressPoint.x, mouse.y - pressPoint.y)
                            window.sidebarDragRect = Qt.rect(topLeft.x, topLeft.y, sidebarItem.width, sidebarItem.height)
                        }
                        onPositionChanged: mouse => {
                            // Once a folder drag is active it keeps tracking even if
                            // the list recycles this delegate during auto-scroll.
                            if (!draggingProject && projectDragArmed && !window.draggingProjectId
                                    && (pressedButtons & Qt.LeftButton)
                                    && Math.abs(mouse.x - pressPoint.x) + Math.abs(mouse.y - pressPoint.y) >= 10) {
                                projectDragArmed = false
                                draggingProject = true
                                window.draggingProjectId = modelData.id
                                window.draggingProjectPinned = modelData.pinned === true
                                window.draggingProjectRemote = modelData.isRemote === true
                                window.projectDragStartScroll = sessionList.contentY
                            }
                            if (draggingProject) {
                                if (window.draggingProjectId) {
                                    positionPreview(mouse)
                                    window.updateProjectDrag(mapToItem(sessionList, mouse.x, mouse.y).y)
                                }
                                return
                            }
                            if (!dragRow || !(pressedButtons & Qt.LeftButton)) return
                            if (!draggingSession && Math.abs(mouse.x - pressPoint.x) + Math.abs(mouse.y - pressPoint.y) < 10)
                                return
                            const cursor = mapToItem(window.contentItem, mouse.x, mouse.y)
                            dragProxy.x = cursor.x
                            dragProxy.y = cursor.y
                            positionPreview(mouse)
                            if (!draggingSession) {
                                draggingSession = true
                                window.sessionDragColor = sessionList.selectedRowId === modelData.id && window.page === "chat"
                                    ? Theme.surface : (rowBackground.color.a > 0 ? rowBackground.color : Theme.sidebar)
                                window.projectDragStartScroll = sessionList.contentY
                                window.draggedSession = dragRow
                                dragProxy.Drag.start()
                            }
                        }
                        onReleased: mouse => {
                            projectDragArmed = false
                            if (draggingProject) {
                                const point = mapToItem(sessionList, mouse.x, mouse.y)
                                window.finishProjectDrag(window.draggingProjectId, window.projectDropBeforeId,
                                    mouse.button === Qt.LeftButton && window.projectDropValid
                                    && point.x > -16 && point.x < sessionList.width + 16
                                    && point.y > -16 && point.y < sessionList.height + 16)
                                return
                            }
                            if (!draggingSession || !dragRow || mouse.button !== Qt.LeftButton) return
                            const point = mapToItem(window.contentItem, mouse.x, mouse.y)
                            if (window.contentItem.contains(point)) {
                                dragProxy.x = point.x
                                dragProxy.y = point.y
                                dragProxy.Drag.drop()
                            } else {
                                dragProxy.Drag.cancel()
                            }
                            window.draggedSession = null
                            dragRow = null
                        }
                        onCanceled: {
                            projectDragArmed = false
                            dragProxy.Drag.cancel()
                            window.draggedSession = null
                            dragRow = null
                            draggingSession = false
                            if (draggingProject) {
                                draggingProject = false
                                window.endProjectDrag()
                            }
                        }
                        onClicked: mouse => {
                            if (draggingSession || draggingProject) return
                            if (mouse.button === Qt.RightButton) {
                                sidebarMenus.openFor(modelData, mapToItem(sidebarMenus, mouse.x, mouse.y))
                                return
                            }
                            window.selectSidebar(modelData, sidebarItem)
                        }
                    }
                    Accessible.description: sidebarItem.remoteLabel ? I18n.t("远程项目：") + sidebarItem.remoteLabel : ""
                    Accessible.role: Accessible.Button
                    Accessible.name: sidebarItem.coworkType ? I18n.t("%1，%2 个会话").replace("%1", modelData.title).replace("%2", modelData.count)
                                     : sidebarItem.projectMore ? modelData.title + " · " + sidebarRowTitle.text
                                     : sidebarItem.coworkMore ? sidebarRowTitle.text
                                     : ((modelData.studyLabel || modelData.instanceLabel) ? (modelData.studyLabel || modelData.instanceLabel) + " · " : "")
                                       + (modelData.displayTitle || modelData.title)
                                       + (sidebarItem.elapsedLabelText ? " · " + sidebarItem.elapsedLabelText : "")
                                       + (sidebarStatus.visible ? " · " + sidebarStatus.text : "")
                                       + (modelData.extraFeatures ? " · " + modelData.extraFeatures.join(" · ") : "")
                                       + (sidebarItem.coworkDraft ? " · " + I18n.t("草稿") : "")
                    Accessible.onPressAction: if (rowMouse.enabled) window.selectSidebar(modelData, sidebarItem)
                    ActionButton {
                        id: projectPlusButton
                        parent: sidebarItem.reordering ? rowVisual : sidebarItem
                        objectName: "newProjectSession_" + modelData.id
                        anchors.right: parent.right; anchors.rightMargin: sidebarContent.rowActionSize; anchors.verticalCenter: parent.verticalCenter
                        width: sidebarContent.rowActionSize; height: width; quiet: true; glyph: "plus"
                        visible: sidebarItem.project && !backend.showArchived
                        hint: I18n.t("新增会话")
                        onClicked: {
                            if (backend.externalPiReady && !modelData.isRemote) {
                                projectRuntimeMenu.openFor(modelData, projectPlusButton)
                            } else {
                                window.startProjectChat(modelData)
                            }
                        }
                    }
                    Loader {
                        id: featureActions
                        active: sidebarItem.coworkType
                        anchors.fill: parent
                        sourceComponent: Item {
                            ActionButton {
                                id: featurePlus
                                objectName: "coworkFeatureNew_" + (modelData.typeId || "")
                                visible: sidebarItem.coworkType && !backend.showArchived
                                // A blind press (on a button that was not shown yet) keeps it hidden.
                                opacity: sidebarItem.featureActive && !(pressed && pressSeen && !pressShown) ? 1 : 0
                                // A press must not focus a hidden button, which would show it;
                                // Tab still reaches it. A press on the hidden button, for
                                // example a touch tap, acts like a press on the row. A click
                                // without a press (accessibility Invoke) decides at click time.
                                property bool pressSeen: false
                                property bool pressShown: false
                                onPressed: { pressSeen = true; pressShown = sidebarItem.featureActive }
                                onCanceled: pressSeen = false
                                focusPolicy: Qt.TabFocus
                                anchors.right: parent.right; anchors.rightMargin: sidebarContent.rowActionSize; anchors.verticalCenter: parent.verticalCenter
                                width: sidebarContent.rowActionSize; height: width
                                quiet: true; glyph: "plus"
                                Rectangle {
                                    objectName: featurePlus.objectName + "FocusBorder"
                                    anchors.fill: parent
                                    radius: 8
                                    color: "transparent"
                                    border.color: Theme.accent
                                    visible: featurePlus.activeFocus
                                }
                                hint: sidebarItem.featureActive ? I18n.t("新增会话") : ""
                                Accessible.name: I18n.t("新增会话") + " · " + (modelData.title || "")
                                Accessible.onPressAction: sidebarItem.invokeFeatureAction(featurePlus)
                                function activate(shown) {
                                    if (shown) window.startFeatureSession(modelData.typeId, sidebarMenus.mapFromItem(featurePlus, 0, featurePlus.height))
                                    else window.selectSidebar(modelData, sidebarItem)
                                }
                                onClicked: {
                                    const act = pressSeen ? pressShown : sidebarItem.featureActive
                                    pressSeen = false
                                    activate(act)
                                }
                            }
                            ActionButton {
                                id: featureMore
                                objectName: "coworkFeatureMore_" + (modelData.typeId || "")
                                visible: sidebarItem.coworkType
                                // A blind press (on a button that was not shown yet) keeps it hidden.
                                opacity: sidebarItem.featureActive && !(pressed && pressSeen && !pressShown) ? 1 : 0
                                // A press must not focus a hidden button, which would show it;
                                // Tab still reaches it. A press on the hidden button, for
                                // example a touch tap, acts like a press on the row. A click
                                // without a press (accessibility Invoke) decides at click time.
                                property bool pressSeen: false
                                property bool pressShown: false
                                onPressed: { pressSeen = true; pressShown = sidebarItem.featureActive }
                                onCanceled: pressSeen = false
                                focusPolicy: Qt.TabFocus
                                anchors.right: parent.right
                                anchors.rightMargin: (backend.showArchived ? 1 : 2) * sidebarContent.rowActionSize
                                anchors.verticalCenter: parent.verticalCenter
                                width: sidebarContent.rowActionSize; height: width
                                quiet: true; glyph: "more"
                                Rectangle {
                                    objectName: featureMore.objectName + "FocusBorder"
                                    anchors.fill: parent
                                    radius: 8
                                    color: "transparent"
                                    border.color: Theme.accent
                                    visible: featureMore.activeFocus
                                }
                                hint: sidebarItem.featureActive ? I18n.t("更多操作") : ""
                                Accessible.name: I18n.t("更多操作") + " · " + (modelData.title || "")
                                Accessible.onPressAction: sidebarItem.invokeFeatureAction(featureMore)
                                function activate(shown) {
                                    if (shown) sidebarMenus.openFor(modelData, sidebarMenus.mapFromItem(featureMore, 0, featureMore.height))
                                    else window.selectSidebar(modelData, sidebarItem)
                                }
                                onClicked: {
                                    const act = pressSeen ? pressShown : sidebarItem.featureActive
                                    pressSeen = false
                                    activate(act)
                                }
                            }
                        }
                    }
                    Loader {
                        objectName: "sidebarRowTip_" + modelData.id
                        active: (modelData.cowork === true && !sidebarItem.coworkMore
                                 || sidebarItem.remoteLabel !== ""
                                 || (sidebarItem.sessionRow && sidebarRowTitle.truncated))
                                && !rowVisual.lifted && rowMouse.containsMouse
                                && !sidebarItem.elapsedHovered && !sidebarItem.statusHovered
                        anchors.fill: parent
                        // Feature rows name the feature and a collapsed running or failed
                        // state; conversation rows show the full title, then the folder.
                        sourceComponent: HoverTip {
                            active: true
                            text: sidebarItem.remoteLabel ? I18n.t("远程：") + sidebarItem.remoteLabel
                                  : sidebarItem.coworkType
                                  ? (modelData.title || "") + (featureTrail.summary === "running" ? "\n" + I18n.t("运行中")
                                                               : featureTrail.summary === "failed" ? "\n" + I18n.t("失败") : "")
                                  : (modelData.displayTitle || modelData.title || "") + (modelData.path ? "\n" + modelData.path : "")
                                    + (modelData.extraFeatures ? "\n" + modelData.extraFeatures.join(" · ") : "")
                        }
                    }
                    ActionButton {
                        parent: sidebarItem.reordering ? rowVisual : sidebarItem
                        objectName: sidebarItem.coworkType ? "toggleCoworkType_" + modelData.typeId : "toggleProject_" + modelData.id
                        anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                        width: sidebarContent.rowActionSize; height: width; quiet: true
                        // A feature without conversations has nothing to unfold.
                        glyph: modelData.collapsed || sidebarItem.coworkType && modelData.empty ? "chevron-right" : "chevron-down"
                        visible: sidebarItem.project || sidebarItem.coworkType
                        onClicked: {
                            if (sidebarItem.coworkType) backend.cowork.toggleType(modelData.typeId)
                            else backend.toggleProject(modelData.id)
                        }
                    }
                }
            }
            Rectangle {
                objectName: "sessionDropIndicator"
                parent: window.contentItem
                readonly property real viewportY: projectDrop.insertionY - sessionList.contentY
                visible: projectDrop.insertionY >= 0 && viewportY >= 0 && viewportY <= sessionList.height
                readonly property point origin: sessionList.mapToItem(parent, 22, viewportY)
                x: origin.x; y: origin.y - 1; width: Math.max(0, sessionList.width - 30)
                height: 2; radius: 1; color: Theme.accent; z: sidebarDragPreview.z + 1
                Rectangle {
                    width: 6; height: width; radius: width / 2; color: parent.color
                    anchors.verticalCenter: parent.verticalCenter
                }
            }
            Rectangle {
                id: projectDropIndicator
                objectName: "projectDropIndicator"
                parent: window.contentItem
                readonly property real viewportY: Math.max(0, window.projectDropLine - 1) - sessionList.contentY
                visible: !!window.draggingProjectId && window.projectDropLine >= 0
                         && viewportY >= -1 && viewportY < sessionList.height
                readonly property point origin: sessionList.mapToItem(parent, 8, viewportY)
                x: origin.x; y: origin.y; width: Math.max(0, sessionList.width - 16)
                height: 2; radius: 1; color: Theme.accent; z: sidebarDragPreview.z + 1
            }
            Timer {
                id: projectDragScroll
                objectName: "projectDragScroll"
                interval: 16; repeat: true
                running: window.draggingProjectId.length > 0 && window.projectDragY >= 0
                onTriggered: {
                    const edge = 28, step = 10
                    const delta = window.projectDragY < edge ? -step : window.projectDragY > sessionList.height - edge ? step : 0
                    if (!delta) return
                    const start = sessionList.originY
                    const end = start + Math.max(0, sessionList.contentHeight - sessionList.height)
                    const next = Math.min(end, Math.max(start, sessionList.contentY + delta))
                    if (next === sessionList.contentY) return
                    sessionList.contentY = next
                    window.updateProjectDrag(window.projectDragY)
                }
            }
            SidebarSessionDrop {
                id: projectDrop; anchors.fill: parent; z: 20; listView: backend.cowork.active ? coworkSessions.item : sessionList; groupButton: groupShortcut
                onSessionTransferRequested: (row, projectId, title, anchor, after) => sidebarMenus.confirmTransfer(row, projectId, title, anchor, after)
                onGroupInviteRequested: identifier => window.inviteDraggedSession(identifier)
                onFolderOpened: if (welcomeOverlay.projectGuide) providerWelcome.item.goTo("chat")
            }
            Rectangle {
                anchors.left: projectDrop.left; anchors.right: projectDrop.right
                anchors.leftMargin: 7; anchors.rightMargin: 7
                anchors.top: sessionList.top; anchors.topMargin: -36
                anchors.bottom: sessionList.bottom
                z: 19; radius: 10; color: "transparent"; border.color: Theme.accent
                visible: welcomeOverlay.visible && welcomeOverlay.projectGuide && !projectDrop.containsDrag
            }
            Rectangle {
                anchors.fill: parent; anchors.margins: 7; radius: 10; z: 21; visible: projectDrop.containsDrag && !projectDrop.internalSession; color: projectDrop.sessionDrop ? "transparent" : Theme.accentBg; border.color: Theme.accent
                Column { anchors.horizontalCenter: parent.horizontalCenter; y: projectDrop.sessionDrop ? 12 : parent.height / 2 - height / 2; spacing: 12; Glyph { name: projectDrop.sessionDrop ? "chat" : "folder"; width: Theme.icon(26); height: Theme.icon(26); anchors.horizontalCenter: parent.horizontalCenter } Text { font.family: Theme.fontFamily; text: projectDrop.sessionDrop ? (projectDrop.targetProjectTitle ? I18n.t("导入会话到 %1").replace("%1", projectDrop.targetProjectTitle) : I18n.t("导入 JSONL 会话")) : I18n.t("打开项目文件夹"); color: Theme.accent; font.pixelSize: Theme.font(12, visible) } }
            }
            // Keep the fixed controls visibly separate from the last scrollable row.
            Rectangle {
                id: sidebarDivider; objectName: "sidebarFooterDivider"
                anchors.top: sessionList.bottom; anchors.left: parent.left
                width: parent.width - 1; height: 1; color: Theme.line
                SidebarScrollShadow {
                    objectName: "sidebarMoreBelow"
                    list: backend.cowork.active ? coworkSessions.item : sessionList
                }
            }
            ActionButton {
                id: recentSessionsButton; objectName: "recentSessionsButton"
                visible: !backend.cowork.active && !backend.showArchived
                         && sessionList.sidebarRows.some(r => r.hasSessions || r.kind === "session")
                x: settingsButton.x; anchors.bottom: apiStatus.top; anchors.bottomMargin: visible ? 4 : 0
                width: settingsButton.width; height: visible ? Math.max(34, Theme.control(32)) : 0
                quiet: true; text: I18n.t("最近"); Accessible.name: I18n.t("最近对话")
                onClicked: sessionPicker.showAt(mapToItem(Overlay.overlay, width + 19, height / 2), "", "")
                background: Rectangle {
                    radius: 8
                    color: sessionPicker.visible && sessionPicker.recent ? Theme.accentBg
                         : recentSessionsButton.interactionHovered ? Theme.hover : "transparent"
                }
                contentItem: Item {
                    Glyph {
                        id: recentGlyph
                        name: "clock"; x: 14; anchors.verticalCenter: parent.verticalCenter
                        width: Theme.icon(17); height: width; color: Theme.iconMuted
                    }
                    Text {
                        anchors.left: recentGlyph.right; anchors.leftMargin: 8; anchors.verticalCenter: parent.verticalCenter
                        text: recentSessionsButton.text; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); color: Theme.ink
                    }
                    Glyph {
                        name: "chevron-right"; anchors.right: parent.right; anchors.rightMargin: 11
                        anchors.verticalCenter: parent.verticalCenter; width: Theme.icon(13); height: width
                    }
                }
            }
            Item {
                id: apiStatus; objectName: "apiProxySidebarStatus"; visible: backend.serverRunning
                x: 26; anchors.bottom: workbenchButton.visible ? workbenchButton.top : coworkButton.visible ? coworkButton.top : settingsButton.top; anchors.bottomMargin: visible ? 9 : 0; width: parent.width - 52; height: visible ? 29 : 0
                Rectangle { x: 1; y: 10; width: 6; height: 6; radius: 3; color: "#72a783" }
                Text { font.family: Theme.fontFamily; x: 17; y: 5; width: Math.max(0, apiPort.x - x - 8); elide: Text.ElideRight; text: I18n.t("API 代理运行中"); color: Theme.muted; font.pixelSize: Theme.font(10, visible) }
                Text { id: apiPort; anchors.right: parent.right; y: 5; text: ":" + UiSettings.server.port; color: Theme.muted; font.pixelSize: Theme.font(10, visible); font.family: "Consolas" }
                MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: window.settings(1) }
            }
            ActionButton {
                id: workbenchButton; objectName: "openWorkbenchButton"
                x: settingsButton.x; anchors.bottom: coworkButton.visible ? coworkButton.top : settingsButton.top; anchors.bottomMargin: 4
                width: settingsButton.width; height: Math.max(Theme.control(40), workbenchLabel.implicitHeight + 12); quiet: true
                visible: backend.desktopSettings.workbenchEnabled === true
                text: backend.language === "en" ? "Workbenches" : "工作台"
                Accessible.name: text
                hint: text
                onClicked: window.page === "workbench" ? window.page = "chat" : window.openWorkbenches()
                background: Rectangle {
                    radius: 8
                    color: window.page === "workbench" ? Theme.accentBg : workbenchButton.interactionHovered ? Theme.hover : "transparent"
                }
                contentItem: Item {
                    StyledIcon {
                        id: workbenchGlyph
                        objectName: "workbenchModeIcon"
                        anchors.left: parent.left; anchors.leftMargin: 14; anchors.verticalCenter: parent.verticalCenter
                        width: Theme.icon(18); height: width
                        assetName: "cowork-workspace"
                        selected: window.page === "workbench"
                        tint: selected || workbenchButton.interactionHovered ? Theme.accent : Theme.iconMuted
                    }
                    Text {
                        id: workbenchLabel
                        anchors.left: workbenchGlyph.right; anchors.leftMargin: 8; anchors.verticalCenter: parent.verticalCenter
                        text: workbenchButton.text; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); color: Theme.ink
                    }
                }
            }
            ActionButton {
                id: coworkButton; objectName: "openCoworkButton"
                x: settingsButton.x; anchors.bottom: settingsButton.top; anchors.bottomMargin: 4
                width: settingsButton.width; height: Math.max(Theme.control(40), modeLabel.implicitHeight + 12); quiet: true
                visible: backend.desktopSettings.coworkEnabled
                text: backend.cowork.active ? I18n.t("返回 Umeko") : I18n.t("协同办公")
                Accessible.name: text
                hint: text
                onClicked: window.openCowork()
                background: Rectangle {
                    radius: 8
                    color: backend.cowork.active ? Theme.accentBg : coworkButton.interactionHovered ? Theme.hover : "transparent"
                }
                contentItem: Item {
                    StyledIcon {
                        id: modeGlyph
                        objectName: "coworkModeIcon"
                        anchors.left: parent.left; anchors.leftMargin: 14
                        anchors.verticalCenter: parent.verticalCenter
                        width: Theme.icon(18); height: width
                        assetName: backend.cowork.active ? "umeko-mode" : "cowork-mode"
                        selected: backend.cowork.active
                        tint: backend.cowork.active || coworkButton.interactionHovered ? Theme.accent : Theme.iconMuted
                    }
                    Text {
                        id: modeLabel; objectName: "coworkSidebarModeLabel"
                        anchors.left: modeGlyph.right; anchors.leftMargin: 8
                        anchors.right: parent.right; anchors.rightMargin: 10
                        anchors.verticalCenter: parent.verticalCenter
                        text: coworkButton.text; textFormat: Text.PlainText; wrapMode: Text.Wrap
                        font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); color: Theme.ink
                    }
                }
            }
            ActionButton {
                id: settingsButton; objectName: "settingsButton"
                x: 12; anchors.bottom: parent.bottom; anchors.bottomMargin: 17; width: parent.width - 24; height: Theme.control(44); quiet: true
                onClicked: window.page === "settings" ? window.page = "chat" : window.settings(0)
                contentItem: Item {
                    RowLayout {
                        anchors.left: parent.left; anchors.leftMargin: 14
                        anchors.right: parent.right; anchors.rightMargin: appUpdateBadge.width + 22
                        anchors.verticalCenter: parent.verticalCenter
                        spacing: 8
                        Glyph { name: "sidebar-settings"; color: settingsButton.interactionHovered || window.page === "settings" ? Theme.accent : Theme.iconMuted; width: Theme.icon(18); height: width; Layout.alignment: Qt.AlignVCenter }
                        Text { objectName: "sidebarSettingsLabel"; font.family: Theme.fontFamily; text: I18n.t("设置"); color: Theme.ink; font.pixelSize: Theme.font(12, visible); Layout.fillWidth: true; elide: Text.ElideRight; Layout.alignment: Qt.AlignVCenter }
                    }
                }
                AppUpdateBadge { id: appUpdateBadge; anchors.right: parent.right; anchors.rightMargin: 16; anchors.verticalCenter: parent.verticalCenter }
            }
            }
            Item {
                objectName: "sidebarSearchPane"
                anchors.fill: parent
                visible: window.searchVisible
                ConversationSearch {
                    id: searchPane; anchors.fill: parent
                    onBackRequested: window.closeConversationSearch(false)
                    onDismissRequested: window.closeConversationSearch(false)
                    onNewChatRequested: window.startChat()
                    onResultRequested: row => { window.closeConversationSearch(false); chatCover.begin(); backend.chatSearch.open(row) }
                }
            }
        }
    }

    MouseArea {
        id: sidebarResizeHandle; objectName: "sidebarResizeHandle"
        x: sidebar.width - width / 2; y: header.height; width: 22; height: window.height - header.height - 5; z: 40
        // A PID target change must not hide the active handle and cancel its grab.
        visible: resizing || !window.sidebarLayoutCollapsed && !sidebarWidthMotion.moving; enabled: !chatSelection.dragging
        cursorShape: Qt.SizeHorCursor; hoverEnabled: true; preventStealing: true
        readonly property bool resizing: sidebarGesture.active
        readonly property real dragWidth: sidebarGesture.dragWidth
        property real webWidthAtPress: 0
        PanelResizeGesture {
            id: sidebarGesture
            minimumWidth: window.sidebarMinimumWidth; maximumWidth: window.sidebarMaximumWidth
            collapseThreshold: window.sidebarCollapseThreshold
        }
        function finishResize(collapse) {
            if (!resizing) return
            const releasedWidth = sidebarGesture.dragWidth
            const settled = sidebarGesture.settledWidth
            if (collapse) {
                // Preserve the last committed width for the next expansion.
                sidebarWidthMotion.snapTo(Qt.rect(0, 0, releasedWidth + 1, 1))
                window.sidebarCollapseHintPending = true
                if (window.page === "settings") window.settingsSidebarExpanded = false
                else window.sidebarCollapsed = true
                sidebarGesture.end()
                if (releasedWidth >= 0.5) sidebarWidthMotion.moving = true
            } else {
                const rebound = Math.abs(releasedWidth - settled) >= 0.5
                if (rebound) sidebarWidthMotion.snapTo(Qt.rect(0, 0, releasedWidth + 1, 1))
                window.sidebarPreferredWidth = settled
                sidebarGesture.end()
                if (rebound) sidebarWidthMotion.moving = true
                else sidebarWidthMotion.snap()
            }
            window.saveSidebarLayout()
            window.showSidebarCollapseHint()
        }
        onPressed: mouse => {
            webWidthAtPress = webPane.opened ? webPane.width : 0
            sidebarGesture.begin(mapToItem(window.contentItem, mouse.x, mouse.y).x, sidebar.width)
            window.sidebarCollapseHintPending = false; sidebarToggle.stopCollapseHint()
            sidebarWidthMotion.snapTo(Qt.rect(0, 0, sidebar.width + 1, 1))
        }
        onPositionChanged: mouse => {
            if (!pressed || !resizing) return
            window.deferResizeLayout()
            sidebarGesture.move(mapToItem(window.contentItem, mouse.x, mouse.y).x)
        }
        onReleased: finishResize(sidebarGesture.collapseReady)
        onCanceled: finishResize(false)
        Rectangle { width: 2; height: parent.height; anchors.horizontalCenter: parent.horizontalCenter; color: parent.containsMouse || parent.pressed ? Theme.accent : "transparent"; opacity: 0.5 }
    }

    Item {
        id: mainArea; objectName: "mainArea"
        TapHandler { acceptedButtons: Qt.LeftButton; onPressedChanged: if (pressed && window.searchVisible) window.closeConversationSearch(false) }
        anchors.left: sidebar.right; anchors.right: parent.right; anchors.top: header.bottom; anchors.bottom: parent.bottom

        Loader {
            id: workbenchLoader
            anchors.fill: parent
            active: window.page === "workbench" && backend.desktopSettings.workbenchEnabled === true
            visible: active
            source: "WorkbenchPage.qml"
        }
        Loader {
            id: coworkHomeLoader
            anchors { left: parent.left; right: parent.right; top: parent.top; bottom: parent.bottom }
            // Prepare on pointer approach, keep just this page for quick
            // round trips, and release it after two minutes away.
            readonly property bool showing: window.page === "chat" && window.coworkEmpty
            readonly property bool wanted: showing || (coworkButton.hovered && !backend.cowork.active)
            property bool retained: false
            readonly property bool shouldLoad: backend.desktopSettings.coworkEnabled && (wanted || retained)
            asynchronous: !showing
            visible: showing
            onWantedChanged: if (wanted) retained = true
            Timer {
                interval: 120000
                running: coworkHomeLoader.retained && !coworkHomeLoader.wanted
                onTriggered: coworkHomeLoader.retained = false
            }
            function syncSource() {
                if (shouldLoad) setSource(Qt.resolvedUrl("CoworkOverview.qml"), { service: backend.cowork })
                else setSource("")
            }
            onShouldLoadChanged: syncSource()
            Component.onCompleted: syncSource()
            onLoaded: if (showing) Qt.callLater(window.focusWorkArea)
        }
        Connections {
            target: coworkHomeLoader.item
            function onCreateRequested(typeId) { window.createCoworker(typeId, "") }
            function onEditTypeRequested(typeId) { window.editCoworkType(typeId, "") }
            function onOpenInstanceRequested(instanceId) {
                backend.cowork.openRole(instanceId)
                Qt.callLater(window.focusWorkArea)
            }
            function onNewSessionRequested(instanceId) { backend.cowork.requestTask(instanceId) }
            function onCloneInstanceRequested(instanceId) { window.manageCoworker(instanceId, "clone") }
            function onDeleteInstanceRequested(instanceId, name) { sidebarMenus.confirmDeleteInstance(instanceId, name) }
            function onRenameInstanceRequested(instanceId, name) { sidebarMenus.renameInstance(instanceId, name) }
            function onChangeFolderRequested(instanceId) { window.manageCoworker(instanceId, "folder") }
        }

        Item {
            id: chatPage; objectName: "chatPage"; anchors.top: parent.top; anchors.bottom: parent.bottom; width: parent.width - (window.page === "chat" ? webPane.animatedWidth : 0); clip: window.resizeLayoutHold
            readonly property Item chatFooter: backend.historyOnly ? archiveNotice : composer
            visible: window.page === "chat" && !window.coworkEmpty
            opacity: visible ? 1 : 0
            Behavior on opacity { NumberAnimation { duration: 180 } }
            ChatWallpaperLayer {
                id: chatWallpaper
                objectName: "chatWallpaperLayer"
                readonly property var settings: backend.chatWallpaper.settings
                readonly property bool custom: settings.source !== ""
                anchors.fill: parent
                visible: custom || !window.coworkEmpty && (Theme.defaultWallpaper !== "" || useCharacter || seaSaltDecorations)
                source: custom ? settings.source : Theme.defaultWallpaper
                useCharacter: !custom && Theme.defaultWallpaper === "" && strength > 0
                seaSaltDecorations: Theme.yanami && !custom
                mode: settings.mode
                strength: Theme.wallpaperOpacity(settings.opacity, custom)
                zoom: settings.zoom
                offsetX: settings.offsetX; offsetY: settings.offsetY; angle: settings.angle
            }
            Item {
                id: welcome; width: Math.min(parent.width - 70, 620); height: welcomeMascot.height + 60
                x: composer.x + (composer.width - width) / 2; anchors.verticalCenter: parent.verticalCenter
                anchors.verticalCenterOffset: starterBar.active
                    ? Math.min(-119, starterBar.y - (parent.height + height) / 2 - 4) : -119
                visible: !window.coworkEmpty && (conversationHost.revealPending ? conversationHost.heldWelcome : backend.messageCount === 0)
                opacity: welcomeOverlay.visible && !welcomeOverlay.projectGuide ? 0 : 1
                enabled: opacity > 0
                WelcomeMascot { id: welcomeMascot; anchors.horizontalCenter: parent.horizontalCenter; portraitIndex: backend.portrait }
                Connections { target: backend; function onViewChanged() { welcomeMascot.reset() } }
                Text { font.family: Theme.fontFamily; objectName: "welcomeGreeting"; anchors.horizontalCenter: parent.horizontalCenter; y: welcomeMascot.height + 21; width: parent.width; text: welcomeMascot.reactionText || welcomeMascot.rareGreeting || Character.greeting(I18n.t(backend.greeting), welcomeMascot.portraitIndex); color: Theme.yanami ? Theme.accent : Theme.muted; font.pixelSize: Theme.font(14, visible); horizontalAlignment: Text.AlignHCenter; wrapMode: Text.Wrap; lineHeight: 1.35 }
                Rectangle {
                    id: externalPiWelcomeBanner
                    objectName: "externalPiWelcomeBanner"
                    visible: backend.activeExternalPi
                    anchors.horizontalCenter: parent.horizontalCenter
                    y: welcomeMascot.height + 54
                    width: Math.min(parent.width, extPiWelcomeText.implicitWidth + 24)
                    height: extPiWelcomeText.implicitHeight + 12
                    radius: 8
                    color: Theme.dark ? "#132c25" : "#eefbf6"
                    border.width: 1; border.color: Theme.dark ? "#226552" : "#a7e6cf"
                    Text {
                        id: extPiWelcomeText
                        anchors.centerIn: parent
                        width: Math.min(implicitWidth, parent.width - 20)
                        text: I18n.t("外部 Pi 会话 · 认证与模型来自本机 ~/.pi，已桥接 Umeko 预览、桌面工具与会话间通信")
                        color: Theme.dark ? "#6ee7b7" : "#047857"
                        font.family: Theme.fontFamily; font.pixelSize: Theme.font(11, visible)
                        horizontalAlignment: Text.AlignHCenter; wrapMode: Text.Wrap
                    }
                }
            }

            Item {
                id: conversationHost
                objectName: "conversationHost"
                property var panes: ({})
                property var paneOrder: []
                readonly property int paneLimit: 3
                property var currentPane: null
                property int retainedCount: 0
                property string parkedTailKey: ""
                // The previous pane (or the welcome page) stays visible until the
                // newly activated pane has positioned its first screen.
                property var heldPane: null
                property bool heldWelcome: false
                property int pendingGeneration: -1
                property string pendingKey: ""
                property int historyGeneration: -1
                property int fillGeneration: -1
                property string fillKey: ""
                // A draft can receive its transcript one event before promote().
                // During a switch from a draft, the model changes before stage()
                // can attach its resident pane. Only promotion needs this fallback.
                property bool changingView: false
                readonly property bool revealPending: currentPane ? currentPane.concealed : !changingView && backend.messageCount > 0
                x: chatWidth.conversationLeft
                Binding on width {
                    value: chatWidth.conversationWidth
                    when: !conversation.visible || (!sidebarWidthMotion.moving || sidebarResizeHandle.resizing) && !window.resizeLayoutHold
                    restoreMode: Binding.RestoreNone
                }
                anchors.top: parent.top; anchors.topMargin: 20; anchors.bottom: chatPage.chatFooter.top; anchors.bottomMargin: 24
                property bool welcomeShown: true
                function deactivate() {
                    pendingGeneration = -1
                    fillGeneration = -1
                    welcomeShown = welcome.visible
                    if (!currentPane) return
                    // Keep the outgoing pane drawn without a gap, so its text
                    // and code colours stay exactly as they were.
                    if (!welcomeShown && !currentPane.concealed) currentPane.holding = true
                    currentPane.deactivate()
                }
                function releaseBodies(pane) {
                    pane.selection.releaseControls()
                    pane.renderReady = false
                    pane.view.releaseGroups()
                }
                function park(pane) {
                    pane.holding = false
                    if (pane.current) return
                    if (!pane.renderReady || (!pane.view.followTail && !pane.messageModel?.paged)) {
                        releaseBodies(pane)
                        return
                    }
                    // Keep paged reading positions as well as tails in the pane LRU.
                    // Only the most recently parked tail may keep a potentially
                    // much larger, non-paged live transcript.
                    const previous = panes[parkedTailKey]
                    if (previous && previous !== pane && !previous.current
                            && !previous.messageModel?.paged)
                        releaseBodies(previous)
                    parkedTailKey = pane.viewKey
                }
                function release() {
                    if (heldPane) park(heldPane)
                    heldPane = null
                    heldWelcome = false
                }
                function canReusePane(key, model, epoch, opening) {
                    const p = panes[key]
                    return !!p && !!model && !p.released && p.initialized && p.renderReady
                        && p.firstPaintReady && !p.layoutDirty && !p.concealed && !p.view.restoring
                        && p.messageModel === model && epoch >= 0 && p.attachedBodyEpoch === epoch
                        && p.positionedGeneration === (opening ? model.previousOpenGeneration : model.openGeneration)
                }
                function reveal() {
                    if (currentPane) {
                        if (!currentPane.renderReady || currentPane.released || currentPane.viewKey !== backend.conversationToken
                                || currentPane.messageModel !== backend.messageModel
                                || currentPane.renderGeneration !== stagedGeneration
                                || currentPane.attachedBodyEpoch !== backend.conversationBodyEpoch(currentPane.viewKey))
                            return
                        currentPane.view.forceLayout()
                        if (currentPane.view.followTail)
                            currentPane.view.pinTail()
                        currentPane.positionedGeneration = stagedGeneration
                        currentPane.openingRows = currentPane.firstFrameRows ? currentPane.view.count : 0
                        currentPane.firstPaintReady = !currentPane.restoreTimedOut
                        currentPane.concealed = false
                        currentPane.holding = false
                        if (currentPane.messageModel.partialHistory)
                            historyGeneration = stagedGeneration
                        fillKey = currentPane.viewKey
                        fillGeneration = currentPane.renderGeneration
                    }
                    release()
                }
                property int stagedGeneration: -1
                // A URL keeps transcript delegates out of Main's compilation graph.
                // Leave the QML compiler free for immediate popups. A real
                // conversation switch can still finish this Loader on demand.
                Loader {
                    id: paneFactory
                    active: backend.startupPhase2Ready
                    asynchronous: true
                    source: "SessionPaneFactory.qml"
                    onLoaded: {
                        if (conversationHost.initialDraft && backend.blankConversation())
                            conversationHost.stage(true)
                    }
                }
                property bool initialDraft: false
                function stage(immediate = false) {
                    const blank = backend.blankConversation()
                    if (!immediate && blank && !backend.turnStatus.state) {
                        release()
                        if (currentPane) park(currentPane)
                        currentPane = null
                        stagedGeneration = pendingGeneration = fillGeneration = -1
                        return
                    }
                    stagedGeneration = backend.messageModel.openGeneration
                    const key = backend.conversationToken
                    if (key === parkedTailKey) parkedTailKey = ""
                    const previous = currentPane
                    let pane = panes[key]
                    const epoch = backend.conversationBodyEpoch(key)
                    const wasCached = canReusePane(key, backend.messageModel, epoch, true)
                    if (pane && pane.messageModel !== backend.messageModel) {
                        evict(key)
                        pane = null
                    }
                    if (!pane) {
                        // Bound native controls even if rapid switches interrupt
                        // staging before reveal(). Models have a separate budget.
                        if (paneOrder.length >= paneLimit) {
                            const victim = paneOrder.find(k => panes[k] !== previous && panes[k] !== heldPane)
                            evict(victim || paneOrder[0])
                        }
                        // Finishing an in-flight Loader synchronously preserves
                        // first-message and immediate session-switch behavior.
                        paneFactory.asynchronous = false
                        paneFactory.active = true
                        if (!paneFactory.item) return
                        pane = paneFactory.item.factory.createObject(conversationHost, {
                            window: appWindow, requestInspector: sharedRequestInspector,
                            blocked: Qt.binding(() => chatCover.visible),
                            viewKey:key, messageModel:backend.messageModel, renderReady:false, officeMode:backend.cowork.active
                        })
                        if (!pane) return
                        panes[key] = pane
                        retainedCount = Object.keys(panes).length
                    }
                    const at = paneOrder.indexOf(key)
                    if (at >= 0) paneOrder.splice(at, 1)
                    paneOrder.push(key)
                    // An interrupted attachment has never painted. Retain the
                    // last drawn pane, even if it is itself the return target.
                    const returning = heldPane === pane && pane.renderReady && pane.attachedBodyEpoch === epoch
                    if (heldPane === pane) heldPane = null
                    if (previous && previous !== pane && previous.holding) {
                        if (heldPane && heldPane !== previous) park(heldPane)
                        heldPane = previous
                    } else if (previous && previous !== pane) park(previous)
                    pane.holding = false
                    heldWelcome = welcomeShown && previous !== pane
                    currentPane = pane
                    if (wasCached && pane.view.matchesViewport()) {
                        pendingKey = ""
                        pendingGeneration = -1
                        // Do not reapply the cold opening's extra delegate margin.
                        pane.openingRows = 0
                        pane.current = true
                        pane.refreshState()
                        pane.positionedGeneration = stagedGeneration
                        release()
                        pane.view.scheduleRange()
                        if (pane.messageModel.partialHistory)
                            historyGeneration = stagedGeneration
                        return
                    }
                    pane.firstPaintReady = false
                    pane.restoreTimedOut = false
                    pane.attachedBodyEpoch = epoch
                    pane.concealed = true
                    pane.holding = returning
                    pane.current = true
                    pane.view.restoring = true
                    // A changed viewport needs positioning. The initial blank
                    // pane has no rows to position, so waiting a frame would
                    // unnecessarily block the welcome screen and first input.
                    if (wasCached || blank || immediate) {
                        pendingKey = ""
                        pendingGeneration = -1
                        activate(key, pane.renderGeneration)
                    } else {
                        // Attachment, queue and status controls set the viewport
                        // height before a new ListView receives its row model.
                        pendingKey = key
                        pendingGeneration = pane.renderGeneration
                    }
                }
                function activate(key, generation) {
                    if (backend.conversationToken !== key || backend.messageModel.openGeneration !== generation)
                        return
                    const pane = panes[key]
                    if (!pane || pane !== currentPane || pane.messageModel !== backend.messageModel
                            || pane.attachedBodyEpoch !== backend.conversationBodyEpoch(key))
                        return
                    pane.renderReady = true
                    pane.activate()
                    if (!pane.view.restoring || pane.view.firstScreenPositioned)
                        reveal()
                }
                FrameAnimation {
                    running: conversationHost.pendingGeneration >= 0 || conversationHost.revealPending || conversationHost.fillGeneration >= 0
                    onTriggered: {
                        const host = conversationHost
                        if (host.pendingGeneration >= 0) {
                            const generation = host.pendingGeneration
                            host.pendingGeneration = -1
                            host.activate(host.pendingKey, generation)
                        } else if (host.currentPane && host.revealPending && (!host.currentPane.view.restoring || host.currentPane.view.firstScreenPositioned)) {
                            conversationHost.reveal()
                        } else if (host.fillGeneration >= 0) {
                            const generation = host.fillGeneration
                            const key = host.fillKey
                            host.fillGeneration = -1
                            const pane = host.panes[key]
                            if (pane && pane === host.currentPane && key === backend.conversationToken
                                    && generation === backend.messageModel.openGeneration)
                                pane.finishOpening(generation)
                        }
                    }
                }
                function promote() {
                    // First input can arrive while the deferred factory is still loading.
                    // Attach the model and refresh the footer in the same turn.
                    if (!currentPane && !changingView && (!backend.blankConversation() || backend.turnStatus.state))
                        stage(true)
                }
                function evict(key) {
                    const pane = panes[key]
                    if (!pane) return
                    if (heldPane === pane) release()
                    if (parkedTailKey === key) parkedTailKey = ""
                    if (currentPane === pane) currentPane = null
                    delete panes[key]
                    const at = paneOrder.indexOf(key)
                    if (at >= 0) paneOrder.splice(at, 1)
                    retainedCount = Object.keys(panes).length
                    pane.release()
                    if (pane.messageModel) pane.messageModel.trimRetainedHistory()
                    pane.destroy()
                }
                Component.onCompleted: {
                    backend.enableFirstFrameStaging()
                    initialDraft = backend.blankConversation()
                    if (!initialDraft) stage()
                }
                Connections { target: backend
                    function onViewAboutToChange() {
                        conversationHost.initialDraft = false
                        conversationHost.changingView = true
                        conversationHost.deactivate()
                    }
                    function onViewChanged() {
                        conversationHost.stage()
                        conversationHost.changingView = false
                    }
                    function onChatChanged() {
                        if (!conversationHost.currentPane && backend.turnStatus.state)
                            conversationHost.promote()
                    }
                    function onMessageCountChanged() {
                        if (!conversationHost.currentPane && backend.messageCount > 0)
                            Qt.callLater(conversationHost.promote)
                    }
                    function onReadingPositionReady(key, generation) {
                        const p = conversationHost.currentPane
                        if (p && p.viewKey === key && p.renderGeneration === generation && !p.view.explicitJump)
                            p.view.restoreViewport()
                    }
                    function onConversationEvicted(key) { conversationHost.evict(key) }
                    function onConversationViewsClosing() {
                        for (const key of Object.keys(conversationHost.panes)) conversationHost.evict(key)
                    }
                }
            }

            ReplyMascot {
                id: widthLimitMascot; objectName: "chatWidthLimitMascot"
                x: composer.x+33; y: Math.max(0,composer.y-height-12); z: 50
                visible: reaction.length > 0
            }
            Connections { target: backend; function onViewChanged() { widthLimitMascot.reset() } }

            Item {
                id: conversationHoverArea
                x: 0; width: parent.width
                anchors.top: conversationHost.top; anchors.bottom: conversationHost.bottom
                z: -1
                HoverHandler { id: conversationAreaHover; blocking: false }
            }

            QuestionNavigator {
                anchors.left: parent.left; anchors.leftMargin: sidebar.width < 10 ? 10 : 4
                anchors.top: conversationHost.top; anchors.bottom: conversationHost.bottom
                side: "left"
                view: conversation; enabled: !chatCover.visible; z: 20
            }

            HoverScrollBar {
                id: mainConversationScrollBar
                objectName: "conversationScrollBar"
                anchors.right: parent.right; anchors.rightMargin: webPane.opened ? 13 : 10
                anchors.top: conversationHost.top; anchors.bottom: conversationHost.bottom
                z: 26
                orientation: Qt.Vertical
                enabled: conversation.visible && !chatCover.visible
                reveal: conversationAreaHover.hovered || !!(conversationHost.currentPane && conversationHost.currentPane.selection.hovering)
                size: Math.min(1, conversation.height / Math.max(1, conversation.contentHeight))
                Binding {
                    target: mainConversationScrollBar
                    property: "position"
                    value: conversation.visibleArea.yPosition
                    when: !mainConversationScrollBar.pressed
                    restoreMode: Binding.RestoreNone
                }
                onPressedChanged: if (pressed) {
                    conversation.forceActiveFocus()
                    conversation.beginBrowsing()
                }
                onPositionChanged: {
                    if (pressed && !conversation.anchoring) {
                        const maxRange = Math.max(0.0001, 1 - size)
                        const progress = Math.max(0, Math.min(1, position / maxRange))
                        const target = conversation.originY + progress * Math.max(0, conversation.contentHeight - conversation.height)
                        if (Math.abs(target - conversation.contentY) > 1)
                            conversation.scrollBy(target - conversation.contentY)
                    }
                }
            }
            ActionButton {
                id: latestMessages; objectName: "latestMessagesButton"
                readonly property real distanceFromBottom: Math.max(0, conversation.originY + conversation.contentHeight - conversation.height - conversation.contentY)
                readonly property bool offered: conversation.visible && !conversation.followTail && !conversation.restoring && !chatCover.visible && distanceFromBottom > Math.max(Theme.control(160), conversation.height * 0.65)
                anchors.horizontalCenter: composer.horizontalCenter; anchors.bottom: chatPage.chatFooter.top; anchors.bottomMargin: Theme.control(12)
                z: 35; implicitHeight: Theme.control(31)
                text: I18n.t("最新消息"); glyph: "arrow-down"
                opacity: offered ? 1 : 0; visible: opacity > 0.01; enabled: offered
                Behavior on opacity { NumberAnimation { duration: 140 } }
                background: Rectangle { radius: height / 2; color: latestMessages.interactionHovered ? Theme.hover : Theme.surface; border.color: Theme.line }
                onClicked: conversation.jumpToLatest()
            }

            Loader {
                id: starterBar
                x: composer.x; width: composer.width
                anchors.bottom: composer.top; anchors.bottomMargin: Theme.control(12)
                active: !!backend.cowork.activeRole && welcome.visible && welcome.enabled
                    && !conversationHost.revealPending && backend.messageCount === 0
                    && composer.acceptsStarter && !welcomeOverlay.visible
                sourceComponent: CoworkStarters {
                    onSelected: text => composer.sendStarter(text)
                }
            }
            Composer {
                id: composer; objectName: "composer"
                visible: !backend.historyOnly
                enabled: visible && !chatCover.visible
                focusAllowed: window.active && window.page === "chat" && !window.searchVisible
                    // The popup stays visible during exit, but typing resumes on dismissal.
                    && !sidebarMenus.modalOpen && !workspacePicker.visible && !modelPopup.desiredOpen
                    && !attachmentDialog.visible && !window.mediaOverlayActive
                    && !window.localCapabilitiesVisible && !window.wallpaperDialogVisible
                    && !webPane.sideInputFocused && !webPane.subagentInputFocused && !webPane.pluginInputFocused
                    && backend.pendingApproval.id === undefined && backend.sideChat.pendingApproval.id === undefined
                    && backend.desktopPlugins.hostServices.pendingApproval.id === undefined
                onConfigureProvider: window.settings(0)
                onSetupVoiceInput: window.openLocalCapabilities("speech-input")
                x: chatWidth.composerLeft; anchors.bottom: parent.bottom
                anchors.bottomMargin: Math.max(57, desktopPluginMenu.height + Theme.control(10) + 13)
                width: chatWidth.composerWidth
                modelChooserVisible: modelPopup.visible
                onOpenModels: modelPopup.toggle()
                onChooseFiles: attachmentDialog.open()
                onMessageSent: if (!conversation.followTail) conversation.jumpToLatest()
            }
            Text {
                id: archiveNotice
                objectName: "historyOnlyNotice"
                visible: backend.historyOnly
                x: composer.x; width: composer.width
                anchors.bottom: composer.bottom
                horizontalAlignment: Text.AlignHCenter; wrapMode: Text.Wrap
                text: I18n.t("这段历史仅供查看。请新建会话继续聊天。")
                color: Theme.muted
                font.family: Theme.fontFamily; font.pixelSize: Theme.font(13, visible)
            }
            ChatWidthControls { id: chatWidth; anchors.fill: parent; z: 25; enabled: !chatCover.visible && !window.mediaOverlayActive }
            SessionAttachmentDrop {
                anchors.fill: parent; z: 71; picker: sessionPicker
                enabled: window.page === "chat" && !chatCover.visible && !backend.historyOnly
                         && !backend.cowork.active && !window.groupPageOpen && !window.mediaOverlayActive
                onAttached: {
                    modelPopup.close()
                    Qt.callLater(window.focusChatInput)
                }
            }
            ChatFileDrop { id: chatDrop; anchors.fill: parent; z: 70; enabled: !chatCover.visible && !backend.historyOnly; chatWindow: window }
            ChatLoadingOverlay {
                id: chatCover; anchors.fill: parent; z: 50; view: conversation
                // The first live message has no outgoing transcript to shield.
                contentHeld: !conversationHost.initialDraft && conversationHost.revealPending
                // Revealing a pane must not steal focus from another editor or popup.
            }
            DesktopPluginMenu {
                id: desktopPluginMenu
                visible: !window.studyBuddyActive
                readonly property bool docked: webPane.opened && chatPage.width - composer.x - composer.width < width + Theme.control(24)
                readonly property bool docking: pluginDockMotion.moving
                anchors.right: parent.right; anchors.bottom: parent.bottom
                anchors.rightMargin: 12 + Math.max(0, pluginDockMotion.value.x); anchors.bottomMargin: 12; z: 45
                onManageRequested: window.settings(7)
                onSideChatFocusRequested: Qt.callLater(webPane.focusSideInput)
                onSideChatDismissRequested: { webPane.dismiss(); composer.focusInput() }
            }
            ActionButton {
                objectName: "studySidebarToggle"
                visible: window.studyBuddyActive
                anchors.right: parent.right; anchors.rightMargin: 12
                anchors.bottom: parent.bottom; anchors.bottomMargin: 12
                height: Theme.control(28); glyph: "panel-right"; z: 45
                readonly property bool expanded: webPane.opened && (webPane.mode === "study" || webPane.mode === "database" && backend.database.analysisPanel)
                text: backend.language === "en" ? (expanded ? "Hide sidebar" : "Show sidebar") : (expanded ? "收起侧栏" : "展开侧栏")
                onClicked: {
                    window.studySidebarExpanded = !expanded
                    if (expanded) { webPane.dismiss(); composer.focusInput() }
                    else window.showCoworkSidebar()
                }
            }
            PidMotion {
                id: pluginDockMotion
                targetRect: Qt.rect(desktopPluginMenu.docked ? Math.max(0, chatPage.width - composer.x - composer.width - 12) : 0, 0, 1, 1)
            }
        }

        Loader {
            id: workspaceGroupLoader
            property bool visited: false
            anchors { left: parent.left; top: parent.top; bottom: parent.bottom }
            Component.onCompleted: width = mainArea.width
            Binding on width {
                value: mainArea.width - (window.groupPageOpen ? webPane.animatedWidth : 0)
                when: window.groupPageOpen && ((!sidebarWidthMotion.moving && !webPane.moving) || window.paneResizing)
                restoreMode: Binding.RestoreNone
            }
            visible: window.groupPageOpen
            active: visited
            source: active ? Qt.resolvedUrl("SessionGroupPage.qml") : ""
            onLoaded: {
                item.active = Qt.binding(() => window.groupPageOpen)
            }
        }
        Connections {
            target: workspaceGroupLoader.item
            function onOpenAgent(id) {
                window.selectSidebar({
                    kind: "session", id, title: backend.sessionGroup.memberRows.find(row => row.id === id)?.name || ""
                })
            }
            function onPreviewDocument(item) { webPane.showDocument(item, "") }
        }

        WebPane {
            id: webPane
            onSideConfigureProvider: window.settings(0)
            onSideConfigureVoiceInput: window.openVoiceInputSettings()
            visible: (window.page === "chat" && !window.coworkEmpty || window.groupPageOpen) && animatedWidth > 0.5
            anchors.right: parent.right; anchors.top: parent.top; anchors.bottom: parent.bottom
            minimumPaneWidth: window.webMinimumWidth
            maximumPaneWidth: window.webMaximumWidth
            readonly property real defaultWidth: window.webPreferredWidth > 0 ? window.webPreferredWidth
                    : sidebarResizeHandle.resizing && sidebarResizeHandle.webWidthAtPress > 0 ? sidebarResizeHandle.webWidthAtPress
                    : Math.min(540, Math.max(350, parent.width * 0.46))
            preferredWidth: Math.max(minimumPaneWidth, Math.min(maximumPaneWidth,
                    browserWidth < 0 ? maximumPaneWidth : browserWidth || defaultWidth))
            dragWidth: Math.max(window.webMinimumWidth, Math.min(window.webMaximumWidth, webResizeHandle.dragWidth))
            onStudyAttachFile: path => window.attachChatFile(path)
            resizing: webResizeHandle.resizing
            passiveResizing: sidebarResizeHandle.resizing
            deferContentLayout: window.resizeLayoutHold && mode !== "database"
            blocked: (window.page !== "chat" && !window.groupPageOpen) || !window.visible || window.visibility === Window.Minimized || window.mediaOverlayActive
        }

        MouseArea {
            id: webResizeHandle; objectName: "webPaneResizeHandle"
            // Keep the extra hit area on the chat side, clear of the native browser.
            readonly property bool databasePanel: webPane.mode === "database"
            readonly property int paneOverhang: databasePanel ? 10 : 6
            x: webPane.x - (width - paneOverhang); width: databasePanel ? 22 : 18; anchors.top: parent.top; anchors.bottom: parent.bottom; z: 40
            visible: resizing || webPane.visible && webPane.opened && !webPane.moving
            enabled: !webPane.blocked && !chatSelection.dragging
            cursorShape: Qt.SizeHorCursor; hoverEnabled: true; preventStealing: true
            readonly property bool resizing: webGesture.active
            readonly property real dragWidth: webGesture.dragWidth
            PanelResizeGesture {
                id: webGesture; direction: -1
                minimumWidth: window.webMinimumWidth; maximumWidth: window.webMaximumWidth
                onMaximumExceeded: window.showChatWidthLimitHint()
            }
            function finishResize(collapse) {
                if (!resizing) return
                const releasedWidth = webPane.dragWidth
                if (collapse) {
                    webPane.snapWidthTo(releasedWidth)
                    if (window.webPreferredWidth <= 0) window.webPreferredWidth = webGesture.pressWidth
                    if (webPane.mode === "study" || webPane.mode === "database" && backend.database.analysisPanel) window.studySidebarExpanded = false
                    webPane.dismiss()
                    webGesture.end()
                    if (releasedWidth >= 0.5) webPane.startWidthMotion()
                } else {
                    const settled = webGesture.settledWidth
                    const rebound = Math.abs(releasedWidth - settled) >= 0.5
                    window.webPreferredWidth = settled
                    if (rebound) webPane.snapWidthTo(releasedWidth)
                    else webPane.snapWidth()
                    webGesture.end()
                    if (rebound) webPane.startWidthMotion()
                }
            }
            onPressed: mouse => {
                webGesture.begin(mapToItem(window.contentItem,mouse.x,mouse.y).x,webPane.width)
                webPane.snapWidthTo(webPane.width)
            }
            onPositionChanged: mouse => {
                if (!pressed || !resizing) return
                window.deferResizeLayout()
                webGesture.move(mapToItem(window.contentItem,mouse.x,mouse.y).x)
            }
            onReleased: finishResize(webGesture.collapseReady)
            onCanceled: finishResize(false)
            Rectangle { x: parent.width - parent.paneOverhang - 1; width: 2; height: parent.height; color: parent.containsMouse || parent.pressed ? Theme.accent : "transparent"; opacity: 0.5 }
            Rectangle {
                objectName: "databaseWidthGrip"
                visible: parent.databasePanel
                x: parent.width - parent.paneOverhang - 1
                anchors.verticalCenter: parent.verticalCenter
                width: 3; height: Theme.control(32); radius: 2
                color: parent.containsMouse || parent.pressed ? Theme.accent : Theme.muted
                opacity: parent.containsMouse || parent.pressed ? 1 : 0.55
            }
        }

        // Prewarm on explicit request, hover or keyboard focus, never on idle.
        // Opening finishes any pending load synchronously and retains the page.
        Loader {
            id: settingsLoader
            objectName: "settingsPageLoader"
            property var pendingAction: null
            // Read the latest request at dispatch time. A newer navigation
            // can replace or cancel it before the event loop resumes.
            function applyPendingAction() {
                if (!item || !pendingAction || window.page !== "settings") return
                const action = pendingAction
                pendingAction = null
                action(item)
            }
            anchors.top: parent.top; anchors.bottom: parent.bottom
            visible: window.page === "settings"
            Component.onCompleted: width = mainArea.width
            Binding on width {
                value: mainArea.width
                when: window.page === "settings"
                restoreMode: Binding.RestoreNone
            }
            active: window.settingsPreload || window.settingsVisited || window.page === "settings"
                    || settingsButton.hovered || settingsButton.visualFocus
            asynchronous: window.page !== "settings"
            source: active ? Qt.resolvedUrl("SettingsPage.qml") : ""
            onLoaded: {
                item.objectName = "settingsPage"
                item.visible = Qt.binding(() => window.page === "settings")
                item.tab = Qt.binding(() => window.settingsTab)
                item.showUmekoButton = Qt.binding(() => window.page === "settings" && window.sidebarLayoutCollapsed)
                if (pendingAction) Qt.callLater(applyPendingAction)
            }
        }
        Connections {
            target: settingsLoader.item
            function onTabSelected(value) { window.settingsTab = value }
            function onBack() { window.page = "chat" }
            function onReturnToUmeko() {
                if (backend.cowork.active) window.openCowork()
                else window.page = "chat"
            }
        }
    }

    Item {
        id: welcomeOverlay
        anchors.fill: parent
        z: 90
        property bool started: false
        property bool finished: false
        readonly property bool available: chatPage.visible && !webPane.opened && !webPane.visible
                                          && !window.searchVisible && !backend.cowork.active
                                          && !backend.historyOnly && backend.messageCount === 0 && !chatCover.visible
        readonly property bool guiding: providerWelcome.item?.guiding ?? false
        readonly property bool projectGuide: providerWelcome.item?.stage === "project"
        visible: available && providerWelcome.active && !!providerWelcome.item
                 && (backend.providerSetupPending || providerWelcome.item.stage !== "choose")
        Connections {
            target: backend
            function onChatChanged() {
                if (welcomeOverlay.guiding && backend.messageCount > 0) window.finishProviderWelcome(false)
            }
        }
        Rectangle {
            objectName: "providerWelcomeBackdrop"
            anchors.fill: parent
            visible: !welcomeOverlay.guiding
            color: Qt.alpha("#121925", Theme.dark ? 0.7 : 0.43)
        }
        Rectangle {
            visible: welcomeOverlay.guiding && !welcomeOverlay.projectGuide
            x: mainArea.x + composer.x
            y: header.height + composer.y
            width: composer.width
            height: composer.height
            radius: 16
            color: "transparent"
            border.color: Theme.accent
            border.width: 2
        }
        Loader {
            id: providerWelcome
            active: !welcomeOverlay.finished && (welcomeOverlay.started || (welcomeOverlay.available && backend.providerSetupPending))
            onLoaded: welcomeOverlay.started = true
            width: Math.max(0, Math.min(welcomeOverlay.guiding ? 390 : 620, mainArea.width - 48))
            height: item ? Math.min(item.implicitHeight, parent.height - 64) : 0
            x: mainArea.x + (welcomeOverlay.projectGuide ? 16
                           : welcomeOverlay.guiding ? composer.x + (composer.width - width) / 2
                           : (mainArea.width - width) / 2)
            y: welcomeOverlay.projectGuide ? header.height + 18
               : welcomeOverlay.guiding ? Math.max(header.height + 12, header.height + composer.y - height - 14)
               : (parent.height - height) / 2 - 12
            source: active ? Qt.resolvedUrl("ProviderWelcome.qml") : ""
        }
        Connections {
            target: providerWelcome.item
            function onFinished(focusChat) { window.finishProviderWelcome(focusChat) }
            function onProjectGuideStarted() { window.sidebarCollapsed = false }
            function onChatGuideStarted() { Qt.callLater(composer.focusInput) }
        }
    }

    ModelPopup {
        id: modelPopup
        parent: composer.modelAnchor
        heightLimit: window.height - 128
        onConfigure: { window.settings(0) }
        onDismissed: Qt.callLater(function() { if (window.page === "chat" && !modelPopup.desiredOpen && !window.mediaOverlayActive) composer.focusInput() })
    }
    SubagentMatrix { id: subagentMatrix; parent: Overlay.overlay }
    Connections {
        target: backend
        function onViewChanged() {
            subagentMatrix.close()
            composer.contextMenu.dismissMenu()
        }
    }
    // Compile the shared dialog with Main so an approval never waits for
    // asynchronous QML compilation. Create each instance synchronously from
    // pending state (also covers requests already present at startup).
    // Close the previous popup before opening its successor, even when all
    // three loaders are warm and receive their notifications in a different order.
    property var approvalController: backend
    readonly property bool approvalPending: mainApprovalLoader.pending || widgetApprovalLoader.pending || sideApprovalLoader.pending
    readonly property var nextApproval: mainApprovalLoader.pending ? mainApprovalLoader.item
        : widgetApprovalLoader.pending ? widgetApprovalLoader.item
        : sideApprovalLoader.pending ? sideApprovalLoader.item : null
    property var displayedApproval: null
    onNextApprovalChanged: {
        if (displayedApproval) displayedApproval.close()
        displayedApproval = nextApproval
        if (displayedApproval) displayedApproval.open()
    }
    component ApprovalLoader: Loader {
        required property var service
        readonly property bool pending: service?.pendingApproval?.id !== undefined
        active: pending
        onLoaded: active = true // Keep the instance for subsequent requests.
    }
    ApprovalLoader {
        id: mainApprovalLoader
        service: window.approvalController
        sourceComponent: ApprovalDialog {
            parent: Overlay.overlay
            approvalBackend: mainApprovalLoader.service
            // A native WebView can cover an in-scene popup, including its Allow button.
            popupType: webPane.opened && webPane.mode === "web" ? Popup.Window : Popup.Item
        }
    }
    ApprovalLoader {
        id: sideApprovalLoader
        service: window.approvalController?.sideChat
        sourceComponent: ApprovalDialog {
            objectName: "sideChatApproval"; actionPrefix: "sideChat_"; parent: Overlay.overlay
            approvalBackend: sideApprovalLoader.service
        }
    }
    ApprovalLoader {
        id: widgetApprovalLoader
        service: window.approvalController?.desktopPlugins?.hostServices
        sourceComponent: ApprovalDialog {
            objectName: "widgetHostApproval"; actionPrefix: "widgetHost_"; parent: Overlay.overlay
            approvalBackend: widgetApprovalLoader.service
        }
    }
    Item {
        id: sidebarDragPreview
        objectName: "sidebarSessionDragPreview"
        visible: !!window.draggedSession || !!window.draggingProjectId
        readonly property bool overDestination: !!window.draggedSession && !!projectDrop.targetProjectId
        // Offset the floating row instead of covering the destination's name and insertion line.
        readonly property point cursor: overDestination
            ? projectDrop.mapToItem(parent, projectDrop.drag.x, projectDrop.drag.y) : Qt.point(0, 0)
        x: overDestination ? cursor.x + 14 : window.sidebarDragRect.x
        y: overDestination ? cursor.y + 10 : window.sidebarDragRect.y
        width: window.sidebarDragRect.width; height: window.sidebarDragRect.height
        z: 120
    }
    SidebarMenus {
        id: sidebarMenus; objectName: "sidebarMenus"; parent: Overlay.overlay; anchors.fill: parent
        onCoworkInstanceRequested: (id, action) => window.manageCoworker(id, action)
        onFeatureSessionRequested: (typeId, point) => window.startFeatureSession(typeId, point)
        onInstanceSessionRequested: id => window.startInstanceSession(id)
        onFeatureInstanceRequested: typeId => window.createCoworker(typeId, "")
        onFeatureConfigureRequested: typeId => window.editCoworkType(typeId, "")
        onProjectRebuilt: newSession => window.showOpenedProject(newSession)
    }
    Rectangle {
        id: toast
        z: 100; anchors.horizontalCenter: mainArea.horizontalCenter; anchors.bottom: parent.bottom; anchors.bottomMargin: 27
        width: Math.min(toastLabel.implicitWidth + 40, 750); height: toastLabel.implicitHeight + 24; radius: 10
        color: Theme.ink; visible: window.notification !== ""
        opacity: visible ? 1 : 0
        Text { font.family: Theme.fontFamily; id: toastLabel; anchors.centerIn: parent; text: I18n.t(window.notification); color: Theme.bg; font.pixelSize: Theme.font(12, visible); width: Math.min(implicitWidth, 710); wrapMode: Text.Wrap }
    }
}
