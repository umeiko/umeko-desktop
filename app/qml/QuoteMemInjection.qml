import QtQuick
import QtQuick.Layouts

Rectangle {
    id: root
    required property string memoryKey
    required property int messageIndex
    required property var selectionController
    signal toggling()
    readonly property string original: backend.quoteMem.injection(memoryKey)
    readonly property string preview: backend.quoteMem.injectionPreview(memoryKey)
    property bool showOriginal: false
    onMemoryKeyChanged: showOriginal = false
    radius: Theme.control(10)
    color: Theme.surface
    border.color: Theme.line
    implicitHeight: memoryText.y + memoryText.implicitHeight + Theme.control(13)

    RowLayout {
        id: header
        x: Theme.control(14)
        y: Theme.control(8)
        width: parent.width - x - Theme.control(8)
        spacing: Theme.control(6)
        Text {
            Layout.fillWidth: true
            font.family: Theme.fontFamily
            font.pixelSize: Theme.font(12, visible, root.selectionController)
            font.weight: Font.DemiBold
            color: Theme.accent
            elide: Text.ElideRight
            text: I18n.t("本轮注入的记忆")
        }
        ActionButton {
            objectName: "quoteMemOriginal_" + root.messageIndex
            visible: root.preview !== root.original
            selectionController: root.selectionController
            text: root.showOriginal ? I18n.t("只看记忆") : I18n.t("查看注入原文")
            textColor: interactionHovered ? Theme.accent : Theme.muted
            Layout.preferredHeight: Theme.control(24)
            quiet: true
            onClicked: root.showOriginal = !root.showOriginal
        }
        ActionButton {
            objectName: "quoteMemCollapse_" + root.messageIndex
            selectionController: root.selectionController
            glyph: "chevron-up"
            Layout.preferredWidth: Theme.control(24)
            Layout.preferredHeight: Theme.control(24)
            quiet: true
            hint: I18n.t("收起本轮记忆")
            Accessible.name: hint
            onClicked: root.toggling()
        }
    }
    // Plain text, independently selectable. Do not register this as chat text.
    TextEdit {
        id: memoryText
        objectName: "quoteMemContext_" + root.messageIndex
        x: header.x
        y: header.y + header.height + Theme.control(6)
        width: parent.width - 2 * x
        font.family: Theme.fontFamily
        font.pixelSize: Theme.font(13, visible, root.selectionController)
        color: Theme.ink
        selectionColor: Theme.selectionBg
        selectedTextColor: Theme.selectionText
        readOnly: true
        selectByMouse: true
        textFormat: TextEdit.PlainText
        wrapMode: TextEdit.Wrap
        text: root.showOriginal ? root.original : root.preview
    }
}
