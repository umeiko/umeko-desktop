import QtQuick
import QtQuick.Controls

// Shared editor state protocol for all composer surfaces.  The controller owns
// persistence.  This component only captures the small, JSON-safe snapshot and
// keeps late signals from writing into a newly selected scope.
TextArea {
    id: editor

    property string boundScopeKey: ""
    property int bindingGeneration: 0
    property int selectionAnchor: 0
    property bool draftReadFailed: false
    readOnly: draftReadFailed
    property bool restoringDraft: false
    property bool navigationPending: false
    property bool canClaimFocus: false
    property bool bindControllerSignals: false
    property var scrollView: null
    property var pendingSnapshot: null
    property int scrollRestoreToken: 0
    property bool applyingScroll: false
    signal draftEdited()
    signal navigationDeferred()

    function _scrollY() {
        const view = scrollView
        if (!view) return 0
        const item = view.contentItem
        if (item && item.contentY !== undefined) return Number(item.contentY) || 0
        return Number(view.contentY) || 0
    }

    function _setScrollY(value) {
        const view = scrollView
        if (!view || value === undefined || value === null) return
        const item = view.contentItem
        const target = item && item.contentY !== undefined ? item : view
        if (target.contentY === undefined) return
        const maximum = target.contentHeight !== undefined && target.height !== undefined
            ? Math.max(0, target.contentHeight - target.height) : Number(value)
        applyingScroll = true
        target.contentY = Math.max(0, Math.min(Number(value) || 0, maximum))
        applyingScroll = false
    }

    function snapshot() {
        if (selectionStart !== selectionEnd && selectionStart !== cursorPosition)
            selectionAnchor = selectionStart
        else if (selectionStart !== selectionEnd && selectionEnd !== cursorPosition)
            selectionAnchor = selectionEnd
        return {
            text: String(text || ""),
            cursor: Number(cursorPosition) || 0,
            anchor: selectionStart === selectionEnd ? cursorPosition : selectionAnchor,
            scrollY: _scrollY(),
            scopeKey: boundScopeKey,
            generation: bindingGeneration
        }
    }

    function backendSnapshot() {
        if (typeof backend === "undefined" || !backend || typeof backend.composerSnapshot !== "function")
            return null
        try { return backend.composerSnapshot() || null } catch (error) { return null }
    }

    function publishDraft() {
        if (!bindControllerSignals || restoringDraft || navigationPending || pendingSnapshot) return
        const value = snapshot()
        if (typeof backend !== "undefined" && backend && typeof backend.updateComposer === "function") {
            backend.updateComposer(value.scopeKey, value.generation, value.text,
                                   value.cursor, value.anchor, value.scrollY)
        } else if (typeof backend !== "undefined" && backend && typeof backend.setDraft === "function") {
            // Compatibility with older controllers and lightweight QML tests.
            backend.setDraft(value.text)
        }
    }

    function applySnapshot(value) {
        if (!value) return
        pendingSnapshot = null
        restoringDraft = true
        draftReadFailed = value.loadFailed === true
        const nextText = value.text === undefined || value.text === null ? "" : String(value.text)
        boundScopeKey = value.scopeKey === undefined || value.scopeKey === null ? "" : String(value.scopeKey)
        bindingGeneration = Number(value.generation || 0)
        text = nextText
        const limit = nextText.length
        const cursor = Math.max(0, Math.min(limit, Number(value.cursor) || 0))
        const anchor = Math.max(0, Math.min(limit,
            value.anchor === undefined ? cursor : Number(value.anchor) || 0))
        selectionAnchor = anchor
        if (anchor === cursor) {
            cursorPosition = cursor
            deselect()
        } else {
            // QQuickTextControl preserves the active end when the original
            // order is passed directly.  Sorting first loses reversed ranges.
            select(anchor, cursor)
        }
        restoringDraft = false
        scrollRestore.token = ++scrollRestoreToken
        scrollRestore.position = value.scrollY
        scrollRestore.restart()
    }

    // A pane can unload before the next layout. Own the deferred restore
    // here so destroying the editor also cancels the callback.
    Timer {
        id: scrollRestore
        property int token
        property var position
        interval: 0
        onTriggered: if (token === editor.scrollRestoreToken && !editor.restoringDraft)
            editor._setScrollY(position)
    }

    function rebindScopeKey(newKey) {
        boundScopeKey = String(newKey || "")
    }

    function restoreFromBackend() {
        const value = backendSnapshot()
        if (!value) return
        if (!pendingSnapshot && !inputMethodComposing && !preeditText.length) {
            applySnapshot(value)
            return
        }
        if (value.generation !== bindingGeneration ||
                (value.scopeKey !== boundScopeKey && value.promotedFrom !== boundScopeKey)) return
        // Failed sends append to the formal text. Leave the preedit and its
        // insertion point alone until Qt delivers the final textChanged.
        const base = pendingSnapshot ? pendingSnapshot.base : text
        pendingSnapshot = { base: base, scopeKey: boundScopeKey, generation: bindingGeneration, text: value.text }
    }

    function finishRestore() {
        if (!pendingSnapshot || inputMethodComposing || preeditText.length) return
        const pending = pendingSnapshot
        pendingSnapshot = null
        const current = backendSnapshot()
        if (current && pending.scopeKey === boundScopeKey
                && pending.generation === bindingGeneration
                && current.generation === bindingGeneration
                && (current.scopeKey === boundScopeKey || current.promotedFrom === boundScopeKey)) {
            const restored = String(pending.text)
            const tail = restored.startsWith(pending.base) ? restored.slice(pending.base.length) : restored
            const live = snapshot()
            if (tail.length) {
                live.text += live.text.length && !tail.startsWith("\n\n") ? "\n\n" + tail : tail
                applySnapshot(live)
            }
            publishDraft()
            if (typeof backend.flushComposerRestore === "function") backend.flushComposerRestore()
        }
        notifyComposition()
    }

    function claimFocus(reason) {
        if (!canClaimFocus || !editor.Window.window || !editor.Window.window.active || !visible || !enabled || readOnly || inputMethodComposing || preeditText.length)
            return false
        canClaimFocus = false
        forceActiveFocus(reason || Qt.OtherFocusReason)
        return activeFocus
    }

    function prepareForNavigation() {
        navigationPending = true
        if (inputMethodComposing || preeditText.length) {
            cancelComposition()
            navigationDeferred()
        }
        const value = snapshot()
        // Text edits publish synchronously. A backend edit may have replaced
        // the draft since the last editor signal, so never replay stale text.
        const current = backendSnapshot()
        if (current && current.text === value.text && typeof backend.updateComposer === "function")
            backend.updateComposer(value.scopeKey, value.generation, value.text, value.cursor, value.anchor, value.scrollY)
        navigationPending = false
    }

    function cancelComposition() {
        if (typeof backend !== "undefined" && backend && typeof backend.cancelDraftComposition === "function")
            backend.cancelDraftComposition()
        else if (activeFocus && inputMethodComposing)
            Qt.inputMethod.reset()
    }

    function notifyComposition() {
        if (!bindControllerSignals || typeof backend === "undefined" || !backend
                || typeof backend.setComposerComposing !== "function") return
        if (pendingSnapshot && !inputMethodComposing && !preeditText.length) {
            Qt.callLater(finishRestore)
            return
        }
        backend.setComposerComposing(boundScopeKey, bindingGeneration,
                                     !!inputMethodComposing || preeditText.length > 0)
    }

    onCursorPositionChanged: if (!restoringDraft) {
        if (selectionStart === selectionEnd) selectionAnchor = cursorPosition
        else if (selectionStart === cursorPosition) selectionAnchor = selectionEnd
        else if (selectionEnd === cursorPosition) selectionAnchor = selectionStart
        draftEdited()
    }
    onSelectionStartChanged: if (!restoringDraft) {
        if (selectionStart === selectionEnd) selectionAnchor = cursorPosition
        else if (selectionStart === cursorPosition) selectionAnchor = selectionEnd
        else if (selectionEnd === cursorPosition) selectionAnchor = selectionStart
    }
    onSelectionEndChanged: if (!restoringDraft) {
        if (selectionStart === selectionEnd) selectionAnchor = cursorPosition
        else if (selectionStart === cursorPosition) selectionAnchor = selectionEnd
        else if (selectionEnd === cursorPosition) selectionAnchor = selectionStart
    }
    onTextChanged: if (!restoringDraft) {
        selectionAnchor = selectionStart === selectionEnd ? cursorPosition : selectionAnchor
        ++scrollRestoreToken
        draftEdited()
    }
    onInputMethodComposingChanged: notifyComposition()
    onPreeditTextChanged: {
        if (preeditText.length && typeof backend !== "undefined" && backend
                && typeof backend.watchDraftComposition === "function")
            backend.watchDraftComposition(editor)
        notifyComposition()
    }
    onVisibleChanged: if (!visible) notifyComposition()

    Connections {
        target: (typeof backend !== "undefined" && backend) ? backend : null
        function onComposerChanged() { if (editor.bindControllerSignals) editor.restoreFromBackend() }
        function onViewAboutToChange() { if (editor.bindControllerSignals) editor.prepareForNavigation() }
    }
    Connections {
        target: editor.scrollView && editor.scrollView.contentItem ? editor.scrollView.contentItem : null
        function onContentYChanged() {
            if (editor.restoringDraft || editor.applyingScroll) return
            if (target.moving || target.dragging) ++editor.scrollRestoreToken
            if (editor.bindControllerSignals) editor.publishDraft()
        }
    }
}
