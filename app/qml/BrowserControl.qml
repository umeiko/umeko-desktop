import QtQuick
import "BrowserDom.js" as BrowserDom
import "BrowserDiagnostics.js" as Diagnostics

// The host owns tab identity, the current document and approval. Only the
// fixed operations in BrowserDom run in the page's untrusted JS context.
Item {
    id: control
    visible: false
    required property var host
    required property Item viewport
    // Only tabs actually addressed this turn get a marker. Enumerating open
    // tabs doesn't grant ownership, and tab IDs aren't reused on close.
    property var controlledTabs: []
    property Item target: null
    readonly property bool obscured: !!viewport.item?.obscured
    readonly property bool currentControlled: controlled(host.current)
    function controlled(tab) { return active && !!tab && controlledTabs.includes(tab.controlId) }
    readonly property var bridge: host.channel
    readonly property bool available: host.available && backend.desktopSettings.webDisplay !== "external"
                                      && backend.desktopSettings.browserUseEnabled !== false
    readonly property bool active: !!bridge && bridge.active
    property var job: null
    property var snapshot: null
    property var capture: null
    readonly property bool readOnly: backend.desktopSettings.browserUseReadOnly === true
    signal openRequested()

    // Capture is opt-in per document, never a persistent WebView preference.
    // Revoke the host handle before requesting cleanup in the untrusted page.
    function releaseCapture() {
        const old = capture
        capture = null
        if (old?.view)
            old.view.runJavaScript(Diagnostics.script({mode:"stop", token:old.token}))
    }
    Connections {
        target: control.capture?.view ?? null
        function onDocumentEpochChanged() { control.releaseCapture() }
    }
    onReadOnlyChanged: if (readOnly) releaseCapture()
    onAvailableChanged: if (!available) releaseCapture()

    // A single native pointer survives page loads, reads, and model think time.
    Loader {
        id: pointer
        active: control.host.presented && control.active && !!control.controlledTabs.length
        sourceComponent: BrowserPointer {
            viewport: control.viewport
            diagnosing: !!control.capture
            visible: control.currentControlled && control.available && control.host.live && !control.obscured
        }
    }
    onJobChanged: if (!job && pointer.item) pointer.item.cancel()

    Connections {
        target: control.bridge
        function onRequest(id, params) { control.start(id, params) }
        function onTileReady(id, result) {
            const task = control.job
            if (task?.id !== id || task.params.action !== "screenshot") return
            if (!result.ok) return control.fail(result.error)
            if (result.saving) {
                control.restore(task)
                control.job = null // The native encoder replies after saving the PNG.
                return
            }
            task.next = {left:result.left, top:result.top}
            control.capturePage(task)
        }
        function onCancelled(id) {
            if (control.job?.id === id) { control.restore(control.job); control.job = null }
        }
    }
    Connections {
        target: control.host
        function onCurrentChanged() {
            control.releaseCapture()
            control.snapshot = null
            if (control.job && control.host.opened) control.fail("The active tab changed. List tabs and take a fresh snapshot.")
        }
        function onOpenedChanged() {
            if (!control.host.opened && control.active) control.bridge.stop()
        }
    }
    onActiveChanged: if (!active) {
        releaseCapture()
        restore(job)
        job = null
        snapshot = null
        target = null
        controlledTabs = []
    }

    function send(id, data) { bridge.reply(id, JSON.stringify(data)) }
    function finish(data) {
        if (!job) return
        const id = job.id
        job = null
        send(id, data)
    }
    function restore(task) {
        if (task?.origin && task.view && task.view.documentEpoch === task.epoch && !task.view.loading)
            task.view.runJavaScript("window.scrollTo(" + JSON.stringify(task.origin) + ")")
    }
    function fail(error) {
        restore(job)
        if (job?.params.action === "diagnostics") releaseCapture()
        finish({ok:false, error})
    }

    // Never coerce file paths, custom schemes or credential-bearing URLs to
    // HTTPS. Native WebViews may add a slash when displaying a bare origin.
    function webUrl(raw) {
        if (typeof raw !== "string" || raw.length > 8192 || !/^https?:\/\//i.test(raw)
                || /^https?:\/\/[^/?#]*@/i.test(raw) || /[\\\x00-\x1f]/.test(raw)) return ""
        const clean = backend.normalizeWebUrl(raw)
        return clean.replace(/^(https?:\/\/[^/?#]+)(?=[?#]|$)/i, "$1/")
    }
    function location(tab) {
        const url = tab.item ? bridge.encodedUrl(tab.item.url) : ""
        return webUrl(url || (!tab.item?.documentReady && !tab.item?.errorMessage ? tab.location : ""))
    }
    function metadata(tab) {
        return {tabId:tab.controlId, url:location(tab), title:String(tab.label || "").slice(0, 512),
                loading:!!tab.item?.loading || (!tab.item?.documentReady && !tab.item?.errorMessage)}
    }
    function start(id, params) {
        const reject = error => send(id, {ok:false, error})
        if (!active || !available) return reject("Embedded browser control unavailable.")
        if (job) return reject("Wait for the previous browser operation to finish.")
        const action = params.action
        const previous = snapshot
        snapshot = null
        if (action === "tabs") {
            const tabs = host.tabs.filter(t => location(t)).map(t => Object.assign(metadata(t), {active:t === host.current}))
            return send(id, {ok:true, tabs, tabId:tabs.find(t => t.active)?.tabId || ""})
        }
        let reused = false
        if (action === "open") {
            const url = webUrl(params.url)
            if (!url) return reject("Expected an HTTP(S) URL without credentials.")
            const match = host.tabs.find(tab => location(tab) === url && !tab.item?.errorMessage)
            reused = !!match
            const blank = host.current && !host.current.location && !host.current.draft
            if (!match && !blank && host.count >= host.tabLimit)
                return reject("The tab limit has been reached.")
            if (!host.opened) openRequested()
            if (!host.opened || !active) return reject("Cannot open the embedded browser here.")
            if (match) host.select(match)
            else if (blank) host.navigate(url)
            else host.addTab(url)
        } else {
            const tab = host.tabs.find(t => t.controlId === params.tabId)
            if (!host.opened || !tab || !location(tab))
                return reject("Unknown or unsupported tab. List tabs first.")
            if (action === "switch") host.select(tab)
            else if (tab !== host.current) return reject("Select the tab before operating it.")
        }
        const target = host.current
        if (!target) return reject("No active tab.")
        control.target = target
        if (!controlled(target))
            controlledTabs = host.tabs.filter(t => t === target || controlled(t)).map(t => t.controlId)
        // Allow slow document loads without increasing the time available
        // to dispatch a click or a form edit. Keep below the bridge watchdog.
        const waitForPage = ["open", "switch", "snapshot", "text", "screenshot"].includes(action)
        job = {id, params, target, previous, reused, deadline:Date.now() + (waitForPage ? 60000 : 12000), phase:"ready"}
        poll()
    }

    Timer {
        interval: 40
        running: control.job !== null
        repeat: true
        onTriggered: control.poll()
    }
    function poll() {
        const task = job
        if (!task) return
        if (Date.now() > task.deadline) {
            if (task.phase === "ready" && metadata(task.target).loading)
                return fail("Tab " + task.target.controlId + " is still loading. Use snapshot on that tab to wait; do not reopen it.")
            return fail("Browser operation timed out. Inspect the tab before retrying an action.")
        }
        if (task.retryAt > Date.now()) return
        if (!active || !available || !host.opened || task.target !== host.current)
            return fail("No longer on the requested tab.")
        const tab = task.target
        const view = tab.item
        if (host.failed && !view) return fail("Browser component failed to load.")
        if (!host.live || !view || view.loading || obscured) return
        if (host.failed && task.phase !== "status") return navigation(task, true)
        if (task.phase === "status") {
            if (Date.now() > task.statusTimeout) task.fallback()
            return
        }
        if (!view.documentReady || !view.visible) return
        const info = metadata(tab)
        if (!info.url) return fail("Unsupported page URL.")
        const params = task.params
        const action = params.action
        const changed = view.documentEpoch !== task.epoch || info.url !== task.url
        if (task.phase === "tile") {
            if (changed) return fail("Page changed during capture.")
            if (Date.now() >= task.after) capturePage(task)
            return
        }
        if (task.phase === "moving") {
            if (changed || view !== task.view || viewport.width !== task.width || viewport.height !== task.height
                    || (host.presented && !pointer.item?.visible)
                    || (action !== "scroll" && backend.desktopSettings.browserUseReadOnly))
                return fail("Target changed during pointer movement. Take a fresh snapshot.")
            if (pointer.item?.moving) return
            return execute(task, info, false)
        }
        if (task.phase === "script") {
            // Some backends discard JS callbacks when an action navigates.
            // Never execute the operation a second time.
            if (changed) return fail("Page changed during the operation. Take a fresh snapshot before continuing.")
            return
        }
        if (task.phase === "settling") {
            if (Date.now() < task.after) return
            // A successful edit does not discard refs to the same document.
            // BrowserDom checks node, route and hit point on each ref action.
            if (!changed && params.ref) snapshot = task.previous
            if (action === "scroll") {
                if (changed) return fail("Page changed while scrolling. Inspect the current viewport.")
                return finish(Object.assign(info, {ok:true, action, scroll:task.scroll, moved:task.moved}))
            }
            return finish(Object.assign(info, {ok:true, action, navigated:changed}))
        }
        if (action === "open" || action === "switch") return navigation(task, false)
        task.epoch = view.documentEpoch
        task.url = info.url
        if (action === "resize") {
            const pane = host.sidePane, width = params.width
            if (host.presented && (pane.resizing || pane.passiveResizing || pane.deferContentLayout))
                return fail("Finish resizing the window first.")
            if (task.phase === "ready") {
                if (!["max","reset"].includes(width) && (!Number.isInteger(width) || width < 1 || width > 32768))
                    return fail("Use a positive width in pixels, max or reset.")
                task.phase = "resizing"
                host.requestedWidth = width === "reset" ? 0 : width === "max" ? -1 : width
                return
            }
            if (host.presented && Math.abs(pane.width - pane.preferredWidth) > 1) return
            task.view = view
            return execute(task, info, false)
        }
        if (action === "diagnostics") return diagnose(task, view)
        if (action === "screenshot") {
            task.view = view
            return capturePage(task)
        }
        if (action === "text") { task.view = view; return execute(task, info, false) }
        if (["back", "forward", "reload"].includes(action)) {
            if ((action === "back" && !view.canGoBack) || (action === "forward" && !view.canGoForward))
                return fail("No history entry in that direction.")
            task.phase = "settling"
            task.after = Date.now() + 160
            if (action === "back") view.goBack()
            else if (action === "forward") view.goForward()
            else view.reload()
            return
        }
        if (!["snapshot", "scroll", "click", "fill", "press", "select", "type"].includes(action))
            return fail("Unsupported browser operation.")
        if (action !== "snapshot" && action !== "scroll") {
            if (backend.desktopSettings.browserUseReadOnly)
                return fail("Browser is read-only.")
            if (params.ref === undefined && ["click", "press", "type"].includes(action)) {
                // Viewport input is entirely native. Never use coordinates,
                // keys or text supplied by scripts running inside the page.
                const result = bridge.viewportInput(task.id, view, params)
                if (!result.ok) return fail(result.error)
                if (result.point && pointer.item) {
                    pointer.item.moveTo(result.point)
                    pointer.item.click()
                }
                task.phase = "settling"
                task.after = Date.now() + (action === "type" ? 160 : 300)
                return
            }
            const previous = task.previous
            if (!previous || previous.target !== tab || previous.epoch !== task.epoch
                    || previous.url !== task.url || params.url !== task.url
                    || !previous.refs.includes(params.ref))
                return fail("Stale page or element reference. Take a fresh snapshot.")
        }
        task.view = view
        execute(task, info, action !== "snapshot")
    }
    function diagnose(task, view) {
        const {mode, kind, limit} = task.params
        const previous = task.previous
        const tabId = task.target.controlId
        if (mode === "start") {
            if (readOnly || !previous || previous.target !== task.target || previous.epoch !== task.epoch
                    || previous.url !== task.url || task.params.url !== task.url)
                return fail("Take a fresh snapshot before requesting diagnostics on this page.")
            releaseCapture()
            capture = {view, token:task.id, epoch:task.epoch, url:task.url}
        }
        const session = capture
        if (!session || session.view !== view || session.epoch !== task.epoch || session.url !== task.url || readOnly) {
            releaseCapture()
            return finish({ok:true, tabId, active:false, entries:[], truncated:false})
        }
        task.phase = "script"
        const script = Diagnostics.script({mode, kind, limit, url:task.url, token:session.token})
        view.runJavaScript(script, raw => {
            if (task !== job) return
            if (capture !== session || readOnly || !available || !active || !host.live
                    || task.target !== host.current || task.target.item !== view || view.loading
                    || view.documentEpoch !== task.epoch || location(task.target) !== task.url)
                return fail("Page changed during diagnostics.")
            let result
            try {
                if (typeof raw === "string" && raw.length <= 65536) result = JSON.parse(raw)
            } catch (error) { /* The webpage controls its own JS environment. */ }
            if (result?.ok !== true || typeof result.active !== "boolean" ||
                    (mode === "start" && !result.active) || (mode === "stop" && result.active))
                return fail("Page diagnostics unavailable.")
            if (!result.active) capture = null
            finish({ok:true, tabId, active:result.active, entries:result.entries,
                    truncated:result.truncated, performance:result.performance})
        })
    }

    function navigation(task, failed) {
        const tab = task.target, view = tab.item
        const info = metadata(tab)
        task.phase = "status"
        const epoch = view.documentEpoch
        function done(status) {
            if (task !== job) return
            if (epoch !== view.documentEpoch || view.loading) { task.phase = "ready"; return }
            const code = Number.isInteger(status) && status >= 100 && status <= 599 ? status : null
            const similar = host.tabs.filter(t => t !== tab && location(t) && t.item?.documentReady
                                            && (location(t) === info.url || (info.title && t.label === info.title)))
                                     .map(t => t.controlId)
            if (failed) {
                const note = similar.length ? " Existing tab(s): " + similar.join(", ") : ""
                const detail = (view.errorMessage || "").slice(0, 90)
                return fail(("Page failed to load. HTTP " + (code ?? "unknown") + " · httpError=" + (code ? code >= 400 : "unknown") + " · " + info.tabId
                            + note + " " + detail + " Final URL: " + info.url).slice(0, 510))
            }
            finish(Object.assign(info, {ok:true, status:code, httpError:code ? code >= 400 : null,
                                         reused:task.reused, matchingTabs:similar}))
        }
        view.runJavaScript("Number(performance.getEntriesByType('navigation')[0]?.responseStatus || 0)", done)
        task.statusTimeout = Date.now() + 900
        task.fallback = () => done(null)
    }

    function capturePage(task) {
        const view = task.view
        task.phase = "script"
        const script = BrowserDom.capture(task.params, task.crop, task.next)
        view.runJavaScript(script, raw => {
            if (job !== task) return
            if (!host.live || obscured || view.loading || task.epoch !== view.documentEpoch || task.url !== location(task.target))
                return fail("Page changed during capture.")
            let data
            try { if (typeof raw === "string" && raw.length < 2048) data = JSON.parse(raw) } catch (_) {}
            if (!data?.ok) return fail("Invalid screenshot selector or region.")
            if (!task.crop) {
                const {x, y, width, height, scrollX, scrollY} = data
                if (![x,y,width,height,scrollX,scrollY].every(Number.isFinite))
                    return fail("Invalid capture geometry.")
                task.crop = {x, y, width, height}
                task.origin = {left:scrollX, top:scrollY, behavior:"instant"}
                if (x !== scrollX || y !== scrollY) {
                    task.next = {left:x, top:y}
                    return capturePage(task)
                }
            }
            if (task.next) {
                task.next = null
                task.phase = "tile"
                task.after = Date.now() + 120
                return
            }
            bridge.captureTile(task.id, view, Object.assign({}, data, task.crop))
        })
    }

    function execute(task, info, locateOnly) {
        task.phase = "script"
        const view = task.view, tab = task.target, action = task.params.action
        const request = Object.assign({}, task.params, {url:task.url, locateOnly, expectedPoint:task.point})
        view.runJavaScript(BrowserDom.script(request), raw => {
            if (job !== task) return
            if (!active || !available || tab !== host.current || tab.item !== view || !host.live)
                return fail("No longer on the requested tab.")
            let result
            try {
                if (typeof raw === "string" && raw.length <= 65536) result = JSON.parse(raw)
            } catch (error) { /* Returned values are controlled by the webpage. */ }
            const reading = action === "snapshot" || action === "text"
            if (reading && (view.loading || view.documentEpoch !== task.epoch || location(tab) !== task.url)) {
                task.phase = "ready"
                task.retryAt = Date.now() + 150
                return
            }
            // A loaded SPA shell may not have mounted its controls yet.
            // Poll only reads; a delayed callback must never repeat a write.
            if (reading) {
                const state = result?.contentState
                const empty = result?.ok === true && !task.params.selector && !task.params.offset
                              && typeof result.text === "string" && !result.text.trim() && !result.elements?.length
                const rendering = state === "rendering" || result?.error === "Page body not ready."
                if (state === "embedded") {
                    info.contentState = state
                    info.hint = Qt.platform.os === "windows"
                        ? "Cross-origin or sandboxed frame. Use click(tabId,x,y) in browser viewport PNG pixels, then type(tabId,text) or press(tabId,key). No snapshot required."
                        : "Cross-origin or sandboxed frame. Use authorized computer_use for visible controls."
                } else if (rendering || state === "empty-panel" || empty) {
                    const now = Date.now()
                    const budget = rendering ? 35000 : state === "empty-panel" ? 12000 : 2500
                    if (!task.renderStart) task.renderStart = now
                    const delay = Math.min(1200, 250 + (now - task.renderStart) / 6)
                    if (now + delay < Math.min(task.deadline - 500, task.renderStart + budget)) {
                        task.retryAt = now + delay
                        task.phase = "ready"
                        return
                    }
                    info.contentState = "incomplete"
                    if (tab.controlPopupParent) {
                        info.popupParentTabId = tab.controlPopupParent
                        info.hint = "This popup opened as a separate tab. Its content did not appear and it may require its original window. Use computer_use in a desktop browser if authorized: start at the original page and click there. Do not reuse the popup URL, reload or retry this tab. Leave secrets to the user."
                    } else {
                        info.hint = "The main content did not appear. A title is not a loaded form. Check a screenshot once and report the blocker if blank."
                    }
                }
            }
            if (result?.ok !== true)
                return fail(typeof result?.error === "string" ? result.error.slice(0, 512) : "Invalid page response.")
            if (locateOnly) {
                const p = result.point
                if (!p || ![p.x, p.y, p.width, p.height].every(Number.isFinite) || p.width <= 0 || p.height <= 0
                        || p.x < 0 || p.y < 0 || p.x >= p.width || p.y >= p.height
                        || view.documentEpoch !== task.epoch || view.loading || location(tab) !== task.url)
                    return fail("Cannot locate the target. Take a fresh snapshot.")
                task.phase = "moving"
                task.width = viewport.width
                task.height = viewport.height
                task.point = {x:p.x, y:p.y, width:p.width, height:p.height}
                pointer.item?.moveTo(task.point)
                return
            }
            if (action === "resize" || action === "scroll") {
                if (view.documentEpoch !== task.epoch || view.loading || location(tab) !== task.url)
                    return fail("Page changed. Inspect the current viewport.")
                if (action === "scroll") {
                    task.scroll = result.scroll
                    task.moved = result.moved === true
                    task.phase = "settling"
                    task.after = Date.now() + 160
                    return
                }
                // The native view may still report an intermediate frame after
                // the panel settles. At non-default zoom CSS and Qt pixels can
                // legitimately differ, so accept a stable measurement too.
                const measured = result.scroll?.viewportWidth
                if (!Number.isFinite(measured) || measured <= 0) return fail("Invalid browser viewport.")
                if (Math.abs(measured - viewport.width) > 1 && task.lastWidth !== measured) {
                    task.lastWidth = measured
                    task.phase = "resizing"
                    task.retryAt = Date.now() + 100
                    return
                }
                const pane = host.sidePane
                return finish(Object.assign(info, {ok:true, action, scroll:result.scroll, width:Math.round(host.width),
                              minWidth:pane.minimumPaneWidth, maxWidth:Math.floor(pane.maximumPaneWidth)}))
            }
            if (reading && !info.contentState) tab.controlPopupParent = ""
            if (action === "text") {
                if (view.documentEpoch !== task.epoch || view.loading || location(tab) !== task.url ||
                    typeof result.text !== "string" || result.text.length > 24000)
                    return fail("Page changed or invalid text.")
                const items = result.items
                if (items && typeof items.selectorTemplate === "string" && items.selectorTemplate.length <= 512
                        && Array.isArray(items.rows) && items.rows.length <= 128 && Number.isInteger(items.childCount)
                        && items.rows.every(row => Array.isArray(row) && row.length === 2
                            && Number.isInteger(row[0]) && row[0] > 0 && row[0] <= items.childCount
                            && typeof row[1] === "string" && row[1].length <= 40))
                    info.items = {childCount:items.childCount, selectorTemplate:items.selectorTemplate, rows:items.rows}
                return finish(Object.assign(info, {ok:true, text:result.text, nextOffset:result.nextOffset,
                                                    contentType:result.contentType, charset:result.charset}))
            }
            if (action === "snapshot") {
                if (view.documentEpoch !== task.epoch || view.loading || location(tab) !== task.url)
                    return fail("Page changed during the snapshot. Take a fresh snapshot.")
                if (result.url !== task.url || !Array.isArray(result.elements) || result.elements.length > 100
                        || typeof result.text !== "string" || result.text.length > 12000)
                    return fail("Invalid snapshot.")
                const refs = result.elements.map(element => element?.ref).filter(ref => typeof ref === "string")
                snapshot = {target:tab, url:task.url, epoch:task.epoch, refs}
                return finish(Object.assign(info, {ok:true, text:result.text, elements:result.elements,
                              scroll:result.scroll, truncated:!!result.truncated, contentType:result.contentType, charset:result.charset}))
            }
            if (action === "click" && result.popup !== undefined) {
                const url = webUrl(result.popup)
                if (!url || view.loading || view.documentEpoch !== task.epoch || location(tab) !== task.url)
                    return fail("Page changed or unsupported popup URL. Check the current tab.")
                if (host.count >= host.tabLimit) return fail("Tab limit reached. Cannot open the popup.")
                // Selecting the popup is the intended tab change. Complete
                // this click once, without waiting for or replaying a redirect.
                job = null
                host.addTab(url, "", tab.origin)
                const opened = host.current
                if (!opened || opened === tab) return send(task.id, {ok:false, error:"Popup did not open."})
                opened.controlPopupParent = tab.controlId
                control.target = opened
                controlledTabs = host.tabs.filter(t => t === opened || controlled(t)).map(t => t.controlId)
                return send(task.id, {ok:true, action, tabId:opened.controlId, openedTab:true,
                                      loading:true, navigated:true})
            }
            // A link click or form submission may already be navigating at
            // callback time. Report only the host's final URL and title.
            const feedback = action === "click" || action === "press"
            if (feedback && pointer.item) pointer.item.click()
            task.phase = "settling"
            task.after = Date.now() + (feedback ? 300 : 160)
        })
    }
}
