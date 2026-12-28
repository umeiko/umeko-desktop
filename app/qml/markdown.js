.pragma library

// Formulas: $$..$$, \[..\], \(..\) and $..$. A delimiter may only touch space,
// punctuation or CJK text. Numeric formulas need a paired closing $, code spans are
// skipped and backslash escapes are respected. Compiled once.
const MATH_EDGE = /[\s!-\/:-@\[-`{-~ -⁯⺀-鿿　-〿豈-﫿︰-﹏＀-￯]/
const MATH_DIGIT = /[0-9]/
const NUMERIC_MATH = /^\d+(?:\.\d+)?(?:$|\s*(?:[-=+!^_*/<>\\(]|[A-Za-z](?![A-Za-z])))/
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
            if (next === undefined || MATH_SPACE.test(next) || !mathEdge(prev)) continue
            let close = -1
            for (let i = from + 1; i < text.length; i++) {
                const ch = text[i]
                if (ch === "\n" || ch === "`") break
                if (ch === "\\") { i++; continue }
                if (ch !== "$") continue
                if (MATH_SPACE.test(text[i - 1]) || text[i + 1] === "$") break
                const after = text[i + 1]
                if (MATH_DIGIT.test(after || "") || !mathEdge(after)) break
                close = i
                break
            }
            if (close < 0) continue
            const tex = text.slice(from, close)
            // Do not pair a currency amount with the start of a later formula
            // such as "cost $15, then evaluate $\frac{1}{2}$".
            if (MATH_DIGIT.test(next) && !NUMERIC_MATH.test(tex)) continue
            spans.push({start: at, end: close + 1, tex, display: false, closed: true})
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

// Leading quote markers and an optional list marker of a line.
const BLOCK_MARKER = /^[ \t]*(?:>[ \t]*)*(?:(?:[-*+]|\d{1,9}[.)])[ \t]+)?/
const CONTAINER = /^[ \t]*(?:>[ \t]*)*/
const LIST_MARKER = /[-*+]|\d{1,9}[.)]/
// After its container prefix, a line that starts its own block (or is blank)
// is not part of the paragraph before it.
const BLOCK_START = /^(?:$|[-*+][ \t]|\d{1,9}[.)][ \t]|#{1,6}(?:[ \t]|$)|```|~~~|\||(?:=+|-+)[ \t]*$)/
const NON_SPACE = /\S/
const TRAILING_SPACE = /[ \t]+$/
const ONLY_MARKERS = /^(?:\s|>|[-*+](?=[ \t])|\d{1,9}[.)](?=[ \t])|#{1,6}(?=[ \t]))*$/
const SPACER = "\u200a"  // hair space

function lineAt(text, start) {
    const end = text.indexOf("\n", start)
    return text.slice(start, end < 0 ? text.length : end)
}

// Where a display formula's paragraph begins, and the prefix that keeps a new
// line inside the same quotes and list item: quote markers stay, a list marker
// becomes spaces of the same width.
function hasListMarker(line) {
    return BLOCK_MARKER.exec(line)[0].length > CONTAINER.exec(line)[0].length
}

function paragraphOf(text, lineStart) {
    let start = lineStart
    // Walk up while the line continues the paragraph above it; a list item's
    // first line is where its paragraph begins.
    while (start > 0 && !hasListMarker(lineAt(text, start))) {
        const previous = text.lastIndexOf("\n", start - 2) + 1
        const line = lineAt(text, previous)
        if (!hasListMarker(line) && BLOCK_START.test(line.replace(CONTAINER, ""))) break
        start = previous
    }
    const marker = BLOCK_MARKER.exec(lineAt(text, start))[0]
    return {start: start, prefix: marker.replace(LIST_MARKER, m => " ".repeat(m.length))}
}

// Whether a display formula can be its own paragraph: not inside a heading or
// a table row, where a paragraph break would end the heading or the table.
function ownParagraph(text, lineStart, span) {
    const line = lineAt(text, lineStart)
    const body = line.replace(BLOCK_MARKER, "")
    if (/^#{1,6}(?:[ \t]|$)/.test(body)) return false
    const lineEnd = text.indexOf("\n", span.end)
    return (text.slice(lineStart, span.start) + text.slice(span.end, lineEnd < 0 ? text.length : lineEnd)).indexOf("|") < 0
}

// A finished formula image becomes a self-closing <img>; anything else stays as
// its literal source. `held` (optional, per text block while streaming) keeps the
// last image shown at each formula position, so an edited or not yet finished
// formula keeps its previous picture instead of falling back to source.
//
// A finished display formula becomes its own paragraph inside the same list item
// or quote (blank lines with the container's prefix), so it is not merged into the
// text around it, never gets a list marker of its own and can be centred. The
// same paragraphs are produced whether the formula is an image or still source.
function mathMarkup(text, table, held) {
    const spans = mathSpans(text)
    if (!spans.length) return text
    let result = "", copied = 0, fresh = false
    for (const span of spans) {
        const name = (span.display ? "D" : "I") + span.tex
        let image = table[name]
        if (held) {
            const previous = held[span.start]
            if (image) held[span.start] = {image: image, display: span.display}
            else if (previous && previous.display === span.display) image = previous.image
        }
        const lineStart = text.lastIndexOf("\n", span.start - 1) + 1
        const own = span.display && span.closed && ownParagraph(text, lineStart, span)
        // A new paragraph was just opened after the previous formula and only
        // spaces lie between it and this one.
        const opened = fresh && !NON_SPACE.test(text.slice(copied, span.start))
        fresh = false
        let prefix = ""
        if (own) {
            const paragraph = paragraphOf(text, lineStart)
            prefix = paragraph.prefix
            const blank = "\n" + prefix.replace(TRAILING_SPACE, "") + "\n" + prefix
            if (opened) {
                // Already at the start of a paragraph of its own.
            } else if (NON_SPACE.test(text.slice(lineStart, span.start).replace(BLOCK_MARKER, ""))) {
                result += text.slice(copied, span.start).replace(TRAILING_SPACE, "") + blank
            } else if (lineStart > paragraph.start) {
                result += text.slice(copied, lineStart) + blank.slice(1)
            } else result += text.slice(copied, span.start)
        } else result += text.slice(copied, span.start)
        if (image) {
            // Qt's Markdown importer drops the list, quote or heading around the
            // document's first inline content when that content is HTML; a hair
            // space before such a first image keeps the structure.
            // Qt Quick places an image that starts a line at the line's left edge,
            // ignoring the paragraph's alignment, and an image right after a list
            // marker against the marker's baseline instead of the line's
            // (qquicktextnodeengine.cpp addImage). After a hair space it
            // follows the aligned text on the line's baseline.
            if (ONLY_MARKERS.test(result) || own || !NON_SPACE.test(text.slice(lineStart, span.start).replace(BLOCK_MARKER, "")))
                result += SPACER
            // An <img> alone on its line (also after a list or quote marker) would
            // start a raw HTML block that swallows the following lines; an empty
            // comment after it keeps it inside the paragraph.
            // The image's font size sets where Qt's middle alignment puts it, so
            // the formula's baseline meets the text baseline (math_render.py).
            result += '<img src="' + image.src + '" width="' + image.w + '" height="' + image.h + '" align="middle"'
                + (image.f ? ' style="font-size:' + image.f + 'px"' : '') + ' /><!-- -->'
        } else result += text.slice(span.start, span.end).replace(MATH_ESCAPE, "\\$&")
        copied = span.end
        if (!own) continue
        const blank = "\n" + prefix.replace(TRAILING_SPACE, "") + "\n" + prefix
        let lineEnd = text.indexOf("\n", span.end)
        if (lineEnd < 0) lineEnd = text.length
        const rest = text.slice(span.end, lineEnd)
        if (NON_SPACE.test(rest)) {
            result += blank
            copied = span.end + rest.length - rest.replace(/^[ \t]+/, "").length
            fresh = true
        } else if (lineEnd < text.length) {
            const next = lineAt(text, lineEnd + 1)
            if (!BLOCK_START.test(next.replace(CONTAINER, ""))) {
                // The paragraph goes on below the formula: start a new one there,
                // with the container prefix in place of the line's own.
                result += blank
                copied = lineEnd + 1 + CONTAINER.exec(next)[0].length
                fresh = true
            }
        }
    }
    return result + text.slice(copied)
}

// Qt 6.10's Markdown importer loses following table text after an unclosed
// HTML br fragment. Close real breaks, preserving escaped text and code spans.
// With a formula `table` (from the math renderer), formulas become images.
function forQt(text, table, held, replyFiles) {
    if (table) text = mathMarkup(text, table, held)
    if (!/<br\s*>/i.test(text) && !(replyFiles && text.includes("]("))) return text
    const tokens = /\\[\\`<\[]|`+|<br\s*>|\[([^\[\]\r\n]*)\]\(([^()\r\n]+)\)/gi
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
        } else if (replyFiles && match[2] && text[match.index - 1] !== "!") {
            // Both renderers preserve fragment anchors. The native renderer drops
            // relative destinations, and Qt rejects unescaped spaces in them.
            const target = match[2].trim()
            if (/^(?:www\.|#|https?:)/i.test(target)) continue
            result += text.slice(copied, match.index) + "[" + match[1] + "](#reply-file-" + encodeURIComponent(target) + ")"
            copied = tokens.lastIndex
        }
    }
    return result + text.slice(copied)
}

function stripCodePrefix(line, quoteDepth, spaceCols) {
    let text = line.replace(/\r$/, "")
    for (let i = 0; i < quoteDepth; i++) {
        const m = /^[ \t]*>[ \t]?/.exec(text)
        if (!m) break
        text = text.slice(m[0].length)
    }
    let removed = 0
    while (removed < spaceCols && text.length > 0) {
        if (text[0] === " ") { text = text.slice(1); removed += 1 }
        else if (text[0] === "\t") { text = text.slice(1); removed += 4 }
        else break
    }
    return text
}

function blocks(text, markdown, compact) {
    if (compact) {
        text = text.replace(/^[\r\n]+|[\r\n]+$/g, "")
        if (!text.length) return []
    }
    if (!markdown) return [{code:false, text:text}]
    const lines = text.split("\n"), result = []
    let prose = [], code = [], fence = "", language = "", indent = 0, quoteDepth = 0, spaceCols = 0
    function flush() { if (prose.length) { result.push({code:false,text:prose.join("\n")}); prose=[] } }
    for (let line of lines) {
        if (!fence) {
            const match = /^((?:[ \t]*>[ \t]*)*)([ \t]*)(`{3,}|~{3,})([^\r]*)\r?$/.exec(line)
            if (match && !(match[3][0] === "`" && match[4].indexOf("`") >= 0)) {
                flush()
                quoteDepth = (match[1].match(/>/g) || []).length
                spaceCols = match[2].replace(/\t/g, "    ").length
                // Standard top-level fences with 0..3 leading spaces keep indent=0;
                // nested fences inside lists (>=2 spaces after list item) or quotes indent cleanly.
                indent = quoteDepth + (spaceCols >= 4 ? Math.min(2, Math.floor(spaceCols / 2)) : (quoteDepth === 0 && spaceCols >= 2 && prose.length === 0 && result.length > 0 ? 1 : 0))
                if (quoteDepth === 0 && spaceCols >= 2 && spaceCols < 4 && result.length === 0) indent = 0
                fence = match[3]
                language = match[4].trim().split(/\s+/)[0]
                code = []
            } else prose.push(line)
        } else {
            const stripped = stripCodePrefix(line, quoteDepth, spaceCols)
            const close = /^[ \t]*(`{3,}|~{3,})\s*$/.exec(stripped)
            if (close && close[1][0] === fence[0] && close[1].length >= fence.length) {
                result.push({code:true, text:code.join("\n"), language:language, indent:indent})
                fence = ""; code = []; indent = 0; quoteDepth = 0; spaceCols = 0
            } else code.push(stripped)
        }
    }
    if (fence) {
        const block = {code:true, text:code.join("\n"), language:language, indent:indent}
        if (language.toLowerCase() === "mermaid") block.incomplete = true
        result.push(block)
    }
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
