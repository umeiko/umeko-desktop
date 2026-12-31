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
                readonly property bool session: modelData.kind === "session"
                readonly property bool unavailable: !!modelData.unavailable
                readonly property string warning: unavailable
                    ? I18n.t(modelData.uploadError || "草稿附件不可用，请移除或重新添加") : ""
                Accessible.name: modelData.name + (warning ? " · " + warning : "")
                readonly property bool uploading: !!chip.modelData.uploading
                readonly property string folder: terminal ? modelData.initialFolder || "" : ""
                readonly property bool databaseTable: !!backend.database && !!backend.database.sessionEnabled && !terminal && modelData.kind === "file" && /\.(xlsx|xls|csv)$/i.test(String(modelData.name || modelData.path || ""))
                readonly property bool documentEnabled: !!backend.database?.installed && !!backend.database?.sessionEnabled && !!backend.database?.supportsDocuments
                // A staged reference must remain switchable to an ordinary file
                // after disabling the database or changing engine versions.
                readonly property bool databaseDocument: (documentEnabled || !!modelData.databaseSource || modelData.databaseUsage === "turn_ref" || modelData.databaseUsage === "library") && modelData.kind === "file" && /\.(docx|md|txt|pdf)$/i.test(String(modelData.name || modelData.path || ""))
                readonly property bool databaseAttachable: databaseTable || databaseDocument
                readonly property string usage: databaseAttachable
                    ? (modelData.databaseUsage || (databaseTable ? "database" : "ordinary")) : "ordinary"
                readonly property bool indexed: usage !== "ordinary"
                readonly property real markerWidth: databaseAttachable ? Theme.control(indexed ? 28 : 22) : 0
                readonly property bool canPreview: session ? typeof root.Window.window?.openAttachedSession === "function"
                    : !terminal && !!(modelData.localPath || (!uploading && modelData.path))
                      && typeof root.Window.window?.previewDraftAttachment === "function"
                readonly property string audioKey: "draft:" + modelData.id
                readonly property bool playing: canPreview && typeof chatboxAudio !== "undefined" && !!chatboxAudio
                    && chatboxAudio.activeKey === audioKey && chatboxAudio.playing
                Component.onDestruction: if (typeof chatboxAudio !== "undefined" && chatboxAudio) chatboxAudio.deactivate(audioKey)
                readonly property string usageHint: {
                    if (modelData.indexing) return I18n.t("索引中…")
                    if (usage === "existing") return I18n.t("使用资料库中的文档")
                    if (usage === "turn_ref") return I18n.t("仅在本次数据库问答中临时参考，不会写入长期资料库")
                    if (usage === "library") return I18n.t("发送时将加入当前会话的数据库资料库并建立索引")
                    if (usage === "database") return I18n.t("将由数据库引擎建立索引并查询，点击可切换为普通附件")
                    return I18n.t("点击选择附件用途")
                }
                readonly property real nameWidth: Math.min(attachmentName.implicitWidth, terminal ? Theme.control(116) : 165)
                readonly property real folderWidth: folder ? Math.min(folderText.implicitWidth, Theme.control(112)) + Theme.control(33) : 0
                readonly property real available: Math.max(0, width - Theme.control(63) - markerWidth)
                readonly property bool showFolder: !!folder && attachmentFlow.width >= Theme.control(150)
                objectName: terminal ? "terminalAttachment" : ""
                width: Math.min(attachmentFlow.width, nameWidth + (showFolder ? folderWidth : 0)
                                + markerWidth + Theme.control(63))
                height: root.chipHeight
                radius: terminal ? 10 : 7
                color: terminal ? (Theme.dark ? Theme.accentBg : Theme.bg) : Theme.accentBg
                border.width: unavailable ? 2 : 1
                border.color: unavailable ? Theme.danger : terminal ? Theme.line : playing || previewButton.hovered ? Qt.alpha(Theme.accent, 0.45) : "transparent"
                opacity: uploading ? 0.65 : 1
                HoverHandler { id: attachmentHover }
                HoverTip {
                    active: !chip.canPreview && attachmentHover.hovered && !removeButton.hovered
                        && (chip.unavailable || ((chip.terminal || attachmentName.truncated) && !chip.databaseAttachable))
                    heading: chip.terminal ? I18n.t("终端") + " · " + chip.modelData.name : ""
                    text: chip.warning || (chip.folder ? I18n.t("启动目录") + " · " + chip.folder : chip.modelData.name)
                }
                FileArtwork {
                    x: Theme.control(8)
                    anchors.verticalCenter: parent.verticalCenter
                    fileName: chip.modelData.path || chip.modelData.name || ""
                    kind: chip.modelData.kind || ""
                    width: Theme.icon(18); height: width
                }
                Text {
                    id: attachmentName
                    x: Theme.control(31)
                    anchors.verticalCenter: parent.verticalCenter
                    width: Math.min(chip.nameWidth, chip.showFolder ? Math.max(chip.available - chip.folderWidth, chip.available * 0.46) : chip.available)
                    text: chip.unavailable ? "⚠ " + chip.modelData.name
                          : chip.modelData.uploadError ? I18n.t("上传失败，发送时重试") + " · " + chip.modelData.name
                          : chip.modelData.indexing ? chip.modelData.name + " · " + I18n.t("索引中…")
                          : chip.uploading ? chip.modelData.name + " · " + I18n.t("上传中…") : chip.modelData.name
                    textFormat: Text.PlainText
                    elide: Text.ElideMiddle
                    color: chip.unavailable || chip.modelData.uploadError ? Theme.danger : Theme.ink
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(chip.terminal ? 12 : 10, visible)
                    font.weight: chip.terminal ? Font.DemiBold : Font.Normal
                }
                AbstractButton {
                    id: previewButton
                    objectName: "previewComposerAttachment"
                    visible: chip.canPreview
                    anchors { left: parent.left; right: usageButton.left; top: parent.top; bottom: parent.bottom }
                    hoverEnabled: true
                    Accessible.name: (chip.session ? I18n.t("打开原会话") : I18n.t("预览附件")) + " · " + chip.Accessible.name
                    background: Rectangle {
                        color: "transparent"; radius: chip.radius
                        border.color: previewButton.visualFocus ? Theme.accent : "transparent"
                    }
                    HoverHandler { cursorShape: Qt.PointingHandCursor }
                    HoverTip {
                        active: previewButton.hovered && !databaseUsageMenu.visible
                        heading: attachmentName.truncated ? chip.modelData.name : ""
                        text: chip.session ? I18n.t("打开原会话") : chip.warning || (chip.playing ? I18n.t("暂停") : I18n.t("点击预览附件"))
                    }
                    onClicked: {
                        if (chip.session) root.Window.window.openAttachedSession(chip.modelData)
                        else root.Window.window.previewDraftAttachment(chip.modelData)
                    }
                    TapHandler {
                        enabled: chip.databaseAttachable && usageButton.enabled
                        acceptedButtons: Qt.RightButton
                        onTapped: usageButton.openMenu()
                    }
                }
                // The file, database action and remove button have separate hit targets.
                AbstractButton {
                    id: usageButton
                    objectName: "databaseAttachmentUsageButton"
                    visible: chip.databaseAttachable
                    enabled: !chip.modelData.indexing
                    anchors { right: removeButton.left; top: parent.top; bottom: parent.bottom }
                    width: chip.markerWidth
                    hoverEnabled: true
                    Accessible.name: chip.modelData.name + " · " + chip.usageHint
                    StyledIcon {
                        objectName: "databaseAttachmentIcon"
                        visible: chip.indexed
                        assetName: visible ? "file-database" : ""
                        tint: Theme.accent
                        anchors.centerIn: parent
                        width: Theme.icon(16); height: width
                    }
                    Glyph {
                        visible: !chip.indexed
                        name: "chevron-down"; color: Theme.muted
                        anchors.centerIn: parent; width: Theme.icon(13); height: width
                    }
                    background: Rectangle {
                        color: "transparent"
                        radius: chip.radius
                        border.color: usageButton.visualFocus ? Theme.accent : "transparent"
                    }
                    HoverHandler { cursorShape: Qt.PointingHandCursor }
                    HoverTip {
                        active: usageButton.hovered && !databaseUsageMenu.visible
                        heading: attachmentName.truncated ? chip.modelData.name : ""
                        text: chip.usageHint
                    }
                    function openMenu() {
                        databaseUsageMenu.openAt(mapToItem(databaseUsageMenu.parent, 0, height))
                    }
                    onClicked: openMenu()
                    TapHandler { acceptedButtons: Qt.RightButton; onTapped: usageButton.openMenu() }
                }
                FloatingMenu {
                    id: databaseUsageMenu
                    objectName: "databaseAttachmentUsageMenu"
                    ContextAction {
                        objectName: "useDatabaseAttachment"
                        text: I18n.t("使用数据库分析")
                        visible: chip.databaseTable
                        checkable: true
                        autoExclusive: true
                        checked: chip.usage === "database"
                        onTriggered: if (chip.usage !== "database") backend.setAttachmentDatabaseUsage(chip.modelData.id, "database")
                    }
                    ContextAction {
                        objectName: "useOrdinaryAttachment"
                        text: I18n.t("作为普通附件")
                        checkable: true
                        autoExclusive: true
                        checked: chip.usage === "ordinary"
                        onTriggered: if (chip.usage !== "ordinary") backend.setAttachmentDatabaseUsage(chip.modelData.id, "ordinary")
                    }
                    ContextAction {
                        objectName: "useExistingDocumentAttachment"
                        text: I18n.t("使用资料库中的文档")
                        visible: chip.databaseDocument && !!chip.modelData.databaseSource
                        checkable: true
                        autoExclusive: true
                        checked: chip.usage === "existing"
                        enabled: chip.documentEnabled
                        onTriggered: if (chip.usage !== "existing") backend.setAttachmentDatabaseUsage(chip.modelData.id, "existing")
                    }
                    ContextAction {
                        objectName: "useTurnReferenceAttachment"
                        text: I18n.t("仅本次查询参考")
                        visible: chip.databaseDocument
                        checkable: true
                        autoExclusive: true
                        checked: chip.usage === "turn_ref"
                        enabled: chip.documentEnabled && !backend.database.engineVersionMismatch
                        onTriggered: if (chip.usage !== "turn_ref") backend.setAttachmentDatabaseUsage(chip.modelData.id, "turn_ref")
                    }
                    ContextAction {
                        objectName: "useLibraryDocumentAttachment"
                        text: I18n.t("加入数据库资料库")
                        visible: chip.databaseDocument
                        checkable: true
                        autoExclusive: true
                        checked: chip.usage === "library"
                        enabled: chip.documentEnabled && !backend.database.engineVersionMismatch
                        onTriggered: if (chip.usage !== "library") backend.setAttachmentDatabaseUsage(chip.modelData.id, "library")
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
