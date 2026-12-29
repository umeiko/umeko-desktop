import QtQuick
import QtQuick.Controls

DraftEditor {
    id: input
    property bool pasteClipboardAttachments: false
    property var pasteFiles: pasteClipboardAttachments ? () => backend.pasteAttachments() : null
    signal submitted()

    // A native WebView2 child can keep keyboard focus even after the editor
    // gets QML focus. Return it on press, before selection or typing begins.
    function focusFromPress() {
        canClaimFocus = true
        claimFocus(Qt.MouseFocusReason)
        if (Qt.platform.os === "windows" && !activeFocus)
            Window.window?.requestActivate()
    }

    // A repeat click need not change focus. Repair an idle, hidden caret without
    // moving the insertion point or resetting a live IME composition.
    function refreshCaret() {
        if (!activeFocus || readOnly || !visible || !enabled || inputMethodComposing || preeditText.length)
            return
        if (!cursorVisible && selectionStart === selectionEnd) cursorVisible = true
        if (Qt.platform.os === "windows")
            Qt.inputMethod.update(Qt.ImEnabled | Qt.ImCursorRectangle | Qt.ImAnchorRectangle)
    }
    TapHandler {
        acceptedButtons: Qt.LeftButton
        gesturePolicy: TapHandler.DragThreshold
        onPressedChanged: if (pressed && Qt.platform.os === "windows" && !input.Window.window?.activeFocusItem)
            input.focusFromPress()
        onTapped: Qt.callLater(input.refreshCaret)
    }

    ContextMenu.menu: FloatingMenu {
        objectName: input.objectName + "ContextMenu"
        property bool hasClipboardAttachments: false
        onAboutToShow: {
            input.persistentSelection = true
            hasClipboardAttachments = !!input.pasteFiles && backend.hasClipboardAttachments()
        }
        onClosed: input.persistentSelection = false

        ContextAction {
            objectName: "chatInputCut"
            text: I18n.t("剪切")
            enabled: !input.readOnly && input.selectionStart !== input.selectionEnd
            onTriggered: input.cut()
        }
        ContextAction {
            objectName: "chatInputCopy"
            text: I18n.t("复制")
            enabled: input.selectionStart !== input.selectionEnd
            onTriggered: input.copy()
        }
        ContextAction {
            objectName: "chatInputPaste"
            text: I18n.t("粘贴")
            enabled: !input.readOnly && (input.canPaste || menu.hasClipboardAttachments)
            onTriggered: {
                if (!input.pasteFiles || !input.pasteFiles())
                    input.paste()
            }
        }
        ContextAction {
            objectName: "chatInputSelectAll"
            text: I18n.t("全选")
            enabled: input.length > 0
            onTriggered: {
                input.canClaimFocus = true
                input.claimFocus(Qt.OtherFocusReason)
                input.selectAll()
            }
        }
    }

    function handleReturn(event) {
        if (inputMethodComposing || preeditText.length) {
            event.accepted = false
            return
        }
        if (event.modifiers & (Qt.ControlModifier | Qt.AltModifier | Qt.ShiftModifier)) {
            const position = selectionStart
            remove(position, selectionEnd)
            insert(position, "\n")
            cursorPosition = position + 1
        } else {
            submitted()
        }
        event.accepted = true
    }

    Keys.onReturnPressed: event => handleReturn(event)
    Keys.onEnterPressed: event => handleReturn(event)
}
