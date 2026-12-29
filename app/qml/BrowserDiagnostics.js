.pragma library

// Runs in the document's JS world. Results are page-controlled data, never
// host decisions. No evaluation, host bridge, remote inspector or storage.
function script(request) {
    const args = {}
    for (const key of ["mode", "url", "token", "kind", "limit"])
        if (request[key] !== undefined)
            args[key] = typeof request[key] === (key === "limit" ? "number" : "string") ? request[key] : null
    const data = JSON.stringify(args).replace(/\u2028/g,"\\u2028").replace(/\u2029/g,"\\u2029")
    return implementation() + "(" + data + ")"
}

// Keep startup free of tagged-template calls. During Main.qml creation
// the extra allocation in String.raw can trigger a QV4 GC crash on Qt 6.10.
function implementation() {
    return `(request => {
    const fail = error => JSON.stringify({ok:false, error})
    const state = active => JSON.stringify({ok:true, active, entries:[], truncated:false})
    let rollback
    try {
        const {mode, url, token = "", kind = "all", limit = 20} = request
        if (window !== window.top || !/^https?:$/.test(location.protocol) || location.username || location.password
                || ((mode !== "stop" || url !== undefined) && location.href !== url
                    && !(document[Symbol.for("umeko.browser.refs")]?.url === url
                         && document[Symbol.for("umeko.browser.refs")]?.route === location.href
                         && new URL(url).origin === location.origin)))
            return fail("Page changed. Check the active tab.")
        if (!["start","read","clear","stop"].includes(mode) || typeof token !== "string" || token.length > 64
                || !["all","console","errors","network"].includes(kind) || !Number.isInteger(limit) || limit < 1)
            return fail("Invalid diagnostics request.")

        const key = Symbol.for("umeko.browser.diagnostics")
        const previous = document[key]
        if (previous && previous.token === token) {
            if (mode === "stop") { previous.stop(); return state(false) }
            if (mode === "clear") previous.clear()
            return mode === "read" ? previous.read(kind, limit) : state(true)
        }
        if (mode !== "start") return state(false)
        if (previous) previous.stop()

        // Never format arbitrary objects, walk getters, persist page objects,
        // or read headers, cookies, request bodies, response bodies or stacks.
        const guard = fn => { try { return fn() } catch {} }
        const now = () => guard(() => performance.now()) || 0
        const own = (o,k) => Object.getOwnPropertyDescriptor(o,k)?.value
        const native = (prototype, o, k) => guard(() => Object.getOwnPropertyDescriptor(prototype,k).get.call(o))
        const integer = n => Number.isFinite(n) && n >= 0 ? Math.min(2147483647, Math.round(n)) : undefined
        const status = n => Number.isInteger(n) && n >= 0 && n <= 599 ? n : undefined
        const sensitive = /password|passwd|passcode|secret|(?:api|access|private)[-_ ]?key|authorization|bearer\\s|basic\\s+\\S{6}|cookie|token|session[-_ ]?id|credential|one[-_ ]?time[-_ ]?code|\\b(?:otp|pwd|csrf|auth|pin)\\b|密码|密钥|验证码|令牌|凭证|\\b(?:sk-|gh[pousr]_|eyJ|pk_live_)[\\w-]{5,}|[a-z0-9_+-]{32,}|[\\w.+-]{1,64}@[\\w.-]+\\.[a-z]{2,}/i
        function path(value) {
            if (typeof value !== "string" || !value || value.length > 8192) return
            return guard(() => {
                const u = new URL(value, document.baseURI)
                if (!/^https?:$/.test(u.protocol)) return
                const suffix = sensitive.test(decodeURIComponent(u.pathname)) ? "/[redacted]" : u.pathname
                return (u.origin + suffix).slice(0,512)
            })
        }
        function primitive(v) {
            if (typeof v === "string") return v.slice(0,1000)
            if (v === null || ["undefined","boolean","number"].includes(typeof v)) return String(v)
            return "[object]"
        }
        function message(text) {
            const safe = text.slice(0, 2000)
                .replace(/https?:\\/\\/[^\\s"'<>]+/gi, s => path(s) || "[url]")
                .replace(/[?#][^\\s"'<>]*/g, "")
                .replace(/[\\x00-\\x1f\\x7f\\u202a-\\u202e\\u2066-\\u2069]/g, " ")
            return sensitive.test(safe) ? "[redacted]" : safe.slice(0,500).replace(/[\\ud800-\\udbff]$/, "")
        }

        let active = true, epoch = 0, seq = 0, start = now()
        let resourceCount = 0, observer
        const records = [], lost = new Set(), cleanups = [], pending = new Set()
        function record(kind, type, fields) {
            if (!active) return
            const time = Date.now()
            // A failed image or script may also appear as a resource timing.
            if (fields.url && (type === "resource" || type === "resourceerror")) {
                const other = type === "resource" ? "resourceerror" : "resource"
                const i = records.findIndex(r => r.type === other && r.url === fields.url && time - r.time < 500)
                if (i >= 0) {
                    if (type === "resource") return
                    records.splice(i,1)
                }
            }
            if (records.length >= 200) lost.add(records.shift().kind)
            records.push({seq:++seq, time, kind, type, ...fields})
        }
        function clear() {
            epoch++
            start = now()
            records.length = 0
            lost.clear()
            resourceCount = 0
            guard(() => observer?.takeRecords())
            for (const detach of pending) guard(detach)
        }
        function stop() {
            if (!active) return
            active = false
            clear()
            for (const fn of cleanups.reverse()) guard(fn)
            if (document[key] === api) delete document[key]
        }
        function timing() {
            const nav = performance.getEntriesByType("navigation")[0]
            const paint = performance.getEntriesByType("paint")
            return {
                domContentLoadedMs:integer(nav?.domContentLoadedEventEnd || undefined),
                loadMs:integer(nav?.loadEventEnd || undefined),
                firstPaintMs:integer(paint.find(e => e.name === "first-paint")?.startTime),
                firstContentfulPaintMs:integer(paint.find(e => e.name === "first-contentful-paint")?.startTime),
                resourceCount
            }
        }
        function read(kind, limit) {
            guard(() => resources(observer?.takeRecords() || []))
            const entries = []
            let truncated = kind === "all" ? lost.size > 0 : lost.has(kind), budget = 47000
            for (let i = records.length - 1; i >= 0; --i) {
                const row = records[i]
                if (kind !== "all" && kind !== row.kind) continue
                budget -= JSON.stringify(row).length + 1
                if (entries.length >= Math.min(50, limit) || budget < 0) { truncated = true; break }
                entries.push(row)
            }
            return JSON.stringify({ok:true, active, entries:entries.reverse(), truncated, performance:guard(timing)})
        }
        const api = {token, stop, clear, read}
        Object.defineProperty(document, key, {value:api, configurable:true})
        rollback = stop
        function patch(target, name, wrap) {
            return guard(() => {
                const old = Object.getOwnPropertyDescriptor(target, name)
                if (typeof old?.value !== "function") return false
                const replacement = wrap(old.value)
                Object.defineProperty(target, name, {...old, value:replacement})
                cleanups.push(() => {
                    if (own(target,name) === replacement) Object.defineProperty(target, name, old)
                })
                return true
            })
        }
        function listen(type, fn) {
            const listener = event => guard(() => fn(event))
            window.addEventListener(type, listener, true)
            cleanups.push(() => window.removeEventListener(type, listener, true))
        }
        listen("pagehide", stop)
        for (const type of ["log","info","debug","warn","error","assert"]) {
            patch(console, type, original => function(...args) {
                const value = Reflect.apply(original, this, args)
                if (active && (type !== "assert" || !args[0])) guard(() => {
                    const text = args.slice(type === "assert" ? 1 : 0, 12).map(primitive).join(" ")
                    record("console", type, {message:message(text)})
                })
                return value
            })
        }
        listen("error", event => {
            const el = native(Event.prototype,event,"target")
            if (el === window) {
                const detail = k => native(ErrorEvent.prototype,event,k)
                record("errors","exception", {
                    message:message(primitive(detail("message"))), url:path(detail("filename")),
                    line:integer(detail("lineno")), column:integer(detail("colno"))
                })
            } else if (el instanceof Element) {
                if (!el.matches("img,script,link,video,audio,source,iframe")) return
                record("errors","resourceerror", {initiator:el.localName,
                    url:path(el.getAttribute("src") || el.getAttribute("href")), message:"Resource failed to load"})
            }
        })
        listen("unhandledrejection", event => {
            const reason = native(PromiseRejectionEvent.prototype,event,"reason")
            const value = reason && typeof reason === "object" ? guard(() => own(reason,"message")) : reason
            record("errors","unhandledrejection", {message:message(primitive(value))})
        })

        function method(value) {
            const m = typeof value === "string" && value.length <= 8 && value.toUpperCase()
            return ["GET","HEAD","POST","PUT","PATCH","DELETE","OPTIONS"].includes(m) ? m : "OTHER"
        }
        function network(type, ticket, code, problem) {
            if (!active || ticket.epoch !== epoch) return
            record("network", type, {url:ticket.url, method:ticket.method, status:status(code),
                durationMs:integer(now() - ticket.start), message:problem})
        }
        const fetchHook = patch(window, "fetch", original => function(...args) {
            if (!active) return Reflect.apply(original, this, args)
            const ticket = {epoch, start:now()}
            let promise
            try { promise = Reflect.apply(original, this, args) }
            catch (error) { guard(() => network("fetch", ticket, 0, "Fetch failed")); throw error }
            guard(() => {
                const [input, init] = args
                const req = input instanceof Request
                ticket.url = path(req ? native(Request.prototype,input,"url")
                    : input instanceof URL ? native(URL.prototype,input,"href") : input)
                // Read only plain method values. Never invoke a user's getter twice.
                const m = init && Object.getOwnPropertyDescriptor(init,"method")
                ticket.method = method(m ? m.value : req ? native(Request.prototype,input,"method") : "GET")
            })
            // Return the observer chain itself. A detached rejection handler
            // would silently consume otherwise-unhandled fetch failures.
            return guard(() => Promise.prototype.then.call(promise, response => {
                guard(() => network("fetch", ticket, native(Response.prototype,response,"status")))
                return response
            }, error => {
                guard(() => network("fetch", ticket, 0, "Fetch failed"))
                throw error
            })) || promise
        })
        const requests = new WeakMap()
        function observeXHR(xhr, ticket) {
            if (pending.size >= 128) { lost.add("network"); return }
            const events = ["error","timeout","abort","loadend"]
            function detach() {
                pending.delete(detach)
                for (const event of events) xhr.removeEventListener(event, finish)
            }
            function finish(event) {
                guard(detach)
                guard(() => network("xhr", ticket, native(XMLHttpRequest.prototype,xhr,"status"),
                    event.type === "loadend" ? undefined : "XHR " + event.type))
            }
            pending.add(detach)
            for (const event of events) xhr.addEventListener(event, finish)
            return detach
        }
        const xhrOpen = patch(XMLHttpRequest.prototype, "open", original => function(...args) {
            const value = Reflect.apply(original,this,args)
            if (active) guard(() => requests.set(this,{method:method(args[0]), url:path(args[1])}))
            return value
        })
        const xhrSend = patch(XMLHttpRequest.prototype, "send", original => function(...args) {
            if (!active) return Reflect.apply(original,this,args)
            const ticket = {epoch, start:now(), ...requests.get(this)}
            const detach = guard(() => observeXHR(this, ticket))
            try { return Reflect.apply(original,this,args) }
            catch (error) {
                if (detach) guard(detach)
                guard(() => network("xhr", ticket, 0, "XHR failed"))
                throw error
            }
        })
        function resources(items) {
            if (!active) return
            if (items.length > 200) lost.add("network")
            for (const item of items.slice(-200)) {
                if (item.startTime < start) continue
                resourceCount++
                const initiator = item.initiatorType
                if ((fetchHook && initiator === "fetch") ||
                    (xhrOpen && xhrSend && initiator === "xmlhttprequest")) continue
                const url = path(item.name)
                if (url) record("network","resource", {url, durationMs:integer(item.duration),
                    initiator:/^[a-z]{1,32}$/.test(initiator) ? initiator : "other",
                    status:status(item.responseStatus)})
            }
        }
        guard(() => {
            observer = new PerformanceObserver(list => guard(() => resources(list.getEntries())))
            observer.observe({entryTypes:["resource"]})
            cleanups.push(() => observer.disconnect())
        })
        return state(true)
    } catch {
        if (rollback) rollback()
        return fail("Page diagnostics unavailable.")
    }
})`
}
