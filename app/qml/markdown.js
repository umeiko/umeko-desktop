.pragma library

// Formulas: $$..$$, \[..\], \(..\) and $..$. A delimiter may only touch space,
// punctuation or CJK text, "$" followed by a digit is money, code spans are
// skipped and backslash escapes are respected. Compiled once.
const MATH_EDGE = /[\s!-\/:-@\[-`{-~ -⁯⺀-鿿　-〿豈-﫿︰-﹏＀-￯]/
const MATH_DIGIT = /[0-9]/
const MATH_SPACE = /\s/
const MATH_TOKEN = /\\\\|\\\$|\\\[|\\\(|`+|\$\$|\$/g
const MATH_ESCAPE = /[!-\/:-@\[-`{-~]/g

function mathEdge(ch) { return ch === undefined || ch === "" || MATH_EDGE.test(ch) }

// [{start, end, tex, display, closed}] in source order. closed:false only for
// the last span, when the text ends inside $$, \[ or \( (a streaming reply).
function mathSpans(text) {
    const spans = []
    if (text.indexOf("$") < 0 && text.indexOf("\\") < 0) return spans
    MATH_TOKEN.lastIndex = 0
    let match
    while ((match = MATH_TOKEN.exec(text)) !== null) {
        const token = match[0], at = match.index
        if (token === "\\\\" || token === "\\$") continue
        if (token[0] === "`") {
            let end = text.indexOf(token, at + token.length)
            while (end >= 0 && (text[end + token.length] === "`" || text[end - 1] === "`")) end = text.indexOf(token, end + 1)
            if (end >= 0) MATH_TOKEN.lastIndex = end + token.length
            continue
        }
        let closer, display
        const from = at + token.length
        if (token === "$$") { closer = "$$"; display = true }
        else if (token === "\\[") { closer = "\\]"; display = true }
        else if (token === "\\(") { closer = "\\)"; display = false }
        else {
            const next = text[from], prev = at > 0 ? text[at - 1] : ""
            if (next === undefined || MATH_SPACE.test(next) || MATH_DIGIT.test(next) || !mathEdge(prev)) continue
            let close = -1
            for (let i = from + 1; i < text.length; i++) {
                const ch = text[i]
                if (ch === "\n") break
                if (ch === "\\") { i++; continue }
                if (ch !== "$") continue
                if (MATH_SPACE.test(text[i - 1]) || text[i + 1] === "$") break
                const after = text[i + 1]
                if (MATH_DIGIT.test(after || "") || !mathEdge(after)) break
                close = i
                break
            }
            if (close < 0) continue
            spans.push({start: at, end: close + 1, tex: text.slice(from, close), display: false, closed: true})
            MATH_TOKEN.lastIndex = close + 1
            continue
        }
        let end = -1
        for (let i = from; i <= text.length - closer.length; i++) {
            if (text[i] === "\\" && (text[i + 1] === "\\" || text[i + 1] === "$")) { i++; continue }
            if (text.startsWith(closer, i)) { end = i; break }
        }
        if (end < 0) {
            if (text.slice(from).trim().length) spans.push({start: at, end: text.length, tex: text.slice(from), display: display, closed: false})
            break
        }
        const tex = text.slice(from, end)
        if (tex.trim().length) spans.push({start: at, end: end + closer.length, tex: tex, display: display, closed: true})
        MATH_TOKEN.lastIndex = end + closer.length
    }
    return spans
}

// Requests for the formula table: unique {tex, display}.
function mathRequests(spans) {
    const seen = {}, result = []
    for (const span of spans) {
        const name = (span.display ? "D" : "I") + span.tex
        if (seen[name]) continue
        seen[name] = true
        result.push({tex: span.tex, display: span.display})
    }
    return result
}

const BLOCK_MARKER = /^[ \t]*(?:>[ \t]*)*(?:(?:[-*+]|\d{1,9}[.)])[ \t]+)?/
// A line that starts its own block ends the paragraph before it.
const BLOCK_START = /^[ \t]*(?:$|>|[-*+][ \t]|\d{1,9}[.)][ \t]|#{1,6}[ \t]|```|~~~|\|)/
const HARD_BREAK = /(?: {2,}|\\)$/
const NON_SPACE = /\S/
const SOFT_BREAK = /^[ \t]*\n[ \t]*/

// Where a display formula needs line breaks so it sits on its own line inside
// its paragraph: [before, after, characters of a soft line break to drop after].
function displayBreaks(text, span) {
    const lineStart = text.lastIndexOf("\n", span.start - 1) + 1
    let before = NON_SPACE.test(text.slice(lineStart, span.start).replace(BLOCK_MARKER, ""))
    if (!before && lineStart > 0 && !BLOCK_START.test(text.slice(lineStart, span.start + 1))) {
        // The formula begins a continuation line: the previous line flows into
        // it unless it ended with a hard break or was blank.
        const previous = text.slice(text.lastIndexOf("\n", lineStart - 2) + 1, lineStart - 1)
        before = NON_SPACE.test(previous) && !HARD_BREAK.test(previous)
    }
    let lineEnd = text.indexOf("\n", span.end)
    if (lineEnd < 0) lineEnd = text.length
    const rest = text.slice(span.end, lineEnd)
    if (NON_SPACE.test(rest)) return [before, true, 0]
    if (lineEnd >= text.length || HARD_BREAK.test(rest)) return [before, false, 0]
    const next = text.slice(lineEnd + 1, text.indexOf("\n", lineEnd + 1) < 0 ? text.length : text.indexOf("\n", lineEnd + 1))
    if (BLOCK_START.test(next)) return [before, false, 0]
    // A soft break into more paragraph text: break the line here instead.
    return [before, true, SOFT_BREAK.exec(text.slice(span.end, span.end + 400))[0].length]
}

// A finished formula image becomes a self-closing <img>; anything else stays as
// its literal source. `held` (optional, per text block while streaming) keeps the
// last image shown at each formula position, so an edited or not yet finished
// formula keeps its previous picture instead of falling back to source.
function mathMarkup(text, table, held) {
    const spans = mathSpans(text)
    if (!spans.length) return text
    let result = "", copied = 0
    for (const span of spans) {
        const name = (span.display ? "D" : "I") + span.tex
        let image = table[name]
        if (held) {
            const previous = held[span.start]
            if (image) held[span.start] = {image: image, display: span.display}
            else if (previous && previous.display === span.display) image = previous.image
        }
        result += text.slice(copied, span.start)
        // A display formula gets its own line inside the paragraph.
        const breaks = span.display && span.closed ? displayBreaks(text, span) : [false, false, 0]
        if (breaks[0]) result += "<br/>"
        if (image) {
            // An <img> alone on its line (also after a list or quote marker) would
            // start a raw HTML block that swallows the following lines; an empty
            // comment after it keeps it inside the paragraph.
            result += '<img src="' + image.src + '" width="' + image.w + '" height="' + image.h + '" align="middle" /><!-- -->'
        } else result += text.slice(span.start, span.end).replace(MATH_ESCAPE, "\\$&")
        copied = span.end
        if (breaks[1]) {
            result += "<br/>"
            // Kept, the soft line break would start the next line with a space.
            copied += breaks[2]
        }
    }
    return result + text.slice(copied)
}

// Qt 6.10's Markdown importer loses following table text after an unclosed
// HTML br fragment. Close real breaks, preserving escaped text and code spans.
// With a formula `table` (from the math renderer), formulas become images.
function forQt(text, table, held) {
    if (table) text = mathMarkup(text, table, held)
    if (!/<br\s*>/i.test(text)) return text
    const tokens = /\\[\\`<]|`+|<br\s*>/gi
    const ticks = /`+/g, runs = {}, cursors = {}
    let run
    while ((run = ticks.exec(text)) !== null) {
        const size = run[0].length
        if (!runs[size]) runs[size] = []
        runs[size].push([run.index, ticks.lastIndex])
    }
    let result = "", copied = 0, match
    while ((match = tokens.exec(text)) !== null) {
        if (match[0][0] === "`") {
            const size = match[0].length, closing = runs[size]
            let index = cursors[size] || 0
            while (index < closing.length && closing[index][0] < tokens.lastIndex) index++
            cursors[size] = index
            if (index < closing.length) tokens.lastIndex = closing[index][1]
        } else if (match[0][0] === "<") {
            result += text.slice(copied, match.index) + "<br/>"
            copied = tokens.lastIndex
        }
    }
    return result + text.slice(copied)
}

function blocks(text, markdown, compact) {
    if (compact) {
        text = text.replace(/^[\r\n]+|[\r\n]+$/g, "")
        if (!text.length) return []
    }
    if (!markdown) return [{code:false, text:text}]
    const lines = text.split("\n"), result = []
    let prose = [], code = [], fence = "", language = ""
    function flush() { if (prose.length) { result.push({code:false,text:prose.join("\n")}); prose=[] } }
    for (let line of lines) {
        if (!fence) {
            const match = /^ {0,3}(`{3,}|~{3,})([^\r]*)\r?$/.exec(line)
            if (match && !(match[1][0] === "`" && match[2].indexOf("`") >= 0)) {
                flush(); fence=match[1]; language=match[2].trim().split(/\s+/)[0]; code=[]
            } else prose.push(line)
        } else {
            const close = /^ {0,3}(`{3,}|~{3,})\s*$/.exec(line)
            if (close && close[1][0] === fence[0] && close[1].length >= fence.length) {
                result.push({code:true,text:code.join("\n"),language:language}); fence=""; code=[]
            } else code.push(line.replace(/\r$/, ""))
        }
    }
    if (fence) result.push({code:true,text:code.join("\n"),language:language})
    flush()
    return result
}


function selectionSegments(message, row, expanded) {
    const segments = message.role === "user" || message.continuation ? [] : [{block:-100000,text:"umeko",markdown:false}]
            const activity = message.activity || []
            if (activity.length) {
                for (let stepIndex = 0; stepIndex < activity.length; stepIndex++) {
                    const step = activity[stepIndex]
                    if (step.kind === "text") {
                        blocks(step.text || "", !step.error, stepIndex < activity.length - 1).forEach((block, index) => segments.push({block:step.blockOffset + index,text:block.text,markdown:!step.error && !block.code,copyPrefix:index === 0 ? step._copyPrefix || "" : "",copyJoin:index === 0 ? step._copyJoin || "" : ""}))
                    } else if (step.kind === "thinking" && expanded[row + ":" + step.blockOffset]) {
                        segments.push({block:step.blockOffset,text:step.text,markdown:false})
                    } else if (step.kind === "media") {
                        (step.items || []).forEach((item, index) => {
                            const key = step.blockOffset + index * 3
                            segments.push({block:key,text:item.title || item.name || "",markdown:false})
                            if (item.kind === "image" && item.preview && item.caption) segments.push({block:key + 1,text:item.caption,markdown:false})
                        })
                    } else if (step.kind === "tools") {
                        step.tools.forEach((tool, index) => {
                            const key = step.blockOffset + index + 1
                            if (expanded[row + ":" + key]) segments.push({block:key,text:JSON.stringify(tool.arguments || {}, null, 2) + (tool.result ? "\n\n" + tool.result : ""),markdown:false})
                        })
                    }
                }
            } else {
                const markdown = message.role === "assistant" && !message.error
                blocks(message.text || "", markdown).forEach((block, index) => segments.push({block:index,text:block.text,markdown:markdown && !block.code,copyPrefix:index === 0 ? message._copyPrefix || "" : "",copyJoin:index === 0 ? message._copyJoin || "" : ""}))
                if (message.role === "user") (message.attachments || []).forEach((item, index) => segments.push({block:10000 + index,text:item.name,markdown:false}))
            }
    return segments
}
