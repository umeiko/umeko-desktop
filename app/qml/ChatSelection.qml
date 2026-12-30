import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "markdown.js" as Markdown

Item {
    id: root
    objectName: "chatSelection"
    property var view
    property var dataSource: backend
    property bool retainedView: false
    property bool sessionActive: true
    property int renderGeneration: 0
    property double decodedImageBytes: 0
    // Images report deltas, so loading/eviction never walks the visual tree.
    function adjustDecodedImageBytes(delta) { decodedImageBytes = Math.max(0, decodedImageBytes + delta) }
    function openLinkMenu(source, info, x, y) {
        sharedLinkMenu.link = info
        const point = source.mapToItem(root, x, y)
        sharedLinkMenu.popup(point.x, point.y)
    }
    FloatingMenu {
        id: sharedLinkMenu; objectName: "conversationLinkMenu"
        property var link: ({})
        ContextAction { visible: sharedLinkMenu.link.kind === "file"; text: I18n.t("复制路径"); glyph: "file"; onTriggered: backend.copy(sharedLinkMenu.link.target) }
        ContextAction { objectName: "copyConversationUrl"; visible: sharedLinkMenu.link.kind === "url"; text: I18n.t("复制网址"); glyph: "copy"; onTriggered: backend.copy(sharedLinkMenu.link.target) }
    }
    property var editors: []
    property var interactions: []
    readonly property var hoveredTarget: {
        if (!sessionActive) return null
        const scroll = view ? view.contentY : 0
        return hovering ? interactionAt(pointer.x, pointer.y) : null
    }
    function attachInteraction(item) { interactions = interactions.concat([item]) }
    function detachInteraction(item) {
        if (interactions.length) interactions = interactions.filter(value => value !== item)
    }
    function interactionAt(x, y) {
        let found = null, priority = -Infinity
        for (const item of interactions) {
            if (!item.visible || !item.enabled || item.width <= 0 || item.height <= 0) continue
            const p = mapToItem(item, x, y)
            if (typeof item.selectionContains === "function" && !item.selectionContains(p.x,p.y)) continue
            if (p.x >= 0 && p.y >= 0 && p.x <= item.width && p.y <= item.height && item.interactionPriority >= priority) {
                found = item; priority = item.interactionPriority
            }
        }
        return found
    }
    property var anchor: null
    property var cursor: null
    property bool dragging: false
    property double lastScrollTime: 0
    property point pointer: Qt.point(0, 0)
    readonly property bool hovering: hoverTracker.hovered
    // Passive tracking keeps hover current when the selection overlay passes
    // a click through to a card or button underneath it.
    HoverHandler {
        id: hoverTracker; objectName: "chatHoverTracker"
        blocking: false
        onPointChanged: if (hovered) root.pointer = point.position
        onHoveredChanged: if (hovered) root.pointer = point.position
    }
    property point pressPoint: Qt.point(0, 0)
    property bool pointerMoved: false
    property int clickCount: 0
    property double lastClickTime: 0
    property point lastClickPoint: Qt.point(0, 0)
    property string lastClickEditor: ""
    property int selectionUnit: 1
    property var unitAnchor: null
    readonly property bool hasSelection: anchor !== null && cursor !== null && compare(anchor, cursor) !== 0
    readonly property bool selectionFocused: activeFocus || attachSelection.activeFocus || questionSelection.activeFocus
    readonly property bool chatSelectionActive: dataSource === backend && sessionActive && enabled
    readonly property bool sideQuestionAvailable: dataSource === backend && !!backend.sideChat && backend.sideChat.state.available
    readonly property bool canAskAboutSelection: sideQuestionAvailable && hasSelection && Math.abs(anchor.row - cursor.row) <= 100
    property var selectionActionAnchor: null
    property var expandedDetails: ({})
    property bool prependingHistory: false
    function shiftRows(count) {
        function shifted(point) {
            return point && {row: point.row + count, block: point.block, offset: point.offset}
        }
        const details = {}
        for (const key in expandedDetails) {
            const colon = key.indexOf(":")
            details[(Number(key.slice(0, colon)) + count) + key.slice(colon)] = expandedDetails[key]
        }
        expandedDetails = details
        if (unitAnchor)
            unitAnchor = {start: shifted(unitAnchor.start), end: shifted(unitAnchor.end)}
        if (anchor || cursor) {
            anchor = shifted(anchor)
            cursor = shifted(cursor)
            refreshSoon()
        }
    }
    function compare(a, b) { return a.row - b.row || a.block - b.block || a.offset - b.offset }
    function attach(editor) { editors.push(editor); refreshSoon() }
    function detach(editor) {
        if (pressedLink && pressedLink.editor === editor) pressedLink = null
        if (editors.length) editors = editors.filter(item => item !== editor)
    }
    // Only the message delegates register here. Drop both lists before Qt
    // destroys them. Late detach calls still remove by identity after a reload.
    function releaseControls() {
        editors = []
        interactions = []
        clear()
        selectionMenu.close()
        refreshTimer.stop()
        selectionActionTimer.stop()
    }
    function refreshSoon() { refreshTimer.restart() }
    function hideDetails(row, first, count) {
        for (let i = 0; i < count; i++) expandedDetails[row + ":" + (first + i)] = false
        refreshSoon()
    }
    function clear() {
        sharedLinkMenu.close()
        pressedLink = null
        dragging = false; anchor = null; cursor = null; expandedDetails = ({})
        selectionActionAnchor = null
        clickCount = 0; unitAnchor = null; selectionUnit = 1; pointerMoved = false
        for (const editor of editors) editor.deselect()
    }
    function refresh() {
        const start = hasSelection && compare(anchor, cursor) < 0 ? anchor : cursor
        const end = hasSelection && compare(anchor, cursor) < 0 ? cursor : anchor
        for (const editor of editors) {
            const key = editor.messageIndex + ":" + editor.blockIndex
            if (editor.conditionalSelection) expandedDetails[key] = editor.visible
            if (!hasSelection) { if (editor.selectionStart !== editor.selectionEnd) editor.deselect(); continue }
            const first = {row:editor.messageIndex, block:editor.blockIndex, offset:0}
            const last = {row:first.row, block:first.block, offset:editor.length}
            if (compare(last, start) <= 0 || compare(first, end) >= 0) { if (editor.selectionStart !== editor.selectionEnd) editor.deselect() }
            else {
                const from = Math.max(0, compare(first, start) < 0 ? start.offset : 0), to = Math.min(editor.length, compare(last, end) > 0 ? end.offset : editor.length)
                if (editor.selectionStart !== from || editor.selectionEnd !== to) editor.select(from, to)
            }
        }
        scheduleSelectionActions()
    }
    function scheduleSelectionActions() {
        if (chatSelectionActive && hasSelection && !dragging) selectionActionTimer.restart()
    }
    function positionSelectionActions() {
        let first = null
        if (chatSelectionActive && hasSelection && !dragging) {
            for (const editor of editors) {
                if (!editor.visible || editor.selectionStart === editor.selectionEnd) continue
                const start = editor.positionToRectangle(editor.selectionStart)
                const end = editor.positionToRectangle(editor.selectionEnd - 1)
                const top = editor.mapToItem(root, start.x, start.y)
                const bottom = editor.mapToItem(root, end.x, end.y + end.height)
                if (top.y >= height || bottom.y <= 0) continue
                const y = Math.max(0, top.y)
                const x = top.y >= 0 ? top.x : editor.mapToItem(root, editor.leftPadding, 0).x
                if (!first || y < first.y || (y === first.y && x < first.x))
                    first = Qt.rect(x, y, 0, start.height)
            }
        }
        selectionActionAnchor = first
    }
    function pick(x, y, nearest) {
        let best = null, distance = Infinity
        for (const editor of editors) {
            if (!editor.visible || editor.messageIndex < 0 || editor.height <= 0) continue
            const point = editor.mapToItem(root, 0, 0)
            if (point.y + editor.height < 0 || point.y > height) continue
            const inside = x >= point.x && x <= point.x + editor.width && y >= point.y && y <= point.y + editor.height
            if (!nearest && !inside) continue
            const gap = Math.max(point.y - y, 0, y - point.y - editor.height)
            if (gap < distance) { best = editor; distance = gap }
        }
        return best
    }
    function position(editor, x, y) {
        const p = root.mapToItem(editor, x, y)
        return {row:editor.messageIndex, block:editor.blockIndex, offset:editor.positionAt(Math.max(0, Math.min(editor.width, p.x)), Math.max(0, Math.min(editor.height - 1, p.y)))}
    }
    function linkAt(x, y) {
        const editor = pick(x, y, false)
        if (!editor || !editor.conversationLinks) return null
        const p = mapToItem(editor, x, y), href = editor.conversationLinkAt(p.x, p.y)
        return href ? {editor:editor, href:href, x:p.x, y:p.y} : null
    }
    property var pressedLink: null
    function selectionAt(x, y) {
        if (!hasSelection) return false
        const editor = pick(x,y,false)
        if (!editor) return false
        const point = position(editor,x,y)
        const start = compare(anchor,cursor) < 0 ? anchor : cursor
        const end = compare(anchor,cursor) < 0 ? cursor : anchor
        return compare(point,start) >= 0 && compare(point,end) < 0
    }
    function rememberLink(x, y) { pressedLink = linkAt(x, y); pointerMoved = false; return !!pressedLink }
    function activateLink(x, y, button, modifiers) {
        const link = linkAt(x, y), pressed = pressedLink
        pressedLink = null
        // A selection keeps its Copy/Select all menu even when it covers a link.
        if (button === Qt.RightButton && selectionAt(x,y)) return false
        if (!pressed || !link || pointerMoved || pressed.editor !== link.editor || pressed.href !== link.href || (modifiers & Qt.ShiftModifier)) return false
        link.editor.activateConversationLink(link.href, button, link.x, link.y)
        return true
    }
    function extend() {
        if (!dragging) return
        const editor = pick(pointer.x, Math.max(0, Math.min(height - 1, pointer.y)), true)
        if (editor) {
            const target = position(editor, pointer.x, Math.max(0, Math.min(height - 1, pointer.y)))
            if (unitAnchor && selectionUnit > 1) {
                const bounds = unitBounds(editor, target.offset, selectionUnit)
                if (compare(bounds.start, unitAnchor.start) < 0) { anchor = unitAnchor.end; cursor = bounds.start }
                else { anchor = unitAnchor.start; cursor = bounds.end }
            } else cursor = target
            refresh()
        }
    }
    function unitBounds(editor, offset, unit) {
        let start = offset, end = offset
        if (unit === 2) {
            editor.cursorPosition = offset; editor.selectWord()
            start = editor.selectionStart; end = editor.selectionEnd
        } else {
            const text = editor.getText(0, editor.length)
            while (start > 0 && !/[\n\r\u2029]/.test(text[start - 1])) start--
            while (end < text.length && !/[\n\r\u2029]/.test(text[end])) end++
        }
        return {start:{row:editor.messageIndex,block:editor.blockIndex,offset:start}, end:{row:editor.messageIndex,block:editor.blockIndex,offset:end}}
    }
    function selectUnit(editor, offset, unit) {
        selectionUnit = unit
        unitAnchor = unitBounds(editor, offset, unit)
        anchor = unitAnchor.start; cursor = unitAnchor.end; refresh()
    }
    // Formula images read as U+FFFC; `sources` maps their positions back to LaTeX.
    function plainWithMath(text, markdown, row, block) {
        for (const editor of editors) {
            if (editor.visible && editor.messageIndex === row && editor.blockIndex === block)
                return mathText(editor)
        }
        const formatted = markdown ? formulaMarkup(text) : text
        const nativeHtml = markdown && backend.renderMarkdownHtml ? backend.renderMarkdownHtml(formatted, Theme.dark, Theme.font(13)) : ""
        renderer.textFormat = nativeHtml.length ? TextEdit.RichText : markdown ? TextEdit.MarkdownText : TextEdit.PlainText
        renderer.text = nativeHtml.length ? nativeHtml : formatted
        return mathText(renderer)
    }
    function plain(text, markdown, row, block) { return plainWithMath(text, markdown, row, block).text }
    function mathText(editor) {
        const text = editor.getText(0, editor.length)
        const sources = text.indexOf("￼") >= 0 && typeof mathRenderer !== "undefined" ? mathRenderer.imageSources(editor.textDocument) : []
        return {text: text, sources: sources}
    }
    function formulaMarkup(text) {
        const spans = Markdown.mathSpans(text)
        if (!spans.length || typeof mathRenderer === "undefined") return Markdown.forQt(text)
        return Markdown.forQt(text, mathRenderer.table(Markdown.mathRequests(spans), Theme.font(13), String(Theme.ink)))
    }
    function restoreMath(selected, sources, start) {
        if (!sources.length) return selected
        let result = "", copied = 0
        for (const source of sources) {
            const index = source.pos - start
            if (index < 0 || index >= selected.length || selected[index] !== "￼") continue
            // markdown.js may put a hair space before a formula image.
            const before = selected.slice(copied, index)
            result += (before.endsWith("\u200a") ? before.slice(0, -1) : before) + source.text
            copied = index + 1
        }
        return result + selected.slice(copied)
    }
    function selectedText() {
        if (!hasSelection) return ""
        const start = compare(anchor, cursor) < 0 ? anchor : cursor
        const end = compare(anchor, cursor) < 0 ? cursor : anchor
        const count = dataSource.messageCount, pieces = []
        for (let row = start.row; row <= end.row && row < count; row++) {
            const message = dataSource.displayMessage(row), segments = Markdown.selectionSegments(message, row, expandedDetails)
            for (const segment of segments) {
                const rendered = plainWithMath(segment.text, segment.markdown, row, segment.block), text = rendered.text
                const first = {row:row,block:segment.block,offset:0}, last = {row:row,block:segment.block,offset:text.length}
                if (compare(last, start) <= 0 || compare(first, end) >= 0) continue
                const from = compare(first, start) < 0 ? start.offset : 0
                let selected = restoreMath(text.slice(from, compare(last, end) > 0 ? end.offset : text.length), rendered.sources, from)
                if (segment.copyPrefix && (start.row < row || start.block < segment.block)) {
                    const prefix = plain(segment.copyPrefix, true, -2147483647, -2147483647)
                    if (selected.startsWith(prefix)) selected = selected.slice(prefix.length)
                }
                if (segment.copyJoin && pieces.length) pieces[pieces.length - 1] += (segment.copyJoin === "direct" || pieces[pieces.length - 1].endsWith("\n") ? "" : "\n") + selected
                else pieces.push(selected)
            }
        }
        return pieces.join("\n\n").replace(/\u2029|\u2028/g, "\n")
    }
    function serializeSelection() {
        return JSON.stringify({anchor: anchor, cursor: cursor, expanded: expandedDetails})
    }
    function copy() {
        if (!hasSelection) return
        if (dataSource.messageModel.paged || Math.abs(anchor.row - cursor.row) > 100)
            dataSource.copyChatSelection(serializeSelection())
        else backend.copy(selectedText())
    }
    function attachToChat() {
        if (hasSelection && dataSource === backend)
            backend.attachChatSelection(serializeSelection())
    }
    function askAboutSelection() {
        if (canAskAboutSelection) backend.attachSideChatSelection(serializeSelection())
    }
    function selectAll() {
        const count = dataSource.messageCount
        if (!count) return
        anchor = {row:0,block:-100000,offset:0}
        cursor = {row:count - 1,block:2147483647,offset:0}
        refresh(); forceActiveFocus()
    }
    Keys.onPressed: event => {
        if (event.key === Qt.Key_Escape) { clear(); event.accepted = true }
    }
    onVisibleChanged: if (!visible) clear()
    onDraggingChanged: {
        lastScrollTime = Date.now()
        if (dragging) selectionActionAnchor = null
        else scheduleSelectionActions()
    }
    onWidthChanged: scheduleSelectionActions()
    onHeightChanged: scheduleSelectionActions()
    onChatSelectionActiveChanged: scheduleSelectionActions()
    function autoScroll() {
        if (!dragging || !pointerMoved) return
        const now = Date.now(), elapsed = Math.min(100, Math.max(16, now - lastScrollTime))
        lastScrollTime = now
        const edge = 42
        const speed = pointer.y < edge ? -Math.min(28, (edge - pointer.y) * 0.55) : pointer.y > height - edge ? Math.min(28, (pointer.y - height + edge) * 0.55) : 0
        if (speed) { view.scrollBy(speed * elapsed / 16); Qt.callLater(root.extend) }
    }
    Connections {
        target: backend
        function onViewChanged() { root.clear() }
    }
    Connections {
        target: root.chatSelectionActive ? root.view : null
        function onContentYChanged() { root.scheduleSelectionActions() }
    }
    Timer { interval: 16; repeat: true; running: root.dragging; onTriggered: Qt.callLater(root.autoScroll) }
    Timer { id: refreshTimer; interval: 0; onTriggered: root.refresh() }
    Timer { id: selectionActionTimer; interval: 0; onTriggered: root.positionSelectionActions() }
    TextEdit { font.family: Theme.fontFamily; id: renderer; visible: false; readOnly: true }
    FloatingMenu {
        id: selectionMenu; objectName: "selectionContextMenu"
        ContextAction { objectName: "copySelectedText"; text: I18n.t("复制"); glyph: "copy"; enabled: root.hasSelection; onTriggered: root.copy() }
        ContextAction { objectName: "attachSelectedText"; text: I18n.t("附加到聊天"); glyph: "plus"; visible: root.dataSource === backend; enabled: root.hasSelection && !backend.selectionAttachmentBusy; onTriggered: root.attachToChat() }
        ContextAction {
            objectName: "askAboutSelection"; text: I18n.t("在侧边提问这个"); glyph: "quote"
            visible: root.sideQuestionAvailable
            enabled: root.canAskAboutSelection
            onTriggered: root.askAboutSelection()
        }
        ContextAction { objectName: "selectAllChatText"; text: I18n.t("全选"); onTriggered: root.selectAll() }
        onClosed: if (root.visible) root.forceActiveFocus()
    }
    MouseArea {
        id: selectionArea
        anchors.fill: parent; anchors.rightMargin: 14
        objectName: "chatPointerArea"
        acceptedButtons: Qt.LeftButton | Qt.RightButton; preventStealing: true; hoverEnabled: true
        cursorShape: {
            // Drop dependencies on editor.visible before Qt hides the held pane.
            // Otherwise each editor's visibility change rescans the whole list.
            if (!root.sessionActive) return Qt.ArrowCursor
            if (root.hoveredTarget || root.linkAt(root.pointer.x, root.pointer.y)) return Qt.PointingHandCursor
            return root.pick(root.pointer.x, root.pointer.y, false) ? Qt.IBeamCursor : Qt.ArrowCursor
        }
        onPressed: event => {
            root.pressedLink = null
            root.pointer = Qt.point(event.x, event.y)
            if (root.interactionAt(event.x, event.y)) { if (event.button === Qt.LeftButton) root.clear(); event.accepted = false; return }
            const editor = root.pick(event.x, event.y, false)
            if (!editor) { if (event.button === Qt.LeftButton) root.clear(); event.accepted = false; return }
            root.rememberLink(event.x, event.y)
            if (event.button === Qt.RightButton) {
                if (root.selectionAt(event.x,event.y)) { root.pressedLink = null; root.forceActiveFocus(); return }
                if (root.pressedLink) return
                if (!root.hasSelection) root.selectUnit(editor, root.position(editor, event.x, event.y).offset, 2)
                root.forceActiveFocus(); return
            }
            const now = Date.now(), key = editor.messageIndex + ":" + editor.blockIndex
            const close = Math.abs(event.x - root.lastClickPoint.x) <= 5 && Math.abs(event.y - root.lastClickPoint.y) <= 5
            root.clickCount = !(event.modifiers & Qt.ShiftModifier) && key === root.lastClickEditor && close && now - root.lastClickTime <= Qt.styleHints.mouseDoubleClickInterval ? Math.min(3, root.clickCount + 1) : 1
            root.lastClickTime = now; root.lastClickPoint = Qt.point(event.x, event.y); root.lastClickEditor = key
            root.pressPoint = Qt.point(event.x, event.y); root.pointerMoved = false; root.unitAnchor = null; root.selectionUnit = 1
            const position = root.position(editor, event.x, event.y)
            if (root.clickCount > 1) root.selectUnit(editor, position.offset, root.clickCount)
            else {
                if (!(event.modifiers & Qt.ShiftModifier) || !root.anchor) root.anchor = position
                root.cursor = position
            }
            root.pointer = Qt.point(event.x, event.y); root.dragging = true
            root.view.beginBrowsing(); root.forceActiveFocus(); root.refresh()
        }
        onClicked: event => {
            if (!root.activateLink(event.x, event.y, event.button, event.modifiers) && event.button === Qt.RightButton) selectionMenu.popup(event.x, event.y)
        }
        onPositionChanged: event => {
            root.pointer = Qt.point(event.x, event.y)
            if (pressed && root.dragging) {
                if (Math.abs(event.x - root.pressPoint.x) > 2 || Math.abs(event.y - root.pressPoint.y) > 2) root.pointerMoved = true
                if (root.pointerMoved) Qt.callLater(root.extend)
            }
        }
        onReleased: { if (root.dragging && root.pointerMoved) root.extend(); root.dragging = false }
        onCanceled: { root.dragging = false; root.pressedLink = null }
        onDoubleClicked: event => {
            const editor = root.pick(event.x, event.y, false)
            if (!editor) return
            root.clickCount = Math.max(2, root.clickCount)
            root.lastClickTime = Date.now(); root.lastClickPoint = Qt.point(event.x, event.y); root.lastClickEditor = editor.messageIndex + ":" + editor.blockIndex
            root.selectUnit(editor, root.position(editor, event.x, event.y).offset, root.clickCount)
        }
        onWheel: event => {
            const delta = event.pixelDelta.y || event.angleDelta.y / 120 * 60
            if (delta) {
                if (!root.dragging && typeof root.view.scrollWheel === "function")
                    root.view.scrollWheel(-delta)
                else
                    root.view.scrollBy(-delta)
                if (root.dragging) root.extend()
            }
            event.accepted = true
        }
    }

    component SelectionAction: Button {
        id: actionButton
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        leftPadding: Theme.control(8); rightPadding: leftPadding
        topPadding: Theme.control(4); bottomPadding: topPadding
        implicitWidth: implicitContentWidth + leftPadding + rightPadding
        implicitHeight: implicitContentHeight + topPadding + bottomPadding
        focusPolicy: Qt.TabFocus
        hoverEnabled: true
        HoverHandler { cursorShape: Qt.PointingHandCursor }
        background: Rectangle {
            radius: 5
            color: actionButton.down || actionButton.hovered || actionButton.visualFocus ? Theme.hover : "transparent"
        }
        contentItem: Text {
            text: actionButton.text
            color: actionButton.enabled ? Theme.ink : Theme.muted
            font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
            verticalAlignment: Text.AlignVCenter; elide: Text.ElideRight
        }
    }

    Rectangle {
        id: selectionActions
        objectName: "selectionActionBar"
        z: 1
        readonly property int margin: 4
        visible: root.chatSelectionActive && root.hasSelection && !root.dragging && root.selectionActionAnchor !== null
                 && !selectionMenu.visible && !sharedLinkMenu.visible && root.selectionFocused
        x: root.selectionActionAnchor
            ? Math.max(margin, Math.min(root.selectionActionAnchor.x, root.width - width - margin)) : 0
        y: {
            if (!root.selectionActionAnchor) return 0
            const above = root.selectionActionAnchor.y - height - 6
            return above >= margin ? above : Math.max(margin, Math.min(root.height - height - margin,
                root.selectionActionAnchor.y + root.selectionActionAnchor.height + 6))
        }
        width: Math.max(0, Math.min(actionRow.implicitWidth + 4, root.width - margin * 2))
        height: actionRow.implicitHeight + 4
        radius: 7
        color: Theme.surface; border.color: Theme.line
        Rectangle { z: -1; anchors.fill: parent; anchors.margins: -2; anchors.topMargin: 0; radius: 9; color: "#10000000" }
        RowLayout {
            id: actionRow
            anchors.fill: parent; anchors.margins: 2
            spacing: 1
            SelectionAction {
                id: attachSelection; objectName: "attachSelectionAction"
                text: I18n.t("附加到聊天")
                enabled: !backend.selectionAttachmentBusy
                onClicked: { root.attachToChat(); root.clear() }
            }
            Rectangle {
                visible: questionSelection.visible
                Layout.preferredWidth: 1; Layout.fillHeight: true; Layout.topMargin: 4; Layout.bottomMargin: 4
                color: Theme.line
            }
            SelectionAction {
                id: questionSelection; objectName: "sideQuestionSelectionAction"
                text: I18n.t("在侧边提问这个")
                visible: root.sideQuestionAvailable
                enabled: root.canAskAboutSelection
                onClicked: { root.askAboutSelection(); root.clear() }
            }
        }
    }
}
