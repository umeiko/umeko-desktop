import QtQuick
import QtQuick.Controls

// Attachment chips above a composer. Up to three usually fit on the first row, as
// before; more wrap onto further rows (as in UserMessageBody), and past two rows the
// chips scroll vertically so the composer never grows without bound.
Flickable {
    id: root
    required property var items
    signal removeRequested(string id)
    property int maxRows: 2
    readonly property real chipHeight: Theme.control(33)
    readonly property real rowGap: 7
    readonly property real rowsHeight: Math.min(attachmentFlow.implicitHeight, maxRows * chipHeight + (maxRows - 1) * rowGap)
    readonly property bool overflowing: attachmentFlow.implicitHeight > rowsHeight + 0.5
    implicitHeight: rowsHeight + Theme.control(36) - chipHeight
    contentWidth: width
    contentHeight: attachmentFlow.implicitHeight
    flickableDirection: Flickable.VerticalFlick
    boundsBehavior: Flickable.StopAtBounds
    clip: true

    // Show the newest attachment after adding one; otherwise it lands below the clipped edge.
    property int shownCount: 0
    property bool followNewest: false
    onItemsChanged: {
        const count = items ? items.length : 0
        followNewest = count > shownCount
        shownCount = count
        Qt.callLater(keepInView)
    }
    onContentHeightChanged: keepInView()
    onHeightChanged: keepInView()
    onMovementStarted: followNewest = false
    function keepInView() {
        const end = Math.max(0, contentHeight - height)
        contentY = followNewest ? end : Math.max(0, Math.min(contentY, end))
    }
    function reveal(item) {
        const top = item.mapToItem(attachmentFlow, 0, 0).y
        if (top < contentY) contentY = top
        else if (top + item.height > contentY + height) contentY = Math.min(contentHeight - height, top + item.height - height)
    }

    // Step a row per wheel notch rather than Flickable's momentum, which is hard to
    // stop on a row this short.
    WheelHandler {
        objectName: "composerAttachmentsWheel"
        enabled: root.overflowing
        acceptedDevices: PointerDevice.Mouse | PointerDevice.TouchPad
        onWheel: event => {
            root.followNewest = false
            const step = event.pixelDelta.y !== 0 ? event.pixelDelta.y : event.angleDelta.y / 120 * (root.chipHeight + root.rowGap)
            root.contentY = Math.max(0, Math.min(root.contentHeight - root.height, root.contentY - step))
            event.accepted = true
        }
    }

    ScrollBar.vertical: HoverScrollBar {
        objectName: "composerAttachmentsScrollBar"
        orientation: Qt.Vertical
        reveal: root.overflowing
    }

    Flow {
        id: attachmentFlow
        width: root.width - (root.overflowing ? 12 : 0)
        spacing: root.rowGap
        Repeater {
            model: root.items
            delegate: Rectangle {
                id: chip
                required property var modelData
                width: Math.min(attachmentName.implicitWidth, 165) + Theme.control(63)
                height: root.chipHeight
                radius: 7
                color: Theme.accentBg
                border.color: removeButton.visualFocus ? Theme.accent : "transparent"
                Glyph {
                    x: 9
                    anchors.verticalCenter: parent.verticalCenter
                    name: chip.modelData.kind === "web" ? "globe" : chip.modelData.kind === "folder" ? "folder"
                        : chip.modelData.kind === "image" ? "image" : "file"
                    width: Theme.icon(15)
                    height: Theme.icon(15)
                }
                Text {
                    id: attachmentName
                    x: Theme.control(31)
                    anchors.verticalCenter: parent.verticalCenter
                    width: Math.min(implicitWidth, 165)
                    text: chip.modelData.name
                    textFormat: Text.PlainText
                    elide: Text.ElideMiddle
                    color: Theme.ink
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(10, visible)
                }
                ActionButton {
                    id: removeButton
                    objectName: "removeComposerAttachment"
                    anchors.right: parent.right
                    anchors.verticalCenter: parent.verticalCenter
                    width: Theme.control(27)
                    height: Theme.control(27)
                    quiet: true
                    glyph: "x"
                    focusPolicy: Qt.TabFocus
                    Accessible.name: (I18n.language === "en" ? "Remove attachment " : "移除附件 ") + chip.modelData.name
                    onActiveFocusChanged: if (activeFocus) root.reveal(chip)
                    onClicked: root.removeRequested(chip.modelData.id)
                }
            }
        }
    }
}
