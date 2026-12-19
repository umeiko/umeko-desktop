import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

PidPopup {
    id: root
    objectName: "skinRepoManagerDialog"
    parent: Overlay.overlay
    z: 30
    anchors.centerIn: parent
    width: Math.min(560, parent ? parent.width - 40 : 560)
    height: Math.min(640, parent ? parent.height - 40 : 640, repoContent.implicitHeight + padding * 2 + 4)
    padding: Theme.control(22)

    readonly property var pet: backend.desktopPlugins.pet
    readonly property var catalogState: pet ? (pet.skinCatalogState || ({})) : ({})
    readonly property var repositories: catalogState.repositories || []
    readonly property bool busy: !!catalogState.repoBusy
    readonly property string repoError: catalogState.repoError || ""

    property int _prevRepoCount: 0

    onOpened: {
        _prevRepoCount = repositories.length
        if (pet) pet.clearSkinRepoError()
    }

    onRepositoriesChanged: {
        if (repositories.length > _prevRepoCount && !repoError) {
            repoNameInput.text = ""
            repoUrlInput.text = ""
        }
        _prevRepoCount = repositories.length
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
                font.pixelSize: Theme.font(17, visible)
                font.weight: Font.DemiBold
                color: Theme.ink
                text: I18n.t("皮肤仓库管理")
            }
            ActionButton {
                objectName: "closeSkinRepoManager"
                glyph: "x"
                quiet: true
                hint: I18n.t("关闭")
                onClicked: root.close()
            }
        }

        Text {
            Layout.fillWidth: true
            font.family: Theme.fontFamily
            font.pixelSize: Theme.font(12, visible)
            color: Theme.muted
            wrapMode: Text.Wrap
            text: I18n.t("可切换或接入符合 Umeko 皮肤仓库规范的 Git 仓库（支持公网或内网 https://、ssh://、git@host:owner/repo.git）或 HTTPS 静态镜像。客户端按需稀疏拉取目录与单个皮肤包，不执行任何仓库脚本。")
        }

        Flickable {
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.minimumHeight: Math.min(180, Math.max(68, repoList.implicitHeight))
            Layout.preferredHeight: Math.min(220, Math.max(68, repoList.implicitHeight))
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
                        objectName: "skinRepoRow_" + modelData.id
                        Layout.fillWidth: true
                        implicitHeight: rowInner.implicitHeight + 22
                        radius: 10
                        color: modelData.active ? Theme.accentBg : Theme.bg
                        border.color: modelData.active ? Theme.accent : Theme.line
                        border.width: modelData.active ? 1.5 : 1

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
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.font(13, visible)
                                        font.weight: Font.DemiBold
                                        color: Theme.ink
                                        textFormat: Text.PlainText
                                        elide: Text.ElideRight
                                        Layout.maximumWidth: 220
                                        text: modelData.builtin ? I18n.t(modelData.name) : modelData.name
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
                                            font.pixelSize: Theme.font(10, visible)
                                            font.weight: Font.Medium
                                            color: modelData.builtin ? Theme.buttonText : Theme.muted
                                            text: modelData.builtin ? I18n.t("官方默认")
                                                : modelData.transport === "git" ? "Git" : "HTTPS"
                                        }
                                    }
                                    Item { Layout.fillWidth: true }
                                }
                                Text {
                                    Layout.fillWidth: true
                                    font.family: Theme.fontFamily
                                    font.pixelSize: Theme.font(11, visible)
                                    color: Theme.muted
                                    textFormat: Text.PlainText
                                    elide: Text.ElideMiddle
                                    text: modelData.displayUrl || modelData.url || ""
                                }
                            }

                            RowLayout {
                                spacing: 6
                                Rectangle {
                                    visible: !!modelData.active
                                    radius: 6
                                    color: Theme.surface
                                    border.color: Theme.accent
                                    implicitWidth: activeLbl.implicitWidth + 14
                                    implicitHeight: 30
                                    Row {
                                        id: activeLbl
                                        anchors.centerIn: parent
                                        spacing: 4
                                        Glyph { name: "check"; width: Theme.icon(13); height: width; color: Theme.accent; anchors.verticalCenter: parent.verticalCenter }
                                        Text {
                                            font.family: Theme.fontFamily
                                            font.pixelSize: Theme.font(11, visible)
                                            font.weight: Font.Medium
                                            color: Theme.accent
                                            text: I18n.t("当前来源")
                                            anchors.verticalCenter: parent.verticalCenter
                                        }
                                    }
                                }
                                ActionButton {
                                    objectName: "skinRepoSelect_" + modelData.id
                                    visible: !modelData.active
                                    text: I18n.t("切换")
                                    implicitHeight: 30
                                    enabled: !root.busy && !root.catalogState.installingId
                                    onClicked: if (root.pet) root.pet.selectSkinRepository(modelData.id)
                                }
                                ActionButton {
                                    objectName: "skinRepoDelete_" + modelData.id
                                    visible: !modelData.builtin
                                    glyph: "trash"
                                    quiet: true
                                    destructive: true
                                    implicitWidth: 30
                                    implicitHeight: 30
                                    hint: I18n.t("移除皮肤仓库")
                                    enabled: !root.busy && !root.catalogState.installingId
                                    onClicked: if (root.pet) root.pet.removeSkinRepository(modelData.id)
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
            radius: 12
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
                    font.pixelSize: Theme.font(13, visible)
                    font.weight: Font.DemiBold
                    color: Theme.ink
                    text: I18n.t("添加自定义 / 内网皮肤仓库")
                }

                TextField {
                    id: repoNameInput
                    objectName: "skinRepoNameInput"
                    Layout.fillWidth: true
                    implicitHeight: Theme.control(36)
                    leftPadding: 12; rightPadding: 12
                    selectByMouse: true
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(12, visible)
                    color: Theme.ink
                    placeholderTextColor: Theme.muted
                    placeholderText: I18n.t("仓库名称（可选，留空自动从 catalog.json 读取）")
                    enabled: !root.busy
                    background: Rectangle {
                        radius: 8
                        color: Theme.surface
                        border.color: repoNameInput.activeFocus ? Theme.accent : Theme.line
                    }
                    onTextChanged: if (root.pet && root.repoError) root.pet.clearSkinRepoError()
                }

                TextField {
                    id: repoUrlInput
                    objectName: "skinRepoUrlInput"
                    Layout.fillWidth: true
                    implicitHeight: Theme.control(36)
                    leftPadding: 12; rightPadding: 12
                    selectByMouse: true
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(12, visible)
                    color: Theme.ink
                    placeholderTextColor: Theme.muted
                    placeholderText: I18n.t("Git 仓库地址（如 https://git.corp.internal/team/umeko-skins.git#main）")
                    enabled: !root.busy
                    background: Rectangle {
                        radius: 8
                        color: Theme.surface
                        border.color: repoUrlInput.activeFocus ? Theme.accent : Theme.line
                    }
                    onTextChanged: if (root.pet && root.repoError) root.pet.clearSkinRepoError()
                    onAccepted: if (!root.busy && repoUrlInput.text.trim().length > 0 && root.pet) root.pet.addSkinRepository(repoNameInput.text, repoUrlInput.text)
                }

                Text {
                    objectName: "skinRepoErrorText"
                    Layout.fillWidth: true
                    visible: root.repoError.length > 0
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(12, visible)
                    color: Theme.danger
                    wrapMode: Text.Wrap
                    textFormat: Text.PlainText
                    text: I18n.t(root.repoError)
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    BusyIndicator {
                        running: root.busy
                        visible: root.busy
                        implicitWidth: 20
                        implicitHeight: 20
                    }
                    Text {
                        Layout.fillWidth: true
                        visible: root.busy
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.font(12, visible)
                        color: Theme.muted
                        text: I18n.t("正在连接并校验 catalog.json 规范…")
                    }
                    Item { Layout.fillWidth: true; visible: !root.busy }
                    ActionButton {
                        objectName: "skinRepoAddButton"
                        text: I18n.t("验证并接入")
                        glyph: "plus"
                        primary: true
                        enabled: !root.busy && !root.catalogState.installingId && repoUrlInput.text.trim().length > 0
                        onClicked: if (root.pet) root.pet.addSkinRepository(repoNameInput.text, repoUrlInput.text)
                    }
                }
            }
        }
    }
}
