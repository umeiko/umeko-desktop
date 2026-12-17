pragma ComponentBehavior: Bound
import QtQuick
import "fileArtwork.js" as Artwork
import "../../umeko-plugins/git-viewer/qml" as Git

Loader {
    id: root
    required property string fileName
    property string kind: ""
    property color color: Theme.muted
    readonly property string baseName: fileName.slice(Math.max(fileName.lastIndexOf("/"), fileName.lastIndexOf("\\")) + 1)
    readonly property string suffix: kind === "web" || kind === "folder" ? "" : Artwork.suffix(baseName)
    readonly property string artwork: Artwork.lookup(baseName, suffix, kind)
    sourceComponent: artwork ? vector : language

    Component {
        id: vector
        StyledIcon {
            assetName: root.artwork
            tint: root.color
        }
    }
    Component {
        id: language
        Git.FileIcon {
            fileName: root.baseName
            dark: Theme.dark
            uiScale: root.width / 16
        }
    }
}
