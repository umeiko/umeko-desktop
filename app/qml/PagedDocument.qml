import QtQuick
import QtQuick.Controls
import Umeko.Text 1.0

Item {
    id: root
    objectName: "pagedDocumentPreview"
    required property var preview
    readonly property bool sourceCode: preview.state.kind === "code"
    property bool areaHovered: false
    QtObject {
        id: selectionSource
        readonly property var messageModel: ({paged:true})
        readonly property int messageCount: documentList.count
        function copyChatSelection(value) { root.preview.copySelection(value) }
    }
    ListView {
        id: documentList; objectName:"documentBlockList"
        anchors.fill:parent;anchors.leftMargin:18;anchors.rightMargin:18
        clip:true;reuseItems:true;cacheBuffer:height;spacing:root.sourceCode ? 0 : 8
        currentIndex:-1
        boundsBehavior:Flickable.StopAtBounds
        model:root.preview.blocks
        function beginBrowsing() { cancelFlick() }
        function scrollBy(delta) { contentY=Math.max(originY,Math.min(originY+Math.max(0,contentHeight-height),contentY+delta)) }
        header:Item {width:1;height:8}
        footer:Item {width:1;height:24}
        delegate:Item {
            id: part
            required property var block
            required property int index
            property bool pooled: false
            readonly property bool code:block.kind==="code"
            width:documentList.width;height:Math.max(22,body.contentHeight)+(code ? 42 : 0)
            function syncBlock() {
                if (!body) return
                const current = part.block
                const rich = !!(current && current.html)
                let nextText = current ? (current.html || current.text || "") : ""
                // The next delegate starts on a new line. Retain the separator
                // in the model for selection/copy, not as a blank display row.
                if (root.sourceCode && nextText.endsWith("\n"))
                    nextText = nextText.slice(0, -1)
                const nextFormat = rich ? TextEdit.RichText : TextEdit.PlainText
                // Reset text before changing textFormat so recycled delegates never
                // serialize old RichText as HTML source or parse code as HTML.
                if (body.textFormat !== nextFormat) {
                    body.text = ""
                    body.textFormat = nextFormat
                }
                if (body.text !== nextText) body.text = nextText
            }
            onBlockChanged: syncBlock()
            Component.onCompleted: syncBlock()
            Rectangle {anchors.fill:parent;visible:part.code;color:Qt.rgba(Theme.ink.r, Theme.ink.g, Theme.ink.b, Theme.dark ? 0.06 : 0.035);border.color:Theme.line;radius:7}
            Text {x:12;y:6;visible:part.code;text:(part.block.language || I18n.t("代码")).toUpperCase();color:Theme.muted;font.pixelSize:Theme.font(10);font.family:Theme.monoFont;font.weight:Font.Medium}
            SelectableText {
                id:body;objectName:"documentBlockText_"+part.index
                readonly property var syntaxColors: colors
                x:part.code ? 12 : 0;y:part.code ? 27 : 0
                width:part.width-2*x;height:contentHeight
                selectionController:selection;messageIndex:part.pooled ? -1 : part.index;blockIndex:0
                textFormat:TextEdit.PlainText
                wrapMode:part.code || part.block.kind==="source" ? TextEdit.WrapAnywhere : TextEdit.Wrap
                color:Theme.ink
                font.family:part.code || part.block.kind==="source" ? Theme.monoFont : Theme.fontFamily
                font.pixelSize:Theme.font(part.code || part.block.kind==="source" ? 12 : 13)
                onLinkActivated:link=>{
                    if(link[0]==="#") {const row=root.preview.anchorIndex(link);if(row>=0)documentList.positionViewAtIndex(row,ListView.Beginning)}
                    else if(/^https?:\/\//i.test(link))Qt.openUrlExternally(link)
                }
                SyntaxHighlighter {
                    id: colors
                    document:body.textDocument;language:part.block.language || "";dark:Theme.dark
                    context:part.block.context || ""
                    debounceMs:0
                    enabled:!part.pooled && (part.code || root.sourceCode && !!root.preview.state.highlight)
                }
                Item {
                    id:links;anchors.fill:parent;enabled:!part.pooled
                    property int interactionPriority:2
                    function selectionContains(x,y) { return !!body.linkAt(x,y) }
                    Component.onCompleted:selection.attachInteraction(links)
                    Component.onDestruction:selection.detachInteraction(links)
                }
            }
            ListView.onPooled:{part.pooled=true;body.deselect()}
            ListView.onReused:{part.pooled=false;part.syncBlock();selection.refreshSoon()}
        }
    }
    ChatSelection {id:selection;objectName:"documentSelection";anchors.fill:documentList;view:documentList;dataSource:selectionSource}
    HoverScrollBar {
        id: pagedScrollBar
        objectName: "pagedDocumentScrollBar"
        anchors.right: parent.right; anchors.rightMargin: 10
        anchors.top: parent.top; anchors.bottom: parent.bottom
        z: 10
        orientation: Qt.Vertical
        enabled: root.visible && documentList.count > 0
        reveal: root.areaHovered || selection.hovering
        size: Math.min(1, documentList.height / Math.max(1, documentList.contentHeight))
        Binding {
            target: pagedScrollBar
            property: "position"
            value: documentList.visibleArea.yPosition
            when: !pagedScrollBar.pressed
            restoreMode: Binding.RestoreNone
        }
        onPressedChanged: if (pressed) {
            documentList.forceActiveFocus()
            documentList.beginBrowsing()
        }
        onPositionChanged: {
            if (pressed) {
                const maxRange = Math.max(0.0001, 1 - size)
                const progress = Math.max(0, Math.min(1, position / maxRange))
                const target = documentList.originY + progress * Math.max(0, documentList.contentHeight - documentList.height)
                if (Math.abs(target - documentList.contentY) > 1)
                    documentList.scrollBy(target - documentList.contentY)
            }
        }
    }
    // Keep the first visible block and the offset into it when the file is reloaded.
    Connections {
        target: root.preview
        property int topIndex: -1
        property real topOffset: 0
        function onRefreshing() {
            // The top edge can fall in the spacing between blocks; then use the block
            // below it, with a negative offset.
            const y = documentList.contentY
            topIndex = documentList.indexAt(0, y + 1)
            if (topIndex < 0) topIndex = documentList.indexAt(0, y + documentList.spacing + 2)
            const item = topIndex >= 0 ? documentList.itemAtIndex(topIndex) : null
            topOffset = item ? y - item.y : 0
        }
        function onRefreshed() {
            if (topIndex < 0 || documentList.count === 0) return
            const index = Math.min(topIndex, documentList.count - 1), offset = topOffset
            Qt.callLater(() => {
                documentList.positionViewAtIndex(index, ListView.Beginning)
                const item = documentList.itemAtIndex(index)
                if (item) documentList.contentY = item.y + offset
                // The file may have become shorter.
                documentList.scrollBy(0)
            })
        }
    }
    Shortcut {sequences:[StandardKey.Copy];enabled:root.visible && selection.activeFocus && selection.hasSelection;onActivated:Qt.callLater(selection.copy)}
    Shortcut {sequences:[StandardKey.SelectAll];enabled:root.visible && selection.activeFocus;onActivated:selection.selectAll()}
    Shortcut {sequence:"Ctrl+End";enabled:root.visible && selection.activeFocus;onActivated:documentList.positionViewAtEnd()}
    Shortcut {sequence:"Ctrl+Home";enabled:root.visible && selection.activeFocus;onActivated:documentList.positionViewAtBeginning()}
    Connections {target:root.preview;function onChanged(){selection.clear()}}
}
