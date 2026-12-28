import QtQuick
import "coworkTone.js" as CoworkTone
import "iconArtwork.js" as Artwork

Rectangle {
    id: root
    required property string typeId
    required property string tone
    property string typeName: ""
    readonly property string artwork: CoworkTone.artwork(typeId)
    readonly property string iconTone: artwork || !typeName ? tone : CoworkTone.monogramTone(typeName)
    readonly property var colors: CoworkTone.palette(iconTone, Theme.dark)
    readonly property string softTone: Artwork.categoryTone(artwork)
    readonly property color softHue: softTone ? Theme.softToneColor(softTone) : colors.fg
    implicitWidth: 40
    implicitHeight: 40
    radius: Math.round(width * 0.25)
    color: Theme.lineIcons
        ? Theme.hover
        : artwork
            ? Qt.alpha(softHue, Theme.dark ? 0.16 : 0.10)
            : root.colors.bg
    border.color: Theme.lineIcons
        ? Theme.line
        : Qt.alpha(artwork ? softHue : colors.fg, Theme.dark ? 0.22 : 0.14)

    StyledIcon {
        anchors.centerIn: parent
        visible: !!root.artwork
        width: Math.round(parent.width * 0.58); height: width
        assetName: root.artwork
        softTint: true
        tint: Theme.ink
    }
    // Derive the monogram from the role, even when an instance has its own title.
    Loader {
        active: !root.artwork && !!root.typeName
        anchors.centerIn: parent
        width: parent.width; height: parent.height
        sourceComponent: Text {
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
            text: root.typeName ? String.fromCodePoint(root.typeName.codePointAt(0)) : ""
            textFormat: Text.PlainText
            color: Theme.lineIcons ? Theme.ink : root.colors.fg
            font.family: Theme.fontFamily
            font.weight: Font.DemiBold
            font.pixelSize: Math.round(root.width * 0.44)
        }
    }
}
