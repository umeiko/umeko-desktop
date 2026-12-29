.pragma library

// Runs inside the page's world on WKWebView, WebView2 and Qt WebEngine.
// Never put host objects, permission decisions or a callable bridge here.
// Pass a JSON literal containing only data, never concatenate untrusted source code.
function script(request) {
    const args = {}
    for (const key of ["action", "url", "ref", "text", "key", "value", "direction"])
        if (typeof request[key] === "string") args[key] = request[key]
    if (request.locateOnly === true) args.locateOnly = true
    if (request.expectedPoint !== undefined) {
        args.expectedPoint = {}
        for (const key of ["x", "y", "width", "height"])
            if (Number.isFinite(request.expectedPoint?.[key])) args.expectedPoint[key] = request.expectedPoint[key]
    }
    if (typeof request.selector === "string") args.selector = request.selector
    for (const key of ["offset","x","y","pixels"])
        if (Number.isInteger(request[key])) args[key] = request[key]
    const data = JSON.stringify(args).replace(/\u2028/g, "\\u2028").replace(/\u2029/g, "\\u2029")
    return implementation + "(" + data + ")"
}

var implementation = `(request => {
    const fail = error => JSON.stringify({ok:false, error})
    const stale = () => fail("Page or element changed. Take a fresh snapshot.")
    try {
        const {action, url, ref} = request
        if (window !== window.top || !/^https?:$/.test(location.protocol) || typeof url !== "string" || url.length > 8192)
            return fail("Unsupported page context.")
        // WebView2 can retain its native URL after pushState/replaceState.
        // Only re-observe within the host-approved origin. Keep the exact live
        // route in the document, never exporting SPA query strings or hashes.
        const host = new URL(url), route = new URL(location.href)
        if (route.origin !== host.origin || host.username || host.password || route.username || route.password
                || route.href.length > 8192)
            return fail("Page origin changed. Check the active tab before continuing.")
        const storage = Symbol.for("umeko.browser.refs")
        if (!document.body) return fail("Page body not ready.")
        if (!["snapshot","text","scroll","resize"].includes(action) &&
                (document[storage]?.url !== url || document[storage]?.route !== route.href)) return stale()
        function contentState(text, elements) {
            // A redirect can finish long before a client-side form is mounted.
            // A title and footer links alone are not evidence of a usable form.
            if (elements?.some(row => row.role !== "link")) return ""
            const middle = document.elementFromPoint(innerWidth / 2, innerHeight / 2)
            if (middle instanceof HTMLIFrameElement) return "embedded"
            if (text.length > 512) return ""
            if (!text.trim() && document.scripts.length) return "rendering"
            if (middle?.matches("section:empty,main:empty,div:empty,[role=main]:empty")
                    && middle.clientHeight > innerHeight * 0.4 && middle.clientWidth > innerWidth * 0.5)
                return "empty-panel"
            if (document.querySelector('[aria-busy="true"],[role="progressbar"]')?.getClientRects().length)
                return "rendering"
            return ""
        }
        if (action === "text") {
            const nodes = request.selector ? document.querySelectorAll(request.selector) : [document.body]
            if (!nodes.length) return fail("Selector not found.")
            const offset = request.offset || 0
            let text = "", size = 0
            for (const el of nodes) {
                if (!el.getClientRects().length) continue
                const part = (size ? "\\n" : "") + (el.innerText || "")
                text += part.slice(Math.max(0,offset-size), Math.max(0,offset+24001-size))
                size += part.length
                if (size > offset+24000) break
            }
            let end = Math.min(24000,text.length)
            if (end && text.charCodeAt(end-1) >= 0xd800 && text.charCodeAt(end-1) <= 0xdbff) end--
            // Link repeated, non-interactive rows to a CSS capture without
            // exposing HTML, attributes or form values. Index includes hidden
            // siblings so nth-child always addresses the observed DOM row.
            let items
            if (request.selector && nodes.length === 1 && !offset && text && request.selector.length <= 400) {
                const children = nodes[0].children
                if (children.length > 1) {
                    const prefix = ":is(" + request.selector + ") > :nth-child("
                    const rows = []
                    for (let i=0; i < Math.min(children.length,128); ++i) {
                        const child = children[i]
                        if (!child.getClientRects().length || getComputedStyle(child).visibility !== "visible") continue
                        const label = (child.innerText || "").trim().slice(0,40)
                        if (label) rows.push([i+1,label])
                    }
                    if (rows.length > 0) items = {childCount:children.length,
                        selectorTemplate:prefix+"N)", rows}
                }
            }
            return JSON.stringify({ok:true,contentState:!offset && !request.selector && contentState(text),text:text.slice(0,end),items,contentType:document.contentType,
                charset:document.characterSet, nextOffset:text.length > end ? offset+end : null})
        }
        const pointAt = (x,y) => ({x,y,width:innerWidth,height:innerHeight})
        const located = point => JSON.stringify({ok:true, point})
        function matchesPoint(point) {
            const expected = request.expectedPoint
            return !expected || (expected.width === point.width && expected.height === point.height
                && Number.isFinite(expected.x) && Number.isFinite(expected.y)
                && Math.hypot(point.x - expected.x, point.y - expected.y) <= 4)
        }
        const root = document.scrollingElement || document.documentElement
        const scroll = (el = root) => ({
            x:el === root ? scrollX : el.scrollLeft, y:el === root ? scrollY : el.scrollTop,
            width:el.scrollWidth, height:el.scrollHeight,
            viewportWidth:el === root ? innerWidth : el.clientWidth,
            viewportHeight:el === root ? innerHeight : el.clientHeight,
            maxX:Math.max(0, el.scrollWidth - el.clientWidth), maxY:Math.max(0, el.scrollHeight - el.clientHeight)
        })
        if (action === "resize") return JSON.stringify({ok:true, action, scroll:scroll()})
        if (action === "scroll") {
            const {direction, pixels, x, y, selector} = request
            const absolute = x !== undefined || y !== undefined
            const step = ["left","right","up","down"].includes(direction)
            if ((absolute ? direction !== undefined : !step && !["top","bottom","start","end"].includes(direction))
                    || (pixels !== undefined && (!step || pixels <= 0))
                    || [pixels,x,y].some(n => n !== undefined && Math.abs(n) > 1e7))
                return fail("Choose a scroll direction or absolute x and/or y.")
            let el = root
            if (selector) {
                try { el = document.querySelector(selector) } catch { return fail("Invalid scroll selector.") }
                if (!el) return fail("Scroll panel not found.")
            }
            const horizontal = ["left","right","start","end"].includes(direction) || x !== undefined
            const before = scroll(el)
            const amount = pixels ?? Math.max(1, Math.round((horizontal ? before.viewportWidth : before.viewportHeight) * 0.8))
            const left = x ?? (direction === "start" ? 0 : direction === "end" ? before.maxX :
                before.x + (direction === "right" ? amount : direction === "left" ? -amount : 0))
            const top = y ?? (direction === "top" ? 0 : direction === "bottom" ? before.maxY :
                before.y + (direction === "down" ? amount : direction === "up" ? -amount : 0))
            const rect = el === root ? {left:0,top:0,right:innerWidth,bottom:innerHeight} : el.getBoundingClientRect()
            const l = Math.max(0,rect.left), t = Math.max(0,rect.top)
            const w = Math.min(innerWidth,rect.right) - l, h = Math.min(innerHeight,rect.bottom) - t
            if (!(w > 0 && h > 0)) return fail("Scroll panel outside the viewport. Scroll the page first.")
            const point = pointAt(l+w*(horizontal ? (left < before.x ? 0.25 : 0.75) : 0.92),
                                  t+h*(horizontal ? 0.92 : (top < before.y ? 0.25 : 0.75)))
            if (!matchesPoint(point)) return stale()
            // Pin the panel during pointer movement without requiring a prior model snapshot.
            const origin = Symbol.for("umeko.browser.scroll")
            if (request.locateOnly) {
                document[origin] = {el, route:location.href}
                return located(point)
            }
            if (request.expectedPoint && (document[origin]?.el !== el || document[origin]?.route !== location.href))
                return stale()
            delete document[origin]
            const target = el === root ? window : el
            target.scrollTo({left, top, behavior:"instant"})
            const after = scroll(el)
            return JSON.stringify({ok:true,action,scroll:after,moved:after.x !== before.x || after.y !== before.y})
        }

        const clip = (s, limit) => s.slice(0,limit).replace(/[\\ud800-\\udbff]$/, "")
        const clean = (text, max = 160) => clip((text || "").slice(0, max * 3).replace(/\\s+/g," ").trim(), max)
        const sensitive = /password|passcode|passwd|\\bpin\\b|pin[-_ ]?code|secret|token|api[-_ ]?key|otp|one[-_ ]?time|verification[-_ ]?code|security[-_ ]?code|card[-_ ]?(number|no)|credit[-_ ]?card|cvv|cvc|cc-|密码|口令|验证码|密钥|银行卡|信用卡/i
        const editable = el => el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement
        const privateField = el => {
            if (!editable(el) && !(el instanceof HTMLSelectElement)) return false
            if (["hidden","file","password"].includes(el.type)) return true
            return sensitive.test([el.name, el.id, el.autocomplete, el.placeholder,
                el.getAttribute("aria-label"), el.labels?.[0]?.innerText].join(" "))
        }
        function hidden(el) {
            if (el.matches("[hidden],[inert],[aria-hidden=true],script,style,template,noscript,iframe,object,embed,option")) return true
            const style = getComputedStyle(el)
            return style.display === "none" || style.visibility !== "visible" || style.opacity === "0"
        }
        function exposed(el) {
            for (let p = el; p; p = p.parentElement)
                if (hidden(p) || p.isContentEditable || privateField(p)) return false
            return true
        }
        function hit(el, rect) {
            const left = Math.max(0, rect.left), right = Math.min(innerWidth, rect.right)
            const top = Math.max(0, rect.top), bottom = Math.min(innerHeight, rect.bottom)
            if (right <= left || bottom <= top) return false
            const x = (left + right)/2, y = (top + bottom)/2
            const node = document.elementFromPoint(x,y)
            return node && (node === el || el.contains(node)) && pointAt(x,y)
        }

        const allowedURL = value => {
            try {
                const u = new URL(value, document.baseURI)
                return /^https?:$/.test(u.protocol) && !u.username && !u.password
            } catch { return false }
        }
        function targetAllowed(el) {
            const link = el.closest("a[href]")
            const form = el.form
            if (!link && !form) return true
            const baseTarget = document.querySelector("base[target]")?.target
            function sameTab(target) { return !target || target.toLowerCase() === "_self" }
            if (link && (!allowedURL(link.href) || link.hasAttribute("download")
                    || !sameTab(link.target || baseTarget))) return false
            if (form && (!allowedURL(form.action) || !sameTab(form.target || baseTarget)
                    || (el.hasAttribute("formaction") && !allowedURL(el.formAction))
                    || !sameTab(el.formTarget))) return false
            return true
        }
        function visibleOption(o) {
            return !o.closest("[hidden],[aria-hidden=true]") && o.value.length <= 256
                && getComputedStyle(o).display !== "none"
        }
        // A repeated action ("Add", "Delete") needs the item it acts on. Scan
        // each visible group only once per snapshot, never across sibling rows.
        const groupSelector = "article,li,tr,fieldset,[role=article],[role=listitem],[role=row]"
        const contexts = action === "snapshot" ? new WeakMap() : null
        function itemContext(el) {
            const group = el.parentElement?.closest(groupSelector)
            if (!group) return ""
            if (contexts?.has(group)) return contexts.get(group)
            const walker = document.createTreeWalker(group, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT)
            const range = document.createRange()
            let title = ""
            for (let i = 0; i < 48; i++) {
                const node = walker.nextNode()
                if (!node) break
                if (node.nodeType !== 3) continue
                const parent = node.parentElement
                if (parent.closest(groupSelector) !== group
                        || parent.closest("button,[role=button],input,textarea,select,label") || !exposed(parent)) continue
                const text = clean(node.data, 100)
                if (!text || sensitive.test(text)) continue
                range.selectNodeContents(node)
                if (!hit(parent, range.getBoundingClientRect())) continue
                if (parent.closest("h1,h2,h3,h4,h5,h6,legend,th,[role=heading],[role=rowheader],strong,b")) {
                    title = text
                    break
                }
                if (!title) title = text
            }
            contexts?.set(group, title)
            return title
        }
        function describe(el, point) {
            const type = el.type
            let role = el.getAttribute("role")?.split(" ")[0]
            if (el.matches("a[href]")) role = "link"
            else if (el instanceof HTMLButtonElement) role = "button"
            else if (el instanceof HTMLSelectElement) role = "combobox"
            else if (el instanceof HTMLTextAreaElement) role = "textbox"
            else if (el instanceof HTMLInputElement) {
                if (["text","url","email","number","tel"].includes(type)) role = "textbox"
                else if (type === "search") role = "searchbox"
                else if (["button","submit"].includes(type)) role = "button"
                else if (["checkbox","radio"].includes(type)) role = type
                else return null
            } else if (!["button","tab","link","menuitem","checkbox","radio","switch","option","combobox"].includes(role)) {
                return null
            }
            if (el.matches(":disabled") || el.closest("[aria-disabled=true]") || !targetAllowed(el)
                    || !(point || hit(el, el.getBoundingClientRect()))) return null
            const label = el.getAttribute("aria-labelledby")?.split(/\\s+/).slice(0,4)
                .map(id => document.getElementById(id)).filter(node => node && exposed(node))
                .map(node => clean(node.innerText)).join(" ")
            const native = el.labels?.[0]
            const name = clean(label || el.getAttribute("aria-label")
                || (native && exposed(native) && native.innerText) || el.placeholder
                || (role === "button" && el instanceof HTMLInputElement && el.value)
                || (!editable(el) && !el.options && el.innerText) || el.title || el.querySelector("img[alt]")?.alt || el.name)
            if (sensitive.test(name)) return null
            const row = {role,name}
            const context = itemContext(el)
            if (context && context !== name) row.context = context
            if (role === "link" && el.href && allowedURL(el.href) && el.href.length <= 1024
                    && !sensitive.test(el.href)) row.href = el.href
            if (type === "radio" || type === "checkbox") row.checked = el.checked
            if (el.hasAttribute("aria-checked")) row.checked = el.getAttribute("aria-checked") === "true"
            if (el.hasAttribute("aria-selected")) row.selected = el.getAttribute("aria-selected") === "true"
            if (el instanceof HTMLSelectElement) {
                row.options = []
                for (let i=0; i < Math.min(32, el.options.length); i++) {
                    const o = el.options[i]
                    if (!visibleOption(o)) continue
                    row.options.push({value:o.value, label:clean(o.label), disabled:o.matches(":disabled"), selected:o.selected})
                }
            }
            return row
        }
        // Keep the actual nodes, never resolve an old index against a new page.
        // Re-check the action identity too: virtualized lists may reuse nodes.
        function identity(el, row) {
            const link = el.closest("a[href]")
            return JSON.stringify([row, el.id, el.type, el.name, link?.href, el.form?.action,
                el.form?.method, el.formAction, el.formMethod])
        }
        if (action === "snapshot") {
            if (request.locateOnly || request.expectedPoint) return fail("No target to locate.")
            if (!exposed(document.body)) return fail("No visible page.")
            const id = "b" + Array.from(crypto.getRandomValues(new Uint8Array(8)),
                n => n.toString(16).padStart(2,"0")).join("") + "_"
            const nodes = new Map()
            const elements = []
            const range = document.createRange()
            let text = "", budget = 34000 - url.length, inspected = 0, truncated = false
            const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, {
                acceptNode(node) {
                    if (++inspected > 12000) throw new Error("limit")
                    if (node.nodeType === 1 && (hidden(node) || node.isContentEditable || privateField(node)))
                        return NodeFilter.FILTER_REJECT
                    return NodeFilter.FILTER_ACCEPT
                }
            })
            try {
                for (let node = walker.nextNode(); node; node = walker.nextNode()) {
                    if (node.nodeType === 3) {
                        const parent = node.parentElement
                        if (text.length >= 12000) { truncated = true; continue }
                        if (!parent || parent.matches("textarea,select") || !node.data.trim()) continue
                        range.selectNodeContents(node)
                        if (!hit(parent,range.getBoundingClientRect())) continue
                        const part = clean(node.data, 12001)
                        if (text.length + part.length + 1 > 12000) truncated = true
                        text = clip(text + (text ? "\\n" : "") + part,12000)
                        continue
                    }
                    const row = describe(node)
                    if (!row) continue
                    if (node.options?.length > row.options?.length) truncated = true
                    const key = id + elements.length
                    const item = {ref:key, ...row}
                    const size = JSON.stringify(item).length + 1
                    if (elements.length >= 100 || size > budget) { truncated = true; continue }
                    nodes.set(key, {node, identity:identity(node,row)})
                    elements.push(item)
                    budget -= size
                }
            } catch (error) {
                if (inspected <= 12000) throw error
                truncated = true
            }
            document[storage] = {url,route:route.href,nodes}
            const result = {ok:true, url, contentState:contentState(text,elements), title:clean(document.title,300), text, elements, scroll:scroll(), truncated, contentType:document.contentType, charset:document.characterSet}
            let output = JSON.stringify(result)
            if (output.length > 50000) {
                result.truncated = true
                // JSON escapes (especially quotes and controls) can exceed the
                // raw text allowance. Preserve as much useful text as possible.
                do {
                    result.text = clip(result.text, Math.floor(result.text.length / 2))
                    output = JSON.stringify(result)
                } while (result.text && output.length > 50000)
                if (output.length > 50000) return fail("Page too large.")
            }
            return output
        }

        const state = document[storage]
        const saved = state?.url === url && state.nodes.get(ref)
        function current(entry) {
            const el = entry?.node
            if (!el || !el.isConnected || el.ownerDocument !== document || !exposed(el)
                    || location.href !== state.route || document[storage] !== state) return false
            // The visible cursor and the action use the same clipped hit point.
            // Revalidate after focus too, since a page can reflow synchronously.
            const point = hit(el, el.getBoundingClientRect())
            if (!point || (entry === saved && !matchesPoint(point))) return false
            const row = describe(el,point)
            return row && identity(el,row) === entry.identity && point
        }
        const point = current(saved)
        if (!point) return stale()
        const el = saved.node
        const notify = () => {
            el.dispatchEvent(new Event("input", {bubbles:true, composed:true}))
            el.dispatchEvent(new Event("change", {bubbles:true}))
        }
        const enter = action === "press" && request.key === "Enter"
        if (action === "click") {
            if (request.locateOnly) return located(point)
            // A synthetic click has no native popup gesture in WebView2.
            // Forward just one synchronous HTTP(S) popup to the tab host.
            const original = window.open
            let popup
            function openTab(value, target) {
                if (["_top","_parent","_self"].includes(target))
                    return original.apply(window, arguments)
                if (popup === undefined) popup = value && allowedURL(value)
                    ? new URL(value, document.baseURI).href : ""
                return null
            }
            try {
                window.open = openTab
                el.click()
            } finally {
                if (window.open === openTab) window.open = original
            }
            if (popup !== undefined) {
                if (!popup || popup.length > 8192) return fail("Popup URL unavailable. Check the tab before continuing.")
                return JSON.stringify({ok:true, action, ref, popup})
            }
        } else if (action === "fill") {
            if (!editable(el) || el.readOnly || (el instanceof HTMLInputElement &&
                    !["text","url","search","email","tel","number"].includes(el.type)))
                return fail("Not an editable text field.")
            if (typeof request.text !== "string" || request.text.length > 2048
                    || (el.maxLength >= 0 && request.text.length > el.maxLength)) return fail("Invalid text length.")
            if (el.type === "number" && request.text !== "") {
                const probe = document.createElement("input")
                probe.type = "number"
                probe.value = request.text
                if (!probe.value) return fail("Invalid number.")
            }
            if (request.locateOnly) return located(point)
            const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype
            Object.getOwnPropertyDescriptor(proto,"value").set.call(el,request.text)
            notify()
        } else if (action === "select") {
            if (!(el instanceof HTMLSelectElement) || el.multiple || typeof request.value !== "string")
                return fail("Expected a single-choice select and option value.")
            const matches = Array.prototype.slice.call(el.options,0,32).filter(o => o.value === request.value && visibleOption(o))
            if (matches.length !== 1 || matches[0].matches(":disabled")) return fail("Option missing, disabled or ambiguous.")
            if (request.locateOnly) return located(point)
            el.selectedIndex = matches[0].index
            notify()
        } else if (action === "press") {
            const key = request.key
            if (!["Enter","Escape","ArrowDown","ArrowUp","Tab"].includes(key)) return fail("Unsupported key.")
            if (request.locateOnly) return located(point)
            const form = el.form
            const implicit = enter && form && el instanceof HTMLInputElement && !el.readOnly
                && ["search","text","email","url","tel","number"].includes(el.type)
            // Match the default submit button without inspecting sibling field values.
            const defaultButton = () => Array.prototype.find.call(form.elements, c => c.type === "submit")
            const submit = implicit && defaultButton()
            el.focus({preventScroll:true})
            if (!current(saved) || document.activeElement !== el) return stale()
            const keyEvent = type => new KeyboardEvent(type,{key,code:key,bubbles:true,cancelable:true,composed:true})
            const proceed = el.dispatchEvent(keyEvent("keydown"))
            if (proceed && current(saved) && document.activeElement === el) {
                if (enter && form !== el.form) return stale()
                if (enter && el.matches("button,a[href],input[type=submit],input[type=button]")) el.click()
                else if (implicit) {
                    if (defaultButton() !== submit) return stale()
                    if (submit && (!targetAllowed(submit) || submit.matches(":disabled,[aria-disabled=true]")))
                        return fail("Submit button unavailable. Check the page before continuing.")
                    if (submit) submit.click()
                    else form.requestSubmit()
                } else if (key === "Tab") {
                    let next = false
                    for (const entry of state.nodes.values()) {
                        if (next && entry.node.tabIndex >= 0 && current(entry)) { entry.node.focus(); break }
                        if (entry === saved) next = true
                    }
                }
            }
            el.dispatchEvent(keyEvent("keyup"))
        } else return fail("Unsupported browser action.")
        return JSON.stringify({ok:true, action, ref})
    } catch { return fail("Page unavailable. Take a fresh snapshot.") }
})`

function capture(params, crop, next) {
    const input = {selector:params.selector, region:params.region, fullPage:params.fullPage, crop, next}
    return captureScript + "(" + JSON.stringify(input).replace(/\u2028/g, "\\u2028").replace(/\u2029/g, "\\u2029") + ")"
}
var captureScript = `(p => {
    try {
        const doc = document.documentElement, vw = innerWidth, vh = innerHeight
        if (window !== window.top || !/^https?:$/.test(location.protocol)) return ""
        const w = Math.max(vw, doc.scrollWidth), h = Math.max(vh, doc.scrollHeight)
        const viewport = {x:scrollX,y:scrollY,width:vw,height:vh}
        let area = p.crop || p.region || (p.fullPage ? {x:0,y:0,width:w,height:h} : viewport)
        if (!p.crop && p.selector) {
            const r = document.querySelector(p.selector).getBoundingClientRect()
            area = {x:Math.max(0,r.x+scrollX),y:Math.max(0,r.y+scrollY),width:r.width,height:r.height}
        }
        // The native viewport includes non-overlay scrollbars. At the last
        // scroll position it can extend past the document by that gutter.
        const clipped = p.selector || p.region || p.fullPage
        if (area.width<=0 || area.height<=0 ||
                (clipped && (area.x + area.width > w+1 || area.y + area.height > h+1))) return ""
        if (p.next) window.scrollTo({left:p.next.left,top:p.next.top,behavior:"instant"})
        return JSON.stringify({...area,vw,vh,scrollX,scrollY,ok:true})
    } catch(e) { return "" }
})`
