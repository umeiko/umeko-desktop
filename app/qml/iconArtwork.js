.pragma library

// The colour set predates the line-only names. Reuse the original artwork
// for these aliases without changing the glyph chosen for a line icon.
const originals = {
    "search-assistant": "umeko-mode",
    "settings-video": "study-video",
    "tool-desktop": "umeko-mode",
    "tool-resources": "cowork-knowledge",
    "tool-ocr": "cowork-ocr",
    "tool-slide-check": "study-html",
    "file-word": "study-word",
    "file-spreadsheet": "study-excel",
    "file-presentation": "study-powerpoint",
    "file-video": "study-video"
}

function colorPath(name) {
    if (Object.prototype.hasOwnProperty.call(originals, name))
        return "../icons/" + originals[name] + ".svg"
    if (/^(sidebar|search|settings|tool|file|widget)-/.test(name) || name === "scheduled-clock")
        return "../icons/color/" + name + ".svg"
    return ""
}
