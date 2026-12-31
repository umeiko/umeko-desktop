import QtQuick
import QtQuick.Controls.impl

Rectangle {
    id: root
    required property var colors
    property bool lineIcons: false
    property string artwork: ""
    property string iconName: "package"
    readonly property string resolvedName: ["codemode", "tool-search", "mcp", "chatbox", "umeko-control", "background-jobs", "subagents"].indexOf(iconName) >= 0 ? iconName : "package"
    readonly property bool hasTintVariant: ["background-jobs", "chatbox", "package", "subagents", "umeko-control"].indexOf(resolvedName) >= 0
    readonly property color softColor: {
        const dark = !!colors.dark
        if (resolvedName === "codemode" || resolvedName === "tool-search" || resolvedName === "background-jobs")
            return colors.tintBlue || (dark ? "#A4B8D2" : "#50668A")
        if (resolvedName === "chatbox")
            return colors.tintSage || (dark ? "#94B8A3" : "#446F5B")
        return colors.tintViolet || (dark ? "#B9AADC" : "#6D598B")
    }
    width: 40; height: width; radius: Math.round(width * 0.24)
    color: colors.accentBg

    IconImage {
        visible: root.iconName === "code"
        anchors.centerIn: parent
        width: Math.round(parent.width * 0.6); height: width
        source: "assets/pi.svg"
        color: root.colors.iconMuted || root.colors.muted
        sourceSize: Qt.size(width, height)
    }
    IconImage {
        visible: root.iconName !== "code"
        anchors.centerIn: parent
        width: Math.round(parent.width * 0.58); height: width
        source: root.artwork || ("assets/extensions/" + (!root.lineIcons && root.hasTintVariant ? "tint/" : "") + root.resolvedName + ".svg")
        fillMode: Image.PreserveAspectFit
        sourceSize: width > 0 && height > 0 ? Qt.size(width, height) : Qt.size(64, 64)
        color: root.artwork ? "transparent" : root.lineIcons ? (root.colors.accent || root.colors.ink) : root.softColor
    }
}
