import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts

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
    signal previewCsv(string path)
    signal starterClicked(string question, string sourceId, string scope)
    function statusLabel(status) {
        return ({ready: I18n.t("已就绪"), starting: I18n.t("正在启动"), learning: I18n.t("正在处理资料"), running: I18n.t("运行中"), error: I18n.t("启动失败")}[status] || I18n.t("已就绪"))
    }
    function proposalPending(row, key) {
        if (!row || !row[key]) return false
        const state = row.proposal_state
        if (!state) return true
        const value = typeof state === "object" ? (state[key] || state[key.replace("_proposal", "")]) : state
        return value !== "dismissed" && value !== "accepted"
    }
    function citationHeader(citation) {
        const title = citation?.title || citation?.display_name || citation?.document_title || citation?.source_name || ""
        const section = citation?.section || citation?.heading || ""
        const verbatimLabel = I18n.t(citation?.verbatim === true ? "逐字核验" : "未逐字核验")
        const inaccessibleLabel = citation?.accessible === false ? I18n.t("该引用来源当前不可访问") : ""
        return [title, section, verbatimLabel, inaccessibleLabel].filter(Boolean).join(" · ")
    }
    function showCitationPages(citation) {
        if (!citation || citation.page_start === undefined || citation.page_start === null)
            return false
        if (citation.accessible === false)
            return false
        const fmt = String(citation.format || "").trim().toLowerCase()
        if (fmt)
            return fmt === "pdf"
        const names = [citation.path, citation.display_name, citation.source_name, citation.title]
            .filter(v => typeof v === "string" && v.trim())
            .map(v => v.trim().toLowerCase())
        return names.some(v => v.endsWith(".pdf"))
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
        ContextAction { objectName: "databasePaneAddKnowledge"; text: I18n.t("添加业务知识"); enabled: false }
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
                    text: root.statusLabel(manager?.status || "ready")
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
            Flickable { contentWidth: width; contentHeight: sourceBody.implicitHeight + 30; clip: true; boundsBehavior: Flickable.StopAtBounds
                Column { id: sourceBody; x: 14; y: 14; width: parent.width - 28; spacing: 16
                    Text { visible: !!manager?.unavailableReason; width: parent.width; text: I18n.t(manager?.unavailableReason || ""); color: Theme.danger; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11); wrapMode: Text.Wrap }
                    Text { visible: !manager?.unavailableReason && !root.enabledForSession; width: parent.width; text: I18n.t("当前对话已关闭数据库，打开上方开关即可继续查数。"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11); wrapMode: Text.Wrap }
                    Item { width: parent.width; implicitHeight: sessionScopeColumn.implicitHeight
                        id: sessionScope
                        Column { width: parent.width; spacing: 7
                        id: sessionScopeColumn
                        RowLayout { width: parent.width
                            Text { text: I18n.t("当前会话"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13); font.weight: Font.DemiBold; Layout.fillWidth: true }
                            ActionButton { objectName: "databaseSessionAddButton"; text: I18n.t(root.supportsDocuments ? "添加资料" : "添加表格"); glyph: "plus"; quiet: true; enabled: root.enabledForSession; onClicked: { if (root.supportsDocuments) root.openMaterialMenu(this, "session", manager?.sessionId || ""); else root.openSpreadsheet("session", manager?.sessionId || "") } }
                        }
                        Text { width: parent.width; text: I18n.t("仅在当前对话中使用，删除对话时自动清理"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10); elide: Text.ElideRight }
                        DatabaseSources { id: sessionSources; width: parent.width; manager: root.manager; scope: "session"; scopeId: manager?.sessionId || ""; canEdit: root.enabledForSession; emptyText: root.supportsDocuments ? I18n.t("拖入表格或参考文档，或点击添加") + "\n" + I18n.t("支持 .xlsx · .xls · .csv · .docx · .md · .txt · .pdf") : I18n.t("暂无当前会话表格，可直接拖入 .xlsx、.xls 或 .csv 文件。"); onStarterClicked: (question, sourceId, sourceScope) => root.starterClicked(question, sourceId, sourceScope) }
                        }
                        DatabaseDropArea { manager: root.manager; enabled: root.enabledForSession; dashed: !sessionSources.rows.length && !sessionSources.documentRows.length && !sessionSources.ruleRows.length; objectName: "databaseSessionDropArea"; anchors.fill: parent; scope: "session"; scopeId: root.manager?.sessionId || "" }
                    }
                    Item { width: parent.width; implicitHeight: projectScopeColumn.implicitHeight
                        id: projectScope
                        Column { width: parent.width; spacing: 7
                        id: projectScopeColumn
                        RowLayout { width: parent.width
                            Text { text: I18n.t("当前项目"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13); font.weight: Font.DemiBold; Layout.fillWidth: true }
                            ActionButton { objectName: "databaseProjectAddButton"; text: I18n.t(root.supportsDocuments ? "添加资料" : "添加表格"); glyph: "plus"; quiet: true; enabled: root.enabledForSession && !!root.workspaceId; onClicked: { if (root.supportsDocuments) root.openMaterialMenu(this, "project", root.workspaceId); else root.openSpreadsheet("project", root.workspaceId) } }
                        }
                        Text { width: parent.width; text: I18n.t("同一项目下的对话共享，不同项目互不干扰"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10); elide: Text.ElideRight }
                        DatabaseSources { id: projectSources; width: parent.width; manager: root.manager; scope: "project"; scopeId: root.workspaceId; canEdit: root.enabledForSession && !!root.workspaceId; emptyText: root.supportsDocuments ? I18n.t("拖入表格或参考文档，或点击添加") + "\n" + I18n.t("支持 .xlsx · .xls · .csv · .docx · .md · .txt · .pdf") : I18n.t("暂无数据表，拖入文件或点击「添加表格」导入 .xlsx、.xls 或 .csv。"); onStarterClicked: (question, sourceId, sourceScope) => root.starterClicked(question, sourceId, sourceScope) }
                        }
                        DatabaseDropArea { manager: root.manager; enabled: root.enabledForSession && !!root.workspaceId; dashed: !projectSources.rows.length && !projectSources.documentRows.length && !projectSources.ruleRows.length; objectName: "databaseProjectDropArea"; anchors.fill: parent; scope: "project"; scopeId: root.workspaceId }
                    }
                    Column { width: parent.width; spacing: 7
                        RowLayout { width: parent.width
                            Text { text: I18n.t("全局"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13); font.weight: Font.DemiBold; Layout.fillWidth: true }
                            ActionButton { text: I18n.t("在设置中管理"); quiet: true; onClicked: root.openSettingsRequested() }
                        }
                        Text { width: parent.width; text: I18n.t("所有启用数据库的本地对话通用"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10); elide: Text.ElideRight }
                        DatabaseSources { width: parent.width; manager: root.manager; scope: "global"; scopeId: "global"; canEdit: false; onStarterClicked: (question, sourceId, sourceScope) => root.starterClicked(question, sourceId, sourceScope) }
                    }
                }
            }
            Flickable { contentWidth: width; contentHeight: traceBody.implicitHeight + 30; clip: true; boundsBehavior: Flickable.StopAtBounds
                Column { id: traceBody; x: 14; y: 14; width: parent.width - 28; spacing: 10
                    property var traces: manager && typeof manager.traceRows === "function" ? manager.traceRows(manager.sessionId || "") : []
                    Connections { target: root.manager; function onChanged() { traceBody.traces = manager && typeof manager.traceRows === "function" ? manager.traceRows(manager.sessionId || "") : [] } function onTracesChanged() { traceBody.traces = manager.traceRows(manager.sessionId || "") } }
                    Repeater { model: traceBody.traces || []
                        delegate: Frame { required property var modelData; objectName: "databaseTraceCard_" + (modelData.id || modelData.run_id || modelData.status || index); width: traceBody.width; padding: 12; property bool citationExpanded: false; readonly property bool pureDocument: modelData.mode === "documents" && !modelData.sql; background: Rectangle { color: Theme.surface; radius: 9; border.color: Theme.line }
                            ColumnLayout { width: parent.width; spacing: 7
                                RowLayout { Layout.fillWidth: true
                                    Text { text: modelData.question || ""; textFormat: Text.PlainText; color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11); Layout.fillWidth: true; elide: Text.ElideRight }
                                    Label { objectName: "databaseBadge_" + modelData.status; text: ["failed", "error"].includes(modelData.status) ? I18n.t("失败") : ["clarify", "clarification"].includes(modelData.status) ? I18n.t("待澄清") : modelData.status === "cancelled" ? I18n.t("已取消") : I18n.t("成功"); color: ["failed", "error"].includes(modelData.status) ? Theme.danger : Theme.accent; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10) }
                                }
                                Text { text: modelData.timestamp ? new Date(modelData.timestamp).toLocaleString(Qt.locale(I18n.language === "en" ? "en_US" : "zh_CN"), Locale.ShortFormat) : ""; color: Theme.muted; font.pixelSize: Theme.font(10) }
                                Text { visible: !!modelData.answer_preview; text: modelData.answer_preview || ""; textFormat: Text.PlainText; Layout.fillWidth: true; wrapMode: Text.Wrap; color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11) }
                                Text { Layout.fillWidth: true; textFormat: Text.PlainText; visible: (modelData.used_sources || []).length > 0 || !!modelData.source_name || !!modelData.source; text: I18n.t("涉及资料") + "  " + ((modelData.used_sources || []).map(item => item.name || item.display_name || item.title || item.source_name || item.source_id || item).join(" · ") || [modelData.source_name || modelData.source, ({global: I18n.t("全局"), project: I18n.t("当前项目"), session: I18n.t("当前会话")}[modelData.scope] || "")].filter(Boolean).join(" · ")); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10); wrapMode: Text.Wrap }
                                Text { visible: (modelData.citations || []).length > 0; text: I18n.t("文档引用"); color: Theme.ink; font.pixelSize: Theme.font(10); font.weight: Font.DemiBold }
                                ColumnLayout { visible: (modelData.citations || []).length > 0; Layout.fillWidth: true; spacing: 4
                                    Repeater { model: modelData.citations || []; delegate: Rectangle { required property var modelData; property bool expanded: false; Layout.fillWidth: true; implicitHeight: citationColumn.implicitHeight + 10; color: Theme.bg; radius: 5; border.color: Theme.line
                                        Column { id: citationColumn; width: parent.width - 12; x: 6; y: 5; spacing: 2
                                            Text { objectName: "databaseCitationHeader"; width: parent.width; text: root.citationHeader(modelData); textFormat: Text.PlainText; color: Theme.muted; font.pixelSize: Theme.font(9); wrapMode: Text.Wrap }
                                            Text { id: quoteText; width: parent.width; text: modelData.quote || modelData.text || ""; color: Theme.ink; font.pixelSize: Theme.font(10); wrapMode: Text.Wrap; textFormat: Text.PlainText; maximumLineCount: expanded ? 2147483647 : 3; elide: Text.ElideRight }
                                            Text { visible: root.showCitationPages(modelData); text: modelData.page_end !== undefined && modelData.page_end !== null && modelData.page_end !== modelData.page_start ? I18n.t("第 %1–%2 页").arg(modelData.page_start).arg(modelData.page_end) : I18n.t("第 %1 页").arg(modelData.page_start); color: Theme.muted; font.pixelSize: Theme.font(9) }
                                        }
                                        MouseArea { anchors.fill: parent; onClicked: parent.expanded = !parent.expanded }
                                    } }
                                }
                                Text { Layout.fillWidth: true; textFormat: Text.PlainText; visible: (modelData.applied_rules || []).length > 0; text: I18n.t("本次参考的业务规则") + "  " + (modelData.applied_rules || []).map(item => (item.title || item.name || item.content || item) + (item.scope ? " · " + ({global: I18n.t("全局"), project: I18n.t("当前项目"), session: I18n.t("当前会话")}[item.scope] || item.scope) : "")).join("；"); color: Theme.muted; font.pixelSize: Theme.font(10); wrapMode: Text.Wrap }
                                Text { visible: !!modelData.error; text: modelData.error || ""; textFormat: Text.PlainText; Layout.fillWidth: true; wrapMode: Text.Wrap; color: Theme.danger; font.pixelSize: Theme.font(11) }
                                TextArea {
                                    visible: !pureDocument && !!modelData.sql; Layout.fillWidth: true; text: modelData.sql || ""; readOnly: true; wrapMode: TextEdit.WrapAnywhere; selectByMouse: true
                                    font.family: Theme.monoFont; font.pixelSize: Theme.font(10); color: Theme.ink; Layout.preferredHeight: contentHeight + 12
                                    background: Rectangle { color: Theme.bg; radius: 5; border.color: Theme.line }
                                }
                                Text {
                                    objectName: "databaseTraceMeta"
                                    visible: !pureDocument
                                    text: I18n.t("%1 行").arg(modelData.row_count || 0) + " · " + (modelData.duration_ms || 0) + " ms"
                                    color: Theme.muted
                                    font.family: Theme.fontFamily
                                    font.pixelSize: Theme.font(10)
                                    Layout.fillWidth: true
                                    elide: Text.ElideRight
                                }
                                Flow {
                                    objectName: "databaseTraceActions"
                                    visible: !pureDocument && (!!modelData.sql || !!modelData.csv_path || !!modelData.csv)
                                    Layout.fillWidth: true
                                    spacing: 6
                                    ActionButton { objectName: "databaseTraceCopySql"; visible: !!modelData.sql; text: I18n.t("复制 SQL"); quiet: true; onClicked: backend.database.copySql(modelData.sql) }
                                    ActionButton { objectName: "databaseTraceOpenCsv"; visible: !!modelData.csv_path || !!modelData.csv; text: I18n.t("打开 CSV"); quiet: true; onClicked: root.previewCsv(modelData.csv_path || modelData.csv) }
                                    ActionButton { objectName: "databaseTraceOpenFolder"; visible: !!modelData.csv_path || !!modelData.csv; text: I18n.t("所在文件夹"); quiet: true; onClicked: backend.openChatboxPath(modelData.csv_path || modelData.csv, true) }
                                }
                                Repeater {
                                    property var trace: modelData
                                    id: proposals
                                    model: ["rule", "description"].filter(k => root.proposalPending(trace, k + "_proposal"))
                                    delegate: DatabaseProposalCard {
                                        required property string modelData
                                        proposal: proposals.trace
                                        proposalKind: modelData
                                        manager: root.manager
                                        Layout.fillWidth: true
                                    }
                                }
                            }
                        }
                    }
                    Text { visible: !traceBody.traces || traceBody.traces.length === 0; width: parent.width; text: I18n.t("本会话还没有查询记录。"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11); horizontalAlignment: Text.AlignHCenter; topPadding: 20 }
                }
            }
        }
    }
}
