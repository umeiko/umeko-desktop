import QtQuick
import QtQuick.Controls.impl
Item {
    id: root
    property string name: "chat"
    property string sourceName: ""
    property color color: Theme.muted
    implicitWidth: Theme.icon(20); implicitHeight: Theme.icon(20)
    width: implicitWidth; height: implicitHeight
    opacity: enabled ? 0.9 : 0.4
    IconImage {
        anchors.fill: parent
        readonly property string assetName: root.sourceName !== "" ? root.sourceName : root.name
        source: assetName === "" ? "" : "../icons/" + assetName + ".svg"
        // Render fine strokes on the target pixel grid, even at fractional DPI.
        sourceSize: root.color.a === 0 || assetName === "refresh" || assetName === "refresh-cw" || assetName === "globe"
                    ? Qt.size(root.width, root.height) : Qt.size(64, 64)
        color: root.color
        fillMode: Image.PreserveAspectFit
    }
}
