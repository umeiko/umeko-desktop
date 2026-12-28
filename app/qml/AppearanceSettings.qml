import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Dialogs
import QtQuick.Window
import "PetImages.js" as PetImages

Column {
    id: root; objectName: "appearanceSettings"; spacing: 18
    property real draftScale: backend.fontScale
    readonly property real displayScale: scaleSlider.pressed ? draftScale : backend.fontScale
    function commitFontScale(value) {
        const rounded = Math.round(Math.max(0.3, Math.min(2.0, value)) * 100) / 100
        draftScale = rounded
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
            color: parent.enabled && parent.button.hovered ? Theme.accent : Theme.muted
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

        ColumnLayout {
            width: parent.width
            spacing: 14

            RowLayout {
                Layout.fillWidth: true
                spacing: 10
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 2
                    Text {
                        font.family: Theme.fontFamily
                        text: I18n.t("形象与皮肤")
                        color: Theme.ink
                        font.pixelSize: Theme.font(14, visible)
                        font.weight: Font.DemiBold
                    }
                    Text {
                        Layout.fillWidth: true
                        font.family: Theme.fontFamily
                        text: I18n.t("集中选择、导入与管理主角色立绘和桌面伴侣形象，一键访问皮肤商店与皮肤仓库。")
                        color: Theme.muted
                        font.pixelSize: Theme.font(11, visible)
                        wrapMode: Text.Wrap
                    }
                }
                ActionButton {
                    objectName: "appearanceOpenSkinStore"
                    glyph: "widget-market"
                    text: I18n.t("皮肤商店")
                    primary: true
                    onClicked: if (appearanceHub.pet) appearanceHub.pet.openSkinCatalog("pet")
                }
            }

            GridLayout {
                Layout.fillWidth: true
                columns: width < 580 ? 1 : 2
                columnSpacing: 12
                rowSpacing: 12

                // 1. Main Character Card
                Rectangle {
                    Layout.fillWidth: true
                    Layout.preferredWidth: 1
                    Layout.minimumWidth: 0
                    implicitHeight: mainCharCard.implicitHeight + 24
                    radius: 11
                    color: Theme.bg
                    border.color: Theme.line

                    ColumnLayout {
                        id: mainCharCard
                        anchors.fill: parent
                        anchors.margins: 12
                        spacing: 12

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 12
                            Rectangle {
                                Layout.preferredWidth: 54
                                Layout.preferredHeight: 54
                                radius: 10
                                color: Theme.surface
                                border.color: Theme.line
                                clip: true
                                Image {
                                    anchors.fill: parent
                                    anchors.margins: 4
                                    source: appearanceHub.currentCharEntry ? (appearanceHub.currentCharEntry.portrait || "") : ""
                                    sourceSize: Qt.size(128, 128)
                                    asynchronous: true
                                    fillMode: Image.PreserveAspectFit
                                    smooth: true
                                }
                            }
                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 3
                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 6
                                    Text {
                                        font.family: Theme.fontFamily
                                        text: I18n.t("主角色形象")
                                        color: Theme.muted
                                        font.pixelSize: Theme.font(11, visible)
                                    }
                                    Item { Layout.fillWidth: true }
                                    Text {
                                        font.family: Theme.fontFamily
                                        text: I18n.t("共 %1 个").replace("%1", String((backend.characterPacks || []).filter(e => e.id !== "system").length))
                                        color: Theme.muted
                                        font.pixelSize: Theme.font(10, visible)
                                    }
                                }
                                Text {
                                    Layout.fillWidth: true
                                    font.family: Theme.fontFamily
                                    text: Character.personalityEnabled ? I18n.t(backend.characterStyle.name) : I18n.t("未启用（简洁模式）")
                                    textFormat: Text.PlainText
                                    elide: Text.ElideRight
                                    color: Theme.ink
                                    font.pixelSize: Theme.font(14, visible)
                                    font.weight: Font.DemiBold
                                }
                                Text {
                                    Layout.fillWidth: true
                                    font.family: Theme.fontFamily
                                    text: I18n.t("主界面欢迎立绘、回复头像与子智能体形象")
                                    color: Theme.muted
                                    font.pixelSize: Theme.font(11, visible)
                                    elide: Text.ElideRight
                                }
                            }
                        }

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8
                            ActionButton {
                                objectName: "chooseCharacterButton"
                                Layout.fillWidth: true
                                glyph: "user"
                                text: I18n.t("选择与管理")
                                hint: I18n.t("切换主角色、配置子智能体或导入/删除本地人设包")
                                onClicked: characterDialog.open()
                            }
                            ActionButton {
                                objectName: "appearanceBrowseCharacterSkins"
                                glyph: "widget-market"
                                text: I18n.t("角色皮肤")
                                quiet: true
                                onClicked: if (appearanceHub.pet) appearanceHub.pet.openSkinCatalog("character")
                            }
                        }
                    }
                }

                // 2. Desktop Companion Card
                Rectangle {
                    Layout.fillWidth: true
                    Layout.preferredWidth: 1
                    Layout.minimumWidth: 0
                    implicitHeight: petCharCard.implicitHeight + 24
                    radius: 11
                    color: Theme.bg
                    border.color: Theme.line

                    ColumnLayout {
                        id: petCharCard
                        anchors.fill: parent
                        anchors.margins: 12
                        spacing: 12

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 12
                            Rectangle {
                                Layout.preferredWidth: 54
                                Layout.preferredHeight: 54
                                radius: 10
                                color: Theme.surface
                                border.color: Theme.line
                                clip: true
                                Image {
                                    id: petThumbImg
                                    anchors.fill: parent
                                    anchors.margins: 4
                                    source: appearanceHub.currentPetThumb
                                    sourceSize: Qt.size(128, 128)
                                    asynchronous: true
                                    fillMode: Image.PreserveAspectFit
                                    smooth: true
                                    visible: source.toString().length > 0
                                }
                                Glyph {
                                    anchors.centerIn: parent
                                    visible: !petThumbImg.visible || petThumbImg.status !== Image.Ready
                                    name: "smile"
                                    width: Theme.icon(24); height: width
                                    color: Theme.accent
                                }
                            }
                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 3
                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 6
                                    Text {
                                        font.family: Theme.fontFamily
                                        text: I18n.t("桌面伴侣形象")
                                        color: Theme.muted
                                        font.pixelSize: Theme.font(11, visible)
                                    }
                                    Rectangle {
                                        radius: 5
                                        color: appearanceHub.currentPet.live ? Theme.accentBg : Theme.surface
                                        border.color: appearanceHub.currentPet.live ? "transparent" : Theme.line
                                        implicitWidth: petVerLbl.implicitWidth + 8
                                        implicitHeight: petVerLbl.implicitHeight + 3
                                        Text {
                                            id: petVerLbl
                                            anchors.centerIn: parent
                                            font.family: Theme.fontFamily
                                            font.pixelSize: Theme.font(9.5, visible)
                                            font.weight: Font.Medium
                                            color: appearanceHub.currentPet.live ? Theme.accent : Theme.muted
                                            text: appearanceHub.currentPet.live ? "Live2D v2" : I18n.t("帧动画 v1")
                                        }
                                    }
                                    Item { Layout.fillWidth: true }
                                    Text {
                                        font.family: Theme.fontFamily
                                        text: I18n.t("共 %1 个").replace("%1", String(appearanceHub.petPacks.length))
                                        color: Theme.muted
                                        font.pixelSize: Theme.font(10, visible)
                                    }
                                }
                                ComboBox {
                                    id: quickPetPicker
                                    objectName: "appearancePetPicker"
                                    Layout.fillWidth: true
                                    implicitHeight: 32
                                    leftPadding: 10; rightPadding: 26
                                    model: appearanceHub.petPacks
                                    textRole: "name"
                                    valueRole: "id"
                                    currentIndex: Math.max(0, appearanceHub.petPacks.findIndex(p => p.id === appearanceHub.petId))
                                    font.family: Theme.fontFamily
                                    font.pixelSize: Theme.font(12, visible)
                                    onActivated: {
                                        if (appearanceHub.pet && currentValue) {
                                            appearanceHub.pet.activateSkin("pet", currentValue)
                                        }
                                    }
                                    contentItem: Text {
                                        text: I18n.t(quickPetPicker.displayText)
                                        textFormat: Text.PlainText
                                        color: Theme.ink
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.font(12, visible)
                                        font.weight: Font.Medium
                                        verticalAlignment: Text.AlignVCenter
                                        elide: Text.ElideRight
                                    }
                                    indicator: Glyph {
                                        name: "chevron-down"
                                        color: Theme.muted
                                        width: Theme.icon(13); height: width
                                        x: quickPetPicker.width - width - 8
                                        y: (quickPetPicker.height - height) / 2
                                    }
                                    background: Rectangle {
                                        radius: 7
                                        color: Theme.surface
                                        border.color: quickPetPicker.activeFocus ? Theme.accent : Theme.line
                                    }
                                    popup: Popup {
                                        y: quickPetPicker.height + 4
                                        width: quickPetPicker.width
                                        padding: 5
                                        implicitHeight: Math.min(280, quickPetList.contentHeight + 10)
                                        background: Rectangle {
                                            radius: 8
                                            color: Theme.surface
                                            border.color: Theme.line
                                        }
                                        contentItem: ListView {
                                            id: quickPetList
                                            clip: true
                                            boundsBehavior: Flickable.StopAtBounds
                                            implicitHeight: contentHeight
                                            model: quickPetPicker.popup.visible ? quickPetPicker.delegateModel : null
                                            currentIndex: quickPetPicker.highlightedIndex
                                            ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
                                        }
                                    }
                                    delegate: ItemDelegate {
                                        id: petOpt
                                        required property var modelData
                                        required property int index
                                        width: quickPetPicker.width - 10
                                        highlighted: quickPetPicker.highlightedIndex === index
                                        contentItem: RowLayout {
                                            spacing: 6
                                            Text {
                                                Layout.fillWidth: true
                                                font.family: Theme.fontFamily
                                                font.pixelSize: Theme.font(12, visible)
                                                color: Theme.ink
                                                elide: Text.ElideRight
                                                textFormat: Text.PlainText
                                                text: I18n.t(petOpt.modelData.name)
                                            }
                                            Text {
                                                font.family: Theme.fontFamily
                                                font.pixelSize: Theme.font(10, visible)
                                                color: petOpt.modelData.live ? Theme.accent : Theme.muted
                                                text: petOpt.modelData.live ? "v2" : "v1"
                                            }
                                        }
                                        background: Rectangle {
                                            radius: 5
                                            color: petOpt.highlighted ? Theme.accentBg : "transparent"
                                        }
                                    }
                                }
                            }
                        }

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8
                            ActionButton {
                                objectName: "appearanceOpenPetSkinStore"
                                Layout.fillWidth: true
                                glyph: "widget-market"
                                text: I18n.t("获取更多伴侣")
                                onClicked: if (appearanceHub.pet) appearanceHub.pet.openSkinCatalog("pet")
                            }
                            ActionButton {
                                objectName: "appearanceOpenPetSettings"
                                glyph: "sliders"
                                text: I18n.t("详细设置")
                                quiet: true
                                hint: I18n.t("前往「桌宠与陪伴」配置声线、人格、大小与 Hook 规则")
                                onClicked: if (root.Window.window && root.Window.window.settings) root.Window.window.settings(8)
                            }
                        }
                    }
                }
            }
        }
    }

    ThemeSettings { width: parent.width }
    Loader {
        id: wallpaperDialog
        active: false
        sourceComponent: ChatWallpaperDialog {}
    }
    SectionCard {
        width: parent.width
        RowLayout {
            width: parent.width; spacing: 12
            Rectangle {
                width: Theme.control(36); height: width; radius: 9; color: Theme.accentBg
                Glyph {
                    name: Theme.lineIcons ? "image" : "settings-image"
                    width: Theme.icon(Theme.lineIcons ? 20 : 22); height: width
                    color: Theme.accent; anchors.centerIn: parent
                }
            }
            ColumnLayout {
                Layout.fillWidth: true; spacing: 3
                Text {
                    Layout.fillWidth: true
                    text: I18n.t("聊天背景"); color: Theme.ink; font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(14); font.weight: Font.DemiBold
                }
                Text {
                    Layout.fillWidth: true
                    readonly property var wallpaper: backend.chatWallpaper.settings
                    text: wallpaper.source ? wallpaper.name || I18n.t("自定义背景") : I18n.t("默认背景")
                    textFormat: Text.PlainText; color: Theme.muted; font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(11); elide: Text.ElideMiddle
                }
            }
            ActionButton {
                objectName: "chatWallpaperSettings"
                text: I18n.t("配置背景")
                onClicked: {
                    wallpaperDialog.active = true
                    wallpaperDialog.item.begin()
                }
            }
        }
    }
    SectionCard {
        width: parent.width
        ColumnLayout {
            width: parent.width; spacing: 18
            Text { font.family: Theme.fontFamily; text: I18n.t("语言与字号"); color: Theme.ink; font.pixelSize: Theme.font(14, visible); font.weight: Font.DemiBold }
            RowLayout {
                Layout.fillWidth: true
                Text { font.family: Theme.fontFamily; text: I18n.t("界面语言"); color: Theme.ink; font.pixelSize: Theme.font(12, visible) }
                Item { Layout.fillWidth: true }
                Picker { objectName: "interfaceLanguage"; Layout.preferredWidth: 210; model: ["简体中文", "English"]; currentIndex: backend.language === "zh" ? 0 : 1; onActivated: backend.setLanguage(currentIndex === 0 ? "zh" : "en") }
            }
            RowLayout {
                Layout.fillWidth: true; spacing: 14
                Text { font.family: Theme.fontFamily; text: I18n.t("界面字体"); color: Theme.ink; font.pixelSize: Theme.font(12, visible) }
                InterfaceFontPicker {
                    Layout.fillWidth: true
                    Layout.minimumWidth: 40
                }
                ActionButton {
                    objectName: "loadInterfaceFont"
                    glyph: "folder"
                    text: I18n.t("从文件加载…")
                    onClicked: fontDialog.open()
                }
                FileDialog {
                    id: fontDialog
                    objectName: "interfaceFontDialog"
                    title: I18n.t("选择字体文件")
                    nameFilters: ["Fonts (*.ttf *.otf *.ttc *.otc *.TTF *.OTF *.TTC *.OTC)"]
                    onAccepted: backend.loadInterfaceFont(selectedFile)
                }
            }
            RowLayout {
                Layout.fillWidth: true
                Text { font.family: Theme.fontFamily; text: I18n.t("字体大小"); color: Theme.ink; font.pixelSize: Theme.font(12, visible) }
                Item { Layout.fillWidth: true }
                Text { font.family: Theme.fontFamily; objectName: "fontScaleLabel"; text: Math.round(root.displayScale * 100) + "%"; color: Theme.accent; font.pixelSize: Theme.font(13, visible) }
                ActionButton { text: I18n.t("恢复默认"); quiet: true; onClicked: root.commitFontScale(1) }
            }
            RowLayout {
                Layout.fillWidth: true; spacing: 8
                Repeater {
                    model: [{label: "小", scale: .75}, {label: "中", scale: 1}, {label: "大", scale: 1.25}]
                    ActionButton {
                        required property var modelData
                        objectName: "fontPreset_" + Math.round(modelData.scale * 100)
                        text: I18n.t(modelData.label); checkable: true; autoExclusive: true
                        primary: checked
                        checked: Math.abs(root.displayScale - modelData.scale) < .001
                        onClicked: root.commitFontScale(modelData.scale)
                    }
                }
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
                        color: Theme.line
                        Rectangle {
                            x: scaleSlider.mirrored ? parent.width - width : 0
                            width: parent.width * scaleSlider.position
                            height: parent.height; radius: parent.radius
                            color: Theme.accent
                        }
                    }
                    handle: Rectangle {
                        x: scaleSlider.visualPosition * Math.max(0, scaleSlider.availableWidth - width)
                        y: (scaleSlider.height - height) / 2
                        width: Theme.control(16); height: width; radius: width / 2
                        color: scaleSlider.pressed ? Theme.accent : Theme.surface
                        border.color: Theme.accent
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
                    font.family: Theme.fontFamily; font.pixelSize: Theme.font(12, visible)
                    textFromValue: value => value + "%"
                    valueFromText: text => parseInt(text)
                    validator: RegularExpressionValidator { regularExpression: /\d{1,3}%?/ }
                    Accessible.name: I18n.t("字体大小")

                    background: Rectangle {
                        color: Theme.surface; radius: 8
                        border.color: scaleValue.activeFocus ? Theme.accent : Theme.line
                    }
                    contentItem: TextInput {
                        text: scaleValue.displayText
                        font: scaleValue.font
                        color: Theme.ink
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
            Text { font.family: Theme.fontFamily; text: I18n.t("30%–200%，拖动时实时预览字号，松手后应用到全局并自动保存。"); color: Theme.muted; font.pixelSize: Theme.font(11, visible) }
            Text { font.family: Theme.fontFamily; text: I18n.t("这是字体大小预览 Aa 0123456789"); color: Theme.ink; font.pixelSize: Math.max(5, Math.round(16 * (visible ? root.displayScale : 1))); wrapMode: Text.Wrap; Layout.fillWidth: true }
            RowLayout {
                Layout.fillWidth: true; spacing: 8
                Text { font.family: Theme.fontFamily; text: I18n.t("聊天行距"); color: Theme.ink; font.pixelSize: Theme.font(12, visible) }
                Item { Layout.fillWidth: true }
                Repeater {
                    model: [{label: "紧凑", value: "compact"}, {label: "标准", value: "standard"}, {label: "宽松", value: "relaxed"}]
                    ActionButton {
                        required property var modelData
                        objectName: "lineSpacing_" + modelData.value
                        text: I18n.t(modelData.label); checkable: true; autoExclusive: true
                        primary: checked
                        checked: backend.lineSpacing === modelData.value
                        onClicked: backend.setLineSpacing(modelData.value)
                    }
                }
            }
            Text { font.family: Theme.fontFamily; text: I18n.t("调整聊天正文、列表和思考内容的行距，代码块和终端保持不变。"); color: Theme.muted; font.pixelSize: Theme.font(11, visible); wrapMode: Text.Wrap; Layout.fillWidth: true }
        }
    }
    DataDirectorySettings { width: parent.width; quickAccess: true }
}
