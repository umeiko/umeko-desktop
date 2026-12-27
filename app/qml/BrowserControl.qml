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
    readonly property bool currentControlled: controlled(host.current)
    function controlled(tab) { return active && !!tab && controlledTabs.includes(tab.controlId) }
    readonly property var bridge: backend.browserControl ?? null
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
        active: control.active && !!control.controlledTabs.length
        sourceComponent: BrowserPointer {
            viewport: control.viewport
            diagnosing: !!control.capture
            visible: control.currentControlled && control.available && control.host.live
        }
    }
    onJobChanged: if (!job && pointer.item) pointer.item.cancel()

    Connections {
        target: control.bridge
        function onRequest(id, params) { control.start(id, params) }
        function onCancelled(id) {
            if (control.job?.id === id) control.job = null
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
    function fail(error) {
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
        return webUrl(tab.item ? String(tab.item.url) : tab.location)
    }
    function metadata(tab) {
        return {tabId:tab.controlId, url:location(tab), title:String(tab.label || "").slice(0, 512)}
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
        if (action === "open") {
            const url = webUrl(params.url)
            if (!url) return reject("Expected an HTTP(S) URL without credentials.")
            const match = host.tabs.find(tab => location(tab) === url)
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
        job = {id, params, target, previous, started:Date.now(), phase:"ready"}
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
        if (Date.now() - task.started > 12000)
            return fail("Browser operation timed out. Inspect the tab before retrying an action.")
        if (!active || !available || !host.opened || task.target !== host.current)
            return fail("No longer on the requested tab.")
        const tab = task.target
        const view = tab.item
        if (host.failed) return fail("Page failed to load.")
        if (!host.live || !view || view.loading || !view.documentReady || !view.visible) return
        const info = metadata(tab)
        if (!info.url) return fail("Unsupported page URL.")
        const params = task.params
        const action = params.action
        const changed = view.documentEpoch !== task.epoch || info.url !== task.url
        if (task.phase === "moving") {
            if (changed || view !== task.view || viewport.width !== task.width || viewport.height !== task.height
                    || !pointer.item || !pointer.item.visible || (action !== "scroll" && backend.desktopSettings.browserUseReadOnly))
                return fail("Target changed during pointer movement. Take a fresh snapshot.")
            if (pointer.item.moving) return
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
            return finish(Object.assign(info, {ok:true, action, navigated:changed}))
        }
        if (action === "open" || action === "switch") return finish(Object.assign(info, {ok:true}))
        task.epoch = view.documentEpoch
        task.url = info.url
        if (action === "diagnostics") return diagnose(task, view)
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
        if (!["snapshot", "scroll", "click", "fill", "press", "select"].includes(action))
            return fail("Unsupported browser operation.")
        if (action !== "snapshot") {
            if (action !== "scroll" && backend.desktopSettings.browserUseReadOnly)
                return fail("Browser is read-only.")
            const previous = task.previous
            if (!previous || previous.target !== tab || previous.epoch !== task.epoch
                    || previous.url !== task.url || params.url !== task.url
                    || (action !== "scroll" && !previous.refs.includes(params.ref)))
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
            if (result?.ok !== true)
                return fail(typeof result?.error === "string" ? result.error.slice(0, 512) : "Invalid page response.")
            if (locateOnly) {
                const p = result.point
                if (!p || ![p.x, p.y, p.width, p.height].every(Number.isFinite) || p.width <= 0 || p.height <= 0
                        || p.x < 0 || p.y < 0 || p.x >= p.width || p.y >= p.height || !pointer.item
                        || view.documentEpoch !== task.epoch || view.loading || location(tab) !== task.url)
                    return fail("Cannot locate the target. Take a fresh snapshot.")
                task.phase = "moving"
                task.width = viewport.width
                task.height = viewport.height
                task.point = {x:p.x, y:p.y, width:p.width, height:p.height}
                pointer.item.moveTo(task.point)
                return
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
                              scroll:result.scroll, truncated:!!result.truncated}))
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
