.pragma library

// Qt WebView does not expose a context-menu or page-to-host signal.
// Native web content may receive outside clicks without notifying the Qt popup.
function install(limit, followLinksInPlace) {
    return `(() => {
        if (window.__umekoTakeTextContext) return "ready"
        let pending = null
        document.addEventListener("contextmenu", event => {
            if (!event.isTrusted) return
            pending = { dismiss: true, time: performance.now() }
            const text = window.getSelection()?.toString() || ""
            if (!text.trim() || text.length > ${limit}) return
            event.preventDefault()
            event.stopImmediatePropagation()
            pending = { text, x: event.clientX, y: event.clientY,
                        width: window.innerWidth, height: window.innerHeight, time: performance.now() }
        }, true)
        document.addEventListener("pointerdown", event => {
            if (event.isTrusted && event.button === 0)
                pending = { dismiss: true, time: performance.now() }
        }, true)
        if (${followLinksInPlace}) document.addEventListener("click", event => {
            if (!event.isTrusted || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
            const anchor = event.target.closest?.('a[target="_blank"][href]')
            if (anchor && /^https?:/i.test(anchor.href) && !anchor.hasAttribute("download"))
                anchor.target = "_self"
        }, true)
        window.__umekoTakeTextContext = () => {
            const click = pending
            pending = null
            return click && performance.now() - click.time < 900 ? JSON.stringify(click) : ""
        }
        return "ready"
    })()`
}

var take = '(window.__umekoTakeTextContext ? window.__umekoTakeTextContext() : "")'
var selectAll = 'document.body && window.getSelection()?.selectAllChildren(document.body)'
