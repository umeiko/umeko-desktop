pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.impl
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
        IconImage {
            source: root.artwork ? "../icons/" + root.artwork + ".svg" : ""
            sourceSize: width > 0 ? Qt.size(width, height) : Qt.size(64, 64)
            fillMode: Image.PreserveAspectFit
            color: root.color
            opacity: root.enabled ? 0.9 : 0.4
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
