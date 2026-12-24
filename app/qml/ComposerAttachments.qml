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
    // At least one row: the Flow measures its chips only on the next frame, and a row that
    // starts collapsed makes the composer jump under the pointer.
    readonly property real rowsHeight: Math.min(Math.max(chipHeight, attachmentFlow.implicitHeight), maxRows * chipHeight + (maxRows - 1) * rowGap)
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
        onPressedChanged: if (pressed) root.followNewest = false
    }

    Flow {
        id: attachmentFlow
        // Always leave room for the scroll bar, so the width does not depend on
        // whether the chips overflow (which depends on the width).
        width: Math.max(0, root.width - 12)
        spacing: root.rowGap
        Repeater {
            model: root.items
            delegate: Rectangle {
                id: chip
                required property var modelData
                readonly property bool terminal: modelData.kind === "terminal"
                readonly property bool uploading: !!chip.modelData.uploading
                readonly property string folder: terminal ? modelData.initialFolder || "" : ""
                readonly property bool databaseTable: !!backend.database && !!backend.database.sessionEnabled && !terminal && modelData.kind === "file" && /\.(xlsx|xls|csv)$/i.test(String(modelData.name || modelData.path || ""))
                readonly property bool ordinaryDatabaseTable: databaseTable && modelData.databaseUsage === "ordinary"
                readonly property real usagePillWidth: databaseTable ? (ordinaryDatabaseTable ? Theme.control(74) : Theme.control(56)) : 0
                readonly property real nameWidth: Math.min(attachmentName.implicitWidth, terminal ? Theme.control(116) : 165)
                readonly property real folderWidth: folder ? Math.min(folderText.implicitWidth, Theme.control(112)) + Theme.control(33) : 0
                readonly property real available: Math.max(0, width - Theme.control(63) - usagePillWidth - (databaseTable ? Theme.control(6) : 0))
                readonly property bool showFolder: !!folder && attachmentFlow.width >= Theme.control(150)
                objectName: terminal ? "terminalAttachment" : ""
                width: terminal ? Math.min(attachmentFlow.width, nameWidth + (showFolder ? folderWidth : 0) + Theme.control(63)) : nameWidth + usagePillWidth + (databaseTable ? Theme.control(6) : 0) + Theme.control(63)
                height: root.chipHeight
                radius: terminal ? 10 : 7
                color: terminal ? (Theme.dark ? Theme.accentBg : Theme.bg) : Theme.accentBg
                border.color: terminal ? Theme.line : "transparent"
                opacity: uploading ? 0.65 : 1
                HoverHandler { id: attachmentHover }
                HoverTip {
                    active: chip.terminal && attachmentHover.hovered && !removeButton.hovered
                    heading: I18n.t("终端") + " · " + chip.modelData.name
                    text: chip.folder ? I18n.t("启动目录") + " · " + chip.folder : chip.modelData.name
                }
                FileArtwork {
                    x: Theme.control(8)
                    anchors.verticalCenter: parent.verticalCenter
                    fileName: chip.modelData.path || chip.modelData.name || ""
                    kind: chip.modelData.kind || ""
                    width: Theme.icon(chip.terminal ? 19 : 18); height: width
                }
                Text {
                    id: attachmentName
                    x: Theme.control(31)
                    anchors.verticalCenter: parent.verticalCenter
                    width: Math.min(chip.nameWidth, chip.showFolder ? Math.max(chip.available - chip.folderWidth, chip.available * 0.46) : chip.available)
                    text: chip.uploading ? chip.modelData.name + " · " + I18n.t("上传中…") : chip.modelData.name
                    textFormat: Text.PlainText
                    elide: Text.ElideMiddle
                    color: Theme.ink
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(chip.terminal ? 12 : 10, visible)
                    font.weight: chip.terminal ? Font.DemiBold : Font.Normal
                }
                Rectangle {
                    id: databaseUsagePill
                    objectName: "databaseAttachmentUsagePill"
                    visible: chip.databaseTable
                    x: attachmentName.x + attachmentName.width + Theme.control(6)
                    anchors.verticalCenter: parent.verticalCenter
                    width: chip.usagePillWidth
                    height: Theme.control(22)
                    radius: height / 2
                    color: chip.ordinaryDatabaseTable ? Theme.bg : Theme.accentBg
                    border.color: chip.ordinaryDatabaseTable ? Theme.line : Theme.accent
                    Accessible.role: Accessible.Button
                    Accessible.name: I18n.t(chip.ordinaryDatabaseTable ? "普通附件" : "数据库")
                    HoverHandler { id: databaseUsageHover; cursorShape: Qt.PointingHandCursor }
                    Text {
                        anchors.fill: parent
                        anchors.leftMargin: Theme.control(5)
                        anchors.rightMargin: Theme.control(5)
                        text: I18n.t(chip.ordinaryDatabaseTable ? "普通附件" : "数据库")
                        color: chip.ordinaryDatabaseTable ? Theme.muted : Theme.accent
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.font(9, visible)
                        horizontalAlignment: Text.AlignHCenter
                        verticalAlignment: Text.AlignVCenter
                        elide: Text.ElideRight
                    }
                    HoverTip {
                        active: databaseUsageHover.hovered
                        text: I18n.t(chip.ordinaryDatabaseTable ? "已设为普通附件，点击可切回数据库分析" : "将由数据库引擎建立索引并查询，点击可切换为普通附件")
                    }
                    MouseArea {
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: databaseUsageMenu.openAt(databaseUsagePill.mapToItem(databaseUsageMenu.parent, 0, databaseUsagePill.height))
                    }
                }
                FloatingMenu {
                    id: databaseUsageMenu
                    objectName: "databaseAttachmentUsageMenu"
                    ContextAction {
                        objectName: "useDatabaseAttachment"
                        text: I18n.t("使用数据库分析")
                        enabled: chip.databaseTable && chip.ordinaryDatabaseTable
                        onTriggered: backend.setAttachmentDatabaseUsage(chip.modelData.id, "database")
                    }
                    ContextAction {
                        objectName: "useOrdinaryAttachment"
                        text: I18n.t("作为普通附件")
                        enabled: chip.databaseTable && !chip.ordinaryDatabaseTable
                        onTriggered: backend.setAttachmentDatabaseUsage(chip.modelData.id, "ordinary")
                    }
                }
                Row {
                    visible: chip.showFolder
                    x: attachmentName.x + attachmentName.width + Theme.control(8)
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: Theme.control(5)
                    Rectangle { width: 1; height: Theme.control(13); color: Theme.line; anchors.verticalCenter: parent.verticalCenter }
                    Glyph { name: "folder"; width: Theme.icon(13); height: width; anchors.verticalCenter: parent.verticalCenter }
                    Text {
                        id: folderText
                        anchors.verticalCenter: parent.verticalCenter
                        width: Math.max(0, chip.available - attachmentName.width - Theme.control(33))
                        text: chip.folder; textFormat: Text.PlainText; elide: Text.ElideMiddle
                        font.family: Theme.fontFamily; font.pixelSize: Theme.font(11, visible)
                        color: Theme.muted
                    }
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
                    hint: chip.terminal ? I18n.t("移除本条消息的终端引用") : ""
                    Accessible.name: chip.terminal ? hint : (I18n.language === "en" ? "Remove attachment " : "移除附件 ") + chip.modelData.name
                    onClicked: root.removeRequested(chip.modelData.id)
                }
            }
        }
    }
}
