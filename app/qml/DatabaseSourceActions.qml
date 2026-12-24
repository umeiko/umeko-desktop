import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts

Item {
    id: root
    required property var manager
    required property string scope
    required property string scopeId
    required property bool writable
    function replace(item) { replacePicker.targetDocument = item; replacePicker.open() }
    function describe(item) { fieldDialog.openFor(item) }
    function edit(item) { ruleDialog.openFor(item, scope, scopeId) }
    function remove(item, kind) {
        if (kind === "table") confirmDelete.openFor(item)
        else removeMaterial.ask(item, kind === "document")
    }
    // A file picker or destructive confirmation must never follow navigation
    // to a different project or chat while it is open.
    readonly property string owner: scope + "/" + (scope === "session" ? manager?.traceSession : scopeId)
    onOwnerChanged: {
        if (replacePicker.visible) replacePicker.close()
        if (removeMaterial.visible) removeMaterial.close()
        if (confirmDelete.visible) confirmDelete.close()
        if (fieldDialog.visible) fieldDialog.close()
        if (ruleDialog.visible) ruleDialog.close()
    }
    FileDialog {
        id: replacePicker
        title: I18n.t("选择参考文档")
        fileMode: FileDialog.OpenFile
        nameFilters: [I18n.t("参考文档") + " (*.docx *.md *.txt *.pdf)", I18n.t("所有文件 (*)")]
        property var targetDocument: ({})
        onAccepted: if (root.writable && targetDocument) {
            const uid = targetDocument.id || targetDocument.doc_id || targetDocument.document_id
            if (uid) root.manager.replaceDocument(uid, String(selectedFile), root.scope, root.scopeId)
        }
    }
    DatabaseFieldDialog {
        id: fieldDialog
        manager: root.manager
        scope: root.scope
        scopeId: root.scopeId
        writable: root.writable
    }
    DatabaseRuleDialog { id: ruleDialog; manager: root.manager }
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
                        if (removeMaterial.document) root.manager.deleteDocument(removeMaterial.row.id || removeMaterial.row.doc_id || removeMaterial.row.document_id, root.scope, root.scopeId)
                        else root.manager.deleteRule(root.scope, root.scopeId, removeMaterial.row.id)
                        removeMaterial.close()
                    }
                }
            }
        }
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
                        if (root.writable && root.manager && typeof root.manager.deleteSource === "function" && confirmDelete.source?.source_id)
                            root.manager.deleteSource(confirmDelete.source.source_id, root.scope, root.scopeId)
                        confirmDelete.close()
                    }
                }
            }
        }
    }
}
