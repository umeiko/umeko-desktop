.pragma library

// The page owns its context menu and text selection. Only handle navigation
// gestures that request a separate tab, and expose small favicon updates.
function install(followLinksInPlace, openLinksInTabs) {
    return `(() => {
        if (window.__umekoTakePageEvent) return "ready"
        let pending = null, icon = null
        if (${followLinksInPlace}) document.addEventListener("click", event => {
            if (!event.isTrusted || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
            const anchor = event.target.closest?.('a[target="_blank"][href]')
            if (anchor && /^https?:/i.test(anchor.href) && !anchor.hasAttribute("download"))
                anchor.target = "_self"
        }, true)
        if (!${openLinksInTabs}) return "ready"
        {
            ${openLinksInTabs ? siteIcons : ""}
            const openLink = event => {
                if (!event.isTrusted || event.defaultPrevented || event.altKey || event.shiftKey) return
                const link = event.target.closest?.("a[href]")
                if (!link || link.hasAttribute("download") || !/^https?:$/i.test(link.protocol)
                        || link.username || link.password || link.href.length > 8192) return
                if (event.button !== 1 && !(event.button === 0 && (event.ctrlKey || event.metaKey
                        || link.target.toLowerCase() === "_blank"))) return
                event.preventDefault()
                pending = { openTab: link.href, time: performance.now() }
            }
            document.addEventListener("click", openLink)
            document.addEventListener("auxclick", openLink)
        }
        window.__umekoTakePageEvent = (iconVersion, iconsOnly) => {
            if (icon && icon.version !== iconVersion) return JSON.stringify(icon)
            if (iconsOnly) return ""
            const click = pending
            pending = null
            return click && performance.now() - click.time < 900 ? JSON.stringify(click) : ""
        }
        return "ready"
    })()`
}

// Resolve relative links, cookies and image permissions in the page's own
// browser context. The desktop receives a small raster, never a URL to fetch.
var siteIcons = `
    let generation = 0, lastUrls = "", updateTimer
    function readIcon() {
        const candidates = Array.from(document.querySelectorAll('link[rel~="icon" i][href]'))
            .filter(link => !link.media || matchMedia(link.media).matches)
            .map(link => link.href)
            .filter(href => /^(https?:|data:image\\/)/i.test(href))
        const urls = [...new Set(candidates.slice(0, 4).concat(location.origin + "/favicon.ico"))]
        const signature = urls.join("\\n")
        if (signature === lastUrls) return
        lastUrls = signature
        const version = ++generation
        function next() {
            if (generation !== version) return
            if (!urls.length) { icon = { version, png: "" }; return }
            const image = new Image()
            image.crossOrigin = "anonymous"
            image.onerror = next
            image.onload = () => {
                if (generation !== version) return
                try {
                    const canvas = document.createElement("canvas")
                    canvas.width = canvas.height = 32
                    const ratio = 32 / Math.max(image.naturalWidth, image.naturalHeight)
                    const w = image.naturalWidth * ratio, h = image.naturalHeight * ratio
                    canvas.getContext("2d").drawImage(image, (32-w)/2, (32-h)/2, w, h)
                    icon = { version, png: canvas.toDataURL("image/png") }
                } catch { next() }
            }
            try { image.src = urls.shift() } catch { next() }
        }
        next()
    }
    if (document.head) {
        // A page can override the image APIs. Keep link gestures working.
        const refresh = () => { try { readIcon() } catch {} }
        refresh()
        new MutationObserver(() => {
            clearTimeout(updateTimer)
            updateTimer = setTimeout(refresh, 180)
        }).observe(document.head, { childList: true, subtree: true,
            attributeFilter: ["href", "rel", "media"] })
    }
`

function take(version, iconsOnly) {
    return '(window.__umekoTakePageEvent ? window.__umekoTakePageEvent(' + version + ',' + iconsOnly + ') : "")'
}
