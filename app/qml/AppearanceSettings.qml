import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Dialogs
import QtQuick.Window
import "PetImages.js" as PetImages

Column {
    id: root; objectName: "appearanceSettings"; spacing: Theme.space(4)
    // Keep the edited rows in view when a new font size reflows the theme grid.
    signal revealRequested(Item first, Item last)
    property Item pendingReveal: null
    onHeightChanged: {
        if (!pendingReveal) return
        revealRequested(pendingReveal, pendingReveal === sizeRow && fineTune.expanded ? scaleDetails : pendingReveal)
        pendingReveal = null
    }
    property real draftScale: backend.fontScale
    readonly property real displayScale: scaleSlider.pressed ? draftScale : backend.fontScale
    function commitFontScale(value) {
        const rounded = Math.round(Math.max(0.3, Math.min(2.0, value)) * 100) / 100
        draftScale = rounded
        if (rounded !== backend.fontScale) pendingReveal = sizeRow
        backend.setFontScale(rounded)
    }
    Connections {
        target: backend
        function onAppearanceChanged() {
            if (!scaleSlider.pressed) root.draftScale = backend.fontScale
        }
    }

    component ScaleStep: Rectangle {
        required property string glyph
        required property QtObject button
        radius: 6
        color: enabled && button.pressed ? Theme.accentBg : enabled && button.hovered ? Theme.hover : "transparent"
        Glyph {
            anchors.centerIn: parent
            name: parent.glyph
            width: Theme.icon(15); height: width
            color: parent.enabled && parent.button.hovered ? Theme.settingsMark : Theme.settingsMuted
        }
        HoverHandler { cursorShape: parent.enabled ? Qt.PointingHandCursor : Qt.ArrowCursor }
    }

    CharacterDialog { id: characterDialog }

    SectionCard {
        id: appearanceHub
        objectName: "appearanceCharactersSection"
        width: parent.width

        readonly property var pet: backend.desktopPlugins ? backend.desktopPlugins.pet : null
        readonly property var petPacks: pet ? (pet.appearances || []) : []
        readonly property string petId: pet && pet.config ? (pet.config.appearance || "yanami") : "yanami"
        readonly property var currentPet: {
            for (let i = 0; i < petPacks.length; i++) {
                if (petPacks[i].id === petId) return petPacks[i]
            }
            return petPacks.length ? petPacks[0] : ({ id: "yanami", name: "八奈见杏菜", live: true, version: 2 })
        }
        readonly property var currentCharEntry: {
            const list = backend.characterPacks || []
            const cid = backend.characterStyle ? backend.characterStyle.id : "yanami"
            for (let i = 0; i < list.length; i++) {
                if (list[i].id === cid) return list[i]
            }
            return list.length ? list[0] : null
        }
        readonly property string currentPetThumb: {
            const list = backend.characterPacks || []
            for (let i = 0; i < list.length; i++) {
                if (list[i].id === petId && list[i].portrait) return list[i].portrait
            }
            if (pet && pet.skinCatalogState && pet.skinCatalogState.previews) {
                const p = pet.skinCatalogState.previews["pet:" + petId] || pet.skinCatalogState.previews[petId]
                if (p) return p
            }
            if (pet && pet.state && pet.state.source) return PetImages.source(pet.state, pet.state.source)
            return ""
        }

        topPadding: 0
        bottomPadding: 0

        component Profile: AbstractButton {
            id: profile
            required property string value
            required property string portrait
            required property string summary
            property bool opensMenu: false
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            implicitHeight: Math.max(Theme.control(58), implicitContentHeight + 16)
            rightPadding: 2
            hoverEnabled: true
            Accessible.name: text + " · " + value
            Accessible.description: summary
            HoverHandler { cursorShape: Qt.PointingHandCursor }
            Keys.onReturnPressed: profile.click()
            leftInset: -8
            rightInset: -8
            background: Rectangle {
                radius: Theme.radius(7)
                color: profile.hovered || profile.down ? Qt.alpha(Theme.settingsInk, 0.045) : "transparent"
                border.color: profile.visualFocus ? Theme.settingsMark : "transparent"
            }
            contentItem: RowLayout {
                spacing: Theme.space(8)
                Text {
                    Layout.minimumWidth: 0
                    Layout.fillWidth: true
                    text: profile.text
                    wrapMode: Text.Wrap
                    color: Theme.settingsInk
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.settingsBodySize()
                }
                Image {
                    objectName: profile.objectName + "Portrait"
                    visible: status === Image.Ready
                    Layout.preferredWidth: Theme.control(26)
                    Layout.preferredHeight: Layout.preferredWidth
                    source: profile.portrait
                    sourceSize: Qt.size(104, 104)
                    asynchronous: true
                    fillMode: Image.PreserveAspectFit
                    smooth: true
                }
                Text {
                    Layout.minimumWidth: 0
                    Layout.maximumWidth: profile.width * 0.48
                    text: profile.value
                    textFormat: Text.PlainText
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.settingsBodySize()
                    color: profile.hovered ? Theme.settingsInk : Theme.settingsMuted
                    elide: Text.ElideRight
                    HoverTip {
                        active: profile.hovered && !profile.down
                        text: profile.value + "  ·  " + profile.summary
                    }
                }
                Glyph {
                    name: profile.opensMenu ? "chevron-down" : "chevron-right"
                    Layout.preferredWidth: Theme.icon(14)
                    Layout.preferredHeight: Layout.preferredWidth
                    color: Theme.settingsMuted
                }
            }
        }

        ColumnLayout {
            width: parent.width
            spacing: 0
            RowLayout {
                Layout.fillWidth: true
                SettingsLabel { text: I18n.t("形象与皮肤"); font.weight: Font.DemiBold }
                SettingsDisclosure {
                    objectName: "appearanceOpenSkinStore"
                    text: I18n.t("皮肤商店")
                    enabled: !!appearanceHub.pet
                    onClicked: appearanceHub.pet.openSkinCatalog("pet")
                }
            }
            Profile {
                objectName: "chooseCharacterButton"
                text: I18n.t("主角色形象")
                value: Character.personalityEnabled ? I18n.t(backend.characterStyle.name) : I18n.t("未启用（简洁模式）")
                portrait: !Character.personalityEnabled ? Character.asset("avatarSmile", "")
                        : appearanceHub.currentCharEntry ? (appearanceHub.currentCharEntry.portrait || "") : ""
                summary: I18n.t("共 %1 个").replace("%1", (backend.characterPacks || []).filter(e => e.id !== "system").length)
                onClicked: characterDialog.open()
            }
            Rule {}
            Profile {
                id: petPicker
                objectName: "appearancePetPicker"
                text: I18n.t("桌面伴侣形象")
                value: I18n.t(appearanceHub.currentPet.name)
                portrait: appearanceHub.currentPetThumb
                summary: (appearanceHub.currentPet.live ? "Live2D v2" : I18n.t("帧动画 v1"))
                       + "  ·  " + I18n.t("共 %1 个").replace("%1", appearanceHub.petPacks.length)
                opensMenu: true
                onClicked: petMenu.open()
                Keys.onDownPressed: petMenu.open()
                SettingsMenu {
                    id: petMenu
                    objectName: "appearancePetMenu"
                    y: petPicker.height - 4
                    implicitWidth: Math.min(Theme.control(350), Math.max(Theme.control(235), widestAction + 2 * padding))
                    Instantiator {
                        model: appearanceHub.petPacks
                        SettingsMenuItem {
                            required property var modelData
                            objectName: "appearancePet_" + modelData.id
                            text: I18n.t(modelData.name)
                            detail: modelData.live ? "Live2D v2" : I18n.t("帧动画 v1")
                            checkable: true
                            autoExclusive: true
                            checked: modelData.id === appearanceHub.currentPet.id
                            onTriggered: {
                                if (modelData.id !== appearanceHub.petId)
                                    appearanceHub.pet.activateSkin("pet", modelData.id)
                            }
                        }
                        onObjectAdded: (index, item) => petMenu.insertItem(index, item)
                        onObjectRemoved: (index, item) => petMenu.removeItem(item)
                    }
                    MenuSeparator { visible: appearanceHub.petPacks.length > 0 }
                    SettingsMenuItem {
                        objectName: "appearanceOpenPetSettings"
                        text: I18n.t("桌宠与陪伴设置")
                        onTriggered: root.Window.window.settings(8)
                    }
                }
            }
        }
    }

    ThemeSettings { objectName: "appearanceThemes"; width: parent.width }
    Loader {
        id: wallpaperDialog
        active: false
        sourceComponent: ChatWallpaperDialog {}
    }
    SectionCard {
        width: parent.width
        RowLayout {
            width: parent.width
            SettingsLabel { text: I18n.t("聊天背景") }
            SettingsDisclosure {
                objectName: "chatWallpaperSettings"
                Layout.maximumWidth: root.width * 0.62
                readonly property var wallpaper: backend.chatWallpaper.settings
                text: wallpaper.source ? wallpaper.name || I18n.t("自定义背景") : I18n.t("默认背景")
                Accessible.name: I18n.t("配置背景") + " · " + text
                onClicked: {
                    wallpaperDialog.active = true
                    wallpaperDialog.item.begin()
                }
            }
        }
    }

    component TypeRow: GridLayout {
        Layout.fillWidth: true
        Layout.minimumHeight: Theme.control(58)
        Layout.topMargin: columns === 1 ? Theme.space(10) : 0
        Layout.bottomMargin: Layout.topMargin
        columns: 2
        columnSpacing: Theme.space(12)
        rowSpacing: 6
    }
    component Rule: Rectangle {
        Layout.fillWidth: true
        implicitHeight: 1
        color: Theme.settingsLine
    }

    SectionCard {
        objectName: "appearanceFonts"
        width: parent.width
        bottomPadding: 0
        ColumnLayout {
            width: parent.width
            spacing: 0
            Text {
                text: I18n.t("语言与字号")
                font.family: Theme.fontFamily
                color: Theme.settingsInk
                font.pixelSize: Theme.settingsBodySize(visible)
                font.weight: Font.DemiBold
                topPadding: Theme.space(8)
                bottomPadding: Theme.space(5)
            }
            TypeRow {
                id: sizeRow
                objectName: "fontSizeRow"
                columns: width >= sizeOptions.implicitWidth + Theme.control(150) ? 2 : 1
                SettingsLabel {
                    text: I18n.t("字体大小")
                    help: I18n.t("30%–200%，拖动时实时预览字号，松手后应用到全局并自动保存。")
                }
                RowLayout {
                    id: sizeOptions
                    Layout.alignment: Qt.AlignRight
                    Layout.maximumWidth: Math.min(sizeOptions.implicitWidth, sizeRow.width)
                    spacing: 5
                    SettingsSegments {
                        id: sizePresets
                        Layout.minimumWidth: 0
                        Layout.fillWidth: true
                        namePrefix: "fontPreset_"
                        options: [{label: "小", value: 75}, {label: "标准", value: 100},
                                  {label: "大", value: 125}, {label: "特大", value: 150}]
                        value: Math.round(root.displayScale * 100)
                        onSelected: choice => root.commitFontScale(choice / 100)
                    }
                    SettingsDisclosure {
                        id: fineTune
                        objectName: "fontScaleDetails"
                        text: sizePresets.selectedIndex < 0 && !expanded ? sizePresets.value + "%" : I18n.t("自定义")
                        checkable: true
                        expanded: checked
                        onCheckedChanged: if (checked) root.pendingReveal = sizeRow
                        Accessible.name: I18n.t("自定义字号")
                        Accessible.description: sizePresets.value + "%"
                    }
                }
            }
            ColumnLayout {
                Layout.fillWidth: true
                id: scaleDetails
                Layout.bottomMargin: Theme.space(12)
                spacing: Theme.space(8)
                visible: fineTune.expanded
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 16
                    Slider {
                        id: scaleSlider
                        objectName: "fontScaleSlider"
                        Layout.fillWidth: true; Layout.minimumWidth: 60
                        implicitHeight: scaleValue.implicitHeight
                        padding: 0
                        from: .3; to: 2; stepSize: .01
                        value: backend.fontScale
                        onPressedChanged: {
                            if (pressed) root.draftScale = value
                            else if (Math.abs(root.draftScale - backend.fontScale) >= 0.005) root.commitFontScale(root.draftScale)
                        }
                        onMoved: {
                            if (pressed) root.draftScale = value
                            else root.commitFontScale(value)
                        }
                        Accessible.name: I18n.t("字体大小")
                        HoverHandler { cursorShape: Qt.PointingHandCursor }

                        background: Rectangle {
                            x: scaleSlider.handle.width / 2; y: (scaleSlider.height - height) / 2
                            width: Math.max(0, scaleSlider.availableWidth - scaleSlider.handle.width)
                            height: Theme.control(4); radius: height / 2
                            color: Theme.settingsLine
                            Rectangle {
                                x: scaleSlider.mirrored ? parent.width - width : 0
                                width: parent.width * scaleSlider.position
                                height: parent.height; radius: parent.radius
                                color: Theme.settingsMark
                            }
                        }
                        handle: Rectangle {
                            x: scaleSlider.visualPosition * Math.max(0, scaleSlider.availableWidth - width)
                            y: (scaleSlider.height - height) / 2
                            width: Theme.control(16); height: width; radius: width / 2
                            color: scaleSlider.pressed ? Theme.settingsMark : Theme.settingsSurface
                            border.color: Theme.settingsMark
                            border.width: scaleSlider.visualFocus || scaleSlider.hovered ? 2 : 1
                        }
                    }
                    SpinBox {
                        id: scaleValue
                        objectName: "fontScaleValue"; from: 30; to: 200; editable: true
                        readonly property int stepWidth: Theme.control(30)
                        implicitWidth: Theme.control(128)
                        implicitHeight: Math.max(38, font.pixelSize + 16)
                        padding: 0
                        leftPadding: stepWidth + 3; rightPadding: leftPadding
                        value: Math.round(root.displayScale * 100); onValueModified: root.commitFontScale(value / 100)
                        font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(visible)
                        textFromValue: value => value + "%"
                        valueFromText: text => parseInt(text)
                        validator: RegularExpressionValidator { regularExpression: /\d{1,3}%?/ }
                        Accessible.name: I18n.t("字体大小")

                        background: Rectangle {
                            color: Theme.settingsSurface; radius: 8
                            border.color: scaleValue.activeFocus ? Theme.settingsMark : Theme.settingsLine
                        }
                        contentItem: TextInput {
                            objectName: "fontScaleLabel"
                            text: scaleValue.displayText
                            font: scaleValue.font
                            color: Theme.settingsInk
                            selectionColor: Theme.selectionBg; selectedTextColor: Theme.selectionText
                            horizontalAlignment: TextInput.AlignHCenter; verticalAlignment: TextInput.AlignVCenter
                            selectByMouse: true; clip: true
                            readOnly: !scaleValue.editable; validator: scaleValue.validator
                        }
                        down.indicator: ScaleStep {
                            x: scaleValue.mirrored ? scaleValue.width - width - 3 : 3; y: 3
                            implicitWidth: scaleValue.stepWidth; height: scaleValue.height - 6
                            glyph: "minus"; button: scaleValue.down
                        }
                        up.indicator: ScaleStep {
                            x: scaleValue.mirrored ? 3 : scaleValue.width - width - 3; y: 3
                            implicitWidth: scaleValue.stepWidth; height: scaleValue.height - 6
                            glyph: "plus"; button: scaleValue.up
                        }
                    }
                }
                RowLayout {
                    Layout.fillWidth: true
                    Text {
                        Layout.fillWidth: true
                        text: I18n.t("这是字体大小预览 Aa 0123456789")
                        color: Theme.settingsInk
                        font.family: Theme.fontFamily
                        font.pixelSize: Math.max(5, Math.round(16 * root.displayScale))
                        wrapMode: Text.Wrap
                    }
                    SettingsAction {
                        objectName: "fontScaleReset"
                        text: I18n.t("恢复默认")
                        enabled: sizePresets.value !== 100
                        quiet: true
                        onClicked: root.commitFontScale(1)
                    }
                }
            }
            Rule {}
            TypeRow {
                SettingsLabel { text: I18n.t("界面字体") }
                InterfaceFontPicker {
                    Layout.preferredWidth: Math.min(Theme.control(295), root.width * 0.64)
                    Layout.minimumWidth: 0
                    onLoadRequested: fontDialog.open()
                }
                FileDialog {
                    id: fontDialog
                    objectName: "interfaceFontDialog"
                    title: I18n.t("选择字体文件")
                    nameFilters: ["Fonts (*.ttf *.otf *.ttc *.otc *.TTF *.OTF *.TTC *.OTC)"]
                    onAccepted: backend.loadInterfaceFont(selectedFile)
                }
            }
            Rule {}
            TypeRow {
                columns: width >= lineChoices.implicitWidth + Theme.control(145) ? 2 : 1
                SettingsLabel {
                    text: I18n.t("聊天行距")
                    help: I18n.t("调整聊天正文、列表和思考内容的行距，代码块和终端保持不变。")
                }
                SettingsSegments {
                    id: lineChoices
                    Layout.alignment: Qt.AlignRight
                    Layout.maximumWidth: Math.min(lineChoices.implicitWidth, root.width)
                    namePrefix: "lineSpacing_"
                    options: [{label: "紧凑", value: "compact"}, {label: "标准", value: "standard"}, {label: "宽松", value: "relaxed"}]
                    value: backend.lineSpacing
                    onSelected: choice => backend.setLineSpacing(choice)
                }
            }
            Rule {}
            TypeRow {
                SettingsLabel { text: I18n.t("界面语言") }
                SettingsValuePicker {
                    objectName: "interfaceLanguage"
                    Layout.preferredWidth: Math.min(Theme.control(174), root.width * 0.55)
                    Layout.minimumWidth: 0
                    model: ["简体中文", "English"]
                    Accessible.name: I18n.t("界面语言")
                    currentIndex: backend.language === "zh" ? 0 : 1
                    onActivated: index => backend.setLanguage(index === 0 ? "zh" : "en")
                }
            }
        }
    }
    DataDirectorySettings {
        id: directory
        width: parent.width
        quickAccess: true
        onDetailsOpened: root.pendingReveal = directory
    }
}
