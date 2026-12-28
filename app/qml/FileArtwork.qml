pragma ComponentBehavior: Bound
import QtQuick
import "fileArtwork.js" as Artwork

Loader {
    id: root
    required property string fileName
    property string kind: ""
    property color color: Theme.iconMuted
    readonly property string baseName: fileName.slice(Math.max(fileName.lastIndexOf("/"), fileName.lastIndexOf("\\")) + 1)
    readonly property string suffix: kind === "web" || kind === "folder" ? "" : Artwork.suffix(baseName)
    readonly property string artwork: Artwork.lookup(baseName, suffix, kind)
    sourceComponent: vector

    Component {
        id: vector
        StyledIcon {
            assetName: root.artwork || "file"
            tint: root.color
            softTint: true
        }
    }
}
