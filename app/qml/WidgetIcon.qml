import QtQuick
import "iconArtwork.js" as Artwork

Item {
    id: root
    property var plugin: ({})
    property color color: Theme.iconMuted
    implicitWidth: Theme.icon(20)
    implicitHeight: Theme.icon(20)

    // Keep the public glyph catalog unchanged for third-party widgets.
    readonly property string customSource: plugin.iconSource || (assetName ? "../icons/" + assetName + ".svg" : "")
    readonly property string assetName: {
        if (!plugin.builtin || plugin.iconSource) return ""
        switch (plugin.id) {
        case "file-tree":       return "sidebar-folder"
        case "global-agents":   return "tool-agent"
        case "terminal":        return "file-shell"
        case "desktop-pet":     return "widget-pet"
        case "git-viewer":      return "widget-branch"
        case "pi-manager":      return "widget-tools"
        case "scheduled-tasks": return "widget-alarm"
        case "side-chat":       return "widget-chat"
        case "web-browser":     return "widget-browser"
        case "database":        return "file-database"
        case "widget-market":   return "widget-market"
        default: return ""
        }
    }
    readonly property string sourceStem: {
        const src = String(plugin.iconSource || "")
        const slash = src.lastIndexOf("/")
        const file = slash >= 0 ? src.slice(slash + 1) : src
        return file.toLowerCase().endsWith(".svg") ? file.slice(0, -4) : ""
    }
    readonly property string resolvedTone: plugin.builtin ? Artwork.categoryTone(assetName || sourceStem) : ""
    Glyph {
        objectName: "widgetBuiltinGlyph"
        anchors.fill: parent
        name: root.plugin.iconGlyph || "puzzle"
        color: root.color
        visible: custom.status !== Image.Ready
    }
    StyledIcon {
        id: custom
        objectName: "widgetCustomImage"
        anchors.fill: parent
        lineSource: root.customSource
        assetName: root.plugin.builtin ? (root.assetName || root.sourceStem) : ""
        originalColorSource: root.plugin.builtin ? "" : (root.plugin.colorIconSource || "")
        tintSource: root.plugin.builtin ? (root.plugin.tintIconSource || Artwork.tintPath(root.assetName)) : ""
        tone: root.resolvedTone
        softTint: !!root.plugin.builtin && root.resolvedTone !== ""
        preserveOriginal: !root.plugin.builtin
        asynchronous: !root.plugin.builtin
        sourceSize: root.plugin.builtin && root.width > 0 ? Qt.size(root.width, root.height) : Qt.size(64, 64)
        tint: root.plugin.builtin ? root.color : "transparent"
        visible: status === Image.Ready
    }
}
