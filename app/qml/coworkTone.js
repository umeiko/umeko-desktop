.pragma library

// The home cards, sidebar and launcher share each catalog tone.
const tones = {
    sage:   [{ bg: "#e8f4ec", fg: "#256945", border: "#b7dec6" }, { bg: "#1f3328", fg: "#7fd1a2", border: "#355d47" }],
    blue:   [{ bg: "#e8f1ff", fg: "#265fd8", border: "#b9d3ff" }, { bg: "#1d2d47", fg: "#7fb0ff", border: "#335182" }],
    violet: [{ bg: "#f1ecff", fg: "#6741d9", border: "#d3c3ff" }, { bg: "#2d2347", fg: "#b49cff", border: "#4d3c7a" }],
    amber:  [{ bg: "#fef3dc", fg: "#b46900", border: "#f5d79b" }, { bg: "#3b2d17", fg: "#f4be66", border: "#664d24" }],
    teal:   [{ bg: "#e4f5f4", fg: "#0f766e", border: "#aee2de" }, { bg: "#1a3534", fg: "#6cd4cc", border: "#2f615f" }],
    rose:   [{ bg: "#fdebf0", fg: "#c4325e", border: "#f5bfd0" }, { bg: "#3d212c", fg: "#f58ead", border: "#6b384c" }],
    indigo: [{ bg: "#ebefff", fg: "#3b4cc0", border: "#c3cdfc" }, { bg: "#222847", fg: "#93a4ff", border: "#3c477d" }]
}

function palette(tone, dark) {
    const pair = tones[tone] || tones.blue
    return pair[dark ? 1 : 0]
}

const illustratedRoles = ["study", "office", "papers", "ocr", "knowledge", "media", "data", "briefing"]

function artwork(typeId) {
    return illustratedRoles.includes(typeId) ? "cowork-" + typeId : ""
}

// Keep a custom role's initials consistent across its cards and conversations.
const letterTones = ["blue", "teal", "rose", "violet", "sage", "amber"]
function monogramTone(name) {
    let hash = 0
    for (let i = 0; i < name.length; ++i)
        hash = (hash * 31 + name.charCodeAt(i)) % letterTones.length
    return letterTones[hash]
}
