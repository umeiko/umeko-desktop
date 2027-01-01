import QtQuick

Picker {
    font.pixelSize: Theme.settingsBodySize(visible)
    implicitHeight: Math.max(34, font.pixelSize + 20)
    palette.base: Theme.settingsSurface
    palette.window: Theme.settingsSurface
    palette.mid: Theme.settingsLine
}
