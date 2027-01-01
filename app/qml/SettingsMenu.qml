import QtQuick
import QtQuick.Controls

FloatingMenu {
    transformOrigin: Popup.TopRight
    surfaceColor: Theme.settingsSurface
    borderColor: Theme.settingsLine
    x: parent ? parent.width - width : 0
    y: parent ? parent.height + 3 : 0
}
