import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

FocusScope {
    id: root
    required property var editor
    readonly property var state: editor.state
    readonly property bool inputFocused: activeFocus
    signal previewRequested()
    signal discardRequested()
    Shortcut {
        sequence: "Ctrl+S"
        enabled: root.inputFocused && !edit.inputMethodComposing
        onActivated: root.editor.save()
    }

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 12
        spacing: 8

        ScrollView {
            Layout.fillWidth: true
            Layout.fillHeight: true
            contentWidth: availableWidth
            clip: true
            background: Rectangle { radius: 8; color: Theme.bg; border.color: edit.activeFocus ? Theme.accent : Theme.line }

            TextArea {
                id: edit
                objectName: "documentEditInput"
                property bool initialized: false
                font.family: Theme.fontFamily
                font.pixelSize: Theme.font(13, visible)
                color: Theme.ink
                padding: 12
                selectByMouse: true
                wrapMode: TextEdit.Wrap
                textFormat: TextEdit.PlainText
                readOnly: root.state.busy
                background: null
                Accessible.name: backend.language === "en" ? "Edit document contents" : "编辑成果正文"
                Component.onCompleted: {
                    text = root.editor.text()
                    initialized = true
                    forceActiveFocus()
                }
                onTextChanged: if (initialized) root.editor.changeText(text)
            }
        }

        Text {
            objectName: "documentEditStatus"
            Layout.fillWidth: true
            text: root.state.error ? root.editor.errorText(root.state.error, backend.language)
                : root.state.busy ? (backend.language === "en" ? "Saving…" : "正在保存…")
                : root.state.dirty ? (backend.language === "en" ? "Unsaved changes" : "有未保存的修改")
                : root.state.saved ? (backend.language === "en" ? "Saved" : "已保存") : ""
            visible: !!text
            wrapMode: Text.Wrap
            textFormat: Text.PlainText
            color: root.state.error ? Theme.danger : Theme.muted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.font(11, visible)
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: 5
            ActionButton {
                objectName: "cancelDocumentEditButton"
                text: backend.language === "en" ? "Preview" : "返回预览"
                quiet: true
                enabled: !root.state.busy
                height: Theme.control(31)
                onClicked: root.previewRequested()
            }
            Item { Layout.fillWidth: true }
            ActionButton {
                objectName: "discardDocumentEditButton"
                text: backend.language === "en" ? "Discard" : "放弃修改"
                quiet: true
                visible: root.state.dirty
                enabled: !root.state.busy
                height: Theme.control(31)
                onClicked: confirmDiscard.open()
            }
            ActionButton {
                objectName: "saveDocumentEditButton"
                text: I18n.t("保存")
                primary: true
                enabled: root.state.dirty && !root.state.busy
                height: Theme.control(31)
                hint: text + " · Ctrl+S"
                onClicked: root.editor.save()
            }
        }
    }

    Dialog {
        id: confirmDiscard
        objectName: "confirmDiscardDocumentEdit"
        parent: Overlay.overlay
        anchors.centerIn: parent
        modal: true
        title: backend.language === "en" ? "Discard this draft?" : "放弃这次修改？"
        footer: DialogButtonBox {
            ActionButton { text: I18n.t("取消"); DialogButtonBox.buttonRole: DialogButtonBox.RejectRole }
            ActionButton {
                objectName: "confirmDiscardDocumentEditButton"
                text: backend.language === "en" ? "Discard" : "放弃"
                destructive: true
                DialogButtonBox.buttonRole: DialogButtonBox.DestructiveRole
            }
        }
        onDiscarded: Qt.callLater(root.discardRequested)
    }
}
