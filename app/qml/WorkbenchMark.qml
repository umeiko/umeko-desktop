import QtQuick

Item {
    id: mark
    implicitWidth: 20
    implicitHeight: width
    Repeater {
        model: ["#50c6ff", "#657bff", "#3275f6", "#8d6efa"]
        Rectangle {
            required property int index
            required property string modelData
            width: mark.width * 0.44; height: width; radius: width * 0.27
            x: index % 2 * mark.width * 0.56
            y: Math.floor(index / 2) * mark.width * 0.56
            color: modelData; rotation: index === 1 ? 14 : 0
        }
    }
}
