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
    spacing: 16

    QtObject {
        id: settingsSdk
        readonly property var colors: ({
            bg: Theme.bg, surface: Theme.surface, ink: Theme.ink, muted: Theme.muted,
            line: Theme.line, hover: Theme.hover, accent: Theme.accent, accentBg: Theme.accentBg, danger: Theme.danger
        })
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

    SectionCard {
        width: parent.width
        RowLayout {
            width: parent.width
            spacing: 14
            WidgetIcon {
                plugin: root.petRow || ({ id: "desktop-pet" })
                Layout.preferredWidth: Theme.icon(34)
                Layout.preferredHeight: Theme.icon(34)
            }
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 4
                RowLayout {
                    spacing: 8
                    Text {
                        text: I18n.t("桌宠与陪伴")
                        color: Theme.ink
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.font(16, visible)
                        font.weight: Font.DemiBold
                    }
                    Text {
                        text: root.pluginEnabled
                            ? (root.petRow && root.petRow.running ? I18n.t("运行中") : I18n.t("已启用"))
                            : I18n.t("已停用")
                        color: root.pluginEnabled ? Theme.accent : Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.font(11, visible)
                    }
                }
                Text {
                    Layout.fillWidth: true
                    wrapMode: Text.Wrap
                    text: I18n.t("管理桌面小宠物形象、声线、人格注入开关，以及独立的人格记忆、Hook 规则与每日睡眠整理。")
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(12, visible)
                }
            }
            ActionButton {
                objectName: "petTabOpenPersonaManagerButton"
                text: I18n.t("人格管理")
                primary: true
                enabled: root.pluginEnabled
                onClicked: backend.desktopPlugins.pet.openPersonaManager()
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
    }

    SectionCard {
        width: parent.width
        visible: root.pluginEnabled && !!root.detail.settingsUrl
        Loader {
            id: petSettingsLoader
            objectName: "petTabSettingsLoader"
            width: parent.width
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
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.font(13, visible)
            }
            ActionButton {
                text: I18n.t("启用桌面小宠物")
                primary: true
                onClicked: root.manager.setEnabled("desktop-pet", true)
            }
        }
    }
}
