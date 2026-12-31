pragma Singleton
import QtQuick
import "../theme.js" as Colors
QtObject {
    readonly property bool appContext: typeof backend !== "undefined"
    readonly property real uiScale: appContext ? Math.max(1, backend.fontScale) : 1
    readonly property var style: appContext && backend.themeStyle ? backend.themeStyle : ({})
    readonly property var variants: (style && style.variants && typeof style.variants === "object") ? style.variants : null
    readonly property bool hasVariants: !!(variants && variants.light && variants.dark
        && Object.keys(variants.light).length > 0 && Object.keys(variants.dark).length > 0)
    readonly property string activeVariant: {
        const v = style && style.activeVariant
        return hasVariants && (v === "light" || v === "dark") ? v : ""
    }
    readonly property string base: appContext ? (style.base || (backend.interfaceSettings || backend.config).theme) : "white"
    readonly property bool dark: activeVariant ? (activeVariant === "dark") : (base === "dark")
    readonly property var colors: Colors.palette(base, style.colors, variants, activeVariant)

    // Controls use accent, which may differ from the button fill in a custom theme.
    readonly property color accent: colors.accent
    readonly property color accentMark: Colors.luminance(colors.accent) > 0.18 ? "#101820" : "#ffffff"
    readonly property color track: Qt.tint(colors.surface, Qt.alpha(colors.iconMuted, dark ? 0.38 : 0.18))
    readonly property color outline: Qt.tint(colors.surface, Qt.alpha(colors.iconMuted, dark ? 0.89 : 0.76))
    readonly property color hoverTint: dark ? "#1cffffff" : "#13000000"
    readonly property color pressTint: dark ? "#33ffffff" : "#25000000"
}
