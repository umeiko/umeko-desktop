import QtQuick
import QtQuick.Shapes

DropArea {
    id: zone
    required property string scope
    required property string scopeId
    property bool dashed: false
    property var manager: backend.database
    readonly property bool supportsDocuments: !!manager && manager.supportsDocuments === true && manager.engineVersionMismatch !== true
    z: 2
    onEntered: drag => {
        drag.accepted = drag.hasUrls && drag.urls.length > 0 &&
            Array.from(drag.urls).every(url => supportsDocuments
                ? /^file:.*\.(xlsx|xls|csv|docx|md|txt|pdf)$/i.test(String(url))
                : /^file:.*\.(xlsx|xls|csv)$/i.test(String(url)))
    }
    onDropped: drop => {
        drop.acceptProposedAction()
        for (const url of drop.urls) {
            const value = String(url)
            if (/\.(docx|md|txt|pdf)$/i.test(value) && supportsDocuments && typeof manager.addDocument === "function")
                manager.addDocument(value, scope, scopeId)
            else if (/\.(xlsx|xls|csv)$/i.test(value) && typeof manager.addSource === "function")
                manager.addSource(value, scope, scopeId)
        }
    }
    Shape {
        visible: zone.dashed || zone.containsDrag
        anchors.fill: parent
        ShapePath {
            strokeWidth: 1
            strokeColor: zone.containsDrag ? Theme.accent : Theme.line
            fillColor: "transparent"
            strokeStyle: ShapePath.DashLine
            dashPattern: [4, 4]
            startX: 0.5; startY: 0.5
            PathRectangle { width: Math.max(0, zone.width - 1); height: Math.max(0, zone.height - 1); radius: 8 }
        }
    }
}
