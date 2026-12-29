import QtQuick
import QtWebView
import "web-page.js" as WebPage

WebView {
    id: view
    objectName: "embeddedWebView"
    readonly property color backdrop: Theme.surface
    // WindowContainer may publish its native host after component completion.
    property bool surfaceReady: false
    Component.onCompleted: surfaceReady = true
    readonly property var backdropHost: surfaceReady && Qt.platform.os === "windows" ? view.window : null
    readonly property var occlusions: surfaceReady && Window.window?.webOcclusions
                                       ? Window.window.webOcclusions(view) : []
    readonly property bool obscured: occlusions.length > 0
    readonly property var backdropLayer: backdropHost ? backend.installWebBackdrop(backdropHost, view) : null
    onBackdropLayerChanged: if (backdropLayer) backdropLayer.cover(occlusions)
    onOcclusionsChanged: if (backdropLayer) backdropLayer.cover(occlusions)
    // WKWebView also stacks above the scene, but has no Windows mask.
    visible: Qt.platform.os !== "osx" || !obscured
    property string errorMessage: ""
    property bool followLinksInPlace: false
    property bool openLinksInTabs: false
    signal newTabRequested(string url)
    readonly property bool pageReady: documentReady
    property string siteIcon: ""
    property int iconVersion: 0
    property int backgroundChecks: 0
    property int pageEpoch: 0
    // Visibility changes also increment pageEpoch. Showing a permission
    // dialog must not invalidate an otherwise unchanged document.
    property int documentEpoch: 0
    property bool documentReady: false
    property bool eventsReady: false
    property bool readingEvents: false

    function pollPage() {
        if (readingEvents) return
        const epoch = pageEpoch
        readingEvents = true
        if (!visible) backgroundChecks--
        runJavaScript(WebPage.take(iconVersion, !visible), raw => {
            if (epoch !== pageEpoch) return
            readingEvents = false
            if (!raw || typeof raw !== "string" || raw.length > 65536) return
            try {
                const event = JSON.parse(raw)
                if (Number.isSafeInteger(event?.version) && typeof event.png === "string") {
                    iconVersion = event.version
                    backgroundChecks = 0
                    siteIcon = event.png.length <= 16384 && event.png.startsWith("data:image/png;base64,") ? event.png : ""
                } else if (visible && typeof event?.openTab === "string"
                           && event.openTab.length <= 8192 && /^https?:\/\//i.test(event.openTab)) {
                    const url = backend.normalizeWebUrl(event.openTab)
                    if (url) newTabRequested(url)
                }
            } catch (error) {
                // A host page can change its JavaScript context during navigation.
            }
        })
    }

    // Native child windows also need hiding when an overlay covers the page.
    onVisibleChanged: {
        if (Qt.platform.os === "windows" && view.window) view.window.visible = visible
        pageEpoch++
        readingEvents = false
    }
    // Fragment and History API changes need not trigger a load event.
    onUrlChanged: documentEpoch++
    settings.javaScriptEnabled: true
    settings.localStorageEnabled: true
    settings.allowFileAccess: false
    settings.localContentCanAccessFileUrls: false
    onLoadingChanged: request => {
        documentReady = request.status === WebView.LoadSucceededStatus
        if (request.status === WebView.LoadFailedStatus) errorMessage = request.errorString
        else if (request.status === WebView.LoadStartedStatus) {
            documentEpoch++
            errorMessage = ""
            siteIcon = ""
            iconVersion = 0
            backgroundChecks = openLinksInTabs ? 16 : 0
            eventsReady = false
            pageEpoch++
            readingEvents = false
        } else if (documentReady && (openLinksInTabs || followLinksInPlace)) {
            const loadedUrl = String(view.url)
            runJavaScript(WebPage.install(followLinksInPlace, openLinksInTabs), value => {
                if (loadedUrl === String(view.url) && !loading) eventsReady = openLinksInTabs && value === "ready"
            })
        }
    }

    Timer {
        interval: 150
        repeat: true
        running: view.eventsReady && (view.visible || view.backgroundChecks > 0) && !view.loading
        onTriggered: view.pollPage()
    }
}
