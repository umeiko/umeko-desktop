import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// Readable body of a confirm request; see approval-view.js for the parsing.
ColumnLayout {
    id: root
    property var view: ({})
    spacing: 14

    Repeater {
        model: root.view.sections || []
        delegate: ColumnLayout {
            id: section
            required property var modelData
            required property int index
            objectName: "approvalSection_" + index
            Layout.fillWidth: true; spacing: 6
            Text {
                visible: !!section.modelData.label
                text: I18n.t(section.modelData.label || "")
                color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11, visible)
            }
            TextArea {
                objectName: "approvalSectionText_" + section.index
                Layout.fillWidth: true
                text: section.modelData.text
                readOnly: true; selectByMouse: true; wrapMode: TextArea.Wrap
                textFormat: TextEdit.PlainText
                color: Theme.ink
                font.family: section.modelData.mono ? "Consolas" : Theme.fontFamily
                font.pixelSize: Theme.font(section.modelData.mono ? 12 : 13, visible)
                padding: section.modelData.mono ? 12 : 0
                leftPadding: padding; rightPadding: padding; topPadding: padding; bottomPadding: padding
                background: Rectangle { visible: section.modelData.mono; color: Theme.bg; radius: 7; border.color: Theme.line }
            }
        }
    }
}
