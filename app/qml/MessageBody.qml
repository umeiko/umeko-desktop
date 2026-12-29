import QtQuick
import QtQuick.Controls
import QtQuick.Window
import Umeko.Text 1.0
import "markdown.js" as Markdown

Column {
    id: root
    property string text: ""
    property bool markdown: true
    property color textColor: Theme.ink
    property var selectionController: null
    property int messageIndex: -1
    property int blockOffset: 0
    property bool compact: false
    property var preparedBlocks: null
    readonly property var blocks: root.text.length ? (preparedBlocks || Markdown.blocks(root.text, root.markdown, root.compact)) : []
    spacing: compact ? 6 : 12
    // Keep one delegate per position. An integer Repeater model resets every
    // document (and its highlighter) whenever another fence is appended.
    ListModel {
        id: rows
        // Resolve the initial message and its prepared history together.
        property bool ready: false
        Component.onCompleted: ready = true
        readonly property var sourceBlocks: ready ? root.blocks : []
        // Compare the last parser result directly. Reading every unchanged
        // block back through ListModel.get() converts the maps on each delta.
        property var previous: []
        readonly property var owner: root.selectionController?.view?.model ?? root.selectionController
        onSourceBlocksChanged: reconcile()
        onOwnerChanged: resetRows()

        function resetRows() {
            if (!count) return
            clear()
            reconcile()
        }
        function matches(index, block) {
            const old = previous[index]
            return old.code === block.code && old.text === block.text && old.language === block.language
                && old.indent === block.indent && old.incomplete === block.incomplete && old.html === block.html
        }
        function reconcile() {
            const next = sourceBlocks
            let start = 0, oldEnd = count, newEnd = next.length
            while (start < oldEnd && start < newEnd && matches(start, next[start])) ++start
            // Preserve the suffix across insertions/deletions in the middle.
            while (oldEnd !== newEnd && oldEnd > start && newEnd > start && matches(oldEnd - 1, next[newEnd - 1])) {
                --oldEnd
                --newEnd
            }
            const sharedEnd = Math.min(oldEnd, newEnd)
            for (let i = start; i < sharedEnd; ++i) {
                if (i === start || !matches(i, next[i])) setProperty(i, "block", next[i])
            }
            if (oldEnd > newEnd) remove(newEnd, oldEnd - newEnd)
            if (newEnd > oldEnd) {
                const added = []
                for (let i = oldEnd; i < newEnd; ++i) added.push({block: next[i]})
                insert(oldEnd, added)
            }
            previous = next
        }
    }
    // Inserting earlier history renumbers the same delegate. Keep its text
    // documents, highlighters and selection; content edits still reconcile.
    onMessageIndexChanged: if (!selectionController?.prependingHistory) rows.resetRows()
    onBlockOffsetChanged: rows.resetRows()

    // Formulas become images once rendered; until then they stay as source.
    // The binding only follows the renderer while one of its formulas is missing.
    function markup(text, editor) {
        const spans = Markdown.mathSpans(text)
        if (!spans.length || typeof mathRenderer === "undefined") return Markdown.forQt(text, null, null, true)
        mathRenderer.styleRevision
        const table = mathRenderer.table(Markdown.mathRequests(spans), editor.font.pixelSize, root.textColor)
        for (const span of spans) {
            if (!(((span.display ? "D" : "I") + span.tex) in table)) { mathRenderer.revision; break }
        }
        const markup = Markdown.forQt(text, table, editor.mathHeld, true)
        if (mathRenderer.tracing) {
            let states = ""
            for (const span of spans) {
                const name = (span.display ? "D" : "I") + span.tex, held = editor.mathHeld[span.start]
                states += span.start + (table[name] || held && held.display === span.display ? ":img," : ":src,")
            }
            mathRenderer.trace(root.messageIndex, editor.blockIndex, states)
        }
        return markup
    }
    // Prepared history HTML follows the current text colour, font size and scale.
    function prepared(html, editor) {
        if (html.indexOf("image://umath/") < 0 || typeof mathRenderer === "undefined") return html
        mathRenderer.styleRevision
        const result = mathRenderer.restyle(html, editor.font.pixelSize, root.textColor)
        if (result.missing) mathRenderer.revision
        return result.html
    }
    Repeater {
        model: rows
        Loader {
            id: part
            required property int index
            required property var block
            width: root.width
            sourceComponent: part.block.code ? code : prose
            Component {
                id: prose
                SelectableText {
                    id: proseText
                    conversationLinks: true
                    replyFiles: root.markdown
                    selectionController: root.selectionController; messageIndex: root.messageIndex; blockIndex: root.blockOffset + part.index
                    // Last image shown at each formula position while this block streams.
                    property var mathHeld: ({})
                    readonly property string nativeHtml: {
                        if (part.block.html !== undefined || !root.markdown || !backend.renderMarkdownHtml) return ""
                        const source = root.markup(part.block.text, proseText)
                        return backend.renderMarkdownHtml(source, Theme.dark, proseText.font.pixelSize)
                    }
                    // While native HTML is available, depend only on its result.
                    // Reading block first also reapplies the old HTML on each delta.
                    text: nativeHtml.length ? nativeHtml
                        : part.block.html !== undefined ? root.prepared(part.block.html, proseText)
                        : root.markdown ? root.markup(part.block.text, proseText) : part.block.text
                    color: root.textColor
                    wrapMode: TextEdit.Wrap
                    textFormat: (nativeHtml.length || part.block.html !== undefined) ? TextEdit.RichText
                              : root.markdown ? TextEdit.MarkdownText : TextEdit.PlainText
                    font.pixelSize: Theme.font(13, visible, root.selectionController)
                    readonly property bool hasFormula: proseText.text.indexOf("umath") >= 0
                    // The width lets a display formula wider than a narrow pane shrink to fit.
                    // TextEdit can replace the Markdown block formats without a document contentsChange signal.
                    onTextChanged: {
                        if (spacingHelper) spacingHelper.refresh()
                        if (backdrop) backdrop.refresh()
                    }
                    Component.onCompleted: proseText.spacingHelper.refresh()
                    readonly property QtObject spacingHelper: editorHelper("TextSpacing", {
                        factor: () => Theme.proseLineHeight,
                        styleInlineCode: () => root.markdown,
                        dark: () => Theme.dark,
                        lineColor: () => Theme.line
                    })
                    Binding {
                        target: proseText.spacingHelper
                        property: "width"
                        value: proseText.hasFormula ? proseText.width - proseText.leftPadding - proseText.rightPadding : 0
                        when: !proseText.hasFormula || !proseText.Window.window || !proseText.Window.window.paneResizing
                        restoreMode: Binding.RestoreNone
                    }
                    readonly property QtObject backdrop: editorHelper("InlineCodeBackdrop", {
                        objectName: () => "inlineCodeBackdrop_" + root.messageIndex + "_" + (root.blockOffset + part.index),
                        active: () => root.markdown && proseText.visible,
                        paused: () => !!(proseText.Window.window && proseText.Window.window.paneResizing),
                        dark: () => Theme.dark,
                        inkColor: () => Theme.ink,
                        pillColor: () => Qt.rgba(Theme.ink.r, Theme.ink.g, Theme.ink.b, Theme.dark ? 0.11 : 0.068),
                        pillBorderColor: () => Theme.dark ? Qt.rgba(Theme.ink.r, Theme.ink.g, Theme.ink.b, 0.08) : Qt.rgba(0, 0, 0, 0),
                        lineColor: () => Theme.line,
                        radius: () => 4.5
                    })
                    Binding {
                        target: proseText.backdrop
                        property: "layoutWidth"
                        value: proseText.width
                        when: !proseText.Window.window || !proseText.Window.window.paneResizing
                        restoreMode: Binding.RestoreNone
                    }
                    Item {
                        z: -1
                        anchors.fill: parent
                        visible: root.markdown && proseText.backdrop.hasCode
                        Repeater {
                            model: proseText.backdrop.items
                            Rectangle {
                                required property var modelData
                                x: modelData.x; y: modelData.y
                                width: modelData.w; height: modelData.h
                                radius: modelData.r
                                color: modelData.c
                                border.color: modelData.bc
                                border.width: modelData.bw
                            }
                        }
                    }
                    // Selected formulas are drawn again in the selection text colour.
                    // A formula may first appear during streaming. Create the
                    // document observer at most once, only when it is needed.
                    property QtObject formulas: null
                    onHasFormulaChanged: {
                        if (hasFormula && !formulas)
                            formulas = editorHelper("FormulaSelection", {
                                color: () => proseText.selectedTextColor,
                                selectionStart: () => proseText.selectionStart,
                                selectionEnd: () => proseText.selectionEnd
                            })
                    }
                    Repeater {
                        model: proseText.formulas ? proseText.formulas.rects : []
                        Rectangle {
                            required property var modelData
                            x: modelData.x; y: modelData.y; width: modelData.w; height: modelData.h
                            color: proseText.selectionColor
                            Image { anchors.fill: parent; source: parent.modelData.src }
                        }
                    }
                }
            }
            Component {
                id: code
                Item {
                    id: codeShell
                    readonly property real indentPx: Math.min(48, (part.block.indent || 0) * 16)
                    property bool wrapCode: false
                    readonly property bool diagram: (part.block.language || "").toLowerCase() === "mermaid"
                        && !part.block.incomplete && typeof mermaidRenderer !== "undefined"
                    readonly property bool preview: !!diagramLoader.item?.preview
                    readonly property bool overflowsX: !preview && !wrapCode && codeText.implicitWidth > codeViewport.width + 2
                    height: codeCard.height
                    Rectangle {
                        id: codeCard
                        x: codeShell.indentPx
                        width: Math.max(0, codeShell.width - codeShell.indentPx)
                        height: codeHeader.height + (codeShell.preview ? diagramLoader.item.bodyHeight
                            : codeText.contentHeight + (codeShell.overflowsX ? 28 : 20))
                        radius: 9; clip: true
                        color: codeShell.preview ? diagramLoader.item.background
                              : Theme.dark ? Qt.rgba(Theme.sidebar.r, Theme.sidebar.g, Theme.sidebar.b, 0.92)
                                          : Qt.rgba(Theme.surface.r, Theme.surface.g, Theme.surface.b, 0.78)
                        border.color: Theme.line
                        Rectangle {
                            id: codeHeader
                            anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
                            height: Theme.control(codeShell.diagram ? 40 : 32)
                            color: Qt.rgba(Theme.ink.r, Theme.ink.g, Theme.ink.b, Theme.dark ? 0.06 : 0.045)
                            Text {
                                visible: !codeShell.diagram
                                x: 14; anchors.verticalCenter: parent.verticalCenter
                                text: part.block.language || I18n.t("代码")
                                font.pixelSize: Theme.font(10, visible, root.selectionController)
                                font.weight: Font.Medium
                                color: Theme.muted; font.family: Theme.monoFont
                            }
                            Row {
                                id: codeActions
                                anchors.right: parent.right; anchors.rightMargin: 6; anchors.verticalCenter: parent.verticalCenter
                                spacing: 2
                                ActionButton {
                                    id: wrapButton; objectName: "wrapCode_" + part.index
                                    visible: !codeShell.preview
                                    selectionController: root.selectionController
                                    height: Theme.control(26)
                                    text: codeShell.wrapCode ? I18n.t("取消换行") : I18n.t("换行")
                                    quiet: true
                                    onClicked: codeShell.wrapCode = !codeShell.wrapCode
                                }
                                ActionButton {
                                    id: copyButton; objectName: "copyCode_" + part.index
                                    selectionController: root.selectionController
                                    property bool copied: false
                                    readonly property string copyText: part.block.text
                                    onCopyTextChanged: copied = false
                                    height: Theme.control(26)
                                    text: codeShell.diagram && codeCard.width < Theme.control(380) ? "" : copied ? I18n.t("已复制") : I18n.t("复制")
                                    hint: codeShell.diagram ? I18n.t("复制代码") : ""
                                    glyph: copied ? "check" : "copy"; quiet: true
                                    onClicked: { backend.copy(copyText); copied = true; resetCopy.restart() }
                                    Timer { id: resetCopy; interval: 1600; onTriggered: copyButton.copied = false }
                                }
                            }
                            Rectangle {
                                anchors.left: parent.left; anchors.right: parent.right; anchors.bottom: parent.bottom
                                height: 1; color: Theme.line
                            }
                        }
                        Loader {
                            id: diagramLoader
                            active: codeShell.diagram
                            width: codeCard.width
                            sourceComponent: Component {
                                MermaidPreview {
                                    sourceText: part.block.text
                                    selectionController: root.selectionController
                                    headerHeight: codeHeader.height
                                    rightInset: codeActions.width + 6
                                }
                            }
                        }
                        Flickable {
                            id: codeViewport
                            visible: !codeShell.preview
                            anchors.left: parent.left; anchors.right: parent.right
                            anchors.top: codeHeader.bottom; anchors.bottom: parent.bottom
                            anchors.leftMargin: 12; anchors.rightMargin: 12
                            anchors.topMargin: 10; anchors.bottomMargin: codeShell.overflowsX ? 12 : 10
                            clip: true
                            interactive: false
                            flickableDirection: Flickable.HorizontalFlick
                            boundsBehavior: Flickable.StopAtBounds
                            contentWidth: codeShell.wrapCode ? width : Math.max(width, codeText.implicitWidth + 4)
                            contentHeight: codeText.contentHeight
                            WheelHandler {
                                enabled: codeShell.overflowsX
                                acceptedDevices: PointerDevice.Mouse | PointerDevice.TouchPad
                                onWheel: wheel => {
                                    const delta = wheel.angleDelta.x !== 0 ? wheel.angleDelta.x
                                        : (wheel.modifiers & Qt.ShiftModifier) ? wheel.angleDelta.y : 0
                                    if (!delta) { wheel.accepted = false; return }
                                    const maxX = Math.max(0, codeViewport.contentWidth - codeViewport.width)
                                    codeViewport.contentX = Math.max(0, Math.min(maxX, codeViewport.contentX - delta * 0.6))
                                    wheel.accepted = true
                                }
                            }
                            SelectableText {
                                selectionController: root.selectionController; messageIndex: root.messageIndex; blockIndex: root.blockOffset + part.index
                                id: codeText; objectName: "codeBlock_" + part.index
                                width: codeShell.wrapCode ? codeViewport.width : Math.max(codeViewport.width, implicitWidth)
                                text: part.block.text; color: Theme.ink
                                wrapMode: codeShell.wrapCode ? TextEdit.WrapAtWordBoundaryOrAnywhere : TextEdit.NoWrap
                                textFormat: TextEdit.PlainText
                                font.family: Theme.monoFont; font.pixelSize: Theme.font(12, visible, root.selectionController)
                                readonly property bool isDiff: (part.block.language || "").toLowerCase() === "diff"
                                property QtObject diffBackdrop: null
                                onIsDiffChanged: {
                                    if (isDiff && !diffBackdrop)
                                        diffBackdrop = editorHelper("DiffLineBackdrop", {
                                            objectName: () => "diffBackdrop_" + root.messageIndex + "_" + (root.blockOffset + part.index),
                                            active: () => codeText.isDiff,
                                            dark: () => Theme.dark
                                        })
                                }
                                Item {
                                    z: -1
                                    anchors.fill: parent
                                    visible: codeText.isDiff && !!codeText.diffBackdrop?.hasBands
                                    Repeater {
                                        model: codeText.diffBackdrop ? codeText.diffBackdrop.bands : []
                                        Rectangle {
                                            required property var modelData
                                            x: 0; y: modelData.y
                                            width: parent.width; height: modelData.h
                                            color: modelData.c
                                        }
                                    }
                                }
                                readonly property QtObject syntaxColors: editorHelper("SyntaxHighlighter", {
                                    objectName: () => "syntax_" + root.messageIndex + "_" + (root.blockOffset + part.index),
                                    language: () => part.block.language || "",
                                    dark: () => Theme.dark,
                                    visiblePosition: () => {
                                        if (codeText.lineCount <= 1000 || !root.selectionController?.view) return 0
                                        const view = root.selectionController.view
                                        void view.contentY
                                        return codeText.positionAt(0, Math.max(0, codeText.mapFromItem(view, 0, 0).y))
                                    },
                                    enabled: () => codeText.visible && (!root.selectionController || root.selectionController.sessionActive),
                                    renderGeneration: () => root.selectionController ? root.selectionController.renderGeneration : 0
                                })
                            }
                        }
                        ScrollBar {
                            id: codeHScroll
                            orientation: Qt.Horizontal
                            anchors.left: parent.left; anchors.right: parent.right; anchors.bottom: parent.bottom
                            anchors.leftMargin: 8; anchors.rightMargin: 8; anchors.bottomMargin: 2
                            height: 8
                            policy: codeShell.overflowsX ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff
                            visible: codeShell.overflowsX
                            interactive: true
                            size: codeViewport.contentWidth > 0 ? Math.min(1, codeViewport.width / codeViewport.contentWidth) : 1
                            position: codeViewport.contentWidth > codeViewport.width
                                ? codeViewport.contentX / codeViewport.contentWidth : 0
                            onPositionChanged: {
                                if (pressed && codeViewport.contentWidth > codeViewport.width) {
                                    const maxX = codeViewport.contentWidth - codeViewport.width
                                    codeViewport.contentX = Math.max(0, Math.min(maxX, position * codeViewport.contentWidth))
                                }
                            }
                            property int interactionPriority: 10
                            Component.onCompleted: if (root.selectionController) root.selectionController.attachInteraction(codeHScroll)
                            Component.onDestruction: if (root.selectionController) root.selectionController.detachInteraction(codeHScroll)
                        }
                    }
                }
            }
        }
    }
}
