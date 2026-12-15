import QtQuick
import QtQuick.Window
import Umeko.Text 1.0

Item {
    id: root
    property string text: ""
    property bool scheduledWake: false
    property var origin: null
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
    implicitWidth: Math.max(wakeLabel.visible ? wakeLabel.implicitWidth : 0, foldable ? Theme.control(112) : 0,
        Math.ceil(textMeasure.advanceWidth) + attachmentMeasure.implicitWidth + Math.max(0, attachments.length - (text.length ? 0 : 1)) * 6 + 1)
    implicitHeight: content.y + content.implicitHeight + (foldable ? toggle.height + 4 : 0)
    Text {
        id: wakeLabel
        objectName: (root.scheduledWake ? "scheduledWakeLabel_" : "messageOrigin_") + root.messageIndex
        visible: root.scheduledWake || !!root.origin
        width: root.width
        textFormat: Text.PlainText
        text: {
            if (root.scheduledWake) return I18n.t("由定时任务唤醒")
            if (!root.origin) return ""
            const kind = root.origin.kind
            const label = kind === "group" ? I18n.t("来自群聊")
                : kind === "agent" ? I18n.t("来自全局智能体") : I18n.t("来自会话")
            const sender = root.origin.name || root.origin.id || ""
            return sender ? label + " · " + sender : label
        }
        maximumLineCount: 2
        elide: Text.ElideRight
        HoverHandler { id: senderHover; enabled: !!root.origin }
        HoverTip {
            active: senderHover.hovered
            heading: root.origin ? root.origin.name || "" : ""
            text: root.origin ? root.origin.id || "" : ""
        }
        color: Theme.accent
        font.family: Theme.fontFamily
        font.pixelSize: Theme.font(11, visible, root.selectionController)
        font.weight: Font.DemiBold
        wrapMode: Text.Wrap
    }
    TextMetrics { id: textMeasure; font: prose.font; text: root.text.slice(0,512).split("\n").reduce((a,b) => a.length > b.length ? a : b, "") }
    Row {
        id: attachmentMeasure; visible: false
        Repeater {
            model: root.attachments
            Item {
                required property var modelData
                width: Math.ceil(measure.advanceWidth) + Theme.control(34); height: 1
                TextMetrics { id: measure; font.pixelSize: Theme.font(12, root.visible, root.selectionController); text: root.attachmentLabel(modelData) }
            }
        }
    }
    Flow {
        id: content; y: wakeLabel.visible ? wakeLabel.height + 4 : 0; width: root.width; spacing: 6
        SelectableText {
            id: prose; visible: root.text.length > 0
            width: Math.min(root.width, Math.max(1, Math.ceil(textMeasure.advanceWidth) + 1))
            text: root.expanded ? root.text : root.summary; color: Theme.ink; textFormat: TextEdit.PlainText
            font.pixelSize: Theme.font(13, visible, root.selectionController); wrapMode: TextEdit.Wrap; topPadding: 3; bottomPadding: 3
            TextSpacing { document: prose.textDocument; factor: Theme.proseLineHeight }
            selectionController: root.selectionController; messageIndex: root.messageIndex; blockIndex: 0
        }
        Repeater {
            model: root.attachments
            Rectangle {
                id: attachment
                required property var modelData
                required property int index
                readonly property bool terminal: modelData.kind === "terminal"
                objectName: "userAttachment_" + root.messageIndex + "_" + index
                width: Math.min(root.width, Math.ceil(nameMeasure.advanceWidth) + Theme.control(34))
                height: Math.max(26, filename.contentHeight + 8)
                radius: terminal ? 8 : 5
                color: terminal ? Theme.surface : attachmentHit.interactionHovered ? Theme.hover : Theme.accentBg
                border.color: Theme.line
                TextMetrics { id: nameMeasure; font: filename.font; text: root.attachmentLabel(modelData) }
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
                    Accessible.description: attachment.terminal ? I18n.t("终端") : modelData.path
                }
                ChatHitArea {
                    enabled: !attachment.terminal
                    id: attachmentHit; objectName: "openUserAttachment_" + root.messageIndex + "_" + attachment.index
                    anchors.fill: parent; selectionController: root.selectionController; acceptedButtons: Qt.LeftButton | Qt.RightButton
                    onClicked: mouse => { if (mouse.button === Qt.RightButton) fileMenu.popup(mouse.x, mouse.y); else if (root.Window.window) root.Window.window.previewChatImage(attachment.modelData) }
                }
                MediaContextMenu { id: fileMenu; item: attachment.modelData; itemKey: "user_" + root.messageIndex + "_" + attachment.index; chatWindow: root.Window.window }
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
