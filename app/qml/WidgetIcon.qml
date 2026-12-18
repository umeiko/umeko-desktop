import QtQuick
import "iconArtwork.js" as Artwork

Item {
    id: root
    property var plugin: ({})
    property color color: Theme.muted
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
        case "umeko-morning":   return "widget-morning"
        case "side-chat":       return "widget-chat"
        case "web-browser":     return "widget-browser"
        case "widget-market":   return "widget-market"
        default: return ""
        }
    }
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
        colorSource: root.plugin.colorIconSource || Artwork.colorPath(root.assetName)
        asynchronous: !root.plugin.builtin
        sourceSize: root.plugin.builtin && root.width > 0 ? Qt.size(root.width, root.height) : Qt.size(64, 64)
        tint: root.plugin.builtin && root.plugin.id !== "umeko-morning" ? root.color : "transparent"
        visible: status === Image.Ready
    }
}
