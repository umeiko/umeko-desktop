import QtQuick
import "../../umeko-plugins/global-agents/qml" as Shared

Shared.GroupChat {
    id: root
    objectName: "workspaceGroupChat"
    active: false
    signal previewDocument(var item)
    agents: backend.sessionGroup.memberRows
    sessionCandidates: backend.sessionGroup.candidates
    sdk: bridge

    DropArea {
        anchors.fill: parent
        z: 6
        keys: ["umeko-session"]
        enabled: root.active
        onEntered: drag => {
            drag.accepted = root.sessionCandidates.some(row => row.id === drag.source?.sessionRow?.id)
        }
        onDropped: drop => {
            if (root.inviteSession(drop.source?.sessionRow?.id || "")) drop.accept(Qt.CopyAction)
            else drop.accepted = false
        }
        Rectangle {
            anchors.fill: parent; anchors.margins: 12
            visible: parent.containsDrag
            radius: 14; color: Qt.alpha(Theme.bg, 0.94); border.color: Theme.accent
            Text {
                anchors.centerIn: parent
                text: root.tr("松开后邀请会话加入群聊", "Drop to invite the conversation")
                color: Theme.ink
                font.family: Theme.fontFamily
                font.pixelSize: Theme.font(14, visible)
            }
        }
    }

    QtObject {
        id: bridge
        readonly property real scale: Theme.fontScale
        readonly property string language: I18n.language
        readonly property var colors: ({
            bg: Theme.bg, surface: Theme.surface, ink: Theme.ink, muted: Theme.muted,
            line: Theme.line, hover: Theme.hover, accent: Theme.accent, accentBg: Theme.accentBg,
            danger: Theme.danger, dark: Theme.dark
        })
        signal response(string request, var value)
        function call(method, args) { return backend.sessionGroup.call(method, JSON.stringify(args || {})) }
        function copyText(text) { backend.copy(text) }
        function groupChatAttachments(urls) { return backend.sessionGroup.attachments(urls ? JSON.stringify(urls) : "") }
    }
    Connections {
        target: backend.sessionGroup
        function onResponse(request, value) {
            if (root.active && value.ok && value.result?.preview) root.previewDocument(value.result.preview)
            bridge.response(request, value)
        }
    }
}
