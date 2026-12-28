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
        Layout.fillWidth: true
        RowLayout {
            width: parent.width
            spacing: 14
            WidgetIcon {
                plugin: root.imRow || ({ id: "im-bot" })
                Layout.preferredWidth: Theme.icon(34)
                Layout.preferredHeight: Theme.icon(34)
            }
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 4
                RowLayout {
                    spacing: 8
                    Text {
                        text: I18n.t("消息接入")
                        color: Theme.ink
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.font(16, visible)
                        font.weight: Font.DemiBold
                    }
                    Text {
                        text: root.pluginEnabled
                            ? (root.imRow && root.imRow.running ? I18n.t("运行中") : root.imRow && root.imRow.starting ? I18n.t("正在启动") : I18n.t("已启用"))
                            : I18n.t("已停用")
                        color: root.pluginEnabled ? Theme.accent : Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.font(11, visible)
                    }
                }
                Text {
                    Layout.fillWidth: true
                    wrapMode: Text.Wrap
                    text: I18n.t("从微信、飞书、QQ 等私聊渠道连接你的全局智能体，共用该智能体的桌面会话与工作区。")
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(12, visible)
                }
            }
            ActionButton {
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

    Rectangle {
        Layout.fillWidth: true
        Layout.fillHeight: true
        Layout.minimumHeight: 300
        Layout.bottomMargin: 4
        visible: root.pluginEnabled
        radius: 12
        color: Theme.surface
        border.color: Theme.line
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
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.font(12, visible)
            }
        }
    }

    SectionCard {
        Layout.fillWidth: true
        visible: !root.pluginEnabled
        ColumnLayout {
            width: parent.width
            spacing: 12
            Text {
                Layout.fillWidth: true
                wrapMode: Text.Wrap
                text: I18n.t("消息接入插件当前已停用。启用后可在此直接配置微信、飞书、QQ 渠道，并与任意全局智能体绑定。")
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.font(13, visible)
            }
            ActionButton {
                objectName: "imBotTabEnableButton"
                text: I18n.t("启用消息接入")
                primary: true
                onClicked: root.manager.setEnabled("im-bot", true)
            }
        }
    }
}
