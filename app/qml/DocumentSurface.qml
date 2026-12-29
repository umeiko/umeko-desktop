import QtQuick
import QtQuick.Controls
import Umeko.Text 1.0

Item {
    id: root
    property var preview: backend.documentPreview
    property bool webviewAvailable: backend.webviewAvailable
    readonly property var state: preview.state
    property bool browserAllowed: false
    property bool showBrowserNavigation: false
    property bool browserReady: false
    readonly property string previewUrl: state.previewUrl || ""
    readonly property bool pdf: state.fileType === "pdf"
    readonly property bool browserMode: (pdf || state.fileType === "html") && state.mode === "rendered" && previewUrl.length > 0
    readonly property bool rich: state.mode !== "source" && !!state.html
    readonly property bool sourceMode: state.mode === "source" && ["markdown","html"].includes(state.fileType || "")
    readonly property bool multiSheet: state.kind === "xlsx" && (state.sheetCount || 0) > 1
    readonly property bool codeView: root.state.kind === "code" || root.sourceMode
    readonly property bool textScrollVisible: root.state.kind !== "xlsx" && !root.pdf && !root.state.chunked && !root.browserMode && !root.state.busy && !root.state.error
    onPreviewUrlChanged: browserReady = false
    function syncDocument() {
        // Set the format first. Updating two bindings independently can parse
        // Markdown source as HTML during a rich-to-source transition.
        editor.textFormat = root.rich ? TextEdit.RichText : TextEdit.PlainText
        editor.text = root.browserMode || root.state.chunked ? "" : root.rich ? root.state.html : root.state.text || ""
        // A reload after the file changed on disk keeps the reading position.
        if (!root.state.refreshed) {
            scroll.contentX = 0
            scroll.contentY = 0
        } else {
            // The file may have become shorter.
            Qt.callLater(() => {
                scroll.contentY = Math.max(0, Math.min(scroll.contentY, scroll.contentHeight - scroll.height))
                scroll.contentX = Math.max(0, Math.min(scroll.contentX, scroll.contentWidth - scroll.width))
            })
        }
    }
    Timer { id: syncTimer; interval: 0; onTriggered: root.syncDocument() }
    onStateChanged: syncTimer.restart()
    onRichChanged: syncTimer.restart()
    Component.onCompleted: syncDocument()

    HoverHandler {
        id: previewAreaHover
        blocking: false
    }

    Column {
        id: notices; x: 18; y: 10; width: parent.width - 36; spacing: 4
        Text { objectName: "documentTruncatedNotice"; font.family: Theme.fontFamily; width: parent.width; visible: !!root.state.truncated && !root.browserMode && !root.multiSheet; text: I18n.t("仅显示部分内容，打开可查看完整文件"); wrapMode: Text.Wrap; color: Theme.muted; font.pixelSize: Theme.font(10, visible) }
        Text { font.family: Theme.fontFamily; width: parent.width; visible: !!root.state.simple && !root.sourceMode; text: I18n.t("文档较复杂，已使用纯文本预览"); wrapMode: Text.Wrap; color: Theme.muted; font.pixelSize: Theme.font(10, visible) }
        Text { font.family: Theme.fontFamily; width: parent.width; visible: !!root.state.renderNote; text: I18n.t(root.state.renderNote || ""); wrapMode: Text.Wrap; color: Theme.muted; font.pixelSize: Theme.font(10, visible) }
        Text {
            // One line for a workbook: which sheet is shown, and whether it is cut as well.
            objectName: "documentSheetNotice"; font.family: Theme.fontFamily; width: parent.width; visible: root.multiSheet
            text: (root.state.sheetTruncated ? I18n.t("仅显示第一个工作表的部分内容，此工作簿共 %1 个工作表") : I18n.t("仅显示第一个工作表，此工作簿共 %1 个工作表")).arg(root.state.sheetCount || 0)
            wrapMode: Text.Wrap; color: Theme.muted; font.pixelSize: Theme.font(10, visible)
        }
        Text {
            objectName: "documentTextOnlyNotice"
            readonly property var parts: root.state.textOnly || []
            font.family: Theme.fontFamily; width: parent.width; wrapMode: Text.Wrap; color: Theme.muted; font.pixelSize: Theme.font(10, visible)
            visible: root.state.fileType === "markdown" && !root.sourceMode && parts.length > 0
            text: parts.length > 1 ? I18n.t("预览中图片以文字标出，公式显示为源码")
                : parts[0] === "image" ? I18n.t("预览中图片以文字标出")
                : I18n.t("预览中公式显示为源码")
        }
    }

    Flickable {
        id: scroll; objectName: "documentPreviewScroll"
        anchors.left: parent.left; anchors.right: parent.right; anchors.rightMargin: 10; anchors.bottom: parent.bottom
        anchors.top: notices.bottom; anchors.topMargin: notices.height > 0 ? 4 : 0
        visible: root.textScrollVisible
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        contentWidth: width
        contentHeight: Math.max(height, editor.contentHeight + editor.topPadding + editor.bottomPadding)
        ScrollBar.vertical: HoverScrollBar {
            id: previewVScrollBar
            objectName: "documentPreviewScrollBar"
            orientation: Qt.Vertical
            reveal: previewAreaHover.hovered
            z: 5
        }
        TextArea {
            id: editor; objectName: "documentPreviewText"
            readonly property var syntaxColors: documentColors
            width: scroll.width
            height: Math.max(scroll.height, contentHeight + topPadding + bottomPadding)
            readOnly: true; selectByMouse: true; persistentSelection: true
            ContextMenu.menu: TextEditMenu {
                field: editor
                ContextAction {
                    objectName: "attachDocumentSelection"
                    text: I18n.t("附加到聊天")
                    enabled: editor.selectionStart !== editor.selectionEnd && !backend.selectionAttachmentBusy
                             && !backend.historyOnly && !root.Window.window?.groupPageOpen
                    onTriggered: {
                        const win = root.Window.window
                        if (backend.attachPreviewSelection(editor.selectedText) && win?.focusChatInput)
                            Qt.callLater(win.focusChatInput)
                    }
                }
            }
            textFormat: TextEdit.PlainText
            wrapMode: TextEdit.Wrap
            color: Theme.ink; selectionColor: Theme.selectionBg; selectedTextColor: Theme.selectionText
            font.family: root.codeView ? Theme.monoFont : Qt.application.font.family
            font.pixelSize: Theme.font(root.codeView ? 12 : 13, visible)
            leftPadding: 18; rightPadding: 16; topPadding: 4; bottomPadding: 24
            background: null
            onLinkActivated: link => { if (/^https?:\/\//i.test(link)) Qt.openUrlExternally(link) }
            TextSpacing {
                document: editor.textDocument
                fixedLineHeight: root.codeView ? Math.max(18, Math.round(editor.font.pixelSize * 1.5)) : 0
            }
            SyntaxHighlighter {
                id: documentColors
                objectName: "documentPreviewSyntax"
                document: editor.textDocument; language: root.state.language || ""; dark: Theme.dark
                debounceMs: 0
                enabled: root.textScrollVisible && !root.rich && !!root.state.highlight
            }
        }
    }
    Loader {
        objectName:"pagedDocumentLoader"
        anchors.left:parent.left;anchors.right:parent.right;anchors.bottom:parent.bottom;anchors.top:notices.bottom;anchors.topMargin:4
        active:!!root.state.chunked && !root.browserMode && !root.state.busy && !root.state.error
        visible:active
        sourceComponent: PagedDocument { preview: root.preview; areaHovered: previewAreaHover.hovered }
    }
    Loader {
        anchors.left: parent.left; anchors.right: parent.right; anchors.bottom: parent.bottom
        anchors.top: notices.bottom; anchors.margins: 14
        active: root.state.kind === "xlsx" && !root.state.error
        sourceComponent: Item {
            Text {
                id: sheetTitle; objectName: "workbookSheetTitle"
                width: parent.width; elide: Text.ElideRight
                text: root.state.sheetName || ""; color: Theme.ink; font.family: Theme.fontFamily
                font.pixelSize: Theme.font(12, visible); font.weight: Font.DemiBold
            }
            Flickable {
                id: sheetViewport; objectName: "workbookPreview"
                anchors.top: sheetTitle.bottom; anchors.topMargin: 10; anchors.bottom: parent.bottom; width: parent.width
                readonly property int columns: root.state.sheetColumns || 1
                readonly property real cellWidth: Math.max(Theme.control(105), width / columns)
                contentWidth: Math.max(width, columns * cellWidth); contentHeight: sheetRows.height
                clip: true; boundsBehavior: Flickable.StopAtBounds
                ScrollBar.vertical: HoverScrollBar { anchors.rightMargin: 10; orientation: Qt.Vertical; reveal: previewAreaHover.hovered }
                ScrollBar.horizontal: HoverScrollBar { anchors.bottomMargin: 10; orientation: Qt.Horizontal; reveal: previewAreaHover.hovered }
                Column {
                    id: sheetRows
                    Repeater {
                        model: root.state.sheetRows || []
                        Row {
                            id: spreadsheetRow; required property var modelData; required property int index
                            Repeater {
                                model: spreadsheetRow.modelData
                                Rectangle {
                                    required property string modelData
                                    width: sheetViewport.cellWidth; height: Theme.control(34)
                                    color: spreadsheetRow.index === 0 ? Theme.hover : Theme.surface
                                    border.color: Theme.line
                                    Text {
                                        anchors.fill: parent; anchors.leftMargin: 9; anchors.rightMargin: 9
                                        text: parent.modelData; textFormat: Text.PlainText; verticalAlignment: Text.AlignVCenter
                                        horizontalAlignment: /^[-+]?\d+(\.\d+)?$/.test(text) ? Text.AlignRight : Text.AlignLeft
                                        font.family: Theme.fontFamily; font.pixelSize: Theme.font(11, visible); elide: Text.ElideRight; color: Theme.ink
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
    Timer { interval: 0; running: root.browserMode && root.browserAllowed && !root.browserReady; onTriggered: root.browserReady = true }
    WebNavigation {
        id: browserNavigation
        x: 9; y: 4
        visible: root.showBrowserNavigation && root.browserMode
        browser: browserLoader.item
    }
    BriefingBar {
        id: briefing
        x: 10; y: browserNavigation.visible ? browserNavigation.y + browserNavigation.height + 4 : 4
        width: Math.max(0, parent.width - 20)
        browser: root.pdf ? null : browserLoader.item
        previewUrl: root.previewUrl
    }
    Loader {
        id: browserLoader; objectName: root.pdf ? "pdfPreviewBrowser" : "htmlPreviewBrowser"
        anchors.fill: parent; anchors.margins: 8
        anchors.topMargin: briefing.visible ? briefing.y + briefing.height + 4
                          : browserNavigation.visible ? browserNavigation.y + browserNavigation.height + 4 : 8
        // Keep the native web surface clear of the macOS window resize grips.
        anchors.rightMargin: Qt.platform.os === "osx" ? 10 : 8
        anchors.bottomMargin: Qt.platform.os === "osx" ? 10 : 8
        active: root.webviewAvailable && root.browserMode && root.browserReady
                && (root.browserAllowed || root.showBrowserNavigation)
        visible: root.browserAllowed && (!item || !item.errorMessage)
        source: active ? "WebSurface.qml" : ""
        onLoaded: { item.followLinksInPlace = root.showBrowserNavigation; item.url = root.previewUrl }
    }
    Text {
        font.family: Theme.fontFamily; anchors.centerIn: parent; width: parent.width - 40
        visible: root.browserMode && (!root.webviewAvailable || browserLoader.status === Loader.Error || !!browserLoader.item && !!browserLoader.item.errorMessage)
        text: root.pdf ? I18n.t("无法预览此 PDF，请打开原文件")
              : I18n.t("网页加载失败") + (root.showBrowserNavigation ? "" : "\n" + I18n.t("可以切换到源码查看文件"))
        color: Theme.muted; wrapMode: Text.Wrap; horizontalAlignment: Text.AlignHCenter; font.pixelSize: Theme.font(12, visible)
    }
    BusyIndicator { anchors.centerIn: parent; visible: !!root.state.busy; running: visible; width: 30; height: 30 }
    Text { font.family: Theme.fontFamily; anchors.centerIn: parent; width: parent.width - 40; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.Wrap; visible: !!root.state.error; text: I18n.t(root.state.error || ""); color: Theme.muted; font.pixelSize: Theme.font(12, visible) }
}
