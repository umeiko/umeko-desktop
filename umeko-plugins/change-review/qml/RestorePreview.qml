pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "../../../app/qml" as Umeko

ColumnLayout {
    id: pane
    required property var review
    readonly property var report: review.restoreReport
    readonly property var result: review.restoreResult
    readonly property bool blocked: !!report.conflicts || !!report.partial && !report.changes
    spacing: 8

    ListView {
        id: list
        objectName: "changeReviewRestoreFiles"
        Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: 0
        clip: true
        model: pane.report.entries || []
        boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
        header: Item {
            width: list.width; height: summary.implicitHeight + 22
            ColumnLayout {
                id: summary
                anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
                anchors.margins: 16; anchors.topMargin: 6; spacing: 8
                ReviewLabel {
                    Layout.fillWidth: true
                    pixels: 14; font.weight: Font.DemiBold
                    text: pane.review.report.kind === "origin" ? pane.review.t("初始状态", "Initial state") : pane.report.title || ""
                }
                ReviewLabel {
                    Layout.fillWidth: true
                    wrapMode: Text.Wrap; elide: Text.ElideNone
                    color: Umeko.Theme.muted; pixels: 12; lineHeight: 1.28
                    text: pane.review.t("恢复会修改工作区文件，保留聊天记录、Git 暂存区和提交历史。操作前会自动备份受影响的文件。",
                                        "Restoring changes workspace files only. Chat, staging and commits stay intact. Affected files are backed up first.")
                }
                ReviewLabel {
                    Layout.fillWidth: true
                    wrapMode: Text.Wrap; elide: Text.ElideNone
                    font.weight: Font.Medium
                    color: pane.result.ok ? pane.review.addInk : pane.blocked || pane.result.ok === false ? Umeko.Theme.danger : Umeko.Theme.accent
                    text: pane.result.ok ? pane.review.t("已恢复到此版本", "Restored this version")
                        : pane.result.ok === false ? ((pane.result.failed || {}).error || pane.review.t("恢复失败", "Restore failed"))
                            + " · " + pane.review.t("已完成 %1 项，剩余 %2 项", "%1 done, %2 pending").arg((pane.result.completed || []).length).arg((pane.result.pending || []).length)
                        : pane.report.conflicts ? pane.review.t("有 %1 项冲突，已阻止恢复", "%1 conflicts prevent restoring").arg(pane.report.conflicts)
                        : pane.report.changes ? pane.review.t("将更改 %1 个文件", "%1 files will change").arg(pane.report.changes)
                        : pane.review.t("文件已与此版本一致", "Files already match this version")
                }
                ReviewLabel {
                    visible: !!pane.report.overwrites && !pane.result.ok
                    Layout.fillWidth: true
                    wrapMode: Text.Wrap; elide: Text.ElideNone
                    text: pane.review.t("其中 %1 个文件的后续修改将被覆盖", "Later edits to %1 files will be overwritten").arg(pane.report.overwrites || 0)
                    color: Umeko.Theme.danger
                }
                ReviewLabel {
                    visible: !!pane.report.partial
                    text: pane.review.t("仅包含已记录的文件", "Only recorded files are included")
                    color: Umeko.Theme.muted
                }
            }
        }
        delegate: Rectangle {
            id: row
            required property var modelData
            readonly property string action: modelData.action
            objectName: "changeReviewRestoreRow_" + modelData.path
            x: 10; width: Math.max(0, list.width - 20); height: Umeko.Theme.control(37); radius: 8
            color: mouse.containsMouse && mouse.enabled ? Umeko.Theme.hover : "transparent"
            RowLayout {
                anchors.fill: parent; anchors.margins: 7; spacing: 8
                Umeko.Glyph {
                    visible: row.action === "conflict" || row.action === "unavailable"
                    name: "alert-triangle"
                    color: pane.review.actionInk(row.action)
                    Layout.preferredWidth: Umeko.Theme.icon(17); Layout.preferredHeight: width
                }
                Umeko.FileArtwork {
                    active: row.action !== "conflict" && row.action !== "unavailable"
                    visible: active
                    fileName: row.modelData.path
                    Layout.preferredWidth: Umeko.Theme.icon(17)
                    Layout.preferredHeight: Umeko.Theme.icon(17)
                }
                ReviewLabel {
                    Layout.fillWidth: true; Layout.minimumWidth: 0
                    text: row.modelData.path; elide: Text.ElideMiddle
                }
                ReviewTag {
                    ink: pane.review.actionInk(row.action)
                    text: row.action === "restore" ? pane.review.t("替换", "Replace") : row.action === "create" ? pane.review.t("重建", "Recreate")
                        : row.action === "delete" ? pane.review.t("删除", "Delete") : row.action === "none" ? pane.review.t("无变化", "Unchanged")
                        : row.action === "conflict" ? pane.review.t("冲突", "Conflict") : pane.review.t("未覆盖", "Unavailable")
                }
            }
            MouseArea {
                id: mouse
                anchors.fill: parent; hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                enabled: row.action !== "none" && !pane.review.locked && !pane.result.ok
                onClicked: pane.review.showRestoreDiff(row.modelData.path)
            }
        }
    }
    Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Umeko.Theme.line }
    RowLayout {
        Layout.fillWidth: true; Layout.bottomMargin: 12; Layout.rightMargin: 14
        Item { Layout.fillWidth: true }
        Umeko.ActionButton {
            objectName: "changeReviewRestoreCancel"
            enabled: !pane.review.locked
            text: pane.result.ok ? pane.review.t("完成", "Done") : pane.review.t("取消", "Cancel")
            onClicked: pane.review.back()
        }
        Umeko.ActionButton {
            objectName: "changeReviewRestoreConfirm"
            primary: true; visible: !pane.result.ok
            enabled: !!pane.report.changes && !pane.blocked && !pane.review.locked
            text: pane.review.locked ? pane.review.t("正在恢复…", "Restoring…") : pane.review.t("确认恢复", "Restore")
            onClicked: pane.review.confirmRestore()
        }
    }
}
