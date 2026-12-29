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
        width: parent.width; spacing: 18
        RowLayout {
            Layout.fillWidth: true
            spacing: 8
            Text { font.family: Theme.fontFamily; text: I18n.t("主题"); color: Theme.ink; font.pixelSize: Theme.font(14, visible); font.weight: Font.DemiBold }
            Item { Layout.fillWidth: true }
            ActionButton {
                objectName: "openThemeStoreButton"
                glyph: "layers"
                text: I18n.t("界面皮肤商店")
                primary: true
                hint: I18n.t("浏览官方与自定义 Git 仓库的纯数据界面皮肤")
                onClicked: themeStoreDialog.open()
            }
            ActionButton { objectName: "copyThemePrompt"; glyph: "copy"; text: I18n.t("制作提示词"); quiet: true; hint: I18n.t("复制完整格式、示例与制作提示词"); onClicked: backend.copyThemePrompt() }
            ActionButton {
                objectName: "importThemeButton"; glyph: "plus"; text: I18n.t("导入主题")
                enabled: !backend.chatWallpaper.draft.busy
                onClicked: picker.open()
            }
        }
        // Optional Light/Dark variant switcher when active skin provides paired variants
        RowLayout {
            visible: Theme.hasVariants
            Layout.fillWidth: true
            spacing: 8
            Text {
                font.family: Theme.fontFamily
                text: I18n.t("当前皮肤配色变体")
                color: Theme.muted
                font.pixelSize: Theme.font(12, visible)
            }
            ActionButton {
                objectName: "themeVariantLight"
                text: I18n.t("浅色变体")
                primary: !Theme.dark
                Accessible.role: Accessible.RadioButton
                Accessible.checked: !Theme.dark
                implicitHeight: Theme.control(30)
                onClicked: backend.setThemeVariant("light")
            }
            ActionButton {
                objectName: "themeVariantDark"
                text: I18n.t("深色变体")
                primary: Theme.dark
                Accessible.role: Accessible.RadioButton
                Accessible.checked: Theme.dark
                implicitHeight: Theme.control(30)
                onClicked: backend.setThemeVariant("dark")
            }
            Item { Layout.fillWidth: true }
        }
        GridLayout {
            Layout.fillWidth: true; columns: width < 640 ? 2 : 4; columnSpacing: 20; rowSpacing: 18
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
                        Layout.fillWidth: true; height: 136; radius: Math.max(4, Math.round(10 * choice.rScale)); color: choice.palette.bg
                        border.color: UiSettings.theme === choice.modelData.id ? Theme.accent : hover.containsMouse ? Theme.accent : Theme.line
                        border.width: UiSettings.theme === choice.modelData.id ? 2 : 1
                        clip: true
                        Rectangle { x: 2; y: 2; width: parent.width * 0.22; height: parent.height - 4; radius: Math.max(3, Math.round(8 * choice.rScale)); color: choice.palette.sidebar }
                        Rectangle { x: parent.width * 0.32; y: 72; width: parent.width * 0.55; height: 36; radius: Math.max(3, Math.round(6 * choice.rScale)); color: choice.palette.surface; border.color: choice.palette.line
                            Rectangle { x: 12; y: 12; width: parent.width * 0.44; height: 3; radius: 1; color: choice.palette.muted }
                        }
                        Rectangle { x: parent.width * 0.54; y: 30; width: 22; height: 22; radius: Math.max(3, Math.round(8 * choice.rScale)); color: choice.palette.button }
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
                            textFormat: Text.PlainText; color: Theme.ink; font.pixelSize: Theme.font(12, visible); elide: Text.ElideRight; Layout.fillWidth: true
                        }
                        Glyph { name: "check"; width: Theme.icon(15); height: Theme.icon(15); color: Theme.accent; visible: UiSettings.theme === choice.modelData.id }
                        ActionButton {
                            objectName: "exportTheme_" + choice.modelData.id
                            glyph: "download"; quiet: true
                            implicitWidth: Theme.control(24); implicitHeight: Theme.control(24)
                            visible: choice.isCustom
                            hint: I18n.t("导出主题")
                            onClicked: root.startExport(choice.modelData.id)
                        }
                        ActionButton { objectName: "deleteTheme_" + choice.modelData.id; glyph: "trash"; quiet: true; destructive: true; implicitWidth: Theme.control(24); implicitHeight: Theme.control(24); visible: choice.isCustom; hint: I18n.t("删除主题"); onClicked: backend.removeTheme(choice.modelData.id) }
                    }
                }
            }
        }
        Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.line }
        GridLayout {
            Layout.fillWidth: true
            columns: width < Theme.control(510) ? 1 : 2
            rowSpacing: 12
            Text {
                Layout.fillWidth: true
                text: I18n.t("图标风格")
                color: Theme.ink
                font.family: Theme.fontFamily
                font.pixelSize: Theme.font(14, visible)
                font.weight: Font.DemiBold
            }
            RowLayout {
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                Layout.preferredWidth: Theme.control(380)
                Layout.maximumWidth: Theme.control(380)
                spacing: 10
                Repeater {
                    model: ["line", "color"]
                    AbstractButton {
                        id: styleChoice
                        required property string modelData
                        readonly property bool outline: modelData === "line"
                        objectName: "iconStyle_" + modelData
                        text: outline ? I18n.t("单线") : I18n.t("柔彩")
                        checkable: true
                        autoExclusive: true
                        checked: backend.iconStyle === modelData
                        Accessible.role: Accessible.RadioButton
                        Accessible.name: text
                        Accessible.checked: checked
                        Layout.fillWidth: true
                        Layout.preferredWidth: 1
                        Layout.minimumWidth: 0
                        implicitHeight: Theme.control(46)
                        horizontalPadding: 12
                        hoverEnabled: true
                        onClicked: backend.setIconStyle(modelData)
                        HoverHandler { cursorShape: Qt.PointingHandCursor }
                        background: Rectangle {
                            radius: Theme.radius(10)
                            color: styleChoice.checked ? Theme.accentBg : styleChoice.hovered ? Theme.hover : Theme.surface
                            border.color: styleChoice.checked || styleChoice.visualFocus ? Theme.accent : Theme.line
                            border.width: styleChoice.visualFocus ? 2 : 1
                        }
                        contentItem: RowLayout {
                            spacing: 6
                            Repeater {
                                model: ["file-markdown", "cowork-knowledge", "tool-agent"]
                                StyledIcon {
                                    required property string modelData
                                    required property int index
                                    assetName: modelData
                                    lineStyle: styleChoice.outline
                                    softTint: !styleChoice.outline
                                    visible: styleChoice.width >= Theme.control(105 + index * 28)
                                    Layout.preferredWidth: Theme.control(20)
                                    Layout.preferredHeight: Layout.preferredWidth
                                }
                            }
                            Text {
                                Layout.fillWidth: true
                                horizontalAlignment: Text.AlignHCenter
                                text: styleChoice.text
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.font(13, visible)
                                color: styleChoice.checked ? Theme.accent : Theme.ink
                            }
                            Glyph {
                                name: "check"
                                color: Theme.accent
                                opacity: styleChoice.checked ? 1 : 0
                                Layout.preferredWidth: Theme.control(15)
                                Layout.preferredHeight: Layout.preferredWidth
                            }
                        }
                    }
                }
            }
        }
    }
}
