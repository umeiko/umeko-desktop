import QtQuick

Row {
    id: root
    AppInstallDialog { id: installConfirmation; about: root.about }
    function openInstallConfirmation() { installConfirmation.open() }
    property var about: backend.appAbout
    property bool compact: (parent ? parent.width < 220 : false) || Theme.fontScale > 1.15
    readonly property bool downloading: about.download.state === "downloading" || about.download.state === "verifying"
    readonly property bool ready: about.download.state === "ready"
    readonly property bool showReadyLabel: ready && !compact
    spacing: 4
    ActionButton {
        id: updateButton
        objectName: "sidebarUpdateButton"
        readonly property bool downloading: root.downloading
        readonly property bool ready: root.ready
        visible: about.release.state === "available" || ready || downloading
        onVisibleChanged: root.forceLayout()
        implicitWidth: root.showReadyLabel ? readyRow.implicitWidth + 14 : Theme.control(26)
        width: implicitWidth
        height: Theme.control(26)
        quiet: !ready
        enabled: !downloading && !about.busy
        hint: downloading
              ? (about.download.state === "verifying"
                 ? I18n.t("正在校验更新包…")
                 : I18n.t("正在后台下载更新") + " " + (about.download.progress || 0) + "%")
              : ready
                ? I18n.t("新版本已就绪，重启即可更新") + (about.release.version ? " (" + about.release.version + ")" : "")
                : (about.msiManaged ? I18n.t("发现新版本，点击查看 MSI 安装包") : I18n.t("发现新版本，点击下载")) + " " + (about.release.version || "")
        Accessible.name: hint
        background: Rectangle {
            radius: updateButton.ready ? height / 2 : 8
            color: updateButton.ready
                   ? (updateButton.down ? Qt.alpha(Theme.accent, 0.24) : updateButton.interactionHovered ? Qt.alpha(Theme.accent, 0.18) : Theme.accentBg)
                   : (updateButton.down ? Theme.accentBg : updateButton.interactionHovered ? Theme.hover : "transparent")
            border.width: updateButton.ready ? 1 : 0
            border.color: updateButton.ready ? Qt.alpha(Theme.accent, 0.45) : "transparent"
        }
        onClicked: {
            if (ready) {
                if (about.busy) return
                if (!about.restartToUpdate()) installConfirmation.open()
            } else {
                about.downloadUpdate()
            }
        }
        contentItem: Item {
            Row {
                id: readyRow
                anchors.centerIn: parent
                spacing: 4
                visible: updateButton.ready
                Glyph { name: "refresh"; color: Theme.accent; width: Theme.icon(13); height: width; anchors.verticalCenter: parent.verticalCenter }
                Text {
                    font.family: Theme.fontFamily
                    visible: root.showReadyLabel
                    text: backend.language === "en" ? "Restart" : "重启更新"
                    color: Theme.accent
                    font.pixelSize: Theme.font(10, visible)
                    font.weight: Font.DemiBold
                    anchors.verticalCenter: parent.verticalCenter
                }
            }
            Glyph { anchors.centerIn: parent; name: "download"; color: Theme.accent; width: Theme.icon(17); height: width; visible: !updateButton.downloading && !updateButton.ready }
            Text { font.family: Theme.fontFamily; anchors.centerIn: parent; text: about.download.state === "verifying" ? "…" : (about.download.progress || 0) + "%"; color: Theme.accent; font.pixelSize: Theme.font(9, visible); visible: updateButton.downloading }
        }
    }
    Text { font.family: Theme.fontFamily;
        anchors.verticalCenter: parent.verticalCenter
        visible: Theme.fontScale <= 1.5 && !root.ready
        text: "v" + about.info.version
        color: Theme.muted; font.pixelSize: Theme.font(10, visible)
    }
}
