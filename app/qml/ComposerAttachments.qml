import QtQuick

Flickable {
    id: root
    required property var items
    signal removeRequested(string id)
    implicitHeight: Theme.control(36)
    contentWidth: attachmentRow.width
    contentHeight: height
    clip: true

    Row {
        id: attachmentRow
        spacing: 7
        Repeater {
            model: root.items
            delegate: Rectangle {
                id: chip
                required property var modelData
                readonly property bool terminal: modelData.kind === "terminal"
                readonly property bool uploading: !!chip.modelData.uploading
                readonly property string folder: terminal ? modelData.initialFolder || "" : ""
                readonly property real nameWidth: Math.min(attachmentName.implicitWidth, terminal ? Theme.control(116) : 165)
                readonly property real folderWidth: folder ? Math.min(folderText.implicitWidth, Theme.control(112)) + Theme.control(33) : 0
                readonly property real available: Math.max(0, width - Theme.control(63))
                readonly property bool showFolder: !!folder && root.width >= Theme.control(150)
                objectName: terminal ? "terminalAttachment" : ""
                width: terminal ? Math.min(root.width, nameWidth + (showFolder ? folderWidth : 0) + Theme.control(63)) : nameWidth + Theme.control(63)
                height: Theme.control(33)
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
                    Accessible.name: chip.terminal ? hint : I18n.language === "en" ? "Remove attachment" : "移除附件"
                    onClicked: root.removeRequested(chip.modelData.id)
                }
            }
        }
    }
}
