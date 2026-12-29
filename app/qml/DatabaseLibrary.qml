import QtQuick
import "DatabaseStatus.js" as Status
import QtQuick.Controls
import QtQuick.Layouts

Item {
    id: library
    required property var manager
    required property bool canEdit
    signal addRequested(var button, string scope, string key)
    signal previewRequested(var file)
    property var target: null
    readonly property bool draggingFile: session.receiving || project.receiving || globalSection.receiving
    onDraggingFileChanged: if (draggingFile && menu.selecting) menu.close()
    readonly property string owner: manager.traceSession + "/" + manager.workspaceScopeId
    onOwnerChanged: {
        menu.close()
        target = null
        Qt.callLater(library.resetLists)
    }
    function title(scope) {
        return scope === "session" ? I18n.t("当前会话") : scope === "project" ? I18n.t("当前项目") : I18n.t("全局")
    }
    function description(scope) {
        if (scope === "session") return I18n.t("仅在当前对话中使用，删除对话时自动清理")
        if (scope === "project") return I18n.t("同一项目下的对话共享，不同项目互不干扰")
        return I18n.t("所有启用数据库的本地对话通用")
    }
    function editable(section) {
        return canEdit && (section.scope !== "project" || !!section.key)
    }
    function sameItem(a, b) {
        return !!a && !!b && a.scope === b.scope && a.key === b.key && a.kind === b.kind && a.uid === b.uid
    }
    function reload() {
        session.reload()
        project.reload()
        globalSection.reload()
    }
    function resetLists() {
        reload()
        session.scrollToTop()
        project.scrollToTop()
        globalSection.scrollToTop()
    }
    function refresh() {
        for (const [scope, key] of [["session", manager.sessionId], ["project", manager.workspaceScopeId], ["global", "global"]])
            if (key) manager.refreshSources(scope, key)
        reload()
    }
    function open(r) {
        if (r.kind !== "rule") {
            const file = manager.previewSource(r.scope, r.key, r.kind, r.uid)
            if (file.path) previewRequested(file)
        } else if (editable(r) && !manager.engineVersionMismatch) {
            target = r
            actions.edit(r.item)
        }
    }
    DatabaseSourceActions {
        id: actions
        manager: library.manager
        scope: library.target?.scope || ""
        scopeId: library.target?.key || ""
        writable: !!library.target && library.editable(library.target) && !manager.engineVersionMismatch
    }
    FloatingMenu {
        id: menu
        objectName: "databaseSourceMenu"
        focus: true
        modal: true
        dim: false
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
        // Keep the originating row highlighted throughout the popup animation.
        // QVariant maps can be rewrapped on every access and on engine refresh.
        property bool selecting: false
        onClosed: selecting = false
        readonly property string kind: library.target?.kind || ""
        ContextAction {
            objectName: "databaseRevealSource"
            visible: menu.kind !== "rule"
            text: I18n.t("在文件管理器中打开")
            glyph: "folder"
            onTriggered: {
                const row = library.target
                if (row) library.manager.revealSource(row.scope, row.key, row.kind, row.uid)
            }
        }
        ContextAction {
            objectName: "databaseMenuRebuild"
            visible: menu.kind === "table" && actions.writable
            text: I18n.t("刷新重建")
            glyph: "refresh"
            onTriggered: actions.rebuild(library.target.item)
        }
        ContextAction {
            objectName: "databaseMenuDescription"
            visible: menu.kind === "table" && actions.writable && library.manager.supportsKnowledge
                     && library.target.item.state === "ready"
                     && (library.target.item.tables || []).some(t => t.columns?.length)
            text: I18n.t("编辑字段说明")
            glyph: "edit"
            onTriggered: actions.describe(library.target.item)
        }
        ContextAction {
            objectName: "databaseDocumentReplace"
            visible: menu.kind === "document" && actions.writable
            text: I18n.t("替换文档")
            onTriggered: actions.replace(library.target.item)
        }
        ContextAction {
            visible: menu.kind === "rule" && actions.writable
            text: I18n.t("编辑规则")
            onTriggered: actions.edit(library.target.item)
        }
        ContextAction {
            objectName: "databaseMenuDelete"
            visible: actions.writable
            destructive: true
            glyph: "trash"
            text: menu.kind === "table" ? I18n.t("删除数据源") : menu.kind === "document" ? I18n.t("删除文档") : I18n.t("删除")
            onTriggered: actions.remove(library.target.item, menu.kind)
        }
    }
    Component.onCompleted: refresh()
    Connections {
        target: library.manager
        function onSourcesChanged() { Qt.callLater(library.reload) }
        function onKnowledgeChanged() { Qt.callLater(library.reload) }
        function onInstalledChanged() { Qt.callLater(library.reload) }
    }

    Text {
        id: warning
        visible: !!library.manager.unavailableReason || !library.canEdit
        width: parent.width
        padding: 12
        text: I18n.t(library.manager.unavailableReason || "已关闭 Rubik 引擎，表格将作为普通附件发送。")
        color: library.manager.unavailableReason ? Theme.danger : Theme.muted
        font.family: Theme.fontFamily
        font.pixelSize: Theme.font(11)
        wrapMode: Text.Wrap
    }
    SplitView {
        id: split
        objectName: "databaseLibrarySplit"
        anchors.fill: parent
        anchors.topMargin: warning.visible ? warning.height : 0
        orientation: Qt.Vertical
        handle: Rectangle {
            id: grip
            objectName: "databaseScopeHandle"
            implicitHeight: 11
            color: Theme.surface
            readonly property bool active: SplitHandle.pressed || SplitHandle.hovered
            Rectangle { width: parent.width; height: 1; anchors.verticalCenter: parent.verticalCenter; color: Theme.line }
            Rectangle {
                width: Theme.control(32); height: 3; radius: 2; anchors.centerIn: parent
                color: grip.active ? Theme.accent : Theme.muted
                opacity: grip.active ? 1 : 0.55
            }
            HoverHandler { cursorShape: Qt.SplitVCursor }
        }
        ScopePane { id: session; scope: "session"; key: library.manager.sessionId }
        ScopePane { id: project; scope: "project"; key: library.manager.workspaceScopeId }
        ScopePane { id: globalSection; scope: "global"; key: "global"; SplitView.fillHeight: true }
    }

    component ScopePane: Item {
        id: section
        required property string scope
        required property string key
        property var rows: []
        readonly property bool receiving: drop.containsDrag
        readonly property bool globalScope: scope === "global"
        readonly property string label: library.title(scope)
        objectName: "databaseScope_" + scope
        clip: true
        // Compact until resized. Only the file rows scroll, keeping each drop target accessible.
        implicitHeight: Math.min(split.height * 0.42, header.height + Math.max(2, rows.length) * Theme.control(28) + 4)
        SplitView.minimumHeight: Math.min(header.height + Theme.control(30), Math.max(0, (split.height - 22) / 3))
        function scrollToTop() { list.positionViewAtBeginning() }
        function reload() {
            const entries = []
            function append(kind, items) {
                for (const item of items) {
                    const uid = kind === "table" ? item.source_id : item.id || item.doc_id || item.document_id
                    if (uid) entries.push({scope: section.scope, key: section.key, kind, uid, item})
                }
            }
            append("table", library.manager.sourcesFor(scope, key))
            if (library.manager.supportsDocuments) append("document", library.manager.documentsFor(scope, key))
            if (library.manager.supportsKnowledge) append("rule", library.manager.rulesFor(scope, key))
            if (menu.selecting && library.target?.scope === scope) {
                const next = entries.find(entry => library.sameItem(entry, library.target))
                if (next) library.target = next
                else menu.close()
            }
            rows = entries
        }

        RowLayout {
            id: header
            x: 16
            width: parent.width - 20
            height: Math.max(Theme.control(32), implicitHeight)
            spacing: 7
            Text {
                HoverHandler { id: headingHover }
                HoverTip { active: headingHover.hovered && !menu.selecting && !library.draggingFile; text: library.description(section.scope) }
                text: section.label
                font.family: Theme.fontFamily
                font.pixelSize: Theme.font(12)
                font.weight: Font.DemiBold
                color: Theme.ink
            }
            Text {
                text: section.rows.length
                font.family: Theme.fontFamily
                font.pixelSize: Theme.font(11)
                color: Theme.muted
            }
            Item { Layout.fillWidth: true }
            ActionButton {
                objectName: section.globalScope ? "databaseGlobalAddButton" : section.scope === "session" ? "databaseSessionAddButton" : "databaseProjectAddButton"
                Layout.preferredHeight: Theme.control(28)
                text: I18n.t(library.manager.supportsDocuments ? "添加资料" : "添加表格")
                glyph: "plus"
                quiet: true
                enabled: library.editable(section)
                onClicked: library.addRequested(this, section.scope, section.key)
            }
        }
        Text {
            visible: !section.rows.length
            anchors.top: header.bottom
            leftPadding: 16
            height: Theme.control(28)
            verticalAlignment: Text.AlignVCenter
            text: I18n.t("暂无资料")
            font.family: Theme.fontFamily
            font.pixelSize: Theme.font(11)
            color: Theme.muted
        }
        ListView {
            id: list
            objectName: "databaseLibraryList_" + section.scope
            anchors { top: header.bottom; bottom: parent.bottom; left: parent.left; right: parent.right }
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            currentIndex: -1
            cacheBuffer: Math.max(0, Math.ceil(height / 2))
            reuseItems: true
            ScrollBar.vertical: ScrollBar {}
            // Retain the delegates and scroll position when only status or progress changes.
            model: section.rows.length
            delegate: AbstractButton {
                id: entry
                required property int index
                readonly property var row: section.rows[index] || ({})
                readonly property var record: row.item || ({})
                readonly property string kind: row.kind || ""
                readonly property string title: record.display_name || record.title || record.name || record.filename || record.path || row.uid || ""
                objectName: "databaseLibrary_" + section.scope + "_" + kind + "_" + row.uid
                width: list.width
                implicitHeight: Math.max(Theme.control(28), contentItem.implicitHeight + 6)
                leftPadding: 16
                rightPadding: 12
                verticalPadding: 0
                hoverEnabled: true
                readonly property string status: kind === "table" ? Status.statusText(record, I18n)
                    : kind === "rule" ? record.content || record.desc || "" : I18n.t(record.state === "ready" ? "已就绪" : record.state || "")
                Accessible.name: title + " · " + status
                onClicked: library.open(row)
                function context(x, y) {
                    library.target = row
                    menu.selecting = true
                    menu.openAt(mapToItem(menu.parent, x, y))
                }
                Keys.onMenuPressed: context(12, height)
                Keys.onPressed: event => {
                    if (event.key === Qt.Key_F10 && event.modifiers & Qt.ShiftModifier) {
                        context(12, height)
                        event.accepted = true
                    }
                }
                TapHandler {
                    acceptedButtons: Qt.RightButton
                    onTapped: point => entry.context(point.position.x, point.position.y)
                }
                HoverHandler { cursorShape: Qt.PointingHandCursor }
                HoverTip { active: entry.hovered && !menu.selecting && !library.draggingFile; text: entry.title + (entry.status ? "\n" + entry.status : "") }
                background: Rectangle {
                    color: menu.selecting ? (library.sameItem(entry.row, library.target) ? Theme.hover : "transparent")
                        : library.draggingFile ? "transparent"
                        : entry.down ? Theme.accentBg : entry.hovered || entry.visualFocus ? Theme.hover : "transparent"
                }
                contentItem: RowLayout {
                    spacing: 7
                    FileArtwork {
                        visible: entry.kind !== "rule"
                        fileName: entry.title
                        Layout.preferredWidth: Theme.icon(15)
                        Layout.preferredHeight: Theme.icon(15)
                    }
                    Glyph {
                        visible: entry.kind === "rule"
                        name: "tool-badge-list"
                        color: Theme.accent
                        Layout.preferredWidth: Theme.icon(15)
                        Layout.preferredHeight: Theme.icon(15)
                    }
                    Text {
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        text: entry.title
                        textFormat: Text.PlainText
                        elide: Text.ElideMiddle
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.font(12)
                        color: entry.kind === "rule" && entry.record.enabled === false ? Theme.muted : Theme.ink
                    }
                    Text {
                        visible: entry.kind === "table" && (entry.record.state !== "ready" || !!entry.record.pending_rebuild)
                        text: entry.status
                        color: entry.record.state === "failed" ? Theme.danger : Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.font(10)
                    }
                }
            }
        }
        DatabaseDropArea {
            id: drop
            objectName: section.globalScope ? "databaseLibraryGlobalDropArea" : section.scope === "session" ? "databaseSessionDropArea" : "databaseProjectDropArea"
            enabled: library.editable(section)
            anchors.fill: parent
            manager: library.manager
            scope: section.scope
            scopeId: section.key
            Rectangle {
                visible: drop.containsDrag
                anchors.fill: parent
                anchors.margins: 2
                radius: 7
                color: Theme.accentBg
                Text {
                    width: parent.width - 20
                    anchors.centerIn: parent
                    horizontalAlignment: Text.AlignHCenter
                    text: I18n.t("松开以添加至「%1」").arg(section.label)
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(12)
                    font.weight: Font.DemiBold
                    color: Theme.accent
                    elide: Text.ElideRight
                }
            }
        }
    }
}
