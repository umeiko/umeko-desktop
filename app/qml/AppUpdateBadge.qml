import QtQuick

Row {
    id: root
    AppInstallDialog { id: installConfirmation; about: root.about }
    property var about: backend.appAbout
    spacing: 4
    ActionButton {
        id: updateButton
        objectName: "sidebarUpdateButton"
        readonly property bool downloading: (about.download.state === "downloading" || about.download.state === "verifying")
        readonly property bool ready: about.download.state === "ready"
        visible: about.release.state === "available"
        onVisibleChanged: root.forceLayout()
        width: Theme.control(26); height: Theme.control(26)
        quiet: true; enabled: !downloading && !about.busy
        hint: downloading ? I18n.t(about.download.message) : ready ? I18n.t("更新包已校验，点击安装") : I18n.t("发现新版本，点击下载") + " " + (about.release.version || "")
        onClicked: ready ? installConfirmation.open() : about.downloadUpdate()
        contentItem: Item {
            Glyph { anchors.centerIn: parent; name: updateButton.ready ? "refresh" : "download"; color: Theme.accent; width: Theme.icon(17); height: width; visible: !updateButton.downloading }
            Text { font.family: Theme.fontFamily; anchors.centerIn: parent; text: about.download.state === "verifying" ? "…" : (about.download.progress || 0) + "%"; color: Theme.accent; font.pixelSize: Theme.font(9, visible); visible: updateButton.downloading }
        }
    }
    Text { font.family: Theme.fontFamily;
        anchors.verticalCenter: parent.verticalCenter
        visible: Theme.fontScale <= 1.5
        text: "v" + about.info.version
        color: Theme.muted; font.pixelSize: Theme.font(10, visible)
    }
}
