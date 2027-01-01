import QtQuick

ActionButton {
    id: action
    labelPixelSize: Theme.settingsBodySize(visible)
    implicitHeight: Math.max(34, labelPixelSize + 20)
    textColor: primary ? Theme.settingsMarkText : destructive ? Theme.danger : Theme.settingsInk
    glyphColor: primary ? Theme.settingsMarkText : destructive ? Theme.danger
                         : interactionHovered ? Theme.settingsMark : Theme.settingsMuted
    background: Rectangle {
        radius: Theme.radius(7)
        color: action.primary ? Theme.settingsMark
             : action.down || action.interactionHovered ? Theme.settingsSelected
             : action.quiet ? "transparent" : Theme.settingsSurface
        opacity: action.primary && action.interactionHovered ? 0.87 : 1
        border.color: action.visualFocus ? Theme.settingsMuted
                    : action.primary || action.quiet ? "transparent" : Theme.settingsLine
    }
}
