import QtQuick
import QtQuick.Controls

ScrollView {
    id: root
    property bool scrollOnHover: false
    function scrollBy(delta) {
        const flick = contentItem
        const end = Math.max(0, flick.contentHeight - flick.height)
        const next = Math.max(0, Math.min(end, flick.contentY + delta))
        if (next === flick.contentY) return false
        flick.cancelFlick()
        flick.contentY = next
        return true
    }
    readonly property var coordinator: {
        let item = parent
        while (item && typeof item.activateInlineScroll !== "function") item = item.parent
        return item
    }
    readonly property bool wheelActive: coordinator && coordinator.activeInlineScroll === root
    background: Item {
        MouseArea {
            parent: root; anchors.fill: parent; z: 100
            onPressed: mouse => { if (root.coordinator) root.coordinator.activateInlineScroll(root); mouse.accepted = false }
        }
    }

    WheelHandler {
        enabled: root.scrollOnHover || !root.wheelActive
        target: null
        acceptedDevices: PointerDevice.Mouse | PointerDevice.TouchPad
        onWheel: event => {
            if (!root.coordinator) { event.accepted = false; return }
            const delta = event.pixelDelta.y || event.angleDelta.y / 120 * 60
            if (!root.scrollOnHover || !root.scrollBy(-delta))
                root.coordinator.scrollSettings(delta)
            event.accepted = true
        }
    }
}
