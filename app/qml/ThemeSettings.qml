import QtCore
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Dialogs
import "theme.js" as Colors

SectionCard {
    id: root
    property string exportTargetId: ""
    readonly property var marketplace: backend && backend.themeMarketplace ? backend.themeMarketplace : null
    readonly property var choices: [
        {id: "white", name: I18n.t("纯白"), base: "white"},
        {id: "light", name: I18n.t("草绿"), base: "light"},
        {id: "dark", name: I18n.t("深色"), base: "dark"},
        {id: "yanami", name: I18n.t("海盐蓝"), base: "yanami"},
        {id: "lemon-yellow", name: I18n.t("柠檬黄"), base: "lemon-yellow"}
    ].concat(backend.customThemes)

    function startExport(themeId) {
        exportTargetId = themeId
        const cleanId = themeId.startsWith("custom:") ? themeId.slice(7) : themeId
        const folder = String(exportPicker.currentFolder || StandardPaths.writableLocation(StandardPaths.DownloadLocation))
        exportPicker.selectedFile = folder + "/" + encodeURIComponent(cleanId) + ".zip"
        exportPicker.open()
    }

    ThemeStoreDialog { id: themeStoreDialog }

    SettingsMenu {
        id: actions
        property string themeId: ""
        SettingsMenuItem {
            objectName: "exportTheme_" + actions.themeId
            text: I18n.t("导出主题") + "…"
            onTriggered: root.startExport(actions.themeId)
        }
        SettingsMenuItem {
            objectName: "deleteTheme_" + actions.themeId
            text: I18n.t("删除主题")
            destructive: true
            onTriggered: backend.removeTheme(actions.themeId)
        }
    }

    Connections {
        target: root.marketplace
        function onStoreRequested() { themeStoreDialog.open() }
    }

    FileDialog {
        id: picker
        title: I18n.t("导入主题")
        nameFilters: [I18n.t("Umeko 主题 (*.umeko-theme.json *.json *.zip)")]
        onAccepted: backend.importTheme(selectedFile.toString())
    }
    FileDialog {
        id: exportPicker
        objectName: "exportThemeDialog"
        title: I18n.t("导出界面皮肤")
        fileMode: FileDialog.SaveFile
        defaultSuffix: "zip"
        currentFolder: StandardPaths.writableLocation(StandardPaths.DownloadLocation)
        nameFilters: [
            I18n.t("Umeko 界面皮肤包 (*.zip)"),
            I18n.t("Umeko 主题 JSON (*.umeko-theme.json *.json)")
        ]
        onAccepted: {
            if (root.exportTargetId) backend.exportTheme(root.exportTargetId, selectedFile.toString())
        }
    }
    ColumnLayout {
        width: parent.width; spacing: Theme.space(14)
        RowLayout {
            Layout.fillWidth: true
            SettingsLabel { text: I18n.t("主题"); font.weight: Font.DemiBold }
            SettingsDisclosure {
                id: manage
                objectName: "manageThemesButton"
                text: I18n.t("管理主题")
                opensMenu: true
                onClicked: themeMenu.open()
                Keys.onDownPressed: themeMenu.open()
                SettingsMenu {
                    id: themeMenu
                    objectName: "appearanceThemeMenu"
                    SettingsMenuItem {
                        objectName: "openThemeStoreButton"
                        text: I18n.t("主题商店")
                        onTriggered: themeStoreDialog.open()
                    }
                    SettingsMenuItem {
                        objectName: "importThemeButton"
                        text: I18n.t("导入主题") + "…"
                        enabled: !backend.chatWallpaper.draft.busy
                        onTriggered: picker.open()
                    }
                    SettingsMenuItem {
                        objectName: "copyThemePrompt"
                        text: I18n.t("复制主题制作提示词")
                        onTriggered: backend.copyThemePrompt()
                    }
                }
            }
        }
        RowLayout {
            visible: Theme.hasVariants
            Layout.fillWidth: true
            SettingsLabel { text: I18n.t("当前皮肤配色变体") }
            SettingsSegments {
                namePrefix: "themeVariant"
                options: [{label: "浅色", value: "Light"}, {label: "深色", value: "Dark"}]
                value: Theme.dark ? "Dark" : "Light"
                onSelected: choice => backend.setThemeVariant(choice.toLowerCase())
            }
        }
        GridLayout {
            Layout.fillWidth: true; columns: Math.max(1, Math.min(5, Math.floor(width / Theme.control(145)))); columnSpacing: 14; rowSpacing: 14
            Repeater {
                model: root.choices
                ColumnLayout {
                    id: choice
                    required property var modelData
                    readonly property var palette: Colors.palette(modelData.base, modelData.colors)
                    readonly property real rScale: Number((modelData.tokens && modelData.tokens.radiusScale) || 1.0)
                    readonly property bool isCustom: choice.modelData.id.startsWith("custom:")
                    Layout.fillWidth: true; Layout.preferredWidth: 1; Layout.minimumWidth: 0; spacing: 8
                    Rectangle {
                        objectName: "theme_" + choice.modelData.id
                        activeFocusOnTab: true
                        Accessible.role: Accessible.RadioButton
                        Accessible.name: I18n.language === "en" && choice.modelData.englishName ? choice.modelData.englishName : choice.modelData.name
                        Accessible.checked: UiSettings.theme === choice.modelData.id
                        Accessible.onPressAction: backend.setTheme(choice.modelData.id)
                        Keys.onReturnPressed: backend.setTheme(choice.modelData.id)
                        Keys.onSpacePressed: backend.setTheme(choice.modelData.id)
                        Layout.fillWidth: true; implicitHeight: 104; radius: Math.max(4, Math.round(10 * choice.rScale)); color: choice.palette.bg
                        border.color: UiSettings.theme === choice.modelData.id || hover.containsMouse || activeFocus ? Theme.settingsMark : Theme.settingsLine
                        border.width: UiSettings.theme === choice.modelData.id ? 2 : 1
                        clip: true
                        Rectangle { x: 2; y: 2; width: parent.width * 0.22; height: parent.height - 4; radius: Math.max(3, Math.round(8 * choice.rScale)); color: choice.palette.sidebar }
                        Rectangle { x: parent.width * 0.32; y: 54; width: parent.width * 0.55; height: 30; radius: Math.max(3, Math.round(6 * choice.rScale)); color: choice.palette.surface; border.color: choice.palette.line
                            Rectangle { x: 12; y: 12; width: parent.width * 0.44; height: 3; radius: 1; color: choice.palette.muted }
                        }
                        Rectangle { x: parent.width * 0.54; y: 21; width: 20; height: 20; radius: Math.max(3, Math.round(8 * choice.rScale)); color: choice.palette.button }
                        Loader {
                            anchors.fill: parent
                            anchors.margins: 2
                            active: choice.isCustom && !!(choice.modelData.previewUrl)
                            sourceComponent: Image {
                                visible: status === Image.Ready
                                source: choice.modelData.previewUrl || ""
                                fillMode: Image.PreserveAspectCrop
                                asynchronous: true
                                smooth: true
                                sourceSize.width: 320
                                sourceSize.height: 200
                            }
                        }
                        MouseArea { id: hover; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: backend.setTheme(choice.modelData.id) }
                    }
                    RowLayout {
                        Layout.fillWidth: true; spacing: 4
                        Text {
                            font.family: Theme.fontFamily
                            text: I18n.language === "en" && choice.modelData.englishName ? choice.modelData.englishName : choice.modelData.name
                            textFormat: Text.PlainText; color: Theme.settingsInk; font.pixelSize: Theme.settingsBodySize(visible); elide: Text.ElideRight; Layout.fillWidth: true
                        }
                        Glyph { name: "check"; width: Theme.icon(15); height: Theme.icon(15); color: Theme.settingsMark; visible: UiSettings.theme === choice.modelData.id }
                        SettingsAction {
                            id: more
                            objectName: "themeMore_" + choice.modelData.id
                            glyph: "more"; quiet: true
                            implicitWidth: Theme.control(28); implicitHeight: Theme.control(26)
                            visible: choice.isCustom
                            hint: I18n.t("更多操作")
                            Accessible.name: hint + " · " + choice.modelData.name
                            onClicked: {
                                actions.themeId = choice.modelData.id
                                actions.parent = more
                                actions.open()
                            }
                        }
                    }
                }
            }
        }
        Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.settingsLine }
        RowLayout {
            Layout.fillWidth: true
            SettingsLabel { text: I18n.t("图标风格") }
            IconStylePicker {
                Layout.minimumWidth: 0
                Layout.preferredWidth: Math.min(Theme.control(260), root.width * 0.6)
            }
        }
    }
}
