import QtQuick
import "CanvasAdapter.js" as Original

Canvas {
    id: canvas
    objectName: "kuroLiveCanvas"
    required property var host
    property var cat: null
    property double changedAt: 0
    property bool interacting: false
    property int buttons: 0
    property var lastCursor: null
    visible: interacting
    canvasSize: Qt.size(336,352)

    function ready() {
        if (!available) return false
        if (!cat) cat = Original.make(getContext("2d"))
        return true
    }
    function wake() {
        changedAt = Date.now()
        interacting = true
        requestPaint()
    }
    function key(position, pressed, repeat) {
        if (!ready()) return
        if (pressed) cat.onKeyDown(position, repeat, false, false)
        else if (!repeat) cat.onKeyUp(position)
        wake()
    }
    function reset() {
        interacting = false
        cat = null
        buttons = 0
    }
    Component.onCompleted: host.pet.attachPetCanvas(canvas)
    Timer {
        interval: 33; repeat: true; running: true
        onTriggered: {
            const sample = canvas.host.pet.petPointer()
            const previous = canvas.lastCursor
            canvas.lastCursor = Qt.point(sample.x, sample.y)
            if (previous && (previous.x !== sample.x || previous.y !== sample.y) && canvas.ready()) {
                canvas.cat.onGlobalMouseMove(sample.x, sample.y)
                canvas.wake()
            }
            for (const [flag,name] of [[Qt.LeftButton,"left"],[Qt.RightButton,"right"],[Qt.MiddleButton,"middle"]]) {
                if (((sample.buttons ^ canvas.buttons) & flag) && canvas.ready()) {
                    if (sample.buttons & flag) canvas.cat.onMouseDown(name)
                    else canvas.cat.onMouseUp(name)
                    canvas.wake()
                }
            }
            canvas.buttons = sample.buttons
            if (!canvas.interacting) return
            if (Date.now() - canvas.changedAt > 1800 && !canvas.buttons && !canvas.cat.heldKeys.size)
                canvas.reset()
            else canvas.requestPaint()
        }
    }
    property bool capturePending: false
    onInteractingChanged: if (!interacting) host.pet.inputMask.clearLiveFrame()
    Component.onDestruction: if (host && host.pet) host.pet.inputMask.clearLiveFrame()
    onPainted: {
        if (!interacting || capturePending) return
        capturePending = grabToImage(function(frame) {
            capturePending = false
            if (interacting && host && host.pet) host.pet.inputMask.liveFrame(frame.image)
        }, Qt.size(168, 176))
    }
    onPaint: {
        if (!cat) return
        cat.update(1/30, Date.now())
        cat.render()
    }
}
