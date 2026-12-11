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
    // Formulas become images once rendered; until then they stay as source.
    // The binding only follows the renderer while one of its formulas is missing.
    function markup(text, editor) {
        const spans = Markdown.mathSpans(text)
        if (!spans.length || typeof mathRenderer === "undefined") return Markdown.forQt(text)
        mathRenderer.styleRevision
        const table = mathRenderer.table(Markdown.mathRequests(spans), editor.font.pixelSize, root.textColor)
        for (const span of spans) {
            if (!(((span.display ? "D" : "I") + span.tex) in table)) { mathRenderer.revision; break }
        }
        const markup = Markdown.forQt(text, table, editor.mathHeld)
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
        model: root.blocks.length
        Loader {
            id: part
            required property int index
            property var modelData: root.blocks[index] || ({code:false, text:"", language:""})
            width: root.width
            sourceComponent: modelData.code ? code : prose
            Component {
                id: prose
                SelectableText {
                    id: proseText
                    conversationLinks: true
                    selectionController: root.selectionController; messageIndex: root.messageIndex; blockIndex: root.blockOffset + part.index
                    // Last image shown at each formula position while this block streams.
                    property var mathHeld: ({})
                    text: part.modelData.html !== undefined ? root.prepared(part.modelData.html, proseText) : root.markdown ? root.markup(part.modelData.text, proseText) : part.modelData.text
                    color: root.textColor
                    wrapMode: TextEdit.Wrap; textFormat: part.modelData.html !== undefined ? TextEdit.RichText : root.markdown ? TextEdit.MarkdownText : TextEdit.PlainText
                    font.pixelSize: Theme.font(Theme.proseSize, visible, root.selectionController)
                    readonly property bool hasFormula: proseText.text.indexOf("umath") >= 0
                    // The width lets a display formula wider than a narrow pane shrink to fit.
                    // TextEdit can replace the Markdown block formats without a document contentsChange signal.
                    onTextChanged: if (proseSpacing) proseSpacing.refresh()
                    TextSpacing {
                        id: proseSpacing
                        Component.onCompleted: refresh()
                        document: proseText.textDocument
                        factor: Theme.proseLineHeight
                        width: 0
                        Binding on width {
                            value: proseText.hasFormula ? proseText.width - proseText.leftPadding - proseText.rightPadding : 0
                            when: !proseText.hasFormula || !proseText.Window.window || !proseText.Window.window.paneResizing
                            restoreMode: Binding.RestoreNone
                        }
                    }
                    // Selected formulas are drawn again in the selection text colour.
                    FormulaSelection {
                        id: formulaSelection
                        document: proseText.textDocument; color: proseText.selectedTextColor
                        selectionStart: proseText.selectionStart; selectionEnd: proseText.selectionEnd
                    }
                    Repeater {
                        model: formulaSelection.rects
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
                Rectangle {
                    height: codeText.contentHeight + 60
                    radius: 9; color: Theme.dark ? "#171c19" : "#f3f5f0"; border.color: Theme.line
                    Text { x: 14; y: 12; text: part.modelData.language || I18n.t("代码"); font.pixelSize: Theme.font(10, visible, root.selectionController); color: Theme.muted; font.family: Theme.fontFamily }
                    ActionButton {
                        id: copyButton; objectName: "copyCode_" + part.index
                        selectionController: root.selectionController
                        property bool copied: false
                        anchors.right: parent.right; anchors.rightMargin: 6; y: 4; height: Theme.control(28)
                        text: copied ? I18n.t("已复制") : I18n.t("复制"); glyph: copied ? "check" : "copy"; quiet: true
                        onClicked: { backend.copy(part.modelData.text); copied = true; resetCopy.restart() }
                        Timer { id: resetCopy; interval: 1600; onTriggered: copyButton.copied = false }
                    }
                    SelectableText {
                        selectionController: root.selectionController; messageIndex: root.messageIndex; blockIndex: root.blockOffset + part.index
                        id: codeText; objectName: "codeBlock_" + part.index
                        readonly property var syntaxColors: codeColors
                        x: 14; y: 42; width: parent.width - 28
                        text: part.modelData.text; color: Theme.ink
                        wrapMode: TextEdit.WrapAnywhere; textFormat: TextEdit.PlainText
                        font.family: Theme.codeFontFamily; font.pixelSize: Theme.font(Theme.codeSize, visible, root.selectionController)
                        SyntaxHighlighter {
                            id: codeColors
                            objectName: "syntax_" + root.messageIndex + "_" + (root.blockOffset + part.index)
                            document: codeText.textDocument; language: part.modelData.language || ""; dark: Theme.dark
                            enabled: codeText.visible && (!root.selectionController || root.selectionController.sessionActive)
                            renderGeneration: root.selectionController ? root.selectionController.renderGeneration : 0
                        }
                    }
                }
            }
        }
    }
}
