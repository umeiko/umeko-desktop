.pragma library

function accepts(urls) {
    if (urls.length !== 1) return false
    const url = String(urls[0]).toLowerCase()
    return url.startsWith("file:") && url.endsWith(".zip")
}

function errorText(error, translate) {
    if (!error.rule) return translate(error.message)
    let text = translate("ZIP 条目") + ": " + JSON.stringify(error.entry) + "\n"
    text += translate("命中规则") + ": " + error.rule + "\n" + translate(error.detail)
    if (error.conflict) text += "\n" + translate("冲突条目") + ": " + JSON.stringify(error.conflict)
    return text
}
