import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

PidPopup {
    id: root
    objectName: "themeRepoManagerDialog"
    parent: Overlay.overlay
    z: 32
    anchors.centerIn: parent
    width: Math.min(580, parent ? parent.width - 40 : 580)
    height: Math.min(660, parent ? parent.height - 40 : 660, repoContent.implicitHeight + padding * 2 + 4)
    padding: Theme.control(22)

    readonly property var marketplace: backend && backend.themeMarketplace ? backend.themeMarketplace : null
    readonly property var marketState: marketplace ? (marketplace.state || ({})) : ({})
    readonly property var repositories: marketState.repositories || []
    readonly property bool busy: !!marketState.repoBusy
    readonly property bool loading: !!marketState.loading
    readonly property string repoError: marketState.repoError || ""

    property bool _wasBusy: false

    onOpened: {
        _wasBusy = false
        if (marketplace) marketplace.clearRepoError()
    }

    onBusyChanged: {
        if (_wasBusy && !busy && !repoError) {
            repoNameInput.text = ""
            repoUrlInput.text = ""
        }
        _wasBusy = busy
    }

    contentItem: ColumnLayout {
        id: repoContent
        spacing: 14

        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            Glyph { name: "branch"; width: Theme.icon(18); height: width; color: Theme.accent }
            Text {
                Layout.fillWidth: true
                font.family: Theme.fontFamily
                font.pixelSize: Theme.settingsTitleSize(visible)
                font.weight: Font.DemiBold
                color: Theme.ink
                text: I18n.t("界面皮肤仓库管理")
            }
            ActionButton {
                objectName: "closeThemeRepoManager"
                glyph: "x"
                quiet: true
                hint: I18n.t("关闭")
                onClicked: root.close()
            }
        }

        Text {
            Layout.fillWidth: true
            font.family: Theme.fontFamily
            font.pixelSize: Theme.settingsMetaSize(visible)
            color: Theme.muted
            wrapMode: Text.Wrap
            text: I18n.t("可添加、开关或刷新符合 Umeko 界面皮肤仓库规范的 Git 仓库（支持 https://、ssh://、git@host:owner/repo.git）或 HTTPS 静态源。此仓库独立于桌宠/角色皮肤，仅读取纯数据 JSON 与图片，不执行任何 QML/JS/Python 脚本。")
        }

        Flickable {
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.minimumHeight: Math.min(200, Math.max(76, repoList.implicitHeight))
            Layout.preferredHeight: Math.min(240, Math.max(76, repoList.implicitHeight))
            clip: true
            contentHeight: repoList.implicitHeight
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: ScrollBar {}

            ColumnLayout {
                id: repoList
                width: parent.width - 8
                spacing: 8

                Repeater {
                    model: root.repositories
                    delegate: Rectangle {
                        id: repoCard
                        required property var modelData
                        objectName: "themeRepoRow_" + modelData.id
                        Layout.fillWidth: true
                        implicitHeight: rowInner.implicitHeight + 22
                        radius: Theme.radius(10)
                        color: modelData.enabled ? Theme.bg : Theme.surface
                        border.color: Theme.line
                        opacity: modelData.enabled ? 1.0 : 0.72

                        RowLayout {
                            id: rowInner
                            anchors.fill: parent
                            anchors.margins: 11
                            spacing: 10

                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 4
                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 6
                                    Text {
                                        Layout.fillWidth: true
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.settingsBodySize(visible)
                                        font.weight: Font.DemiBold
                                        color: Theme.ink
                                        textFormat: Text.PlainText
                                        elide: Text.ElideRight
                                        text: modelData.builtin ? (I18n.language === "en" && modelData.englishName ? modelData.englishName : I18n.t(modelData.name)) : modelData.name
                                    }
                                    Rectangle {
                                        radius: 5
                                        color: modelData.builtin ? Theme.accent : Theme.surface
                                        border.color: modelData.builtin ? "transparent" : Theme.line
                                        implicitWidth: kindLabel.implicitWidth + 10
                                        implicitHeight: kindLabel.implicitHeight + 4
                                        Text {
                                            id: kindLabel
                                            anchors.centerIn: parent
                                            font.family: Theme.fontFamily
                                            font.pixelSize: Theme.settingsMetaSize(visible)
                                            font.weight: Font.Medium
                                            color: modelData.builtin ? Theme.buttonText : Theme.muted
                                            text: modelData.builtin ? I18n.t("官方内置")
                                                : modelData.transport === "git" ? "Git" : "HTTPS"
                                        }
                                    }
                                    Text {
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.settingsMetaSize(visible)
                                        color: Theme.muted
                                        text: I18n.t("%1 套皮肤").replace("%1", String(modelData.themeCount || 0))
                                    }
                                    Item { Layout.fillWidth: true }
                                }
                                Text {
                                    Layout.fillWidth: true
                                    font.family: Theme.fontFamily
                                    font.pixelSize: Theme.settingsMetaSize(visible)
                                    color: Theme.muted
                                    textFormat: Text.PlainText
                                    elide: Text.ElideMiddle
                                    text: modelData.displayUrl || modelData.url || ""
                                }
                                Text {
                                    Layout.fillWidth: true
                                    visible: !!(modelData.lastError)
                                    font.family: Theme.fontFamily
                                    font.pixelSize: Theme.settingsMetaSize(visible)
                                    color: Theme.danger
                                    textFormat: Text.PlainText
                                    elide: Text.ElideRight
                                    text: I18n.t(modelData.lastError || "")
                                }
                            }

                            RowLayout {
                                spacing: 6
                                Toggle {
                                    objectName: "themeRepoToggle_" + repoCard.modelData.id
                                    checked: !!repoCard.modelData.enabled
                                    enabled: !root.busy
                                    onToggled: if (root.marketplace) root.marketplace.toggleRepository(repoCard.modelData.id, checked)
                                }
                                ActionButton {
                                    objectName: "themeRepoRefresh_" + repoCard.modelData.id
                                    visible: !repoCard.modelData.builtin
                                    glyph: "refresh-cw"
                                    quiet: true
                                    implicitWidth: 30
                                    implicitHeight: 30
                                    hint: I18n.t("刷新仓库")
                                    enabled: !root.busy && !root.loading
                                    onClicked: if (root.marketplace) root.marketplace.refreshCatalog(repoCard.modelData.id)
                                }
                                ActionButton {
                                    objectName: "themeRepoDelete_" + repoCard.modelData.id
                                    visible: !repoCard.modelData.builtin
                                    glyph: "trash"
                                    quiet: true
                                    destructive: true
                                    implicitWidth: 30
                                    implicitHeight: 30
                                    hint: I18n.t("移除界面皮肤仓库")
                                    enabled: !root.busy && !root.marketState.installingKey
                                    onClicked: if (root.marketplace) root.marketplace.removeRepository(repoCard.modelData.id)
                                }
                            }
                        }
                    }
                }
            }
        }

        Rectangle {
            Layout.fillWidth: true
            Layout.minimumHeight: addForm.implicitHeight + 24
            Layout.preferredHeight: addForm.implicitHeight + 24
            radius: Theme.cardRadius
            color: Theme.bg
            border.color: Theme.line
            implicitHeight: addForm.implicitHeight + 24

            ColumnLayout {
                id: addForm
                anchors.fill: parent
                anchors.margins: 12
                spacing: 10

                Text {
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.settingsBodySize(visible)
                    font.weight: Font.DemiBold
                    color: Theme.ink
                    text: I18n.t("添加自定义 / 内网界面皮肤仓库")
                }

                TextField {
                    id: repoNameInput
                    objectName: "themeRepoNameInput"
                    Layout.fillWidth: true
                    implicitHeight: Theme.control(36)
                    leftPadding: 12; rightPadding: 12
                    selectByMouse: true
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.settingsMetaSize(visible)
                    color: Theme.ink
                    placeholderTextColor: Theme.muted
                    placeholderText: I18n.t("仓库名称（可选，留空自动从 catalog.json 读取）")
                    enabled: !root.busy
                    background: Rectangle {
                        radius: Theme.controlRadius
                        color: Theme.surface
                        border.color: repoNameInput.activeFocus ? Theme.accent : Theme.line
                    }
                    onTextChanged: if (root.marketplace && root.repoError) root.marketplace.clearRepoError()
                }

                TextField {
                    id: repoUrlInput
                    objectName: "themeRepoUrlInput"
                    Layout.fillWidth: true
                    implicitHeight: Theme.control(36)
                    leftPadding: 12; rightPadding: 12
                    selectByMouse: true
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.settingsMetaSize(visible)
                    color: Theme.ink
                    placeholderTextColor: Theme.muted
                    placeholderText: I18n.t("Git 仓库地址（如 https://git.example.com/team/umeko-themes.git#main）")
                    enabled: !root.busy
                    background: Rectangle {
                        radius: Theme.controlRadius
                        color: Theme.surface
                        border.color: repoUrlInput.activeFocus ? Theme.accent : Theme.line
                    }
                    onTextChanged: if (root.marketplace && root.repoError) root.marketplace.clearRepoError()
                    onAccepted: if (!root.busy && repoUrlInput.text.trim().length > 0 && root.marketplace) root.marketplace.addRepository(repoNameInput.text, repoUrlInput.text)
                }

                Text {
                    objectName: "themeRepoErrorText"
                    Layout.fillWidth: true
                    visible: root.repoError.length > 0
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.settingsMetaSize(visible)
                    color: Theme.danger
                    wrapMode: Text.Wrap
                    textFormat: Text.PlainText
                    text: I18n.t(root.repoError)
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    ActivitySpinner {
                        running: root.busy
                        visible: root.busy
                        color: Theme.accent
                        implicitWidth: 18
                        implicitHeight: 18
                    }
                    Text {
                        Layout.fillWidth: true
                        visible: root.busy
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.settingsMetaSize(visible)
                        color: Theme.muted
                        text: I18n.t("正在连接并校验界面皮肤目录…")
                    }
                    Item { Layout.fillWidth: true; visible: !root.busy }
                    ActionButton {
                        objectName: "themeRepoAddButton"
                        text: I18n.t("验证并接入")
                        glyph: "plus"
                        primary: true
                        enabled: !root.busy && !root.marketState.installingKey && repoUrlInput.text.trim().length > 0
                        onClicked: if (root.marketplace) root.marketplace.addRepository(repoNameInput.text, repoUrlInput.text)
                    }
                }
            }
        }
    }
}
