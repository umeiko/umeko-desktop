import QtQuick
import QtQuick.Controls

Frame {
    // Keep label and control edges aligned, including single-switch rows.
    padding: 0
    topPadding: Theme.space(13)
    bottomPadding: Theme.space(15)
    background: Item {
        Rectangle {
            anchors.bottom: parent.bottom
            width: parent.width
            height: 1
            color: Theme.settingsLine
        }
    }
}
