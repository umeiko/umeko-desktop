import QtQuick

DropArea {
    id: root
    objectName: "sessionAttachmentDrop"
    required property var picker
    signal attached()
    keys: ["umeko-session"]

    // An internal Qt drag can reach the chat underneath the picker itself.
    function overPicker(x, y) {
        if (!picker.visible) return false
        const panel = picker.contentItem
        return panel.contains(mapToItem(panel, x, y))
    }
    onEntered: event => {
        const row = event.source?.sessionRow
        event.accepted = !!row?.draggable && row.id !== backend.activeSession
    }
    onDropped: event => {
        const row = event.source?.sessionRow
        if (!row?.draggable || overPicker(event.x, event.y) || !backend.attachSession(row.id)) {
            event.accepted = false
            return
        }
        event.accept(Qt.CopyAction)
        root.attached()
    }

    Rectangle {
        objectName: "sessionAttachmentHint"
        visible: root.containsDrag && !root.overPicker(root.drag.x, root.drag.y)
        anchors.fill: parent; anchors.margins: 9
        radius: Theme.control(14)
        color: Qt.alpha(Theme.accent, 0.04)
        border.color: Qt.alpha(Theme.accent, 0.55)
        Rectangle {
            anchors.horizontalCenter: parent.horizontalCenter
            y: Theme.control(18)
            width: label.width + Theme.control(32); height: Theme.control(36)
            color: Theme.surface; radius: height / 2
            border.color: Theme.line
            Row {
                id: label
                anchors.centerIn: parent; spacing: Theme.control(7)
                Glyph {
                    name: "chat"; color: Theme.accent
                    width: Theme.icon(16); height: width; anchors.verticalCenter: parent.verticalCenter
                }
                Text {
                    text: I18n.t("松开以附加会话"); color: Theme.ink
                    font.family: Theme.fontFamily; font.pixelSize: Theme.font(13)
                    anchors.verticalCenter: parent.verticalCenter
                }
            }
        }
    }
}
