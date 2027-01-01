import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Column {
    id: root
    objectName: "petCompanionSettings"
    property var manager: backend.desktopPlugins
    readonly property var petRow: manager.rows.find(p => p.id === "desktop-pet") || null
    readonly property var detail: petRow && I18n.language ? manager.details("desktop-pet") : ({})
    readonly property bool pluginEnabled: !!(petRow && petRow.enabled)
    property int section: 0
    property int personaSection: 0
    property real availableHeight: 580
    property bool soulVisited: false
    spacing: Theme.space(16)
    onSectionChanged: if (section > 0) soulVisited = true
    onPluginEnabledChanged: if (!pluginEnabled) section = 0

    QtObject {
        id: settingsSdk
        readonly property int bodySize: Theme.settingsBodySize()
        readonly property int metaSize: Theme.settingsMetaSize()
        readonly property Component helpButton: HelpButton {}
        readonly property var colors: ({
            bg: Theme.settingsBg, surface: Theme.settingsSurface, ink: Theme.settingsInk, muted: Theme.settingsMuted,
            line: Theme.settingsLine, hover: Theme.hover, accent: Theme.settingsMark, accentBg: Theme.settingsSelected,
            dark: Theme.dark, danger: Theme.danger, markText: Theme.settingsMarkText
        })
        readonly property int companionSection: root.section
        readonly property string family: Theme.fontFamily
        readonly property int volume: backend.desktopSettings.soundVolume ?? 70
        function setVolume(volume) {
            if (volume !== settingsSdk.volume) backend.saveDesktopSettings(JSON.stringify({ soundVolume: volume }))
        }
        function amplitude() { return root.manager.pet.speechAmplitude() }
        readonly property bool lineIcons: Theme.lineIcons
        readonly property real scale: Theme.fontScale
        readonly property bool active: root.visible && root.pluginEnabled
        readonly property var config: root.detail.configText ? JSON.parse(root.detail.configText) : ({})
        signal response(string request, var value)
        signal configSaved(string request, var value)
        function t(text) { return I18n.t(text) }
        function call(method, args) { return root.manager.settingsCall("desktop-pet", method, JSON.stringify(args || {})) }
        function saveConfig(value) { return root.manager.saveConfig("desktop-pet", JSON.stringify(value)) }
        function openSpeechSettings() {
            if (root.Window.window && root.Window.window.openSpeechSettings)
                root.Window.window.openSpeechSettings()
        }
        function openLocalCapabilities(packageId) {
            if (root.Window.window && root.Window.window.openLocalCapabilities)
                root.Window.window.openLocalCapabilities(packageId || "")
        }
    }

    Connections {
        target: root.manager
        function onResponse(request, value) { settingsSdk.response(request, value) }
        function onManaged(request, value) { settingsSdk.configSaved(request, value) }
    }

    RowLayout {
        id: title
        width: parent.width
        spacing: Theme.space(10)
        Text {
            text: I18n.t("桌宠与陪伴")
            font.family: Theme.fontFamily
            font.pixelSize: Theme.settingsTitleSize()
            font.weight: Font.DemiBold
            color: Theme.settingsInk
        }
        Rectangle {
            width: 6; height: 6; radius: 3
            color: root.pluginEnabled && root.petRow.running ? Theme.success : Theme.settingsMuted
        }
        Text {
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            text: root.pluginEnabled ? (root.petRow.running ? I18n.t("运行中") : I18n.t("已启用")) : I18n.t("已停用")
            font.pixelSize: Theme.settingsMetaSize()
            font.family: Theme.fontFamily
            color: Theme.settingsMuted
            elide: Text.ElideRight
        }
        Text {
            visible: root.width > Theme.control(430)
            text: I18n.t("启用桌宠")
            color: Theme.settingsInk
            font.pixelSize: Theme.settingsBodySize()
            font.family: Theme.fontFamily
        }
        Toggle {
            objectName: "petTabEnableToggle"
            checked: root.pluginEnabled
            Accessible.name: I18n.t("启用桌面小宠物")
            onClicked: {
                const value = checked
                checked = Qt.binding(() => root.pluginEnabled)
                root.manager.setEnabled("desktop-pet", value)
            }
        }
    }
    SettingsTabs {
        id: tabs
        width: parent.width
        namePrefix: "petSection_"
        visible: root.pluginEnabled
        labels: [I18n.t("基础设置"), I18n.t("人格管理"), I18n.t("独立记忆"), I18n.t("Hook 规则"), I18n.t("睡眠整理")]
        currentIndex: root.section
        onSelected: index => root.section = index
    }

    Loader {
        id: petSettingsLoader
        objectName: "petTabSettingsLoader"
        width: parent.width
        visible: active && root.section < 2
        active: root.visible && root.pluginEnabled && !!root.detail.settingsUrl
        property string settingsUrl: root.detail.settingsUrl || ""
        function syncSource() {
            if (active && settingsUrl) {
                if (String(source) !== settingsUrl || !item) setSource(settingsUrl, { sdk: settingsSdk })
            } else {
                setSource("")
            }
        }
        onActiveChanged: syncSource()
        onSettingsUrlChanged: syncSource()
        onLoaded: Qt.callLater(() => { if (petSettingsLoader.item && petSettingsLoader.item.refresh) petSettingsLoader.item.refresh() })
        Component.onCompleted: syncSource()
    }

    RowLayout {
        id: personaNav
        visible: root.pluginEnabled && root.section === 1
        width: parent.width
        SettingsTabs {
            Layout.fillWidth: true
            namePrefix: "petPersonaSection_"
            labels: [I18n.t("状态与心智"), I18n.t("灵魂与手账"), I18n.t("设置")]
            currentIndex: root.personaSection
            onSelected: index => root.personaSection = index
        }
        SettingsAction {
            objectName: "petTabOpenPersonaManagerButton"
            text: I18n.t("独立窗口")
            glyph: "external-link"
            quiet: true
            onClicked: root.manager.pet.openPersonaManager()
        }
    }
    // Load the shared editor only on demand, retaining unsaved text between tabs.
    Loader {
        id: soul
        width: parent.width
        active: root.pluginEnabled && root.soulVisited
        visible: active && root.section > 0
        height: Math.max(Theme.control(335), root.availableHeight - y - 2)
        sourceComponent: DesktopPetSoulPanel {
            pet: root.manager.pet
            embedded: true
            currentTab: root.section <= 1 ? [0, 3, 4][root.personaSection] : root.section === 2 ? 1 : 2
            sleepOnly: root.section === 4
            onHooksRequested: root.section = 3
        }
    }

    SectionCard {
        width: parent.width
        visible: !root.pluginEnabled
        ColumnLayout {
            width: parent.width
            spacing: 12
            Text {
                Layout.fillWidth: true
                wrapMode: Text.Wrap
                text: I18n.t("桌面小宠物插件当前已停用。开启后可在此配置桌宠外观、声线、人格注入与定时 Hook。")
                color: Theme.settingsMuted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.settingsBodySize(visible)
            }
            SettingsAction {
                text: I18n.t("启用桌面小宠物")
                primary: true
                onClicked: root.manager.setEnabled("desktop-pet", true)
            }
        }
    }
}
