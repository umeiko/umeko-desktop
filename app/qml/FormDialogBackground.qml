import QtQuick

Rectangle {
    id: panel
    radius: 18
    color: Theme.surface
    border.color: Theme.line

    // Lightweight depth even with Qt's software renderer.
    Repeater {
        model: 6
        Rectangle {
            required property int index
            z: -1
            anchors.fill: parent
            anchors.margins: -2 * index
            anchors.topMargin: 3 - index
            anchors.bottomMargin: -3 - 3 * index
            radius: panel.radius + 2 * index
            color: Qt.alpha("#0e192f", Theme.dark ? .055 : .025)
        }
    }
}
