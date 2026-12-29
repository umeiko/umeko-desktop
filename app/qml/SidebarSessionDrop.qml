import QtQuick

DropArea {
    id: root
    objectName: "projectDropArea"
    property var listView
    property Item groupButton
    property bool groupTarget: false
    property bool sessionDrop: false
    property var internalSession: null
    signal sessionTransferRequested(var row, string projectId, string title)
    signal groupInviteRequested(string identifier)
    signal folderOpened()
    property string targetProjectId: ""
    property string targetProjectTitle: ""
    property string targetSessionId: ""
    property bool insertAfter: false
    property real insertionY: -1
    function locate(x, y) {
        targetSessionId = ""; insertionY = -1
        targetProjectId = ""; targetProjectTitle = ""
        groupTarget = !!internalSession && !!groupButton?.visible
            && groupButton.contains(groupButton.mapFromItem(root, x, y))
            && backend.sessionGroup.candidates.some(row => row.id === internalSession.id)
        if (groupTarget || internalSession?.busy || !(sessionDrop || backend.cowork.active) || !listView) return
        const point = listView.mapFromItem(root, x, y)
        if (!listView.contains(point)) return
        const contentX = point.x + listView.contentX, contentY = point.y + listView.contentY
        let index = listView.indexAt(contentX, contentY)
        if (index < 0 && internalSession?.projectId) {
            // The narrow gap between two rows is a natural insertion point.
            const previous = listView.indexAt(contentX, contentY - listView.spacing)
            if (previous >= 0 && listView.sidebarRows[previous].kind === "session") index = previous
        }
        if (index < 0) return
        const row = listView.sidebarRows[index]
        if (backend.cowork.active) {
            targetProjectId = row.typeId || ""
            return
        }
        if (internalSession?.projectId && row.kind === "session") {
            if (!backend.showArchived && row.projectId === internalSession.projectId
                    && row.pinned === internalSession.pinned && row.id !== internalSession.id) {
                const item = listView.itemAtIndex(index)
                if (item) {
                    targetSessionId = row.id
                    insertAfter = contentY >= item.y + item.height / 2
                    insertionY = item.y + (insertAfter ? item.height : 0)
                }
            }
            return
        }
        if (internalSession && !internalSession.draggable) return
        targetProjectId = row.kind === "project" ? row.id : row.projectId || ""
        const project = listView.sidebarRows.find(item => item.kind === "project" && item.id === targetProjectId)
        if (internalSession && targetProjectId === internalSession.projectId) {
            targetProjectId = ""
            return
        }
        targetProjectTitle = project ? project.title : ""
    }
    onEntered: drag => {
        internalSession = drag.source?.sessionRow || null
        if (internalSession) {
            drag.accepted = !backend.cowork.active && !backend.sessionFiles.busy
            sessionDrop = drag.accepted
            locate(drag.x, drag.y)
            return
        }
        drag.accepted = drag.urls.length > 0 && !backend.sessionFiles.busy
        sessionDrop = drag.urls.some(url => /\.jsonl$/i.test(url.toString()))
        if (backend.cowork.active) {
            drag.accepted = drag.urls.length === 1 && backend.cowork.folderPath(drag.urls[0].toString()) !== ""
            sessionDrop = false
        }
        locate(drag.x, drag.y)
    }
    onPositionChanged: drag => locate(drag.x, drag.y)
    function clearDrop() {
        internalSession = null
        targetSessionId = ""; insertionY = -1
        groupTarget = false
        targetProjectId = ""
        targetProjectTitle = ""
        sessionDrop = false
    }
    onExited: clearDrop()
    onDropped: drop => {
        locate(drop.x, drop.y)
        if (internalSession) {
            if (groupTarget) {
                root.groupInviteRequested(internalSession.id)
                drop.accept(Qt.CopyAction)
            } else if (targetSessionId) {
                const accepted = backend.reorderProjectSession(internalSession.projectId, internalSession.id,
                                                               targetSessionId, insertAfter)
                drop.accepted = accepted
            } else if (targetProjectId) {
                root.sessionTransferRequested(internalSession, targetProjectId, targetProjectTitle)
                drop.accept(Qt.CopyAction)
            } else drop.accepted = false
            clearDrop()
            return
        }
        if (backend.cowork.active)
            backend.cowork.requestCreate(targetProjectId, drop.urls[0].toString())
        else if (backend.dropProjects(JSON.stringify(drop.urls.map(url => url.toString())), targetProjectId))
            root.folderOpened()
        drop.accept(Qt.CopyAction)
        clearDrop()
    }
}
