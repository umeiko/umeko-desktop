pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "../../git-viewer/qml" as Git
import "../../../app/qml" as Umeko

Rectangle {
    id: root
    objectName: "changeReviewWidget"
    required property var sdk
    readonly property var c: sdk.colors
    readonly property real s: sdk.scale
    property string viewMode: "timeline"
    property string filterKind: "all"
    property var timelineResult: ({entries: []})
    property var timelineRows: []
    property bool focusedTurn: false
    property string lastReveal: ""
    property var report: ({total: 0, empty: true})
    property string selectedCheckpoint: ""
    // null is pending, an empty array is a confirmed empty tree.
    property var treeRows: null
    readonly property bool locked: !!lockRequest || !!lockToken || !!releaseRequest
    readonly property bool historyOnly: viewMode === "timeline"
    readonly property bool showingDiff: viewMode === "diff" || viewMode === "restoreDiff"
    readonly property bool narrow: width < 355 * s
    property int lineDigits: 2
    property int lineColumns: 0
    property var cache: ({})
    property var expanded: ({})
    property var requests: ({})
    property var contextEntry: ({})
    property var diffEntry: ({})
    property string selected: ""
    property string diff: ""
    property var lines: []
    property string error: ""
    property bool truncated: false
    property bool clipped: false
    property int loading: 0
    Timer {
        id: busyDelay
        running: root.loading > 0
        interval: 180
    }
    property int epoch: 0
    property string historyRequest: ""
    property string diffRequest: ""
    property string targetToken: ""
    property var restoreReport: ({entries: []})
    property var restoreResult: ({})
    property string lockRequest: ""
    property string lockToken: ""
    property string releaseRequest: ""
    color: c.surface
    clip: true
    readonly property color addInk: c.dark ? "#70dca0" : "#218449"
    readonly property color removeInk: c.dark ? "#ff9199" : "#c33d45"
    readonly property color modifyInk: c.accent
    readonly property color metaInk: c.muted

    function fileCount(count) {
        return (count || 0) + t(" 个文件", count === 1 ? " file" : " files")
    }
    function statusInk(status) {
        return status === "A" ? addInk : status === "D" ? removeInk : status === "M" ? modifyInk : metaInk
    }
    function actionInk(action) {
        return action === "create" ? addInk : action === "delete" || action === "conflict" || action === "unavailable" ? removeInk : action === "restore" ? modifyInk : metaInk
    }
    function t(zh, en) { return sdk.language.indexOf("zh") === 0 ? zh : en }
    function call(method, args, kind) {
        const token = sdk.call(method, args || {})
        if (!token) { error = t("插件暂时繁忙，请稍后重试", "The Widget is busy. Please retry."); return "" }
        const pending = Object.assign({}, requests)
        pending[token] = {kind: kind || method, path: (args || {}).path || "", epoch: epoch}
        requests = pending; loading++
        return token
    }
    function resetFiles() {
        cache = ({}); expanded = ({}); selected = ""; diff = ""; lines = []; diffRequest = ""
        error = ""; clipped = false; truncated = false; treeRows = null
        restoreReport = ({entries: []}); restoreResult = ({})
    }
    function load(reset) {
        if (reset) {
            fileMenu.close(); epoch++; requests = ({}); loading = 0
            focusedTurn = false; viewMode = "timeline"; selectedCheckpoint = ""; report = ({total: 0, empty: true}); resetFiles()
        }
        historyRequest = call("timeline", {kind: filterKind, offset: 0, limit: 100}, "timeline")
        if (viewMode === "timeline") call("status", {}, "status")
    }
    function openTurn(row, path) {
        if (locked) return
        // A second click on the same version should leave folder state and
        // scroll position alone, even when the first response is in flight.
        if (!historyOnly && row.checkpointId === report.checkpointId && row.loopId === report.loopId && !error) {
            if (path && (viewMode !== "diff" || selected !== path)) show(path)
            else if (!path && viewMode !== "files") {
                fileMenu.close(); diffRequest = ""; selected = ""; diff = ""; lines = []; viewMode = "files"
            }
            return
        }
        fileMenu.close(); epoch++; requests = ({}); loading = 0; resetFiles()
        selectedCheckpoint = row.checkpointId || ""
        report = row
        viewMode = "files"
        files.positionViewAtBeginning()
        loadTree("", false)
        if (path) show(path)
    }
    function revealTurn() {
        if (!sdk.revealPath || lastReveal === sdk.revealPath) return false
        const target = JSON.parse(sdk.revealPath)
        if (!target.loopId || lockRequest || lockToken || releaseRequest) return false
        lastReveal = sdk.revealPath
        focusedTurn = true
        openTurn(target, target.path)
        call("status", {loopId: target.loopId, checkpointId: selectedCheckpoint}, "focused")
        return true
    }
    function loadTree(path, more) {
        if (Object.values(requests).some(item => item.kind === "tree" && item.path === path)) return
        call("tree", {path: path, offset: more && cache[path] ? cache[path].entries.length : 0,
            loopId: report.loopId || "", checkpointId: selectedCheckpoint}, "tree")
    }
    function rebuild() {
        const rows = []
        function append(path, depth) {
            if (depth > 32) { root.clipped = true; return }
            const group = cache[path]
            if (!group) return
            for (const row of group.entries) {
                if (rows.length >= 4000) { root.clipped = true; return }
                rows.push({name: row.name, path: row.path, directory: row.directory, depth: depth,
                    expanded: !!expanded[row.path], more: false, status: row.status,
                    added: row.added, removed: row.removed, omitted: row.omitted, binary: row.binary, count: row.count})
                if (row.directory && expanded[row.path]) append(row.path, depth + 1)
            }
            if (group.hasMore && rows.length < 4000) rows.push({name: t("加载更多", "Load more"), path: path, directory: false,
                depth: depth, expanded: false, more: true, status: "", added: -1, removed: -1, omitted: false, binary: false, count: 0})
        }
        append("", 0)
        // Commit a single immutable model. Never expose an intermediate
        // empty list when a folder or a page of results is added.
        treeRows = rows
    }
    function toggle(path) {
        const next = Object.assign({}, expanded); next[path] = !expanded[path]; expanded = next
        if (next[path] && !cache[path]) loadTree(path, false)
        else rebuild()
    }
    function lookup(path) {
        for (const group of Object.values(cache)) {
            const entry = group.entries.find(row => !row.directory && row.path === path)
            if (entry) return entry
        }
        return {path: path, status: ""}
    }
    function show(path) {
        selected = path; diffEntry = lookup(path); diff = ""; lines = []; error = ""; truncated = false
        viewMode = "diff"
        diffRequest = call("diff", {path: path, loopId: report.loopId || "", checkpointId: selectedCheckpoint}, "diff")
    }
    function back() {
        fileMenu.close(); error = ""; diffRequest = ""; selected = ""; diff = ""; lines = []
        if (viewMode === "diff" || viewMode === "restoreDiff") viewMode = viewMode === "diff" ? "files" : "restore"
        else if (viewMode === "restore") viewMode = "files"
        else load(true)
    }
    function contextMenuAt(item, x, y, entry) {
        contextEntry = entry
        const point = item.mapToItem(root, x, y); fileMenu.x = point.x; fileMenu.y = point.y; fileMenu.open()
    }
    function parse(text) {
        let oldLine = 0, newLine = 0, hunk = false, result = [], columns = 0
        for (const textLine of text.replace(/\n$/, "").split("\n")) {
            if (!hunk && /^(diff --git |index |--- |\+\+\+ )/.test(textLine)) continue
            const match = /^@@ -(\d+)(?:,\d+)? \+(\d+)/.exec(textLine)
            let oldNumber = "", newNumber = "", kind = "meta"
            if (match) { oldLine = Number(match[1]); newLine = Number(match[2]); hunk = true }
            else if (hunk && textLine.startsWith("+")) { newNumber = String(newLine++); kind = "add" }
            else if (hunk && textLine.startsWith("-")) { oldNumber = String(oldLine++); kind = "remove" }
            else if (hunk && textLine.startsWith(" ")) { oldNumber = String(oldLine++); newNumber = String(newLine++); kind = "context" }
            const content = textLine.replace(/\t/g, "    ")
            columns = Math.max(columns, content.replace(/[^\x00-\xff]/g, "xx").length)
            result.push({text: content, oldNumber: oldNumber, newNumber: newNumber, kind: kind})
        }
        lineColumns = columns
        lineDigits = String(Math.max(oldLine, newLine)).length
        return result
    }
    function relativeTime(timestamp) {
        if (!timestamp) return ""
        const seconds = Math.max(0, Math.floor(Date.now() / 1000 - timestamp))
        if (seconds < 60) return t("刚刚", "now")
        if (seconds < 3600) return Math.floor(seconds / 60) + t(" 分钟前", "m ago")
        if (seconds < 86400) return Math.floor(seconds / 3600) + t(" 小时前", "h ago")
        return Math.floor(seconds / 86400) + t(" 天前", "d ago")
    }
    function restoreHeading() {
        const current = timelineResult.currentId
        if (restoreResult.ok || !current || current === selectedCheckpoint) return t("恢复预览", "Restore preview")
        const from = timelineRows.findIndex(row => row.checkpointId === current)
        const to = timelineRows.findIndex(row => row.checkpointId === selectedCheckpoint)
        if (to < 0 || from < 0) return t("恢复预览", "Restore preview")
        return to < from ? t("前进到较新版本", "Restore newer version") : t("回退到较早版本", "Restore older version")
    }
    function previewRestore() {
        restoreReport = ({entries: []}); restoreResult = ({}); error = ""
        call("restorePreview", {checkpointId: selectedCheckpoint}, "restorePreview")
    }
    function confirmRestore() {
        if (!restoreReport.changes || restoreReport.conflicts || lockRequest || lockToken || releaseRequest) return
        lockRequest = sdk.requestHost("checkpoints.acquire", {id: selectedCheckpoint})
        if (!lockRequest) error = t("无法取得工作目录写锁，请稍后重试", "Could not lock the workspace. Please retry.")
    }
    function releaseLock() {
        if (lockToken) releaseRequest = sdk.requestHost("checkpoints.release", {token: lockToken})
        lockToken = ""; lockRequest = ""
    }
    function showRestoreDiff(path) {
        selected = path; diffEntry = lookup(path); diff = ""; lines = []; truncated = false; viewMode = "restoreDiff"
        diffRequest = call("restoreDiff", {checkpointId: selectedCheckpoint, path: path}, "restoreDiff")
    }
    Component.onCompleted: { targetToken = sdk.session.token || ""; if (!revealTurn()) load(true) }
    Connections {
        target: root.sdk
        function onRevealPathChanged() { root.revealTurn() }
        function onSessionChanged() {
            if (root.targetToken !== (root.sdk.session.token || "")) {
                root.releaseLock(); root.targetToken = root.sdk.session.token || ""
                root.timelineRows = []; root.timelineResult = ({entries: []}); root.load(true)
            }
        }
        function onEvent(topic, data) { if (topic === "review.changed" && !root.focusedTurn) root.load(false) }
        function onHostResponse(id, value) {
            if (id === root.releaseRequest) {
                root.releaseRequest = ""
                if (!value.ok) root.error = value.error || root.t("释放工作目录写锁失败", "Could not release the workspace lock")
                return
            }
            if (id !== root.lockRequest) return
            root.lockRequest = ""
            if (!value.ok) { root.error = value.error || root.t("无法取得工作目录写锁", "Could not lock the workspace"); return }
            root.lockToken = (value.result || {}).token || ""
            if (!root.lockToken) { root.error = root.t("工作目录写锁无效", "Invalid workspace lock"); return }
            root.call("restore", {checkpointId: root.selectedCheckpoint, lockToken: root.lockToken}, "restore")
        }
        function onResponse(token, value) {
            const request = root.requests[token]
            if (!request) return
            const pending = Object.assign({}, root.requests); delete pending[token]; root.requests = pending
            root.loading = Math.max(0, root.loading - 1)
            if (request.epoch !== root.epoch) return
            if (request.kind === "timeline" && token !== root.historyRequest) return
            if ((request.kind === "diff" || request.kind === "restoreDiff") && token !== root.diffRequest) return
            if (request.kind === "restore") {
                root.releaseLock()
                root.restoreResult = value.ok ? (value.result || {}) : {ok: false, failed: {error: value.error || root.t("恢复失败", "Restore failed")}}
                if (value.ok) root.load(false)
                return
            }
            if (!value.ok) { root.error = value.error || root.t("读取失败", "Could not read data"); return }
            const result = value.result || {}
            if (request.kind === "timeline") {
                root.timelineResult = result
                root.timelineRows = result.entries || []
            } else if (request.kind === "status") {
                root.error = result.error || ""
            } else if (request.kind === "focused") {
                root.report = result
                if (root.selected) root.diffEntry = (result.entries || []).find(row => row.path === root.selected) || root.diffEntry
            } else if (request.kind === "tree") {
                if ((result.checkpointId || "") !== root.selectedCheckpoint || result.loopId !== root.report.loopId) return
                const cache = Object.assign({}, root.cache)
                const previous = result.offset && cache[result.path] ? cache[result.path].entries : []
                const used = Object.keys(cache).filter(path => path !== result.path).reduce((total, path) => total + cache[path].entries.length, 0)
                const incoming = previous.concat(result.entries || [])
                const entries = incoming.slice(0, Math.max(0, 10000 - used))
                root.clipped = root.clipped || entries.length < incoming.length
                cache[result.path] = {entries: entries, hasMore: result.hasMore && entries.length === incoming.length}
                const top = files.contentY
                root.cache = cache; root.rebuild()
                if (request.path || result.offset) files.contentY = Math.max(0, Math.min(top, files.contentHeight - files.height))
            } else if (request.kind === "diff" || request.kind === "restoreDiff") {
                root.diff = result.text || root.t("没有文本差异", "No textual diff"); root.lines = root.parse(root.diff); root.truncated = !!result.truncated
            } else if (request.kind === "restorePreview" && root.viewMode === "files") {
                root.restoreReport = result; root.restoreResult = ({}); root.viewMode = "restore"
            }
        }
    }

    component ToolAction: Umeko.ActionButton {
        quiet: true
        implicitWidth: Umeko.Theme.control(31)
        implicitHeight: Umeko.Theme.control(31)
        Accessible.name: text || hint
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: 0
        RowLayout {
            Layout.fillWidth: true
            Layout.leftMargin: 16; Layout.rightMargin: 12
            Layout.preferredHeight: Umeko.Theme.control(57)
            spacing: 7
            Rectangle {
                visible: !root.focusedTurn
                Layout.preferredWidth: Umeko.Theme.control(30); Layout.preferredHeight: width
                radius: 9
                color: root.c.accentBg
                Umeko.Glyph {
                    name: "clock"; color: root.c.accent
                    width: Umeko.Theme.icon(18); height: width; anchors.centerIn: parent
                }
            }
            ReviewLabel {
                visible: !root.focusedTurn
                text: root.t("变更历史", "Change history")
                font.weight: Font.DemiBold; pixels: 15; Layout.minimumWidth: 0
                Layout.fillWidth: true
            }
            ToolAction {
                visible: root.focusedTurn
                objectName: "changeReviewHistory"
                text: !root.narrow ? root.t("变更历史", "History") : ""
                hint: root.t("查看变更历史", "View change history")
                glyph: "clock"; glyphColor: root.c.accent; textColor: root.c.accent
                implicitWidth: text ? Umeko.Theme.control(96) : Umeko.Theme.control(31)
                enabled: !root.locked
                onClicked: root.load(true)
            }
            Umeko.Picker {
                objectName: "changeReviewFilter"
                visible: !root.focusedTurn
                Layout.preferredWidth: Umeko.Theme.control(root.sdk.language === "en" ? 117 : 102)
                Layout.preferredHeight: Umeko.Theme.control(31)
                font.family: Umeko.Theme.fontFamily
                model: [root.t("全部", "All"), root.t("任务变更", "Agent edits"), root.t("初始状态", "Initial state")]
                currentIndex: ["all", "agent", "origin"].indexOf(root.filterKind)
                enabled: !root.locked
                onActivated: index => {
                    root.filterKind = ["all", "agent", "origin"][index]
                    root.timelineRows = []
                    root.load(true)
                }
            }
            Umeko.ActivitySpinner {
                id: busy
                visible: root.loading > 0 && !busyDelay.running
                Layout.preferredWidth: Umeko.Theme.control(31)
                Layout.preferredHeight: Umeko.Theme.control(16)
                color: root.c.accent
            }
            ToolAction {
                visible: !root.focusedTurn && !busy.visible
                objectName: "changeReviewRefresh"
                glyph: "refresh-cw"; hint: root.t("刷新", "Refresh")
                enabled: !root.loading && !root.locked
                onClicked: root.load(false)
            }
            Item { visible: root.focusedTurn; Layout.fillWidth: true }
            ReviewLabel {
                visible: root.focusedTurn && !!root.report.total
                text: root.fileCount(root.report.total); pixels: 12
                color: root.c.muted
            }
            LineStats {
                visible: root.focusedTurn && (added + removed > 0)
                added: root.report.addedTotal || 0
                removed: root.report.removedTotal || 0
                showBar: !root.narrow
            }
        }
        ReviewLabel {
            visible: !!text
            text: root.error || (root.focusedTurn ? "" : root.timelineResult.notice || (root.timelineResult.diverged
                ? root.t("工作区有额外修改。继续编辑会舍弃后续 %1 个版本。", "There are other edits. Continuing will discard %1 later versions.").arg(root.timelineResult.futureCount) : ""))
            Layout.fillWidth: true; Layout.leftMargin: 16; Layout.rightMargin: 16
            bottomPadding: 8; wrapMode: Text.Wrap; elide: Text.ElideNone
            color: root.c.danger
        }
        Rectangle { visible: root.focusedTurn; Layout.fillWidth: true; implicitHeight: 1; color: root.c.line }
        SplitView {
            id: split
            Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: 0
            orientation: Qt.Vertical
            handle: Item {
                objectName: "changeReviewSplitHandle"
                implicitHeight: 14
                readonly property bool dragging: SplitHandle.pressed || SplitHandle.hovered
                Rectangle {
                    anchors.verticalCenter: parent.verticalCenter; width: parent.width; height: 1
                    color: parent.dragging ? root.c.accent : root.c.line
                }
                Rectangle {
                    anchors.centerIn: parent; radius: 2
                    width: 33; height: 4
                    color: parent.dragging ? root.c.accent : root.c.muted
                    opacity: parent.dragging ? 1 : 0.5
                }
            }
            Item {
                visible: !root.focusedTurn
                SplitView.fillHeight: root.historyOnly
                SplitView.preferredHeight: Math.min(Umeko.Theme.control(243), timeline.rowsHeight + 6)
                SplitView.minimumHeight: Math.min(Umeko.Theme.control(90), split.height * 0.28)
                SplitView.maximumHeight: root.historyOnly ? split.height : Math.max(0, split.height - Math.min(Umeko.Theme.control(185), split.height * 0.6))
                ReviewTimeline {
                    id: timeline
                    anchors.fill: parent
                    review: root
                }
                ReviewPlaceholder {
                    objectName: "changeReviewEmpty"
                    visible: !root.timelineRows.length && !root.loading && !root.error
                    title: root.filterKind === "all" ? root.t("暂无文件变更", "No changes yet") : root.t("暂无匹配记录", "No matching entries")
                    description: root.filterKind === "all" ? root.t("有改动的轮次会自动显示在这里", "Turns with file changes appear here automatically") : ""
                }
            }
            ColumnLayout {
                visible: !root.historyOnly
                SplitView.fillHeight: !root.historyOnly
                spacing: 0; clip: true
                RowLayout {
                    Layout.fillWidth: true; Layout.leftMargin: 12; Layout.rightMargin: 14
                    Layout.preferredHeight: Umeko.Theme.control(49)
                    spacing: 7
                    ToolAction {
                        objectName: "changeReviewBack"
                        glyph: "arrow-left"; hint: root.t("返回", "Back")
                        enabled: !root.locked
                        onClicked: root.back()
                    }
                    ReviewLabel {
                        id: heading
                        Layout.fillWidth: true; Layout.minimumWidth: 0
                        pixels: 13; font.weight: Font.DemiBold
                        text: root.showingDiff ? root.selected : root.viewMode === "restore" ? root.restoreHeading()
                            : root.report.kind === "origin" ? root.t("初始状态", "Initial state")
                            : root.focusedTurn ? root.report.title || root.t("变更文件", "Changed files")
                            : root.t("变更文件", "Changed files") + "  " + (root.report.total || 0)
                        elide: root.showingDiff ? Text.ElideMiddle : Text.ElideRight
                        HoverHandler { id: titleHover }
                        Umeko.HoverTip { active: titleHover.hovered && heading.truncated; text: heading.text }
                    }
                    ToolAction {
                        objectName: "changeReviewRestore"
                        visible: root.viewMode === "files" && !!root.selectedCheckpoint && !!root.report.restorable
                        glyph: "restore-default"; quiet: false
                        text: root.narrow ? "" : root.t("恢复预览", "Preview restore")
                        hint: root.t("预览恢复到此版本的改动", "Preview restoring this version")
                        implicitWidth: text ? Umeko.Theme.control(root.sdk.language === "en" ? 140 : 102) : Umeko.Theme.control(31)
                        enabled: !root.locked && !root.loading
                        onClicked: root.previewRestore()
                    }
                    ToolAction {
                        objectName: "changeReviewCopy"
                        visible: root.showingDiff
                        glyph: "copy"; hint: root.t("复制差异", "Copy diff")
                        enabled: !!root.diff
                        onClicked: root.sdk.copyText(root.diff)
                    }
                }
                ReviewLabel {
                    visible: root.showingDiff ? root.truncated : root.viewMode === "files" && (!!root.report.limited || root.clipped)
                    Layout.leftMargin: 18; Layout.rightMargin: 16; Layout.fillWidth: true
                    bottomPadding: 7; color: root.c.muted; pixels: 11
                    text: root.showingDiff ? root.t("超出预览限制，仅显示部分内容", "Showing a partial diff")
                        : root.t("部分文件未完整采集", "Some files could not be captured in full")
                }
                Item {
                    Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: 0
                    clip: true
                    ReviewFiles {
                        id: files
                        review: root; anchors.fill: parent
                        visible: root.viewMode === "files" && root.treeRows !== null && root.treeRows.length > 0
                    }
                    ReviewPlaceholder {
                        objectName: "changeReviewFilesEmpty"
                        visible: root.viewMode === "files" && root.treeRows !== null && !root.treeRows.length && !root.error
                        title: root.report.kind === "origin" ? root.t("首次修改前的工作区", "Before the first edit") : root.t("暂无变更", "No changes")
                        description: root.report.kind === "origin" ? root.t("点击恢复预览，查看将要还原的文件", "Preview the restore to see which files would change") : ""
                        glyph: "restore-default"
                    }
                    ReviewDiff {
                        review: root; anchors.fill: parent; visible: root.showingDiff
                    }
                    RestorePreview {
                        review: root; anchors.fill: parent; visible: root.viewMode === "restore"
                    }
                }
            }
        }
    }
    Git.FileContextMenu {
        id: fileMenu; parent: root; sdk: root.sdk; entry: root.contextEntry; readOnly: true
        onOperation: (method, args) => {
            if (method === "diff") root.show(args.path)
            else root.call(method, Object.assign({checkpointId: root.selectedCheckpoint, loopId: root.report.loopId}, args))
        }
    }
}
