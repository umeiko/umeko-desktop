import QtQuick
import QtQuick.Window
import Umeko.Text 1.0

Item {
    id: root
    property string text: ""
    property bool expanded: false
    signal togglingText()
    onTextChanged: expanded = false
    readonly property string summary: {
        // Bound the work even when opening an old conversation with a huge paste.
        const lines = text.slice(0, 512).split("\n")
        if (text.length <= 512 && lines.length <= 8) return text
        return lines.slice(0, 5).join("\n").slice(0, 240).replace(/[\uD800-\uDBFF]$/, "").replace(/\s+$/, "") + "…"
    }
    readonly property bool foldable: summary !== text
    property var attachments: []
    function attachmentLabel(item) {
        if (item.kind !== "terminal") return item.name
        return item.name + (item.initialFolder ? " · " + item.initialFolder : "")
    }
    property var selectionController: null
    property int messageIndex: -1
    implicitWidth: Math.max(foldable ? Theme.control(112) : 0,
        Math.ceil(textMeasure.advanceWidth) + attachmentWidths.reduce((sum, width) => sum + width, 0) + Math.max(0, attachments.length - (text.length ? 0 : 1)) * 6 + 1)
    implicitHeight: content.y + content.implicitHeight + (foldable ? toggle.height + 4 : 0)
    TextMetrics { id: textMeasure; font: prose.font; text: root.text.slice(0,512).split("\n").reduce((a,b) => a.length > b.length ? a : b, "") }
    // A hidden Row reports zero width until polish, making chips wrap for one frame.
    // Use the same label measurements for both the bubble and the actual chips.
    FontMetrics { id: labelMetrics; font.pixelSize: Theme.font(12, root.visible, root.selectionController) }
    readonly property var attachmentWidths: attachments.map(item =>
        Math.ceil(labelMetrics.advanceWidth(root.attachmentLabel(item))) + Theme.control(34))
    Flow {
        id: content; width: root.width; spacing: 6
        SelectableText {
            id: prose; visible: root.text.length > 0
            width: Math.min(root.width, Math.max(1, Math.ceil(textMeasure.advanceWidth) + 1))
            text: root.expanded ? root.text : root.summary; color: Theme.ink; textFormat: TextEdit.PlainText
            font.pixelSize: Theme.font(13, visible, root.selectionController); wrapMode: TextEdit.Wrap; topPadding: 3; bottomPadding: 3
            readonly property QtObject spacingHelper: editorHelper("TextSpacing", {factor: () => Theme.proseLineHeight})
            selectionController: root.selectionController; messageIndex: root.messageIndex; blockIndex: 0
        }
        Repeater {
            model: root.attachments
            Rectangle {
                id: attachment
                required property var modelData
                required property int index
                readonly property bool terminal: modelData.kind === "terminal"
                readonly property bool session: modelData.kind === "session"
                objectName: "userAttachment_" + root.messageIndex + "_" + index
                width: Math.min(root.width, root.attachmentWidths[index] || 0)
                height: Math.max(26, filename.contentHeight + 8)
                radius: terminal ? 8 : 5
                color: terminal ? Theme.surface : attachmentHit.interactionHovered ? Theme.hover : Theme.accentBg
                border.color: Theme.line
                FileArtwork {
                    x: 5; anchors.verticalCenter: parent.verticalCenter
                    width: Theme.icon(16); height: width
                    fileName: attachment.modelData.path || attachment.modelData.name || ""
                    kind: attachment.modelData.kind || ""
                }
                SelectableText {
                    id: filename; objectName: "userAttachmentName_" + root.messageIndex + "_" + index
                    x: 9 + Theme.icon(16); y: 4; width: parent.width - x - 7
                    text: root.attachmentLabel(modelData); textFormat: TextEdit.PlainText; font.pixelSize: Theme.font(12, visible, root.selectionController)
                    color: Theme.ink; wrapMode: TextEdit.WrapAnywhere
                    selectionController: root.selectionController; messageIndex: root.messageIndex; blockIndex: 10000 + index
                    Accessible.description: attachment.session ? I18n.t("打开原会话") : attachment.terminal ? I18n.t("终端") : modelData.path
                }
                ChatHitArea {
                    enabled: !attachment.terminal
                    id: attachmentHit; objectName: "openUserAttachment_" + root.messageIndex + "_" + attachment.index
                    anchors.fill: parent; selectionController: root.selectionController; acceptedButtons: Qt.LeftButton | Qt.RightButton
                    activeFocusOnTab: enabled
                    HoverTip {
                        active: attachment.session && attachmentHit.interactionHovered
                        text: I18n.t("打开原会话")
                    }
                    function openMenu(x, y) {
                        if (attachment.session) return
                        fileMenu.active = true
                        fileMenu.item.popup(x, y)
                    }
                    onClicked: mouse => {
                        if (mouse.button === Qt.RightButton) openMenu(mouse.x, mouse.y)
                        else if (attachment.session) root.Window.window?.openAttachedSession(attachment.modelData)
                        else if (root.Window.window) root.Window.window.previewChatImage(attachment.modelData)
                    }
                    Keys.onMenuPressed: openMenu(12, height)
                    Keys.onPressed: event => {
                        if (attachment.session && (event.key === Qt.Key_Return || event.key === Qt.Key_Enter || event.key === Qt.Key_Space)) {
                            event.accepted = true
                            root.Window.window?.openAttachedSession(attachment.modelData)
                        } else if (event.key === Qt.Key_F10 && event.modifiers & Qt.ShiftModifier) {
                            openMenu(12, height)
                            event.accepted = true
                        }
                    }
                }
                Loader {
                    id: fileMenu
                    active: false
                    sourceComponent: MediaContextMenu {
                        parent: attachment
                        // Cached panes are disabled before they disappear. The popup
                        // lives in the window overlay and can outlive that switch.
                        readonly property bool targetActive: attachment.enabled && attachment.visible
                        onTargetActiveChanged: if (!targetActive) close()
                        item: attachment.modelData
                        itemKey: "user_" + root.messageIndex + "_" + attachment.index
                        chatWindow: root.Window.window
                    }
                }
            }
        }
    }
    Loader {
        id: toggle
        active: root.foldable
        y: content.y + content.implicitHeight + 4
        height: Theme.control(26)
        sourceComponent: ActionButton {
            objectName: "toggleUserText_" + root.messageIndex
            width: Math.min(root.width, implicitWidth)
            quiet: true; textColor: Theme.accent
            selectionController: root.selectionController
            text: root.expanded ? I18n.t("收起全文") : I18n.t("展开全文")
            onClicked: {
                root.togglingText()
                root.expanded = !root.expanded
            }
        }
    }
}
