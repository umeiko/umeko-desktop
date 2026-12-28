.pragma library

// The embedded WebView exposes title changes even when navigation stays in
// the same document. Keep the title in sync with the open reader, including
// previous/next navigation between stories with identical headlines.
function read(includeText) {
    return `(() => {
        const reader = document.getElementById("readerBackdrop")
        const counter = document.getElementById("readerCounter")
        const heading = document.getElementById("readerTitle")
        const masthead = document.querySelector(".masthead-title")
        if (!reader || !counter || !heading || !masthead || !document.getElementById("frontEditionPane")) return ""
        const article = reader.classList.contains("open")
        const title = article ? heading.textContent : masthead.textContent
        if (!window.__umekoDailyObserver) {
            const front = document.title
            const observer = new MutationObserver(() => {
                document.title = reader.classList.contains("open")
                    ? counter.textContent + " · " + heading.textContent : front
            })
            observer.observe(reader, {attributes: true, attributeFilter: ["class"]})
            observer.observe(counter, {childList: true})
            window.__umekoDailyObserver = observer
        }
        const result = {title, article, target: article ? counter.textContent : "front",
                        language: document.documentElement.lang.split("-")[0]}
        if (${includeText}) {
            if (article) {
                result.parts = [title, ...Array.from(reader.querySelectorAll("#readerBody p"), p => p.textContent)]
            } else if (window.umekoDailySummary) {
                result.parts = window.umekoDailySummary()
            } else {
                // Older cached editions embed the same ordered registry as JSON.
                // Only parse its literal, never evaluate page source.
                const script = Array.from(document.scripts).find(s => s.textContent.includes("var STORIES = "))
                const line = script?.textContent.match(/var STORIES = (\\[.*\\]);/)
                if (line) result.parts = JSON.parse(line[1]).flatMap(s => [s.title, s.summary])
            }
        }
        return JSON.stringify(result)
    })()`
}
