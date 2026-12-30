import QtQuick

Text {
    objectName: "sidebarAppVersion"
    text: "v" + backend.appAbout.version
    font.family: Theme.fontFamily
    font.pixelSize: Theme.font(10, visible)
    color: Theme.muted
}
