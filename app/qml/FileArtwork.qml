pragma ComponentBehavior: Bound
import QtQuick
import "fileArtwork.js" as Artwork
import "../../umeko-plugins/git-viewer/qml" as Git

Loader {
    id: root
    required property string fileName
    property string kind: ""
    readonly property string baseName: fileName.slice(Math.max(fileName.lastIndexOf("/"), fileName.lastIndexOf("\\")) + 1)
    readonly property string suffix: kind === "web" || kind === "folder" ? "" : Artwork.suffix(baseName)
    readonly property string artwork: Artwork.lookup(baseName, suffix, kind)
    sourceComponent: artwork ? vector : language

    Component {
        id: vector
        Image {
            source: root.artwork ? "../icons/" + root.artwork + ".svg" : ""
            sourceSize: Qt.size(width, height)
            fillMode: Image.PreserveAspectFit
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
