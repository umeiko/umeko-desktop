import QtQuick
import QtQuick.Controls

Flickable {
    id: root
    required property var items
    signal removeRequested(string id)
    readonly property bool overflowing: contentWidth > width + 0.5
    // A scrollbar row appears below the chips only when they do not fit, so three or
    // fewer attachments keep the original single-row height.
    implicitHeight: Theme.control(36) + (overflowing ? 8 : 0)
    contentWidth: attachmentRow.width
    contentHeight: height
    flickableDirection: Flickable.HorizontalFlick
    boundsBehavior: Flickable.StopAtBounds
    clip: true

    // Show the newest attachment after adding one; otherwise it lands past the clipped edge.
    property int shownCount: 0
    property bool followNewest: false
    onItemsChanged: {
        const count = items ? items.length : 0
        followNewest = count > shownCount
        shownCount = count
        Qt.callLater(keepInView)
    }
    onContentWidthChanged: keepInView()
    onWidthChanged: keepInView()
    onMovementStarted: followNewest = false
    function keepInView() {
        const end = Math.max(0, contentWidth - width)
        contentX = followNewest ? end : Math.max(0, Math.min(contentX, end))
    }

    WheelHandler {
        objectName: "composerAttachmentsWheel"
        enabled: root.overflowing
        acceptedDevices: PointerDevice.Mouse | PointerDevice.TouchPad
        onWheel: event => {
            const delta = event.angleDelta.x !== 0 ? event.angleDelta.x : event.angleDelta.y
            root.followNewest = false
            root.contentX = Math.max(0, Math.min(root.contentWidth - root.width, root.contentX - delta))
            event.accepted = true
        }
    }

    ScrollBar.horizontal: ScrollBar {
        objectName: "composerAttachmentsScrollBar"
        policy: root.overflowing ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff
        height: 6
        y: root.height - height
    }

    Row {
        id: attachmentRow
        spacing: 7
        Repeater {
            model: root.items
            delegate: Rectangle {
                id: chip
                required property var modelData
                width: Math.min(attachmentName.implicitWidth, 165) + Theme.control(63)
                height: Theme.control(33)
                radius: 7
                color: Theme.accentBg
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
                    objectName: "removeComposerAttachment"
                    anchors.right: parent.right
                    anchors.verticalCenter: parent.verticalCenter
                    width: Theme.control(27)
                    height: Theme.control(27)
                    quiet: true
                    glyph: "x"
                    Accessible.name: I18n.language === "en" ? "Remove attachment" : "移除附件"
                    onClicked: root.removeRequested(chip.modelData.id)
                }
            }
        }
    }
}
