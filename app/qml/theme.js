.pragma library

const bases = {
    white: {
        bg: "#ffffff", sidebar: "#f7f9fc", surface: "#ffffff", userBubble: "#f0f5ff",
        hover: "#edf3ff", line: "#e3e8f0", ink: "#182238", muted: "#667085", iconMuted: "#667085",
        accent: "#2864f0", accentBg: "#edf3ff", selectionBg: "#2864f0", selectionText: "#ffffff",
        button: "#2864f0", buttonText: "#ffffff", danger: "#c24141",
        success: "#2E6F4E", successBg: "#E6F4EC", warning: "#855614", warningBg: "#FEF3DC", info: "#2864f0",
        tintBlue: "#50668A", tintSage: "#446F5B", tintViolet: "#6D598B"
    },
    light: {
        bg: "#fcfcfa", sidebar: "#f2f3ef", surface: "#ffffff", userBubble: "#f0f1ee",
        hover: "#e9ede7", line: "#e5e8e1", ink: "#252d28", muted: "#828b83", iconMuted: "#717B73",
        accent: "#365e47", accentBg: "#eaf0e8", selectionBg: "#315e47", selectionText: "#ffffff",
        button: "#365e47", buttonText: "#ffffff", danger: "#a25a44",
        success: "#2E6F4E", successBg: "#E6F4EC", warning: "#855614", warningBg: "#FEF3DC", info: "#365e47",
        tintBlue: "#50668A", tintSage: "#446F5B", tintViolet: "#6D598B"
    },
    dark: {
        bg: "#191c1b", sidebar: "#141716", surface: "#212523", userBubble: "#2b302e",
        hover: "#2a302c", line: "#343a36", ink: "#e7eae5", muted: "#929e95", iconMuted: "#929E95",
        accent: "#9dc5ac", accentBg: "#2b3c31", selectionBg: "#a5cdb3", selectionText: "#13271a",
        button: "#8dbd9e", buttonText: "#19271e", danger: "#e7a791",
        success: "#88C9A1", successBg: "#1F3328", warning: "#E5BC7E", warningBg: "#3B2D17", info: "#9dc5ac",
        tintBlue: "#A4B8D2", tintSage: "#94B8A3", tintViolet: "#B9AADC"
    },
    yanami: {
        bg: "#f4f7ff", sidebar: "#e9effd", surface: "#ffffff", userBubble: "#e5ecfc",
        hover: "#dce6fc", line: "#d6e1f7", ink: "#283957", muted: "#7b8dac", iconMuted: "#627794",
        accent: "#456fbe", accentBg: "#e6edff", selectionBg: "#2f5597", selectionText: "#ffffff",
        button: "#4d75c1", buttonText: "#ffffff", danger: "#a25a44",
        success: "#2E6F4E", successBg: "#E6F4EC", warning: "#855614", warningBg: "#FEF3DC", info: "#456fbe",
        tintBlue: "#50668A", tintSage: "#446F5B", tintViolet: "#6D598B"
    },
    "lemon-yellow": {
        bg: "#FFFCED", sidebar: "#FFF2BF", surface: "#FFFFF8", userBubble: "#FFF0B1",
        hover: "#F8E6A3", line: "#DED09B", ink: "#292719", muted: "#635941", iconMuted: "#635941",
        accent: "#2D6846", accentBg: "#E7F2DC", selectionBg: "#CFE6BF", selectionText: "#203B26",
        button: "#F2D474", buttonText: "#35280C", danger: "#A23432",
        success: "#2D6846", successBg: "#E7F2DC", warning: "#855614", warningBg: "#FEF3DC", info: "#2D6846",
        tintBlue: "#50668A", tintSage: "#446F5B", tintViolet: "#6D598B"
    }
}
// Theme files use opaque #RRGGBB. Preserve the requested pair when readable.
function luminance(hex) {
    function channel(offset) {
        const value = parseInt(hex.slice(offset, offset + 2), 16) / 255
        return value <= 0.04045 ? value / 12.92 : Math.pow((value + 0.055) / 1.055, 2.4)
    }
    return 0.2126 * channel(1) + 0.7152 * channel(3) + 0.0722 * channel(5)
}
function palette(base, colors, variants, activeVariant) {
    let effectiveBase = base
    let variantColors = null
    if (variants && (activeVariant === "light" || activeVariant === "dark") && variants[activeVariant]) {
        effectiveBase = activeVariant === "dark" ? "dark" : (base === "dark" ? "white" : base)
        variantColors = variants[activeVariant]
    }
    const overrides = Object.assign({}, colors || {}, variantColors || {})
    const merged = Object.assign({}, bases[effectiveBase] || bases.white, overrides)
    if (!overrides.iconMuted && overrides.muted) merged.iconMuted = overrides.muted
    if (!overrides.info) merged.info = merged.accent
    const bg = luminance(merged.selectionBg) + 0.05
    const fg = luminance(merged.selectionText) + 0.05
    if (Math.max(bg, fg) / Math.min(bg, fg) < 4.5)
        merged.selectionText = 1.05 / bg >= bg / 0.05 ? "#ffffff" : "#000000"
    return merged
}
