pragma Singleton
import QtQuick
import "../theme.js" as Colors
QtObject {
    readonly property bool appContext: typeof backend !== "undefined"
    readonly property real uiScale: appContext ? Math.max(1, backend.fontScale) : 1
    readonly property var style: appContext && backend.themeStyle ? backend.themeStyle : ({})
    readonly property var variants: (style && style.variants && typeof style.variants === "object") ? style.variants : null
    readonly property string activeVariant: {
        const v = style && style.activeVariant
        return (v === "light" || v === "dark") && variants && variants[v] ? v : ""
    }
    readonly property string base: appContext ? (style.base || backend.config.theme) : "white"
    readonly property bool dark: activeVariant ? (activeVariant === "dark") : (base === "dark")
    readonly property var colors: Colors.palette(base, style.colors, variants, activeVariant)
}
