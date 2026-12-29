import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Window

SectionCard {
    id: card
    property bool quickAccess: false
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
        GridLayout {
            Layout.fillWidth: true
            columns: width < heading.implicitWidth + actions.implicitWidth + 16 ? 1 : 2
            Text {
                id: heading
                Layout.fillWidth: true
                text: card.quickAccess ? I18n.t("用户数据目录") : I18n.t("Umeko 数据缓存目录")
                color: Theme.ink; font.family: Theme.fontFamily
                font.pixelSize: Theme.font(14, visible); font.weight: Font.DemiBold
            }
            RowLayout {
                id: actions
                visible: card.quickAccess
                spacing: 8
                ActionButton {
                    objectName: "openUserDataDirectory"
                    text: I18n.t("打开目录"); glyph: "folder"
                    onClicked: backend.openChatboxPath(card.location.directory, false)
                }
                ActionButton {
                    objectName: "migrateUserDataDirectory"
                    text: I18n.t("迁移"); glyph: "arrow-right"
                    onClicked: backend.chooseDataDirectory(card.Window.window)
                }
            }
        }
        TextEdit {
            selectionColor: Theme.selectionBg; selectedTextColor: Theme.selectionText
            objectName: card.quickAccess ? "appearanceDataDirectoryPath" : "desktopDataDirectoryPath"
            Layout.fillWidth: true
            text: card.location.directory
            textFormat: TextEdit.PlainText; wrapMode: TextEdit.WrapAnywhere
            readOnly: true; selectByMouse: true
            color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12, visible)
        }
        Text {
            visible: card.quickAccess
            Layout.fillWidth: true
            text: I18n.t("供应商、插件、主题和聊天记录保存在此目录，升级应用会保留。")
            color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11, visible)
            wrapMode: Text.Wrap
        }
        Text {
            visible: card.location.fallback
            Layout.fillWidth: true
            text: card.location.unavailableDirectory
                  ? I18n.t("原数据目录不可用，已使用默认目录启动。原目录：%1").arg(card.location.unavailableDirectory)
                  : I18n.t("无法验证原数据目录，已使用默认目录启动。")
            textFormat: Text.PlainText; wrapMode: Text.WrapAnywhere
            color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
        }
        RowLayout {
            visible: !card.quickAccess
            Layout.fillWidth: true
            InputField {
                id: destination
                objectName: "dataDirectoryInput"
                Layout.fillWidth: true
                placeholderText: I18n.t("输入新的目录路径")
                selectByMouse: true
                Accessible.name: placeholderText
                onAccepted: card.confirmMove(text)
            }
            ActionButton {
                objectName: "chooseDataDirectory"
                text: I18n.t("浏览…")
                onClicked: backend.chooseDataDirectory(card.Window.window)
            }
        }
        RowLayout {
            visible: !card.quickAccess
            Layout.alignment: Qt.AlignRight
            ActionButton {
                objectName: "restoreDefaultDataDirectory"
                text: I18n.t("迁回默认目录")
                visible: card.location.directory !== card.location.defaultDirectory
                onClicked: card.confirmMove(card.location.defaultDirectory)
            }
            ActionButton {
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
                font.pixelSize: Theme.font(18); font.weight: Font.DemiBold
            }
            Text {
                Layout.fillWidth: true
                text: confirmation.destination; textFormat: Text.PlainText; wrapMode: Text.WrapAnywhere
                color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13)
            }
            Text {
                Layout.fillWidth: true
                text: confirmation.createMissing
                      ? I18n.t("目录不存在。Umeko 将创建此目录和缺失的上级目录，退出并迁移数据，然后自动重启。")
                      : I18n.t("Umeko 将停止当前任务并退出。迁移设置、会话和缓存后会自动重启。")
                wrapMode: Text.Wrap; color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13)
            }
            RowLayout {
                Layout.alignment: Qt.AlignRight
                ActionButton {
                    objectName: "cancelDataDirectoryMigration"
                    text: I18n.t("取消")
                    onClicked: confirmation.close()
                }
                ActionButton {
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
