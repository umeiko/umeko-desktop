pragma ComponentBehavior: Bound
import QtQuick
import "../../../app/qml" as Umeko

Row {
    id: stats
    required property int added
    required property int removed
    property bool showBar: false
    readonly property color green: Umeko.Theme.dark ? "#70dca0" : "#218449"
    readonly property color red: Umeko.Theme.dark ? "#ff9199" : "#c33d45"
    spacing: Umeko.Theme.control(6)
    ReviewLabel { text: "+" + stats.added; pixels: 11; color: stats.green; font.weight: Font.Medium }
    ReviewLabel { text: "−" + stats.removed; pixels: 11; color: stats.red; font.weight: Font.Medium }
    Row {
        id: barRow
        visible: stats.showBar && stats.added + stats.removed > 0
        anchors.verticalCenter: parent.verticalCenter
        spacing: 2
        readonly property int positive: stats.removed === 0 ? 5 : stats.added === 0 ? 0
            : Math.max(1, Math.min(4, Math.round(5 * stats.added / (stats.added + stats.removed))))
        Repeater {
            model: 5
            Rectangle {
                required property int index
                width: Umeko.Theme.icon(5); height: Umeko.Theme.icon(9); radius: 1.5
                color: index < barRow.positive ? stats.green : stats.red
                opacity: 0.68
            }
        }
    }
}
