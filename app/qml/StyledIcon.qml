import QtQuick
import QtQuick.Controls.impl
import "iconArtwork.js" as Artwork

IconImage {
    property string assetName: ""
    property string iconStyle: Theme.iconStyle
    property bool lineStyle: iconStyle === "line"
    property bool softTint: false
    property bool selected: false
    property bool semanticTint: false
    property bool preserveOriginal: false
    property string tone: ""
    property color tint: Theme.iconMuted
    property string lineSource: assetName ? "../icons/" + assetName + ".svg" : ""
    property string originalColorSource: ""
    property string colorSource: {
        if (originalColorSource) return originalColorSource
        if (preserveOriginal || lineStyle || !assetName) return ""
        const icons = iconStyle === "full" ? Theme.fullIcons : iconStyle === "custom" ? Theme.customIcons : null
        return icons && Object.prototype.hasOwnProperty.call(icons, assetName) ? icons[assetName] : ""
    }
    property string tintSource: assetName ? Artwork.tintPath(assetName) : ""
    readonly property string resolvedTone: tone || Artwork.categoryTone(assetName)
    readonly property bool useCustomColor: !lineStyle && colorSource !== ""
    readonly property bool useSoftTint: softTint && iconStyle === "color" && !lineStyle && !preserveOriginal && !semanticTint && !useCustomColor && resolvedTone !== ""
    readonly property bool useColor: useCustomColor || useSoftTint
    readonly property bool useSelectedTint: selected && !useSoftTint && !preserveOriginal && assetName !== "" && Artwork.isSelectedTintable(assetName) && tintSource !== ""
    readonly property string effectiveSource: useCustomColor
        ? colorSource
        : (useSoftTint || useSelectedTint) && tintSource !== ""
            ? tintSource
            : lineSource

    source: effectiveSource ? Qt.resolvedUrl(effectiveSource) : ""
    color: preserveOriginal || useCustomColor
        ? "transparent"
        : useSoftTint
            ? Theme.softToneColor(resolvedTone)
            : tint
    fillMode: Image.PreserveAspectFit
    sourceSize: width > 0 && height > 0 ? Qt.size(width, height) : Qt.size(64, 64)
}
