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
    function locate(x, y) {
        targetProjectId = ""; targetProjectTitle = ""
        groupTarget = !!internalSession && !!groupButton?.visible
            && groupButton.contains(groupButton.mapFromItem(root, x, y))
            && backend.sessionGroup.candidates.some(row => row.id === internalSession.id)
        if (groupTarget || internalSession?.busy || !(sessionDrop || backend.cowork.active) || !listView) return
        const point = listView.mapFromItem(root, x, y)
        const index = listView.indexAt(point.x + listView.contentX, point.y + listView.contentY)
        if (index < 0) return
        const row = listView.sidebarRows[index]
        if (backend.cowork.active) {
            targetProjectId = row.typeId || ""
            return
        }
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
