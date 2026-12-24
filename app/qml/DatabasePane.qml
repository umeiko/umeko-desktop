import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts
import "DatabaseStatus.js" as Status

Item {
    id: root
    objectName: "databasePane"
    property var manager: backend.database
    property bool live: false
    property bool enabledForSession: manager?.sessionEnabled !== false
    readonly property bool supportsDocuments: !!manager?.supportsDocuments
    readonly property bool supportsKnowledge: !!manager?.supportsKnowledge
    readonly property bool phase2Writable: supportsDocuments && !manager?.engineVersionMismatch
    property string workspaceId: manager?.workspaceScopeId || ""
    property int tab: 0
    signal closed()
    signal openSettingsRequested()
    signal previewDocument(var file)
    Connections {
        target: root.manager
        function onViewRequested(section, runId) {
            if (section === "csv") { root.previewDocument({path: runId, kind: "file"}); return }
            if (section === "settings") { root.openSettingsRequested(); return }
            tabs.currentIndex = section === "history" ? 1 : 0
            history.selected = null
            if (section === "history") {
                history.requested = runId
                traceList.dirty = true
                traceList.refresh()
            }
        }
    }
    FileDialog {
        id: filePicker; title: I18n.t("选择 Excel 或 CSV 文件"); fileMode: FileDialog.OpenFiles
        nameFilters: ["Excel/CSV (*.xlsx *.xls *.csv)", I18n.t("所有文件 (*)")]
        property string targetScope: "session"; property string targetId: ""
        onAccepted: { for (const file of selectedFiles) { if (manager && typeof manager.addSource === "function") manager.addSource(String(file), targetScope, targetId) } }
    }
    FileDialog {
        id: documentPicker
        title: I18n.t("选择参考文档")
        fileMode: FileDialog.OpenFiles
        nameFilters: [I18n.t("参考文档") + " (*.docx *.md *.txt *.pdf)"]
        onAccepted: {
            for (const file of selectedFiles)
                root.manager.addDocument(String(file), filePicker.targetScope, filePicker.targetId)
        }
    }
    FileDialog {
        id: knowledgePicker
        property string kind: "rules"
        title: I18n.t(kind === "rules" ? "选择规则文件" : "选择字段说明文件")
        fileMode: FileDialog.OpenFile
        nameFilters: [title + (kind === "rules" ? " (*.json *.docx *.md *.txt *.pdf)" : " (*.csv *.docx *.md *.txt *.pdf)")]
        onAccepted: root.manager.startKnowledgePreview(kind, filePicker.targetScope, filePicker.targetId, String(selectedFile))
    }
    DatabaseRuleDialog { id: ruleDialog; manager: root.manager }
    DatabasePreviewDialog { id: previewDialog; manager: root.manager; hostActive: root.visible }
    FloatingMenu {
        id: materialMenu
        objectName: "databasePaneMaterialMenu"
        ContextAction { objectName: "databasePaneAddSpreadsheet"; text: I18n.t("添加数据表"); onTriggered: filePicker.open() }
        ContextAction { objectName: "databasePaneAddDocument"; text: I18n.t("添加参考文档"); enabled: root.phase2Writable; onTriggered: documentPicker.open() }
        ContextAction { objectName: "databasePaneNewRule"; text: I18n.t("新建业务规则"); enabled: root.supportsKnowledge && root.phase2Writable; onTriggered: ruleDialog.openFor({}, filePicker.targetScope, filePicker.targetId) }
        ContextAction { objectName: "databasePaneImportRule"; text: I18n.t("导入业务规则"); enabled: root.manager.supportsKnowledgePreview && root.phase2Writable; onTriggered: { knowledgePicker.kind = "rules"; knowledgePicker.open() } }
        ContextAction { objectName: "databasePaneImportDescription"; text: I18n.t("导入表字段说明"); enabled: root.manager.supportsKnowledgePreview && root.phase2Writable; onTriggered: { knowledgePicker.kind = "descriptions"; knowledgePicker.open() } }
    }
    function openMaterialMenu(button, scope, key) {
        filePicker.targetScope = scope
        filePicker.targetId = key
        materialMenu.openAt(button.mapToItem(materialMenu.parent, 0, button.height))
    }
    function openSpreadsheet(scope, id) { filePicker.targetScope = scope; filePicker.targetId = id || ""; filePicker.open() }
    Column {
        anchors.fill: parent
        spacing: 0
        Rectangle { id: headerRect; width: parent.width; height: Theme.control(52); color: Theme.surface; border.color: Theme.line
            RowLayout { anchors.fill: parent; anchors.leftMargin: 14; anchors.rightMargin: 10; spacing: 8
                Text { text: I18n.t("数据库"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(14); font.weight: Font.DemiBold; Layout.fillWidth: true }
                Label {
                    text: Status.engineText(root.manager?.status, I18n)
                    color: manager?.status === "error" ? Theme.danger : Theme.accent; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10); padding: 5
                    background: Rectangle { color: Theme.accentBg; radius: 8 }
                    HoverHandler { id: statusHover }
                    HoverTip { active: statusHover.hovered; text: manager?.status === "error" ? I18n.t("启动失败 · 查看原因") + (manager?.lastError ? "\n" + I18n.t(manager.lastError) : "") : manager?.status === "ready" ? I18n.t("已就绪 · 使用时自动启动") : parent.text }
                }
                Switch { objectName: "databasePaneSessionSwitch"; Accessible.name: I18n.t("在当前对话启用"); checked: root.enabledForSession; enabled: manager.sessionSupported && !backend.config.agent.safeMode; onToggled: root.manager.setSessionEnabled(checked) }
                ActionButton { objectName: "databasePaneSettingsButton"; glyph: "settings"; quiet: true; Layout.preferredWidth: Theme.control(30); Layout.preferredHeight: Theme.control(30); hint: I18n.t("设置"); onClicked: root.openSettingsRequested() }
                ActionButton { objectName: "closeDatabasePaneButton"; glyph: "x"; quiet: true; Layout.preferredWidth: Theme.control(30); Layout.preferredHeight: Theme.control(30); hint: I18n.t("关闭"); onClicked: root.closed() }
            }
        }
        TabBar {
            id: tabs
            objectName: "databaseTabs"
            width: parent.width
            padding: 3
            spacing: 3
            currentIndex: root.tab
            onCurrentIndexChanged: if (currentIndex >= 0) root.tab = currentIndex
            background: Rectangle { color: Theme.bg; border.color: Theme.line; radius: 8 }
            Repeater {
                model: 2
                TabButton {
                    id: tabButton
                    required property int index
                    objectName: "databaseTab_" + index
                    text: index === 0 ? I18n.t("资料库") : I18n.t("查询记录")
                    implicitHeight: Theme.control(34)
                    background: Rectangle {
                        radius: 6
                        color: tabButton.checked ? Theme.accentBg : tabButton.hovered ? Theme.surface : "transparent"
                        border.color: tabButton.activeFocus ? Theme.accent : "transparent"
                    }
                    contentItem: Text {
                        text: tabButton.text
                        color: tabButton.checked ? Theme.accent : Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.font(12)
                        horizontalAlignment: Text.AlignHCenter
                        verticalAlignment: Text.AlignVCenter
                    }
                }
            }
        }
        Text {
            id: mismatch
            visible: !!root.manager?.engineVersionMismatch
            height: visible ? implicitHeight : 0
            width: parent.width
            padding: 10
            text: I18n.t("数据库引擎已更新，请等待当前查询结束后重启应用以启用新功能。")
            color: Theme.danger
            wrapMode: Text.Wrap
        }
        StackLayout { width: parent.width; height: Math.max(0, parent.height - headerRect.height - tabs.height - mismatch.height); currentIndex: root.tab
            DatabaseLibrary {
                id: library
                manager: root.manager
                canEdit: root.enabledForSession
                onPreviewRequested: file => root.previewDocument(file)
                onAddRequested: (button, scope, key) => {
                    if (root.supportsDocuments) root.openMaterialMenu(button, scope, key)
                    else root.openSpreadsheet(scope, key)
                }
            }
            Item {
                id: history
                property var selected: null
                property string requested: ""

                // Older errors can predate the engine assigning a run ID.
                function key(row) {
                    return row.run_id || JSON.stringify([row.timestamp, row.scope_id, row.source_id,
                                                         row.question, row.status, row.error])
                }
                RowLayout {
                    id: traceToolbar
                    visible: !history.selected && traceList.count > 0
                    anchors { left: parent.left; right: parent.right; leftMargin: 16; rightMargin: 6 }
                    height: Math.max(Theme.control(32), implicitHeight)
                    Text {
                        Layout.fillWidth: true
                        text: I18n.t("%1 条记录").arg(traceList.count)
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.font(11)
                        color: Theme.muted
                    }
                    ActionButton {
                        objectName: "databaseClearHistory"
                        glyph: "trash"
                        text: I18n.t("清空记录")
                        quiet: true
                        onClicked: clearDialog.open()
                    }
                }
                PidPopup {
                    id: clearDialog
                    parent: Overlay.overlay
                    anchors.centerIn: parent
                    width: Math.min(390, (parent?.width || 440) - 32)
                    padding: 18
                    modal: true
                    contentItem: ColumnLayout {
                        spacing: 12
                        Text {
                            text: I18n.t("清空当前会话的查询记录？")
                            font.weight: Font.DemiBold
                            color: Theme.ink
                        }
                        Text {
                            Layout.fillWidth: true
                            wrapMode: Text.Wrap
                            text: I18n.t("此操作无法撤销。聊天、资料、业务规则和导出文件都会保留。")
                            color: Theme.muted
                        }
                        RowLayout {
                            Layout.fillWidth: true
                            Item { Layout.fillWidth: true }
                            ActionButton {
                                objectName: "databaseClearCancel"
                                text: I18n.t("取消")
                                onClicked: clearDialog.close()
                            }
                            ActionButton {
                                objectName: "databaseClearConfirm"
                                text: I18n.t("清空记录")
                                destructive: true
                                onClicked: if (root.manager.clearHistory()) clearDialog.close()
                            }
                        }
                    }
                }
                ListView {
                    id: traceList
                    objectName: "databaseTraceList"
                    anchors.fill: parent
                    anchors.topMargin: count > 0 ? traceToolbar.height : 0
                    visible: !history.selected
                    clip: true
                    boundsBehavior: Flickable.StopAtBounds
                    currentIndex: -1
                    reuseItems: true
                    cacheBuffer: Math.ceil(height / 2)
                    ScrollBar.vertical: ScrollBar {}

                    // New queries can arrive while inspecting an older one.
                    // Keep both the detail and scroll anchor tied to the query.
                    function replaceRows(rows) {
                        const top = contentY > originY ? itemAt(1, contentY + 1) : null
                        const offset = top ? contentY - top.y : 0
                        const index = top ? rows.findIndex(r => history.key(r) === history.key(top.modelData)) : -1
                        if (history.selected) {
                            const id = history.key(history.selected)
                            history.selected = rows.find(r => history.key(r) === id) || null
                        }
                        model = rows
                        if (history.requested) {
                            history.selected = rows.find(r => r.run_id === history.requested) || null
                            history.requested = ""
                        }
                        if (index >= 0) {
                            positionViewAtIndex(index, ListView.Beginning)
                            contentY = Math.min(contentY + offset, originY + Math.max(0, contentHeight - height))
                        }
                    }
                    readonly property string session: root.manager?.traceSession || ""
                    property bool dirty: true
                    property bool loading: false
                    function refresh() {
                        if (root.tab !== 1 || !session || !dirty) return
                        dirty = false
                        loading = true
                        root.manager.loadTraceRows()
                    }
                    onSessionChanged: {
                        // In a fresh chat even a session with an empty engine ID
                        // can have an outstanding file picker.
                        if (filePicker.visible) filePicker.close()
                        if (documentPicker.visible) documentPicker.close()
                        if (knowledgePicker.visible) knowledgePicker.close()
                        if (ruleDialog.visible) ruleDialog.close()
                        if (materialMenu.visible) materialMenu.close()
                        if (clearDialog.visible) clearDialog.close()
                        history.selected = null
                        history.requested = ""
                        model = []
                        dirty = true
                        loading = false
                        refresh()
                    }
                    Connections {
                        target: root
                        function onTabChanged() { traceList.refresh() }
                    }
                    Connections {
                        target: root.manager
                        function onHistoryCleared() {
                            history.selected = null
                            history.requested = ""
                            traceList.model = []
                            traceList.loading = false
                            clearDialog.close()
                        }
                        function onTracesChanged() {
                            traceList.dirty = true
                            traceList.refresh()
                        }
                        function onTraceRowsReady(session, rows) {
                            if (session !== traceList.session) return
                            traceList.loading = false
                            traceList.replaceRows(rows)
                        }
                    }
                    Text {
                        visible: !traceList.loading && traceList.count === 0
                        width: parent.width
                        text: I18n.t("本会话还没有查询记录。")
                        color: Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.font(11)
                        horizontalAlignment: Text.AlignHCenter
                        topPadding: 20
                    }
                    delegate: AbstractButton {
                        id: entry
                        required property var modelData
                        required property int index
                        objectName: "databaseTraceRow_" + (modelData.run_id || modelData.id || index)
                        width: traceList.width
                        height: Math.max(Theme.control(58), contentItem.implicitHeight + 18)
                        leftPadding: 16
                        rightPadding: 14
                        hoverEnabled: true
                        Accessible.name: [question.text, statusText.text, timestamp.text].filter(Boolean).join(" · ")
                        onClicked: history.selected = modelData
                        HoverHandler { cursorShape: Qt.PointingHandCursor }
                        HoverTip { active: entry.hovered && question.truncated; text: question.text }
                        background: Rectangle {
                            color: entry.down ? Theme.accentBg : entry.hovered || entry.visualFocus ? Theme.hover : "transparent"
                            Rectangle {
                                anchors { left: parent.left; right: parent.right; bottom: parent.bottom; leftMargin: 16; rightMargin: 16 }
                                height: 1
                                color: Theme.line
                            }
                        }
                        contentItem: RowLayout {
                            spacing: 10
                            ColumnLayout {
                                Layout.fillWidth: true
                                Layout.minimumWidth: 0
                                spacing: 4
                                Text {
                                    id: question
                                    Layout.fillWidth: true
                                    Layout.minimumWidth: 0
                                    text: String(entry.modelData.question || entry.modelData.source_name || entry.modelData.sql || I18n.t("查询详情")).replace(/\s+/g, " ")
                                    textFormat: Text.PlainText
                                    maximumLineCount: 1
                                    elide: Text.ElideRight
                                    font.family: Theme.fontFamily
                                    font.pixelSize: Theme.font(13)
                                    font.weight: Font.Medium
                                    color: Theme.ink
                                }
                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 8
                                    DatabaseTraceStatus { id: statusText; status: entry.modelData.status || "" }
                                    Text {
                                        id: timestamp
                                        Layout.fillWidth: true
                                        Layout.minimumWidth: 0
                                        elide: Text.ElideRight
                                        text: entry.modelData.timestamp ? new Date(entry.modelData.timestamp).toLocaleString(Qt.locale(I18n.language === "en" ? "en_US" : "zh_CN"), Locale.ShortFormat) : ""
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.font(11)
                                        color: Theme.muted
                                    }
                                }
                            }
                            Glyph {
                                name: "chevron-right"
                                color: entry.hovered ? Theme.accent : Theme.muted
                                Layout.preferredWidth: Theme.icon(14)
                                Layout.preferredHeight: Theme.icon(14)
                            }
                        }
                    }
                }
                Loader {
                    anchors.fill: parent
                    active: !!history.selected
                    visible: active
                    focus: active
                    sourceComponent: DatabaseTraceDetail {
                        trace: history.selected || ({})
                        onPreviewCsv: path => root.previewDocument({path, kind: "file"})
                        onBack: history.selected = null
                    }
                }
            }
        }
    }
}
