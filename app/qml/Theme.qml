pragma Singleton
import QtQuick
import "theme.js" as Colors
QtObject {
    readonly property real fontScale: backend.fontScale
    readonly property string fontFamily: backend.config.fontFamily || Qt.application.font.family
    readonly property int headingWeight: Font.Medium
    readonly property int proseSize: 13
    readonly property int codeSize: 12
    readonly property string monoFont: {
        const available = Qt.fontFamilies()
        for (const name of ["Cascadia Mono", "Consolas", "SF Mono", "Menlo", "JetBrains Mono", "DejaVu Sans Mono"]) {
            if (available.indexOf(name) >= 0) return name
        }
        return "monospace"
    }
    readonly property real proseLineHeight: ({compact: 1.0, standard: 1.35, relaxed: 1.5})[backend.lineSpacing || "standard"]
    // Retained pages keep the same font metrics while hidden. Visibility
    // changes must not invalidate every cached QTextDocument layout.
    function font(size, active, selectionController) {
        const retained = selectionController && selectionController.retainedView
        return Math.max(1, Math.round(size * (active === false && !retained ? 1 : fontScale)))
    }
    function icon(size) { return Math.max(1, Math.round(size * fontScale)) }
    function control(size) { return Math.round(size * Math.max(1, fontScale)) }
    readonly property var style: backend.themeStyle
    readonly property string base: style.base || backend.config.theme
    readonly property bool dark: base === "dark"
    readonly property bool yanami: base === "yanami"
    readonly property string defaultWallpaper: base === "lemon-yellow" ? String(Qt.resolvedUrl("wallpapers/lemon-yellow.png")) : ""
    readonly property real defaultWallpaperOpacity: defaultWallpaper !== "" ? 32 : yanami ? 5.5 : 0
    function wallpaperOpacity(configured, custom) {
        return typeof configured === "number" ? configured : custom ? 24 : defaultWallpaperOpacity
    }
    readonly property var palette: Colors.palette(base, style.colors)
    readonly property color bg: palette.bg
    readonly property color sidebar: palette.sidebar
    readonly property color surface: palette.surface
    readonly property color userBubble: palette.userBubble
    readonly property color hover: palette.hover
    readonly property color line: palette.line
    readonly property color ink: palette.ink
    readonly property color muted: palette.muted
    readonly property color accent: palette.accent
    readonly property color accentBg: palette.accentBg
    readonly property color selectionBg: palette.selectionBg
    readonly property color selectionText: palette.selectionText
    readonly property color button: palette.button
    readonly property color buttonText: palette.buttonText
    readonly property color danger: palette.danger
}
