pragma Singleton
import QtQuick
import "theme.js" as Colors
QtObject {
    readonly property real fontScale: backend.fontScale
    readonly property string iconStyle: backend.iconStyle || "line"
    readonly property bool lineIcons: iconStyle === "line"
    readonly property var iconPacks: backend && backend.iconPacks || null
    readonly property var fullIcons: iconPacks ? iconPacks.full : ({})
    readonly property var customIcons: iconPacks ? iconPacks.custom : ({})
    readonly property var activeIcons: iconStyle === "full" ? fullIcons : iconStyle === "custom" ? customIcons : ({})
    readonly property var style: backend.themeStyle || ({})
    readonly property var tokens: (style && style.tokens && typeof style.tokens === "object") ? style.tokens : ({})
    readonly property var variants: (style && style.variants && typeof style.variants === "object") ? style.variants : null
    readonly property bool hasVariants: !!(variants && variants.light && variants.dark
        && Object.keys(variants.light).length > 0 && Object.keys(variants.dark).length > 0)
    readonly property string activeVariant: {
        const v = style && style.activeVariant
        return hasVariants && (v === "light" || v === "dark") ? v : ""
    }
    readonly property real radiusScale: {
        if (tokens.radiusScale === undefined || tokens.radiusScale === null) return 1.0
        const raw = Number(tokens.radiusScale)
        return isFinite(raw) && raw > 0 ? Math.max(0.5, Math.min(1.6, raw)) : 1.0
    }
    readonly property int cardRadius: {
        if (tokens.cardRadius !== undefined && tokens.cardRadius !== null) {
            const raw = Number(tokens.cardRadius)
            if (isFinite(raw)) return Math.round(Math.max(4, Math.min(24, raw)))
        }
        return Math.round(12 * radiusScale)
    }
    readonly property int controlRadius: {
        if (tokens.controlRadius !== undefined && tokens.controlRadius !== null) {
            const raw = Number(tokens.controlRadius)
            if (isFinite(raw)) return Math.round(Math.max(4, Math.min(20, raw)))
        }
        return Math.round(8 * radiusScale)
    }
    readonly property real sidebarOpacity: {
        if (tokens.sidebarOpacity !== undefined && tokens.sidebarOpacity !== null) {
            const raw = Number(tokens.sidebarOpacity)
            if (isFinite(raw)) return Math.max(0.75, Math.min(1.0, raw))
        }
        return 1.0
    }
    readonly property string surfaceStyle: {
        const v = tokens.surfaceStyle
        return (v === "soft" || v === "tinted") ? v : "solid"
    }
    readonly property string density: {
        const v = tokens.density
        return (v === "compact" || v === "comfortable") ? v : "standard"
    }
    readonly property real densityScale: density === "compact" ? 0.88 : density === "comfortable" ? 1.12 : 1.0
    readonly property string skinFontFamily: (typeof tokens.fontFamily === "string" && tokens.fontFamily.length > 0 && tokens.fontFamily.length <= 64) ? tokens.fontFamily : ""
    readonly property string fontFamily: UiSettings.fontFamily || skinFontFamily || Qt.application.font.family
    readonly property string monoFont: {
        const available = Qt.fontFamilies()
        for (const name of ["Cascadia Mono", "Consolas", "SF Mono", "Menlo", "JetBrains Mono", "DejaVu Sans Mono"]) {
            if (available.indexOf(name) >= 0) return name
        }
        return "monospace"
    }
    readonly property real proseLineHeight: ({compact: 1.0, standard: 1.2, relaxed: 1.5})[backend.lineSpacing || "standard"]
    // Retained pages keep the same font metrics while hidden. Visibility
    // changes must not invalidate every cached QTextDocument layout.
    function font(size, active, selectionController) {
        const retained = selectionController && selectionController.retainedView
        return Math.max(1, Math.round(size * (active === false && !retained ? 1 : fontScale)))
    }
    // Settings share three text sizes. Use weight and spacing for section hierarchy.
    // Pass visibility through to avoid reflowing retained pages while they are hidden.
    function settingsTitleSize(active) { return font(20, active) }
    function settingsBodySize(active) { return font(13, active) }
    function settingsMetaSize(active) { return font(12, active) }
    function icon(size) { return Math.max(1, Math.round(size * fontScale)) }
    function control(size) { return Math.round(size * Math.max(1, fontScale)) }
    function radius(size) { return Math.max(2, Math.round(size * radiusScale)) }
    function space(size) { return Math.max(2, Math.round(size * densityScale)) }
    readonly property string base: style.base || UiSettings.theme
    readonly property bool dark: activeVariant ? (activeVariant === "dark") : (base === "dark")
    readonly property bool yanami: base === "yanami" && activeVariant !== "dark"
    readonly property string defaultWallpaper: base === "lemon-yellow" ? String(Qt.resolvedUrl("wallpapers/lemon-yellow.png")) : ""
    readonly property real defaultWallpaperOpacity: defaultWallpaper !== "" ? 32 : yanami ? 5.5 : 0
    function wallpaperOpacity(configured, custom) {
        return typeof configured === "number" ? configured : custom ? 24 : defaultWallpaperOpacity
    }
    readonly property var palette: Colors.palette(base, style.colors, variants, activeVariant)
    readonly property color bg: palette.bg
    readonly property color sidebar: palette.sidebar
    readonly property color sidebarFill: sidebarOpacity >= 0.999 ? sidebar : Qt.rgba(sidebar.r, sidebar.g, sidebar.b, sidebarOpacity)
    readonly property color surface: palette.surface
    readonly property color surfaceFill: surfaceStyle === "tinted"
        ? Qt.tint(surface, Qt.rgba(accent.r, accent.g, accent.b, dark ? 0.10 : 0.065))
        : surfaceStyle === "soft"
        ? Qt.tint(surface, Qt.rgba(accent.r, accent.g, accent.b, dark ? 0.05 : 0.03))
        : surface
    // Keep custom skins and the user's accent intact. Default settings surfaces are neutral.
    readonly property bool neutralSettings: !hasVariants && (UiSettings.theme === "white" || UiSettings.theme === "dark")
        && (!style.colors || Object.keys(style.colors).length === 0)
    readonly property color settingsBg: neutralSettings ? (dark ? "#191a1e" : "#ffffff") : bg
    readonly property color settingsSide: neutralSettings ? (dark ? "#141519" : "#f8f8f9") : sidebarFill
    readonly property color settingsSurface: neutralSettings ? (dark ? "#22242a" : "#ffffff") : surface
    readonly property color settingsMuted: neutralSettings ? (dark ? "#a3a8b4" : "#687080") : muted
    readonly property color settingsSelected: neutralSettings ? (dark ? "#2b2d34" : "#e9e9ec") : hover
    readonly property color settingsLine: neutralSettings ? (dark ? "#303238" : "#eaeaec") : line
    readonly property color settingsInk: neutralSettings ? (dark ? "#eff0f3" : "#232428") : ink
    readonly property color settingsMarkText: neutralSettings ? (dark ? "#141519" : "#ffffff") : buttonText
    readonly property color settingsMark: neutralSettings && !dark ? "#25262a" : accent
    readonly property color userBubble: palette.userBubble
    readonly property color hover: palette.hover
    readonly property color line: palette.line
    readonly property color ink: palette.ink
    readonly property color muted: palette.muted
    readonly property color iconMuted: palette.iconMuted
    readonly property color accent: palette.accent
    readonly property color accentBg: palette.accentBg
    readonly property color selectionBg: palette.selectionBg
    readonly property color selectionText: palette.selectionText
    readonly property color button: palette.button
    readonly property color buttonText: palette.buttonText
    readonly property color danger: palette.danger
    readonly property color success: palette.success
    readonly property color successBg: palette.successBg
    readonly property color warning: palette.warning
    readonly property color warningBg: palette.warningBg
    readonly property color info: palette.info
    readonly property color tintBlue: palette.tintBlue
    readonly property color tintSage: palette.tintSage
    readonly property color tintViolet: palette.tintViolet
    function softToneColor(tone) {
        if (tone === "blue") return tintBlue
        if (tone === "sage") return tintSage
        if (tone === "violet") return tintViolet
        return iconMuted
    }
}
