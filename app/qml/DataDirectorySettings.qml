import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Window

SectionCard {
    id: card
    property bool quickAccess: false
    signal detailsOpened()
    objectName: quickAccess ? "appearanceDataDirectory" : "desktopDataDirectory"
    readonly property var location: backend.dataLocation

    function confirmMove(directory) {
        const target = backend.inspectDataDirectory(directory)
        if (!target.directory || target.directory === location.directory) return
        confirmation.destination = target.directory
        confirmation.createMissing = target.missing
        confirmation.open()
    }

    Connections {
        target: backend
        enabled: card.visible
        function onDataDirectoryPicked(directory) {
            if (!card.quickAccess) destination.text = directory
            card.confirmMove(directory)
        }
    }

    ColumnLayout {
        width: parent.width
        spacing: card.quickAccess ? 12 : 8
        RowLayout {
            Layout.fillWidth: true
            SettingsLabel {
                text: card.quickAccess ? I18n.t("用户数据目录") : I18n.t("Umeko 数据缓存目录")
                font.pixelSize: Theme.settingsBodySize(visible)
                font.weight: card.quickAccess ? Font.Normal : Font.DemiBold
                help: I18n.t("供应商、插件、主题和聊天记录保存在此目录，升级应用会保留。")
            }
            SettingsDisclosure {
                id: manage
                objectName: "appearanceDirectoryDetails"
                visible: card.quickAccess
                text: I18n.t("管理")
                Accessible.name: I18n.t("用户数据目录") + " · " + text
                checkable: true
                expanded: checked
                onCheckedChanged: if (checked) card.detailsOpened()
            }
        }
        TextEdit {
            visible: !card.quickAccess || manage.expanded
            selectionColor: Theme.selectionBg; selectedTextColor: Theme.selectionText
            objectName: card.quickAccess ? "appearanceDataDirectoryPath" : "desktopDataDirectoryPath"
            Layout.fillWidth: true
            text: card.location.directory
            textFormat: TextEdit.PlainText; wrapMode: TextEdit.WrapAnywhere
            readOnly: true; selectByMouse: true
            color: Theme.settingsMuted; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize(visible)
        }
        RowLayout {
            id: actions
            visible: card.quickAccess && manage.expanded
            Layout.alignment: Qt.AlignRight
            spacing: 8
            SettingsAction {
                objectName: "openUserDataDirectory"
                text: I18n.t("打开目录"); glyph: "folder"
                onClicked: backend.openChatboxPath(card.location.directory, false)
            }
            SettingsAction {
                objectName: "migrateUserDataDirectory"
                text: I18n.t("迁移"); glyph: "arrow-right"
                onClicked: backend.chooseDataDirectory(card.Window.window)
            }
        }
        Text {
            visible: card.location.fallback
            Layout.fillWidth: true
            text: card.location.unavailableDirectory
                  ? I18n.t("原数据目录不可用，已使用默认目录启动。原目录：%1").arg(card.location.unavailableDirectory)
                  : I18n.t("无法验证原数据目录，已使用默认目录启动。")
            textFormat: Text.PlainText; wrapMode: Text.WrapAnywhere
            color: Theme.settingsMuted; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize()
        }
        RowLayout {
            visible: !card.quickAccess
            Layout.fillWidth: true
            SettingsField {
                id: destination
                objectName: "dataDirectoryInput"
                Layout.fillWidth: true
                placeholderText: I18n.t("输入新的目录路径")
                selectByMouse: true
                Accessible.name: placeholderText
                onAccepted: card.confirmMove(text)
            }
            SettingsAction {
                objectName: "chooseDataDirectory"
                text: I18n.t("浏览…")
                onClicked: backend.chooseDataDirectory(card.Window.window)
            }
        }
        RowLayout {
            visible: !card.quickAccess
            Layout.alignment: Qt.AlignRight
            SettingsAction {
                objectName: "restoreDefaultDataDirectory"
                text: I18n.t("迁回默认目录")
                visible: card.location.directory !== card.location.defaultDirectory
                onClicked: card.confirmMove(card.location.defaultDirectory)
            }
            SettingsAction {
                objectName: "applyDataDirectory"
                text: I18n.t("迁移…")
                enabled: destination.text.trim().length > 0
                primary: true
                onClicked: card.confirmMove(destination.text)
            }
        }
    }
    Popup {
        id: confirmation
        objectName: "dataDirectoryConfirmation"
        property string destination: ""
        property bool createMissing: false
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(480, parent.width - 48)
        modal: true; focus: true; padding: 24
        closePolicy: Popup.CloseOnEscape
        background: Rectangle { color: Theme.surface; radius: 13; border.color: Theme.line }
        Overlay.modal: Rectangle { color: "#66000000" }
        contentItem: ColumnLayout {
            spacing: 14
            Text {
                text: confirmation.createMissing ? I18n.t("创建目录并迁移？") : I18n.t("迁移数据目录？")
                color: Theme.ink; font.family: Theme.fontFamily
                font.pixelSize: Theme.settingsTitleSize(); font.weight: Font.DemiBold
            }
            Text {
                Layout.fillWidth: true
                text: confirmation.destination; textFormat: Text.PlainText; wrapMode: Text.WrapAnywhere
                color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize()
            }
            Text {
                Layout.fillWidth: true
                text: confirmation.createMissing
                      ? I18n.t("目录不存在。Umeko 将创建此目录和缺失的上级目录，退出并迁移数据，然后自动重启。")
                      : I18n.t("Umeko 将停止当前任务并退出。迁移设置、会话和缓存后会自动重启。")
                wrapMode: Text.Wrap; color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize()
            }
            RowLayout {
                Layout.alignment: Qt.AlignRight
                SettingsAction {
                    objectName: "cancelDataDirectoryMigration"
                    text: I18n.t("取消")
                    onClicked: confirmation.close()
                }
                SettingsAction {
                    objectName: "confirmDataDirectoryMigration"
                    text: confirmation.createMissing ? I18n.t("创建并迁移") : I18n.t("退出并迁移")
                    primary: true
                    onClicked: {
                        if (backend.moveDataLocation(confirmation.destination, confirmation.createMissing))
                            confirmation.close()
                    }
                }
            }
        }
    }
}
