import QtQuick
import QtQuick.Window

Window {
    id: surface
    required property var host
    property int composerHeight: 0
    transientParent: null
    flags: Qt.Tool | Qt.FramelessWindowHint | (host.config.alwaysOnTop ? Qt.WindowStaysOnTopHint : 0)
    color: "transparent"
    visible: host.externalActive && host.pet.visible && host.reminderCard.length > 0
    readonly property rect area: host.effectiveBounds()
    readonly property rect frame: host.effectivePetFrame
    width: Math.min(area.width, Math.max(220, host.width))
    height: card.height + 4
    x: Math.max(area.x, Math.min(area.x + area.width - width, frame.x + (frame.width - width) / 2))
    y: {
        const above = host.effectiveHeadTop - height - 8
        const bottom = area.y + area.height - height
        const below = frame.y + frame.height + 8
        const target = Math.max(area.y, Math.min(bottom, above >= area.y ? above : below))
        // Leave one continuous work-area segment for the composer.
        if (composerHeight && target - area.y < composerHeight + 16 && bottom - target < composerHeight + 16)
            return target - area.y < bottom - target ? area.y : bottom
        return target
    }
    PetDueCard { id: card; host: surface.host; y: 4 }
}
