import QtQuick
import QtQuick.Controls
import QtWebView
import "web-selection.js" as WebSelection

WebView {
    id: view
    objectName: "embeddedWebView"
    property string errorMessage: ""
    property bool followLinksInPlace: false
    readonly property var hostWindow: Window.window
    readonly property int selectionLimit: 262144
    property int selectionEpoch: 0
    property bool selectionReady: false
    property bool readingContext: false
    property string selectedText: ""

    function clearSelectionMenu() {
        selectionEpoch++
        readingContext = false
        textMenu.close()
        selectedText = ""
    }
    function checkTextContext() {
        if (readingContext) return
        const epoch = selectionEpoch
        readingContext = true
        runJavaScript(WebSelection.take, raw => {
            if (epoch !== selectionEpoch) return
            readingContext = false
            if (!visible || !raw || typeof raw !== "string" || raw.length > selectionLimit * 6 + 256) return
            try {
                const click = JSON.parse(raw)
                if (click?.dismiss === true) {
                    textMenu.close()
                    return
                }
                if (!click || typeof click.text !== "string" || !click.text.trim()
                        || click.text.length > selectionLimit || !(click.width > 0 && click.height > 0)
                        || !Number.isFinite(click.x) || !Number.isFinite(click.y)) return
                selectedText = click.text
                const x = Math.max(0, Math.min(width, width * click.x / click.width))
                const y = Math.max(0, Math.min(height, height * click.y / click.height))
                textMenu.openAt(mapToItem(textMenu.parent, x, y))
            } catch (error) {
                // A host page can change its JavaScript context during navigation.
            }
        })
    }

    // Native child windows also need hiding when an overlay covers the page.
    onVisibleChanged: {
        if (Qt.platform.os === "windows" && view.window) view.window.visible = visible
        if (!visible) clearSelectionMenu()
    }
    settings.javaScriptEnabled: true
    settings.localStorageEnabled: true
    settings.allowFileAccess: false
    settings.localContentCanAccessFileUrls: false
    onLoadingChanged: request => {
        if (request.status === WebView.LoadFailedStatus) errorMessage = request.errorString
        else if (request.status === WebView.LoadStartedStatus) {
            errorMessage = ""
            selectionReady = false
            clearSelectionMenu()
        } else if (request.status === WebView.LoadSucceededStatus) {
            const loadedUrl = String(view.url)
            runJavaScript(WebSelection.install(selectionLimit, followLinksInPlace), value => {
                if (loadedUrl === String(view.url) && !loading) selectionReady = value === "ready"
            })
        }
    }

    Timer {
        interval: textMenu.desiredOpen ? 60 : 150
        repeat: true
        running: view.selectionReady && view.visible && !view.loading
        onTriggered: view.checkTextContext()
    }
    Connections {
        target: backend
        function onViewChanged() { view.clearSelectionMenu() }
    }
    FloatingMenu {
        id: textMenu
        objectName: "webTextContextMenu"
        parent: view.hostWindow ? view.hostWindow.contentItem : view
        popupType: Popup.Window
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
        ContextAction {
            objectName: "copyWebSelection"
            text: I18n.t("复制"); glyph: "copy"
            onTriggered: backend.copy(view.selectedText)
        }
        ContextAction {
            objectName: "selectAllWebText"
            text: I18n.t("全选")
            onTriggered: {
                view.forceActiveFocus()
                view.runJavaScript(WebSelection.selectAll)
            }
        }
        ContextAction {
            objectName: "attachWebSelection"
            text: I18n.t("附加到聊天"); glyph: "plus"
            enabled: !backend.selectionAttachmentBusy && !backend.historyOnly && !view.hostWindow?.groupPageOpen
            onTriggered: {
                if (backend.attachWebSelection(view.selectedText) && view.hostWindow)
                    Qt.callLater(view.hostWindow.focusChatInput)
            }
        }
    }
}
