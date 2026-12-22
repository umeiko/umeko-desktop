import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// Shared source browser used by Database Settings and the chat side pane.
// DatabaseManager owns the data and keeps this view read-only while dormant.
Item {
    id: root
    property var manager: backend.database
    property string scope: "global"
    property string scopeId: "global"
    property bool canEdit: true
    property int revision: 0
    property string emptyText: I18n.t("暂无数据源，点击「添加表格」导入 .xlsx 或 .csv 文件。")
    property var rows: {
        root.revision
        return manager ? manager.sourcesFor(scope, scopeId) : []
    }
    Connections {
        target: root.manager
        function onChanged() { root.revision++ }
        function onSourcesChanged() { root.revision++ }
    }
    Component.onCompleted: if (manager && scopeId) manager.refreshSources(scope, scopeId)
    implicitHeight: content.implicitHeight
    Column {
        id: content
        width: parent.width
        spacing: 10
        Repeater {
            model: root.rows
            delegate: Frame {
                id: sourceCard
                objectName: "databaseSource_" + root.scope + "_" + modelData.source_id
                required property var modelData
                width: content.width
                padding: 14
                property bool expanded: false
                background: Rectangle { color: Theme.surface; radius: 10; border.color: Theme.line }
                ColumnLayout {
                    width: parent.width; spacing: 8
                    RowLayout {
                        Layout.fillWidth: true; spacing: 9
                        Glyph { name: "file-spreadsheet"; Layout.preferredWidth: Theme.icon(17); Layout.preferredHeight: Theme.icon(17); color: Theme.accent }
                        ColumnLayout { Layout.fillWidth: true; spacing: 2
                            Text { Layout.fillWidth: true; text: sourceCard.modelData.name || sourceCard.modelData.filename || sourceCard.modelData.path || ""; textFormat: Text.PlainText; elide: Text.ElideMiddle; color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); font.weight: Font.Medium }
                            Text { Layout.fillWidth: true; text: root.statusText(sourceCard.modelData); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10); elide: Text.ElideRight }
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
                    RowLayout { Layout.fillWidth: true; spacing: 6
                        ActionButton { text: sourceCard.expanded ? I18n.t("收起表结构") : I18n.t("查看表结构"); quiet: true; glyph: root.width < 540 ? "" : sourceCard.expanded ? "chevron-up" : "chevron-down"; onClicked: sourceCard.expanded = !sourceCard.expanded }
                        Item { Layout.fillWidth: true }
                        ActionButton { objectName: "databaseRowRebuild"; visible: root.canEdit; text: I18n.t("刷新重建"); quiet: true; glyph: root.width < 540 ? "" : "refresh"; enabled: !!sourceCard.modelData.source_id; onClicked: root.rebuild(sourceCard.modelData) }
                        ActionButton { objectName: "databaseRowDelete"; visible: root.canEdit; text: I18n.t("删除数据源"); quiet: true; destructive: true; glyph: root.width < 540 ? "" : "trash"; enabled: !!sourceCard.modelData.source_id; onClicked: confirmDelete.openFor(sourceCard.modelData) }
                    }
                    ColumnLayout { visible: sourceCard.expanded; Layout.fillWidth: true; spacing: 5
                        Repeater { model: sourceCard.modelData.tables || []
                            delegate: Frame { required property var modelData; Layout.fillWidth: true; padding: 8; background: Rectangle { color: Theme.bg; radius: 7; border.color: Theme.line }
                                ColumnLayout { width: parent.width; spacing: 4
                                    RowLayout { Layout.fillWidth: true
                                        Text { text: modelData.name || ""; color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11); font.weight: Font.Medium; Layout.fillWidth: true }
                                        Text { text: I18n.t("%1 行").arg(modelData.row_count || 0) + " · " + I18n.t("%1 列").arg(modelData.column_count || (modelData.columns || []).length); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10) }
                                    }
                                    Text { Layout.fillWidth: true; text: (modelData.columns || []).map(c => (c.name || "") + " · " + (c.type || "TEXT")).join("   "); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10); wrapMode: Text.Wrap }
                                }
                            }
                        }
                    }
                }
            }
        }
        Text { visible: root.rows.length === 0; width: parent.width; text: root.emptyText; color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11); wrapMode: Text.Wrap; horizontalAlignment: Text.AlignHCenter; topPadding: 12; bottomPadding: 12 }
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
