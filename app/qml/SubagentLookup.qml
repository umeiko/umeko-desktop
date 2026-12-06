import QtQuick

QtObject {
    id: root
    property var snapshot: ({})
    readonly property string agentId: String(snapshot?.id ?? "")
    property var entry: null
    readonly property var agent: entry ? entry.fields : snapshot

    function resolve() {
        entry = agentId ? backend.subagents.rowForId(agentId) : null
    }

    onAgentIdChanged: resolve()
    Component.onCompleted: resolve()
    property Connections membership: Connections {
        target: backend.subagents
        function onRosterMembershipChanged(identifier) {
            if (identifier === root.agentId)
                root.resolve()
        }
    }
}
