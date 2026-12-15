import QtQuick
import QtQuick.Controls.impl
import QtQuick.Layouts

Rectangle {
    id: root
    required property var review
    required property var selectionController
    readonly property bool zh: I18n.language !== "en"
    readonly property bool narrow: width < Theme.control(310)
    readonly property string loop: review.loopId || ""
    property bool expanded: false
    signal toggling()
    onLoopChanged: expanded = false
    objectName: "turnChanges_" + loop
    // An inactive Loader can keep its previous height after unloading the list.
    implicitHeight: header.height + (expanded && details.item ? details.item.implicitHeight : 0)
    color: Theme.surface
    border.color: Theme.line
    radius: Theme.control(10)

    function open(path) { backend.desktopPlugins.openReview(loop, path) }

    component Stat: Text {
        required property int count
        property bool negative: false
        text: (negative ? "−" : "+") + count
        font.family: Theme.fontFamily
        font.pixelSize: Theme.font(12)
        font.weight: Font.Medium
        color: negative ? (Theme.dark ? "#ff9199" : "#c33d45") : (Theme.dark ? "#70dca0" : "#218449")
        Layout.alignment: Qt.AlignVCenter
    }

    RowLayout {
        id: header
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.leftMargin: Theme.control(11)
        anchors.rightMargin: Theme.control(7)
        height: Theme.control(42)
        spacing: Theme.control(6)
        Item {
            Layout.fillWidth: true
            Layout.fillHeight: true
            RowLayout {
                anchors.fill: parent
                spacing: Theme.control(5)
                Text {
                    Layout.maximumWidth: Math.max(0, parent.width - counts.width - arrow.width - 14)
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(12)
                    color: expandHit.interactionHovered ? Theme.accent : Theme.ink
                    elide: Text.ElideRight
                    text: root.zh ? root.review.total + (root.narrow ? " 个文件" : " 个文件有变更")
                        : root.review.total + (root.review.total === 1 ? " file" : " files") + (root.narrow ? "" : " changed")
                }
                RowLayout {
                    id: counts
                    visible: !!root.review.counted
                    spacing: 4
                    Stat { count: root.review.added || 0 }
                    Stat { count: root.review.removed || 0; negative: true }
                }
                Glyph {
                    id: arrow
                    name: root.expanded ? "chevron-down" : "chevron-right"
                    color: expandHit.interactionHovered ? Theme.accent : Theme.muted
                    Layout.preferredWidth: Theme.icon(13)
                    Layout.preferredHeight: Theme.icon(13)
                }
                Item { Layout.fillWidth: true }
            }
            ChatHitArea {
                id: expandHit
                objectName: "expandChanges_" + root.loop
                anchors.fill: parent
                selectionController: root.selectionController
                onClicked: { root.toggling(); root.expanded = !root.expanded }
            }
        }
        Rectangle {
            Layout.preferredHeight: Theme.control(28)
            Layout.preferredWidth: reviewLabel.width + Theme.control(16)
            color: reviewHit.interactionHovered ? Theme.accentBg : Theme.bg
            border.color: reviewHit.interactionHovered ? Theme.accent : Theme.line
            radius: Theme.control(7)
            Row {
                id: reviewLabel
                anchors.centerIn: parent
                spacing: Theme.control(5)
                IconImage {
                    objectName: "reviewIcon_" + root.loop
                    anchors.verticalCenter: parent.verticalCenter
                    source: "../../umeko-plugins/change-review/assets/review.svg"
                    width: Theme.icon(17); height: width
                    sourceSize: width > 0 && height > 0 ? Qt.size(width, height) : Qt.size(64, 64)
                    fillMode: Image.PreserveAspectFit
                    opacity: enabled ? 0.9 : 0.4
                    color: reviewHit.interactionHovered ? Theme.accent : Theme.muted
                }
                Text {
                    id: reviewLabelText
                    visible: root.width >= Theme.control(245)
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(12)
                    color: reviewHit.interactionHovered ? Theme.accent : Theme.ink
                    text: root.zh ? "审查" : "Review"
                }
            }
            ChatHitArea {
                id: reviewHit
                objectName: "reviewChanges_" + root.loop
                anchors.fill: parent
                selectionController: root.selectionController
                onClicked: root.open(root.review.total === 1 && root.review.entries.length ? root.review.entries[0].path : "")
            }
            HoverTip { active: !reviewLabelText.visible && reviewHit.interactionHovered; text: root.zh ? "在侧栏审查本轮变更" : "Review this turn in the sidebar" }
        }
    }

    Loader {
        id: details
        anchors.top: header.bottom
        width: Math.max(0, parent.width - 12)
        x: 6
        active: root.expanded
        sourceComponent: Column {
            spacing: 2
            bottomPadding: 6
            Rectangle { height: 1; width: parent.width - 10; x: 5; color: Theme.line }
            Repeater {
                model: root.review.entries || []
                delegate: Rectangle {
                    required property var modelData
                    width: parent.width
                    height: Theme.control(32)
                    radius: 6
                    color: fileHit.interactionHovered ? Theme.hover : "transparent"
                    RowLayout {
                        anchors.fill: parent
                        anchors.leftMargin: 6
                        anchors.rightMargin: 7
                        spacing: 7
                        FileArtwork {
                            objectName: "reviewFileIcon_" + modelData.path
                            fileName: modelData.path
                            Layout.preferredWidth: Theme.icon(17)
                            Layout.preferredHeight: Theme.icon(17)
                        }
                        Text {
                            Layout.fillWidth: true
                            elide: Text.ElideMiddle
                            textFormat: Text.PlainText
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.font(12)
                            text: modelData.path
                            color: fileHit.interactionHovered ? Theme.accent : Theme.ink
                        }
                        Text {
                            color: Theme.muted
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.font(11)
                            visible: !!text
                            text: modelData.omitted ? (root.zh ? "仅状态" : "Status only")
                                : modelData.binary ? (root.zh ? "二进制" : "Binary")
                                : modelData.status === "D" ? (root.zh ? "删除" : "Deleted")
                                : modelData.status === "A" ? (root.zh ? "新增" : "Added") : ""
                        }
                        Stat { visible: count >= 0; count: modelData.added }
                        Stat { visible: count >= 0; count: modelData.removed; negative: true }
                    }
                    ChatHitArea {
                        id: fileHit
                        objectName: "reviewFile_" + modelData.path
                        anchors.fill: parent
                        selectionController: root.selectionController
                        onClicked: root.open(modelData.path)
                    }
                    HoverTip { active: fileHit.interactionHovered; text: modelData.path }
                }
            }
            ActionButton {
                visible: root.review.total > (root.review.entries || []).length
                selectionController: root.selectionController
                quiet: true
                height: Theme.control(30)
                width: parent.width
                text: root.zh ? "查看全部 " + root.review.total + " 个文件" : "Review all " + root.review.total + " files"
                onClicked: root.open("")
            }
            Text {
                visible: !!root.review.limited
                width: parent.width - 12
                x: 6
                color: Theme.muted
                font.pixelSize: Theme.font(11)
                wrapMode: Text.Wrap
                text: root.zh ? "部分文件超出采集范围，行数仅统计可读文本。" : "Partial coverage. Line counts include readable text only."
            }
        }
    }
}
