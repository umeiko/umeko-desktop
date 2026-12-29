import QtQuick

Rectangle {
    required property Flickable list
    visible: !!list && !list.atYEnd && list.contentHeight > list.height
    anchors.bottom: parent.top; width: parent.width; height: 9
    gradient: Gradient {
        GradientStop { position: 0; color: Qt.alpha(Theme.ink, 0) }
        GradientStop { position: 1; color: Qt.alpha(Theme.ink, 0.08) }
    }
}
