import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// Approval data is untrusted. Keep the full, selectable input as plain text.
ColumnLayout {
    id: root
    property var sections: []
    spacing: 14

    Repeater {
        model: root.sections
        delegate: Rectangle {
            id: section
            required property var modelData
            required property int index
            readonly property bool mono: modelData.mono === true
            objectName: "approvalSection_" + index
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            implicitHeight: body.implicitHeight + (mono ? 22 : 0)
            color: mono ? Theme.sidebar : "transparent"
            border.color: mono ? Theme.line : "transparent"
            radius: 10
            ColumnLayout {
                id: body
                anchors.left: parent.left; anchors.right: parent.right
                anchors.margins: section.mono ? 14 : 0
                anchors.verticalCenter: parent.verticalCenter
                spacing: 5
                RowLayout {
                    Layout.fillWidth: true
                    visible: section.mono
                    spacing: 7
                    Glyph {
                        name: /命令|command/i.test(section.modelData.label || "") ? "terminal" : "code"
                        width: Theme.icon(16); height: width
                    }
                    Text {
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        text: I18n.t(section.modelData.label || "")
                        textFormat: Text.PlainText
                        wrapMode: Text.Wrap
                        color: Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.font(12, visible)
                        font.weight: Font.Medium
                    }
                    ActionButton {
                        objectName: "copyApprovalSection_" + section.index
                        glyph: copied.running ? "check" : "copy"; quiet: true
                        implicitWidth: Theme.control(26); implicitHeight: implicitWidth
                        hint: I18n.t(copied.running ? "已复制" : "复制")
                        Accessible.name: hint + " " + I18n.t(section.modelData.label || "")
                        onClicked: { backend.copy(section.modelData.text); copied.restart() }
                        Timer { id: copied; interval: 1400 }
                    }
                }
                TextArea {
                    objectName: "approvalSectionText_" + section.index
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    text: section.modelData.text
                    readOnly: true; selectByMouse: true; wrapMode: TextArea.Wrap
                    textFormat: TextEdit.PlainText
                    color: Theme.ink; selectionColor: Theme.selectionBg; selectedTextColor: Theme.selectionText
                    font.family: section.mono ? Theme.monoFont : Theme.fontFamily
                    font.pixelSize: Theme.font(14, visible)
                    padding: 0
                    background: null
                }
            }
        }
    }
}
