import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts

// Shared source browser used by Database Settings and the chat side pane.
// DatabaseManager owns the data and keeps this view read-only while dormant.
Item {
    id: root
    property var manager: backend.database
    property string scope: "global"
    property string scopeId: "global"
    property bool canEdit: true
    signal starterClicked(string question, string sourceId, string sourceScope)
    property int revision: 0
    property string emptyText: I18n.t("暂无数据表，拖入文件或点击「添加表格」导入 .xlsx、.xls 或 .csv。")
    FileDialog {
        id: replacePicker
        title: I18n.t("选择参考文档")
        fileMode: FileDialog.OpenFile
        nameFilters: [I18n.t("参考文档") + " (*.docx *.md *.txt *.pdf)", I18n.t("所有文件 (*)")]
        property var targetDocument: ({})
        onAccepted: if (root.manager && typeof root.manager.replaceDocument === "function" && (targetDocument?.id || targetDocument?.doc_id)) root.manager.replaceDocument(targetDocument.id || targetDocument.doc_id, String(selectedFile), root.scope, root.scopeId)
    }
    DatabaseRuleDialog { id: ruleDialog; manager: root.manager }
    property var rows: {
        root.revision
        return manager ? manager.sourcesFor(scope, scopeId) : []
    }
    readonly property bool supportsDocuments: !!manager?.supportsDocuments
    readonly property bool writable: canEdit && !manager?.engineVersionMismatch
    property int knowledgeRevision: 0
    readonly property var documentRows: {
        root.knowledgeRevision
        return supportsDocuments ? manager.documentsFor(scope, scopeId) : []
    }
    readonly property var ruleRows: {
        root.knowledgeRevision
        return manager?.supportsKnowledge ? manager.rulesFor(scope, scopeId) : []
    }
    readonly property bool empty: !rows.length && !documentRows.length && !ruleRows.length
    Component.onCompleted: if (manager && scopeId) manager.refreshSources(scope, scopeId)
    Connections {
        target: root.manager
        function onSourcesChanged() { root.revision++ }
        function onKnowledgeChanged() { root.knowledgeRevision++ }
    }
    PidPopup {
        id: removeMaterial
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(430, (parent?.width || 480) - 32)
        property var row: ({})
        property bool document: false
        function ask(item, isDocument) { row = item; document = isDocument; open() }
        contentItem: ColumnLayout {
            spacing: 12
            Text {
                Layout.fillWidth: true; wrapMode: Text.Wrap; color: Theme.ink; font.weight: Font.DemiBold
                text: I18n.t(removeMaterial.document ? "确认删除文档？" : "确认删除规则？")
            }
            Text {
                Layout.fillWidth: true; wrapMode: Text.Wrap; color: Theme.muted; textFormat: Text.PlainText
                text: removeMaterial.document ? I18n.t("将永久移除「%1」的文档索引和缓存，原始文件不会被删除。").arg(removeMaterial.row.display_name || removeMaterial.row.name || "")
                    : I18n.t("删除后该规则将不再参与后续问答，但不会影响已保存的历史查询记录。")
            }
            RowLayout {
                Layout.fillWidth: true
                Item { Layout.fillWidth: true }
                ActionButton { text: I18n.t("取消"); onClicked: removeMaterial.close() }
                ActionButton {
                    text: I18n.t("删除"); destructive: true; enabled: root.writable
                    onClicked: {
                        if (removeMaterial.document) root.manager.deleteDocument(removeMaterial.row.id, root.scope, root.scopeId)
                        else root.manager.deleteRule(root.scope, root.scopeId, removeMaterial.row.id)
                        removeMaterial.close()
                    }
                }
            }
        }
    }
    implicitHeight: content.implicitHeight
    Column {
        id: content
        width: parent.width
        spacing: 10
        Text {
            objectName: "databaseTablesGroup"
            visible: root.supportsDocuments && root.rows.length > 0
            text: I18n.t("数据表"); color: Theme.ink; font.pixelSize: Theme.font(12); font.weight: Font.DemiBold
        }
        Repeater {
            model: root.rows
            delegate: Frame {
                id: sourceCard
                objectName: "databaseSource_" + root.scope + "_" + modelData.source_id
                required property var modelData
                width: content.width
                padding: 14
                property bool expanded: false
                property bool showMoreStarters: false
                background: Rectangle { color: Theme.surface; radius: 10; border.color: Theme.line }
                ColumnLayout {
                    width: parent.width; spacing: 8
                    RowLayout {
                        Layout.fillWidth: true; spacing: 9
                        Glyph { name: "file-spreadsheet"; Layout.preferredWidth: Theme.icon(17); Layout.preferredHeight: Theme.icon(17); color: Theme.accent }
                        ColumnLayout { Layout.fillWidth: true; spacing: 2
                            Text { Layout.fillWidth: true; text: sourceCard.modelData.name || sourceCard.modelData.filename || sourceCard.modelData.path || ""; textFormat: Text.PlainText; elide: Text.ElideMiddle; color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); font.weight: Font.Medium }
                            Text { Layout.fillWidth: true; text: root.statusText(sourceCard.modelData); textFormat: Text.PlainText; color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10); elide: Text.ElideRight }
                        }
                        Text { text: I18n.t("%1 张表").arg((sourceCard.modelData.tables || []).length); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10) }
                    }
                    ProgressBar {
                        id: progressBar
                        objectName: "databaseSourceProgress"
                        Layout.fillWidth: true; visible: root.progress(sourceCard.modelData) > 0 && root.progress(sourceCard.modelData) < 1; value: root.progress(sourceCard.modelData)
                        padding: 0
                        background: Rectangle { implicitHeight: 5; radius: 3; color: Theme.accentBg }
                        contentItem: Item {
                            implicitHeight: 5
                            Rectangle {
                                width: parent.width * progressBar.visualPosition
                                height: parent.height
                                radius: 3
                                color: Theme.accent
                                Behavior on width { NumberAnimation { duration: 100 } }
                            }
                        }
                    }
                    ColumnLayout {
                        visible: sourceCard.modelData.state === "ready"
                        Layout.fillWidth: true
                        spacing: 5
                        Text { text: I18n.t("试试这样问"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10); font.weight: Font.DemiBold }
                        Flow {
                            Layout.fillWidth: true
                            spacing: 5
                            property var starterRows: {
                                const values = (sourceCard.modelData.starters || []).slice(0, 5)
                                return values.length ? values : [I18n.t("这份表格包含哪些数据？")]
                            }
                            Repeater {
                                model: parent.starterRows.slice(0, sourceCard.showMoreStarters ? 5 : 2)
                                delegate: Button {
                                    objectName: "databaseStarter_" + index
                                    required property string modelData
                                    required property int index
                                    text: modelData
                                    flat: true
                                    padding: 5
                                    implicitWidth: Math.min(300, Math.max(120, contentItem.implicitWidth + 20))
                                    width: Math.min(implicitWidth, Math.max(0, parent.width))
                                    implicitHeight: Theme.control(27)
                                    background: Rectangle { radius: 7; color: parent.hovered ? Theme.hover : Theme.bg; border.color: Theme.line }
                                    contentItem: Text { text: parent.text; textFormat: Text.PlainText; width: Math.min(280, implicitWidth); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10); elide: Text.ElideRight; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                                    onClicked: root.starterClicked(modelData, sourceCard.modelData.source_id || "", root.scope)
                                }
                            }
                            ActionButton {
                                visible: parent.starterRows.length > 2
                                text: sourceCard.showMoreStarters ? I18n.t("收起问题") : I18n.t("查看更多")
                                quiet: true
                                onClicked: sourceCard.showMoreStarters = !sourceCard.showMoreStarters
                            }
                        }
                    }
                    RowLayout { Layout.fillWidth: true; spacing: 6
                        ActionButton { text: sourceCard.expanded ? I18n.t("收起表结构") : I18n.t("查看表结构"); quiet: true; glyph: root.width < 540 ? "" : sourceCard.expanded ? "chevron-up" : "chevron-down"; onClicked: sourceCard.expanded = !sourceCard.expanded }
                        Item { Layout.fillWidth: true }
                        ActionButton { objectName: "databaseRowRebuild"; visible: root.canEdit && root.width >= 460; text: I18n.t("刷新重建"); quiet: true; glyph: root.width < 540 ? "" : "refresh"; enabled: !!sourceCard.modelData.source_id; onClicked: root.rebuild(sourceCard.modelData) }
                        ActionButton { objectName: "databaseRowDelete"; visible: root.canEdit && root.width >= 460; text: I18n.t("删除数据源"); quiet: true; destructive: true; glyph: root.width < 540 ? "" : "trash"; enabled: !!sourceCard.modelData.source_id; onClicked: confirmDelete.openFor(sourceCard.modelData) }
                        ActionButton {
                            id: moreActions
                            objectName: "databaseRowMore"
                            visible: root.canEdit && root.width < 460
                            glyph: "more"
                            quiet: true
                            hint: I18n.t("更多操作")
                            onClicked: rowMenu.openAt(moreActions.mapToItem(rowMenu.parent, 0, moreActions.height))
                            HoverTip { active: moreActions.hovered; text: I18n.t("更多操作") }
                        }
                    }
                    ColumnLayout { visible: sourceCard.expanded; Layout.fillWidth: true; spacing: 5
                        Repeater { model: sourceCard.modelData.tables || []
                            delegate: Frame { id: tableCard; required property var modelData; Layout.fillWidth: true; padding: 8; background: Rectangle { color: Theme.bg; radius: 7; border.color: Theme.line }
                                ColumnLayout { width: parent.width; spacing: 4
                                    RowLayout { Layout.fillWidth: true
                                        Text { text: modelData.name || ""; textFormat: Text.PlainText; color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11); font.weight: Font.Medium; Layout.fillWidth: true }
                                        Text { text: I18n.t("%1 行").arg(modelData.row_count || 0) + " · " + I18n.t("%1 列").arg(modelData.column_count || (modelData.columns || []).length); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10) }
                                    }
                                    ColumnLayout { Layout.fillWidth: true; spacing: 4
                                        Repeater { model: modelData.columns || []; delegate: ColumnLayout {
                                            id: columnRow
                                            required property var modelData
                                            property bool editing: false
                                            readonly property string tableName: String(tableCard.modelData.name || "").replace(/^main\./, "")
                                            readonly property var descriptionRow: {
                                                root.knowledgeRevision
                                                if (!root.manager?.supportsKnowledge) return {}
                                                const rows = root.manager.descriptionsFor(root.scope, root.scopeId, sourceCard.modelData.source_id)
                                                return rows.find(row => row.column_name === modelData.name && row.table_name === tableName) || {}
                                            }
                                            readonly property string description: descriptionRow.content || ""
                                            Layout.fillWidth: true
                                            RowLayout { Layout.fillWidth: true; spacing: 6
                                                Text { Layout.fillWidth: true; text: (modelData.name || "") + " · " + (modelData.type || "TEXT") + (description ? " · " + description : ""); textFormat: Text.PlainText; color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10); wrapMode: Text.Wrap; visible: !columnRow.editing }
                                                TextField { id: descriptionField; objectName: "databaseDescriptionInput"; palette.base: Theme.bg; palette.text: Theme.ink; palette.highlight: Theme.selectionBg; palette.highlightedText: Theme.selectionText; Layout.fillWidth: true; visible: columnRow.editing; text: columnRow.description; color: Theme.ink; placeholderTextColor: Theme.muted; placeholderText: I18n.t("填写该字段的业务含义或统计口径…"); background: Rectangle { color: Theme.bg; border.color: Theme.line; radius: 5 } }
                                            }
                                            Flow { objectName: "databaseDescriptionActions"; Layout.fillWidth: true; spacing: 6; visible: root.writable && root.manager?.supportsKnowledge === true
                                                ActionButton { objectName: "databaseDescriptionEdit"; text: columnRow.editing ? I18n.t("保存说明") : I18n.t("编辑字段说明"); quiet: true; onClicked: {
                                                        if (!columnRow.editing) { descriptionField.text = columnRow.description; columnRow.editing = true; return }
                                                        const payload = {logical_source_id: sourceCard.modelData.source_id || "", table_name: columnRow.tableName, column_name: modelData.name || "", content: descriptionField.text.trim()}
                                                        if (payload.content && typeof root.manager?.putDescription === "function") { root.manager.putDescription(root.scope, root.scopeId, payload); columnRow.editing = false }
                                                    } }
                                                ActionButton { objectName: "databaseDescriptionCancel"; visible: columnRow.editing; text: I18n.t("取消"); quiet: true; onClicked: columnRow.editing = false }
                                                ActionButton { objectName: "databaseDescriptionClear"; visible: !!columnRow.description && !columnRow.editing; text: I18n.t("清空说明"); quiet: true; onClicked: { if (typeof root.manager?.deleteDescription === "function") root.manager.deleteDescription(root.scope, root.scopeId, columnRow.descriptionRow.id) } }
                                            }
                                        } }
                                    }
                                }
                            }
                        }
                    }
                }
                FloatingMenu {
                    id: rowMenu
                    objectName: "databaseRowMoreMenu"
                    ContextAction { objectName: "databaseMenuRebuild"; text: I18n.t("刷新重建"); glyph: "refresh"; onTriggered: root.rebuild(sourceCard.modelData) }
                    ContextAction { objectName: "databaseMenuDelete"; text: I18n.t("删除数据源"); glyph: "trash"; destructive: true; onTriggered: confirmDelete.openFor(sourceCard.modelData) }
                }
            }
        }
        Text { visible: root.empty; width: parent.width; text: root.supportsDocuments ? I18n.t("拖入表格或参考文档，或点击添加") + "\n" + I18n.t("支持 .xlsx · .xls · .csv · .docx · .md · .txt · .pdf") : root.emptyText; color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11); wrapMode: Text.Wrap; horizontalAlignment: Text.AlignHCenter; topPadding: 12; bottomPadding: 12 }
        Column {
            objectName: "databaseDocumentsGroup"
            visible: root.documentRows.length > 0
            width: parent.width; spacing: 7
            Text { text: I18n.t("参考文档"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); font.weight: Font.DemiBold }
            Repeater { model: root.documentRows; delegate: Frame { required property var modelData; width: content.width; padding: 10; objectName: "databaseDocument_" + (modelData.id || modelData.doc_id || index); background: Rectangle { color: Theme.surface; radius: 8; border.color: Theme.line }
                ColumnLayout { width: parent.width; spacing: 5
                    RowLayout { Layout.fillWidth: true; spacing: 8
                        Glyph { name: "file-text"; Layout.preferredWidth: Theme.icon(16); Layout.preferredHeight: Theme.icon(16); color: Theme.accent }
                        Text { objectName: "databaseDocumentName"; Layout.fillWidth: true; text: modelData.display_name || modelData.name || modelData.filename || modelData.title || ""; textFormat: Text.PlainText; color: Theme.ink; elide: Text.ElideMiddle; font.pixelSize: Theme.font(11) }
                        Text { objectName: "databaseDocumentState"; text: I18n.t(modelData.state === "ready" ? "已就绪" : modelData.state || ""); textFormat: Text.PlainText; color: Theme.muted; font.pixelSize: Theme.font(10) }
                    }
                    Flow { objectName: "databaseDocumentActions"; Layout.fillWidth: true; spacing: 6
                        ActionButton { objectName: "databaseDocumentReplace"; text: I18n.t("替换文档"); quiet: true; visible: root.writable; onClicked: { replacePicker.targetDocument = modelData; replacePicker.open() } }
                        ActionButton { objectName: "databaseDocumentDelete"; text: I18n.t("删除文档"); quiet: true; visible: root.writable; onClicked: removeMaterial.ask(modelData, true) }
                    }
                }
            } }
        }
        Column {
            objectName: "databaseRulesGroup"
            visible: root.ruleRows.length > 0
            width: parent.width; spacing: 7
            Text { text: I18n.t("业务规则"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); font.weight: Font.DemiBold }
            Repeater { model: root.ruleRows; delegate: Frame { required property var modelData; width: content.width; padding: 10; objectName: "databaseRule_" + (modelData.id || index); background: Rectangle { color: Theme.surface; radius: 8; border.color: Theme.line }
                ColumnLayout { width: parent.width; spacing: 4; Text { Layout.fillWidth: true; text: modelData.title || modelData.name || ""; textFormat: Text.PlainText; color: Theme.ink; font.pixelSize: Theme.font(11); font.weight: Font.Medium }
                    Text { Layout.fillWidth: true; text: modelData.content || modelData.desc || ""; textFormat: Text.PlainText; color: Theme.muted; wrapMode: Text.Wrap; font.pixelSize: Theme.font(10) }
                    RowLayout {
                        objectName: "databaseRuleActions"
                        Layout.fillWidth: true
                        Item { Layout.fillWidth: true }
                        ActionButton { text: I18n.t("编辑规则"); quiet: true; visible: root.writable; onClicked: ruleDialog.openFor(modelData, root.scope, root.scopeId) }
                        ActionButton { text: I18n.t("删除"); quiet: true; visible: root.writable; onClicked: removeMaterial.ask(modelData, false) }
                    }
                }
            } }
        }
    }
    function progress(source) {
        const value = Number(source.pending_rebuild?.progress ?? source.progress ?? 0)
        return value > 1 ? value / 100 : Math.max(0, value)
    }
    function statusText(source) {
        const p = Math.round(progress(source) * 100)
        const state = source.pending_rebuild ? "rebuilding" : source.state || ""
        const labels = {received: I18n.t("等待学习"), reading: I18n.t("读取中 %1%").arg(p), learning: I18n.t("学习中 %1%").arg(p), rebuilding: I18n.t("重建中 %1%").arg(p), paused: I18n.t("已暂停"), ready: I18n.t("已就绪"), failed: I18n.t("失败")}
        return labels[state] || state || I18n.t("等待学习")
    }
    function rebuild(source) {
        if (manager && typeof manager.rebuildSource === "function") manager.rebuildSource(source.source_id, root.scope, root.scopeId)
    }
    PidPopup {
        id: confirmDelete
        objectName: "databaseDeleteDialog"
        parent: Overlay.overlay
        anchors.centerIn: parent
        // Qt positions the overlay using the initial scale. Keep the PID fade centered.
        scale: 1
        property var source: null
        function openFor(value) { source = value; open() }
        modal: true
        padding: 20
        width: Math.min(420, (parent?.width || 452) - 32)
        height: deleteContent.implicitHeight + padding * 2
        background: Rectangle { color: Theme.surface; radius: 12; border.color: Theme.line }
        contentItem: ColumnLayout {
            id: deleteContent
            spacing: 14
            Text {
                text: I18n.t("确认删除数据源？")
                color: Theme.ink
                font.pixelSize: Theme.font(15)
                font.weight: Font.DemiBold
            }
            Text {
                Layout.fillWidth: true
                textFormat: Text.PlainText
                text: I18n.t("将永久移除「%1」的索引和缓存，原始文件不会被删除。").arg(confirmDelete.source?.name || confirmDelete.source?.filename || "")
                color: Theme.muted
                font.pixelSize: Theme.font(12)
                wrapMode: Text.Wrap
            }
            RowLayout {
                Layout.fillWidth: true
                Item { Layout.fillWidth: true }
                ActionButton { text: I18n.t("取消"); onClicked: confirmDelete.close() }
                ActionButton {
                    objectName: "databaseDeleteConfirmed"
                    destructive: true
                    text: I18n.t("删除数据源")
                    onClicked: {
                        if (root.manager && typeof root.manager.deleteSource === "function" && confirmDelete.source?.source_id)
                            root.manager.deleteSource(confirmDelete.source.source_id, root.scope, root.scopeId)
                        confirmDelete.close()
                    }
                }
            }
        }
    }
}
