.pragma library

// Only artwork names from this table can become SVG paths. Other languages
// retain the bundled Seti icons used by the Git tree.
const bySuffix = Object.create(null)
function register(icon, suffixes) {
    for (const suffix of suffixes.split(" ")) bySuffix[suffix] = icon
}
register("file-word", "doc docx docm dot dotx")
register("file-spreadsheet", "xls xlsx xlsm xlsb xlt xltx")
register("file-presentation", "ppt pptx pptm pps ppsx potx odp key")
register("file-table", "csv tsv ods numbers parquet feather")
register("file-text", "txt text rtf log odt pages srt vtt")
register("file-pdf", "pdf")
register("file-markdown", "md mdx markdown mdown mkd")
register("file-html", "htm html xhtml shtml mhtml")
register("file-css", "css scss sass less")
register("file-python", "py pyw pyi")
register("file-typescript", "ts mts cts")
register("file-javascript", "js mjs cjs")
register("file-json", "json json5 jsonc jsonl ndjson geojson")
register("file-config", "yaml yml toml ini conf cfg properties plist env")
register("file-shell", "sh bash zsh fish cmd bat ps1")
register("file-database", "sql db sqlite sqlite3 db3 duckdb")
register("file-archive", "zip 7z rar tar tgz gz gzip bz2 tbz tbz2 xz txz zst lz4 cab jar war")
register("file-font", "ttf otf woff woff2 ttc")
register("file-vector", "svg svgz ai eps fig sketch")
register("file-image", "png jpg jpeg webp avif gif bmp heic heif tif tiff ico psd")
register("file-video", "mp4 mov mkv avi m4v webm mpg mpeg flv wmv m2ts")
register("file-audio", "mp3 wav m4a aac ogg opus flac aiff wma mid midi")
register("settings-local", "gguf onnx safetensors pt pth")

function suffix(name) {
    const dot = name.lastIndexOf(".")
    return dot > 0 ? name.slice(dot + 1).toLowerCase() : ""
}

function lookup(name, ext, kind) {
    if (kind === "session") return "chat"
    if (kind === "terminal") return "file-shell"
    if (kind === "folder") return "sidebar-folder"
    if (kind === "web") return "settings-network"
    if (bySuffix[ext]) return bySuffix[ext]
    if (kind === "image") return "file-image"
    if (kind === "audio") return "file-audio"
    if (kind === "video") return "file-video"
    if (kind === "markdown") return "file-markdown"
    if (/^\.env(\.|$)/i.test(name)) return "file-config"
    return ""
}
