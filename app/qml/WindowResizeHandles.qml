import QtQuick
import QtQuick.Window

Item {
    id: root
    objectName: "windowResizeHandles"
    required property var targetWindow
    property bool active: true
    readonly property int edgeSize: 10
    readonly property int cornerSize: 30
    readonly property int cornerDepth: 12
    enabled: active && targetWindow.visibility !== Window.Maximized && targetWindow.visibility !== Window.FullScreen

    // Disjoint corner and edge regions keep diagonal drags from hitting a single edge.
    Repeater {
        model: [
            {name:"left", edges:Qt.LeftEdge, cursor:Qt.SizeHorCursor},
            {name:"right", edges:Qt.RightEdge, cursor:Qt.SizeHorCursor},
            {name:"top", edges:Qt.TopEdge, cursor:Qt.SizeVerCursor},
            {name:"bottom", edges:Qt.BottomEdge, cursor:Qt.SizeVerCursor},
            {name:"topLeft", edges:Qt.TopEdge | Qt.LeftEdge, cursor:Qt.SizeFDiagCursor},
            {name:"topRight", edges:Qt.TopEdge | Qt.RightEdge, cursor:Qt.SizeBDiagCursor},
            {name:"bottomLeft", edges:Qt.BottomEdge | Qt.LeftEdge, cursor:Qt.SizeBDiagCursor},
            {name:"bottomRight", edges:Qt.BottomEdge | Qt.RightEdge, cursor:Qt.SizeFDiagCursor}
        ]
        MouseArea {
            id: handle
            required property var modelData
            objectName: "windowResize_" + modelData.name
            readonly property bool horizontalEdge: (modelData.edges & (Qt.LeftEdge | Qt.RightEdge)) !== 0
            readonly property bool verticalEdge: (modelData.edges & (Qt.TopEdge | Qt.BottomEdge)) !== 0
            readonly property bool corner: horizontalEdge && verticalEdge
            readonly property bool leftEdge: (modelData.edges & Qt.LeftEdge) !== 0
            readonly property bool topEdge: (modelData.edges & Qt.TopEdge) !== 0
            property bool resizingLocally: false
            property point pressPosition
            property rect pressGeometry
            width: corner ? root.cornerSize : horizontalEdge ? root.edgeSize : root.width - 2 * root.cornerSize
            height: corner ? root.cornerSize : horizontalEdge ? root.height - 2 * root.cornerSize : root.edgeSize
            x: horizontalEdge ? (leftEdge ? 0 : root.width - width) : root.cornerSize
            y: verticalEdge ? (topEdge ? 0 : root.height - height) : root.cornerSize
            // Follow the edges into the corner without covering inset actions.
            containmentMask: corner ? cornerMask : null
            QtObject {
                id: cornerMask
                function contains(point: point): bool {
                    if (point.x < 0 || point.x >= handle.width || point.y < 0 || point.y >= handle.height)
                        return false
                    const fromSide = handle.leftEdge ? point.x : handle.width - point.x
                    const fromEnd = handle.topEdge ? point.y : handle.height - point.y
                    return fromSide <= root.edgeSize || fromEnd <= root.edgeSize
                        || (fromSide <= root.cornerDepth && fromEnd <= root.cornerDepth)
                }
            }
            hoverEnabled: true
            acceptedButtons: Qt.LeftButton
            preventStealing: true
            cursorShape: modelData.cursor
            onPressed: mouse => {
                const window = root.targetWindow
                resizingLocally = !window.startSystemResize(modelData.edges) && Qt.platform.os === "osx"
                if (!resizingLocally) return
                // Some Cocoa Qt builds do not implement system resizing.
                pressPosition = mapToGlobal(mouse.x, mouse.y)
                pressGeometry = Qt.rect(window.x, window.y, window.width, window.height)
            }
            onPositionChanged: mouse => {
                if (!pressed || !resizingLocally) return
                const window = root.targetWindow
                const position = mapToGlobal(mouse.x, mouse.y)
                const dx = position.x - pressPosition.x
                const dy = position.y - pressPosition.y
                const initial = pressGeometry
                const width = horizontalEdge
                    ? Math.max(window.minimumWidth, Math.min(window.maximumWidth, initial.width + (leftEdge ? -dx : dx)))
                    : initial.width
                const height = verticalEdge
                    ? Math.max(window.minimumHeight, Math.min(window.maximumHeight, initial.height + (topEdge ? -dy : dy)))
                    : initial.height
                window.setGeometry(leftEdge ? initial.x + initial.width - width : initial.x,
                                   topEdge ? initial.y + initial.height - height : initial.y, width, height)
            }
            onReleased: resizingLocally = false
            onCanceled: resizingLocally = false
        }
    }
}
