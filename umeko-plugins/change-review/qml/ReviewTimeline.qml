pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "../../../app/qml" as Umeko

ListView {
    id: history
    required property var review
    readonly property real s: review.s
    readonly property int turnHeight: Umeko.Theme.control(63)
    readonly property int originHeight: Umeko.Theme.control(44)
    readonly property int rowsHeight: review.timelineRows.reduce((sum, item) =>
        sum + (item.kind === "origin" ? originHeight : turnHeight), 0)
    readonly property int currentRow: review.timelineRows.findIndex(row => row.current)
    objectName: "changeReviewTimeline"
    clip: true
    model: review.timelineRows
    boundsBehavior: Flickable.StopAtBounds
    ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
    delegate: Item {
        id: row
        required property var modelData
        required property int index
        readonly property real timestamp: modelData.ended || modelData.started || 0
        readonly property bool origin: modelData.kind === "origin"
        readonly property bool current: !!modelData.current
        readonly property bool future: history.review.timelineResult.futureCount > 0 && index < history.currentRow
        readonly property bool selected: !!modelData.checkpointId ? modelData.checkpointId === history.review.selectedCheckpoint
            : !!modelData.loopId && modelData.loopId === history.review.report.loopId
        readonly property bool failed: modelData.state === "interrupted" || modelData.state === "error"
        readonly property bool available: !failed && !modelData.active
        readonly property string caption: origin ? history.review.t("初始状态", "Initial state")
            : modelData.title || history.review.t("代码检查点", "Code checkpoint")
        readonly property string badge: current ? history.review.t("当前", "Current")
            : future ? history.review.t("后续版本", "Later") : ""
        objectName: "changeReviewTimelineRow_" + (modelData.checkpointId || modelData.loopId)
        width: history.width
        height: origin ? history.originHeight : history.turnHeight
        Rectangle {
            anchors.fill: parent
            anchors.margins: 2
            anchors.leftMargin: 11; anchors.rightMargin: 11
            radius: 10
            color: row.selected ? Umeko.Theme.accentBg : hit.hovered && row.available ? Umeko.Theme.hover : "transparent"
        }
        Item {
            width: Umeko.Theme.control(20); height: parent.height; x: 18
            Rectangle {
                anchors.horizontalCenter: parent.horizontalCenter
                y: row.index === 0 ? parent.height / 2 : 0
                width: 1; height: (row.index === history.count - 1 ? parent.height / 2 : parent.height) - y
                color: Umeko.Theme.line
            }
            Rectangle {
                anchors.centerIn: parent
                width: Umeko.Theme.icon(11); height: width; radius: width / 2
                border.width: 1.5
                border.color: row.selected ? Umeko.Theme.accent : row.current ? history.review.addInk : Umeko.Theme.muted
                color: Umeko.Theme.surface
                Rectangle {
                    anchors.centerIn: parent
                    visible: row.current || row.selected
                    width: Umeko.Theme.icon(5); height: width; radius: width / 2
                    color: parent.border.color
                }
            }
        }
        ColumnLayout {
            anchors.left: parent.left; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
            anchors.leftMargin: 26 + Umeko.Theme.control(20); anchors.rightMargin: 23
            spacing: 4 * history.s
            RowLayout {
                Layout.fillWidth: true; spacing: 7 * history.s
                ReviewLabel {
                    id: title
                    Layout.fillWidth: true; Layout.minimumWidth: 0
                    pixels: 13; font.weight: row.selected ? Font.DemiBold : Font.Medium
                    text: row.caption
                    color: row.selected ? Umeko.Theme.accent : row.origin ? Umeko.Theme.muted : Umeko.Theme.ink
                }
                ReviewTag {
                    visible: !!row.badge
                    text: row.badge; ink: row.current ? history.review.addInk : history.review.removeInk
                }
                ReviewLabel {
                    visible: history.width > 260 * history.s
                    color: Umeko.Theme.muted; pixels: 11
                    text: history.review.relativeTime(row.timestamp)
                    HoverHandler { id: timeHover }
                }
            }
            RowLayout {
                visible: !row.origin
                Layout.fillWidth: true; spacing: 9 * history.s
                ReviewLabel {
                    pixels: 11; color: row.failed ? Umeko.Theme.danger : Umeko.Theme.muted
                    text: row.modelData.active ? history.review.t("采集中…", "Capturing…")
                        : row.failed ? (row.modelData.state === "error" ? history.review.t("采集失败", "Failed") : history.review.t("已中断", "Interrupted"))
                        : history.review.fileCount(row.modelData.total)
                }
                LineStats {
                    visible: row.available && !!row.modelData.total
                    added: row.modelData.added || 0; removed: row.modelData.removed || 0
                    showBar: history.width > 330 * history.s
                }
                ReviewLabel {
                    visible: !!row.modelData.limited
                    Layout.fillWidth: true; Layout.minimumWidth: 0
                    text: history.review.t("部分覆盖", "Partial"); color: Umeko.Theme.muted; pixels: 11
                }
                Item { Layout.fillWidth: true }
            }
        }
        AbstractButton {
            id: hit
            anchors.fill: parent
            enabled: row.available && !history.review.locked
            hoverEnabled: true
            Accessible.name: row.caption
            HoverHandler { cursorShape: hit.enabled ? Qt.PointingHandCursor : Qt.ArrowCursor }
            onClicked: history.review.openTurn(row.modelData, "")
            Umeko.HoverTip {
                active: hit.hovered && !hit.down && (title.truncated || timeHover.hovered || !!row.modelData.pinned)
                heading: row.caption
                text: (row.timestamp ? new Date(row.timestamp * 1000).toLocaleString() : row.caption)
                    + (row.modelData.pinned ? history.review.t(" · 已保留", " · Pinned") : "")
            }
        }
    }
}
