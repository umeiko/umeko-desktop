import QtQuick
import QtQuick.Controls.impl
import "iconArtwork.js" as Artwork

IconImage {
    property string assetName: ""
    property bool lineStyle: Theme.lineIcons
    property color tint: Theme.muted
    property string lineSource: assetName ? "../icons/" + assetName + ".svg" : ""
    property string colorSource: Artwork.colorPath(assetName)
    readonly property bool useColor: !lineStyle && colorSource !== ""

    source: useColor ? Qt.resolvedUrl(colorSource) : lineSource ? Qt.resolvedUrl(lineSource) : ""
    color: useColor ? "transparent" : tint
    opacity: !enabled ? 0.4 : useColor || tint.a === 0 ? 1 : 0.9
    fillMode: Image.PreserveAspectFit
    sourceSize: width > 0 && height > 0 ? Qt.size(width, height) : Qt.size(64, 64)
}
