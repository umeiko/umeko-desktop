pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "../../../app/qml" as Umeko

ListView {
    id: files
    required property var review
    readonly property real s: review.s
    objectName: "changeReviewFiles"
    model: review.treeRows
    clip: true
    boundsBehavior: Flickable.StopAtBounds
    ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
    delegate: Rectangle {
        id: row
        required property var modelData
        readonly property bool folder: !!modelData.directory
        readonly property bool more: !!modelData.more
        readonly property string path: modelData.path
        readonly property bool stats: !folder && !more && !modelData.omitted && !modelData.binary && modelData.added >= 0
        objectName: (more ? "changeReviewMoreFiles_" : "changeReviewRow_") + path
        x: 10; width: Math.max(0, files.width - 20); height: Umeko.Theme.control(40)
        radius: 8
        color: mouse.containsMouse ? Umeko.Theme.hover : "transparent"
        RowLayout {
            anchors.fill: parent
            anchors.leftMargin: 7 + Math.min(row.width * 0.18, row.modelData.depth * 18 * files.s)
            anchors.rightMargin: 10; spacing: 7 * files.s
            Umeko.Glyph {
                name: row.folder ? (row.modelData.expanded ? "chevron-down" : "chevron-right") : ""
                Layout.preferredWidth: Umeko.Theme.icon(13); Layout.preferredHeight: width
                color: Umeko.Theme.muted
            }
            Umeko.FileArtwork {
                objectName: "changeReviewFileIcon_" + row.path
                visible: !row.more
                active: !row.more
                fileName: row.modelData.name
                kind: row.folder ? "folder" : "file"
                Layout.preferredWidth: Umeko.Theme.icon(18)
                Layout.preferredHeight: Umeko.Theme.icon(18)
            }
            ReviewLabel {
                id: nameLabel
                Layout.fillWidth: true; Layout.minimumWidth: 0
                text: row.modelData.name; pixels: 13; elide: Text.ElideMiddle
                color: row.more ? Umeko.Theme.accent : Umeko.Theme.ink
                font.weight: row.folder ? Font.Medium : Font.Normal
                font.strikeout: row.modelData.status === "D"
            }
            ReviewLabel {
                visible: row.folder || (row.modelData.omitted || row.modelData.binary) && files.width > 300 * files.s
                text: row.folder ? files.review.fileCount(row.modelData.count) : row.modelData.omitted
                    ? files.review.t("部分覆盖", "Partial") : files.review.t("二进制", "Binary")
                pixels: 11; color: Umeko.Theme.muted
            }
            LineStats {
                visible: row.stats && files.width > 225 * files.s
                added: row.modelData.added || 0; removed: row.modelData.removed || 0
            }
            ReviewTag {
                visible: !row.folder && !row.more
                text: row.modelData.status === "A" ? files.review.t("新增", "Added") : row.modelData.status === "D"
                    ? files.review.t("删除", "Deleted") : row.modelData.status === "M" ? files.review.t("修改", "Modified") : "?"
                ink: files.review.statusInk(row.modelData.status)
            }
        }
        MouseArea {
            id: mouse
            anchors.fill: parent; hoverEnabled: true
            acceptedButtons: Qt.LeftButton | Qt.RightButton
            cursorShape: Qt.PointingHandCursor
            onDoubleClicked: event => event.accepted = true
            onClicked: event => {
                if (event.button === Qt.RightButton) {
                    if (!row.folder && !row.more) files.review.contextMenuAt(mouse, event.x, event.y, files.review.lookup(row.path))
                } else if (row.more) files.review.loadTree(row.path, true)
                else if (row.folder) files.review.toggle(row.path)
                else files.review.show(row.path)
            }
            Umeko.HoverTip {
                active: mouse.containsMouse && !mouse.pressed && nameLabel.truncated
                text: row.path
            }
        }
    }
}
