import QtQuick
import QtQuick.Controls.impl

Item {
    id: root
    property var plugin: ({})
    property color color: Theme.muted
    implicitWidth: Theme.icon(20)
    implicitHeight: Theme.icon(20)

    // Keep the public glyph catalog unchanged for third-party widgets.
    readonly property string customSource: {
        if (plugin.iconSource) return plugin.iconSource
        if (!plugin.builtin) return ""
        switch (plugin.id) {
        case "file-tree":       return "../icons/sidebar-folder.svg"
        case "global-agents":   return "../icons/tool-agent.svg"
        case "terminal":        return "../icons/file-shell.svg"
        case "desktop-pet":     return "../icons/widget-pet.svg"
        case "git-viewer":      return "../icons/widget-branch.svg"
        case "pi-manager":      return "../icons/widget-tools.svg"
        case "scheduled-tasks": return "../icons/widget-alarm.svg"
        case "side-chat":       return "../icons/widget-chat.svg"
        case "web-browser":     return "../icons/widget-browser.svg"
        case "widget-market":   return "../icons/widget-market.svg"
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
    IconImage {
        id: custom
        objectName: "widgetCustomImage"
        anchors.fill: parent
        source: root.customSource
        asynchronous: !root.plugin.builtin
        sourceSize: root.plugin.builtin && root.width > 0 ? Qt.size(root.width, root.height) : Qt.size(64, 64)
        fillMode: Image.PreserveAspectFit
        // Built-in line icons follow the theme; third-party artwork keeps its colours.
        color: root.plugin.builtin ? root.color : "transparent"
        opacity: root.plugin.builtin ? (enabled ? 0.9 : 0.4) : 1
        visible: status === Image.Ready
    }
}
