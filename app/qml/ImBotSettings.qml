import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: root
    objectName: "imBotSettings"
    property var manager: backend.desktopPlugins
    property real availableHeight: 560
    property bool ownedPage: false
    readonly property var imRow: manager.rows.find(p => p.id === "im-bot") || null
    readonly property bool pluginEnabled: !!(imRow && imRow.enabled)
    readonly property bool imPageReady: pluginEnabled && manager.page && manager.page.id === "im-bot"
    spacing: 14

    function syncEmbeddedPage() {
        if (!root.visible || !root.pluginEnabled) {
            releaseEmbeddedPage()
            return
        }
        if (!manager.page || manager.page.id !== "im-bot") {
            if (manager.openPage("im-bot")) ownedPage = true
        }
    }

    function releaseEmbeddedPage() {
        if (ownedPage && manager.page && manager.page.id === "im-bot") {
            manager.closePage()
        }
        ownedPage = false
    }

    // A tab switch can destroy this page before a deferred sync runs.
    Timer {
        id: pageSync
        interval: 0
        running: true
        onTriggered: root.syncEmbeddedPage()
    }
    Component.onDestruction: releaseEmbeddedPage()
    onVisibleChanged: pageSync.restart()
    onPluginEnabledChanged: pageSync.restart()

    SectionCard {
        id: headerCard
        topPadding: 0
        Layout.fillWidth: true
        GridLayout {
            width: parent.width
            columns: width > Theme.control(520) ? 2 : 1
            columnSpacing: 14; rowSpacing: 8
            RowLayout {
                Layout.fillWidth: true
                spacing: 6
                Text {
                    text: I18n.t("消息接入")
                    color: Theme.settingsInk
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.settingsTitleSize(visible)
                    font.weight: Font.DemiBold
                }
                HelpButton { help: I18n.t("从微信、飞书、QQ 等私聊渠道连接你的全局智能体，共用该智能体的桌面会话与工作区。") }
                Text {
                    text: root.pluginEnabled
                        ? (root.imRow && root.imRow.running ? I18n.t("运行中") : root.imRow && root.imRow.starting ? I18n.t("正在启动") : I18n.t("已启用"))
                        : I18n.t("已停用")
                    color: root.pluginEnabled ? Theme.accent : Theme.settingsMuted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.settingsMetaSize(visible)
                }
                Item { Layout.fillWidth: true }
            }
            RowLayout {
                Layout.alignment: Qt.AlignRight
                spacing: 12
                SettingsAction {
                    objectName: "imBotTabOpenAgentsButton"
                    text: I18n.t("全局智能体")
                    quiet: true
                    onClicked: {
                        root.ownedPage = false
                        root.manager.openPage("global-agents")
                    }
                }
                Toggle {
                    objectName: "imBotTabEnableToggle"
                    checked: root.pluginEnabled
                    Accessible.name: I18n.t("启用消息接入")
                    onClicked: {
                        const value = checked
                        checked = Qt.binding(() => root.pluginEnabled)
                        root.manager.setEnabled("im-bot", value)
                    }
                }
            }
        }
    }

    Rectangle {
        Layout.fillWidth: true
        Layout.fillHeight: true
        Layout.minimumHeight: 300
        Layout.bottomMargin: 4
        visible: root.pluginEnabled
        radius: Theme.radius(8)
        color: Theme.settingsBg
        border.color: root.width >= Theme.control(580) ? "transparent" : Theme.settingsLine
        clip: true

        Loader {
            id: surfaceLoader
            objectName: "imBotTabSurfaceLoader"
            anchors.fill: parent
            anchors.margins: 1
            active: root.visible && root.imPageReady
            sourceComponent: DesktopPluginSurface {
                manager: root.manager
                live: root.visible && root.imPageReady
            }
        }

        ColumnLayout {
            anchors.centerIn: parent
            visible: !root.imPageReady
            spacing: 10
            BusyIndicator {
                running: parent.visible
                Layout.alignment: Qt.AlignHCenter
                implicitWidth: 26
                implicitHeight: 26
            }
            Text {
                text: I18n.t("正在加载消息接入配置…")
                color: Theme.settingsMuted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.settingsMetaSize(visible)
            }
        }
    }

    SectionCard {
        Layout.fillWidth: true
        visible: !root.pluginEnabled
        GridLayout {
            width: parent.width
            columns: width > Theme.control(510) ? 2 : 1
            columnSpacing: Theme.space(20)
            rowSpacing: Theme.space(10)
            Text {
                Layout.fillWidth: true
                wrapMode: Text.Wrap
                text: [I18n.t("微信"), I18n.t("飞书"), "QQ", I18n.t("自定义")].join("  ·  ")
                color: Theme.settingsInk
                font.family: Theme.fontFamily
                font.pixelSize: Theme.settingsBodySize(visible)
            }
            SettingsAction {
                objectName: "imBotTabEnableButton"
                text: I18n.t("启用消息接入")
                primary: true
                onClicked: root.manager.setEnabled("im-bot", true)
            }
        }
    }
    Item { visible: !root.pluginEnabled; Layout.fillHeight: true }
}
