.pragma library

// Turns a confirm request into readable sections. Display only: the request,
// its id and the reply sent back are never changed. Labels are Chinese source
// strings that the dialog passes through I18n.t.

// Pi tool approvals: "原因：…\n\n原始命令：\n…" (or the English form).
function isRememberablePrefix(prefix) {
    return typeof prefix === "string" && /^[a-z][a-z0-9-]*(?:\.exe)?(?: [a-z0-9-]+)?$/i.test(prefix)
}

function pi(request) {
    var match = String(request.detail || "").match(/^(?:原因：|Reason: )([\s\S]*?)\n\n(原始[^\n：]*|Original [^\n:]*)[：:]\n([\s\S]*)$/)
    if (!match) return null
    var sections = [{label: "原因", text: match[1], mono: false}, {label: match[2], text: match[3], mono: true}]
    if (isRememberablePrefix(request.rememberPrefix))
        sections.push({label: "以后允许的命令前缀", text: request.rememberPrefix, mono: true})
    return {structured: true, sections: sections}
}

function present(request) {
    request = request || {}
    if (request.method !== "confirm") return {structured: false}
    return pi(request) || {structured: false}
}
