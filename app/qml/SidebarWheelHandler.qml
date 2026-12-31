import QtQuick

// One wheel line is one row. Pixel scrolling and touch retain native momentum.
WheelHandler {
    id: scroller
    required property ListView view
    parent: view
    required property real rowHeight
    function stop() { motion.stop() }
    property NumberAnimation motion: NumberAnimation {
        target: scroller.view
        property: "contentY"
        duration: 90
        easing.type: Easing.OutCubic
    }
    target: null
    acceptedDevices: PointerDevice.Mouse
    onWheel: event => {
        const angle = event.angleDelta.y
        if (!angle || event.pixelDelta.y || Math.abs(event.angleDelta.x) > Math.abs(angle)) {
            motion.stop()
            event.accepted = false
            return
        }
        const lines = Qt.styleHints.wheelScrollLines
        const row = scroller.rowHeight
        const page = Math.max(row, scroller.view.height - row)
        const step = lines < 0 ? page : Math.min(lines * row, page)
        const delta = -angle * step / 120
        const top = scroller.view.originY
        const bottom = top + Math.max(0, scroller.view.contentHeight - scroller.view.height)
        const current = scroller.view.contentY
        // Accumulate fast notches, dropping pending travel on reversal.
        const base = motion.running && (motion.to - current) * delta > 0
            ? motion.to : current
        motion.stop()
        scroller.view.cancelFlick()
        motion.to = Math.max(top, Math.min(bottom, base + delta))
        if (motion.to !== current) motion.start()
        event.accepted = true
    }
}
