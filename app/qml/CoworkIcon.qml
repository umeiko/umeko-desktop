import QtQuick
import "coworkTone.js" as CoworkTone

Rectangle {
    id: root
    required property string typeId
    required property string tone
    property string typeName: ""
    readonly property string artwork: CoworkTone.artwork(typeId)
    readonly property string iconTone: artwork || !typeName ? tone : CoworkTone.monogramTone(typeName)
    readonly property var colors: CoworkTone.palette(iconTone, Theme.dark)
    implicitWidth: 40
    implicitHeight: 40
    radius: width * .29
    gradient: Gradient {
        GradientStop { position: 0; color: Qt.tint(root.colors.bg, Qt.alpha("#ffffff", Theme.dark ? .04 : .35)) }
        GradientStop { position: 1; color: root.colors.bg }
    }
    border.color: Qt.alpha(colors.fg, Theme.dark ? .13 : .065)

    Image {
        anchors.centerIn: parent
        width: Math.round(parent.width * .8); height: width
        source: root.artwork ? "../icons/" + root.artwork + ".svg" : ""
        sourceSize: Qt.size(width, height)
        fillMode: Image.PreserveAspectFit
    }
    // Derive the monogram from the role, even when an instance has its own title.
    Loader {
        active: !root.artwork && !!root.typeName
        anchors.centerIn: parent
        width: Math.round(parent.width * .60); height: width
        sourceComponent: Rectangle {
            readonly property color ink: CoworkTone.palette(root.iconTone, false).fg
            radius: width * .28
            gradient: Gradient {
                GradientStop { position: 0; color: Qt.lighter(ink, 1.28) }
                GradientStop { position: 1; color: Qt.darker(ink, 1.05) }
            }
            Text {
                anchors.centerIn: parent
                text: root.typeName ? String.fromCodePoint(root.typeName.codePointAt(0)) : ""
                textFormat: Text.PlainText
                color: "white"
                font.family: Theme.fontFamily
                font.weight: Font.DemiBold
                font.pixelSize: Math.round(parent.width * .60)
            }
        }
    }
}
