import QtQuick
import QtQuick.Controls

TextArea {
    id: input
    signal submitted()

    // QQuickTextArea clips its text at leftPadding, so the caret at position 0
    // sits exactly on the clip edge and can be rounded away at 125%/150%
    // scaling. One logical pixel of document margin keeps it inside the clip.
    textMargin: 1
    // The built-in caret is painted under the placeholder text, so an empty
    // focused input can hide it behind the first glyph. A delegate is a child
    // item and can be raised above the placeholder while the margin above
    // keeps it clear of the clip edge.
    cursorDelegate: Rectangle {
        id: caret
        width: 1
        color: input.color
        z: 10
        visible: input.activeFocus && !input.readOnly && input.selectionStart === input.selectionEnd
        opacity: 1
        Timer {
            // Qt does not blink a custom cursor delegate; follow the platform
            // cursor flash time the same way the Material style does. A flash
            // time below 2 stops the timer and leaves the caret steadily on.
            readonly property int flashTime: Application.styleHints.cursorFlashTime
            running: caret.visible && flashTime >= 2
            repeat: true
            interval: flashTime / 2
            onTriggered: caret.opacity = caret.opacity > 0 ? 0 : 1
            onRunningChanged: caret.opacity = 1
        }
        Connections {
            target: input
            function onCursorPositionChanged() { caret.opacity = 1 }
        }
    }

    function handleReturn(event) {
        if (inputMethodComposing) {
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
