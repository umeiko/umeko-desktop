import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
Item {
    id: root
    objectName: "desktopPluginLauncher"
    property var manager: backend.desktopPlugins
    readonly property var recent: manager.recentPlugin
    readonly property bool recentOpen: !!recent.id && (recent.id === "side-chat" ? backend.sideChat.state.open : manager.page.id === recent.id)
    readonly property bool popupVisible: menu.visible
    signal manageRequested()
    signal sideChatDismissRequested()
    signal sideChatFocusRequested()
    implicitWidth: Theme.control(66)
    implicitHeight: Theme.control(30)
    function openRecent() {
        menu.close()
        if (recentOpen && recent.id === "side-chat") sideChatDismissRequested()
        else if (recentOpen) manager.closePage()
        else if (recent.id) manager.openPage(recent.id)
        else manageRequested()
    }
    onVisibleChanged: if (!visible) menu.close()
    Connections { target: backend; function onViewChanged() { menu.close() } }
    Rectangle {
        anchors.fill: parent; radius: 7
        color: (root.manager.page.id || backend.sideChat.state.open) ? Theme.accentBg : Theme.surface
        border.color: menu.desiredOpen ? Theme.accent : Theme.line
        Behavior on border.color { ColorAnimation { duration: 120 } }
    }
    Button {
        id: recentButton
        objectName: "desktopPluginRecentButton"
        x: 2; y: 2; width: parent.width - moreButton.width - 4; height: parent.height - 4
        hoverEnabled: true
        Accessible.name: I18n.t(root.recentOpen ? "收起插件" : "打开最近使用的插件") + (root.recent.name ? " · " + I18n.widgetText(root.recent, root.recent.name) : "")
        HoverHandler { cursorShape: Qt.PointingHandCursor }
        background: Rectangle { radius: 5; color: recentButton.down ? Theme.accentBg : recentButton.hovered ? Theme.hover : "transparent" }
        contentItem: Item { WidgetIcon { plugin:root.recent; color: (root.manager.page.id || backend.sideChat.state.open) ? Theme.accent : Theme.muted; anchors.centerIn: parent; width: Theme.icon(17); height: Theme.icon(17) } }
        HoverTip { active: recentButton.hovered && !recentButton.down; text: root.recent.name ? I18n.t(root.recentOpen ? "收起插件" : "打开最近使用的插件") + " · " + I18n.widgetText(root.recent, root.recent.name) : I18n.t("插件管理") }
        onClicked: root.openRecent()
    }
    Rectangle {
        objectName: "sideChatUnread"; visible: root.recent.id === "side-chat" && backend.sideChat.state.unread
        Accessible.role: Accessible.StaticText; Accessible.name: I18n.t("旁问有新回答")
        x: recentButton.x + recentButton.width - 8; y: 4; width: 6; height: 6; radius: 3; color: Theme.accent
    }
    Rectangle { width: 1; height: parent.height - 12; x: moreButton.x - 1; anchors.verticalCenter: parent.verticalCenter; color: Theme.line }
    Button {
        id: moreButton
        objectName: "desktopPluginMenuButton"
        x: parent.width - width - 2; y: 2; width: Theme.control(22); height: parent.height - 4
        hoverEnabled: true
        Accessible.name: I18n.t("选择插件")
        HoverHandler { cursorShape: Qt.PointingHandCursor }
        background: Rectangle { radius: 5; color: moreButton.down || menu.desiredOpen ? Theme.accentBg : moreButton.hovered ? Theme.hover : "transparent" }
        contentItem: Item { Glyph { name: menu.desiredOpen ? "chevron-up" : "chevron-down"; color: menu.desiredOpen ? Theme.accent : Theme.muted; anchors.centerIn: parent; width: Theme.icon(13); height: Theme.icon(13) } }
        HoverTip { active: moreButton.hovered && !menu.visible; text: I18n.t("选择插件") }
        onClicked: menu.toggle()
    }
    MouseArea { anchors.fill: parent; z: 3; acceptedButtons: Qt.RightButton; cursorShape: Qt.PointingHandCursor; onClicked: menu.toggle() }
    AnchoredPidPopup {
        id: menu
        objectName: "desktopPluginSessionMenu"
        onAboutToShow: focus = true
        onAboutToHide: focus = false
        onClosed: if (backend.sideChat.state.open) root.sideChatFocusRequested()
        parent: root; alignRight: true; padding: 6
        fullWidth: root.manager.sessionPlugins.some(function(row) { return row.id === "database" }) ? Theme.control(304) : Theme.control(240)
        fullHeight: Math.min(Theme.control(330), Math.max(1, root.manager.sessionPlugins.length) * Theme.control(34) + Theme.control(48) + 12)
        contentItem: Item {
            clip: true; opacity: menu.contentOpacity
            ColumnLayout {
                anchors.fill: parent; spacing: 4
                ListView {
                    id: pluginList
                    objectName: "desktopPluginQuickList"
                    Layout.fillWidth: true; Layout.fillHeight: true
                    clip: true; boundsBehavior: Flickable.StopAtBounds
                    model: root.manager.sessionPlugins
                    ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
                    delegate: Item {
                        id: entry
                        required property var modelData
                        objectName: "openDesktopPlugin_" + modelData.id
                        readonly property string text: I18n.widgetText(modelData, modelData.name)
                        Accessible.name: text
                        Accessible.role: Accessible.MenuItem
                        readonly property bool databaseEntry: modelData.id === "database"
                        readonly property bool pageOpen: modelData.id === "side-chat" ? backend.sideChat.state.open : root.manager.page.id === modelData.id
                        width: pluginList.width; height: Theme.control(34)
                        property bool hovered: false
                        HoverHandler { cursorShape: Qt.PointingHandCursor; onHoveredChanged: entry.hovered = hovered }
                        Rectangle { anchors.fill: parent; radius: 6; color: entry.pageOpen ? Theme.accentBg : entry.hovered ? Theme.hover : "transparent" }
                        RowLayout {
                            id: rowContent
                            objectName: entry.databaseEntry ? "databaseMenuContent" : ""
                            anchors.fill: parent
                            anchors.leftMargin: 8
                            anchors.rightMargin: entry.databaseEntry ? databaseSwitch.width + 20 : 8
                            spacing: 9
                            WidgetIcon { plugin:entry.modelData; width: Theme.icon(16); height: Theme.icon(16); color: entry.pageOpen ? Theme.accent : Theme.muted }
                            ColumnLayout {
                                visible: entry.databaseEntry
                                Layout.fillWidth: true
                                spacing: 1
                                Text {
                                    font.family: Theme.fontFamily
                                    text: I18n.t("数据库")
                                    textFormat: Text.PlainText
                                    font.pixelSize: Theme.font(12, visible)
                                    color: Theme.ink
                                    elide: Text.ElideRight
                                    Layout.fillWidth: true
                                }
                                Text {
                                    visible: entry.databaseEntry && entry.databaseSecondary.length > 0
                                    text: entry.databaseSecondary
                                    textFormat: Text.PlainText
                                    font.family: Theme.fontFamily
                                    font.pixelSize: Theme.font(10, visible)
                                    color: Theme.muted
                                    elide: Text.ElideRight
                                    Layout.fillWidth: true
                                }
                            }
                            Text {
                                visible: !entry.databaseEntry
                                font.family: Theme.fontFamily
                                text: entry.text
                                textFormat: Text.PlainText
                                font.pixelSize: Theme.font(12, visible)
                                color: Theme.ink
                                elide: Text.ElideRight
                                Layout.fillWidth: true
                            }
                            Glyph { name: "panel-right"; visible: entry.databaseEntry; width: Theme.icon(14); height: Theme.icon(14); color: entry.pageOpen ? Theme.accent : Theme.muted }
                            Glyph { name: "check"; visible: !entry.databaseEntry && entry.pageOpen; width: Theme.icon(14); height: Theme.icon(14); color: Theme.accent }
                        }
                        readonly property string databaseSecondary: {
                            if (!entry.databaseEntry || !backend.database) return ""
                            if (!backend.database.sessionEnabled) return I18n.t("已关闭")
                            const count = Number(backend.database.readySourceCount || 0)
                            return count > 0 ? I18n.t("%1 项可用").arg(count) : ""
                        }
                        MouseArea {
                            id: leftHit
                            visible: entry.databaseEntry
                            anchors.left: parent.left; anchors.top: parent.top; anchors.bottom: parent.bottom
                            anchors.right: databaseSwitch.left
                            anchors.rightMargin: 4
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: { menu.close(); if (entry.pageOpen) root.manager.closePage(); else root.manager.openPage("database") }
                            HoverTip { active: leftHit.containsMouse; text: I18n.t("打开数据库面板") }
                        }
                        MouseArea {
                            id: ordinaryHit
                            visible: !entry.databaseEntry
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: { menu.close(); root.manager.openPage(entry.modelData.id) }
                        }
                        Switch {
                            id: databaseSwitch
                            visible: entry.databaseEntry
                            objectName: entry.databaseEntry ? "databaseSessionSwitch" : ""
                            anchors.right: parent.right; anchors.rightMargin: 6; anchors.verticalCenter: parent.verticalCenter
                            Accessible.name: I18n.t("在当前对话启用或关闭数据库")
                            scale: 0.82
                            checked: !!backend.database.sessionEnabled
                            enabled: !backend.config.agent.safeMode
                            onToggled: backend.database.setSessionEnabled(checked)
                            HoverTip { active: databaseSwitch.hovered && backend.config.agent.safeMode; text: I18n.t("安全模式下数据库暂停使用。关闭安全模式后即可继续。") }
                            HoverTip { active: databaseSwitch.hovered && !backend.config.agent.safeMode; text: I18n.t("在当前对话启用或关闭数据库") }
                        }
                        Rectangle { visible: entry.databaseEntry; width: 1; height: parent.height - 12; color: Theme.line; anchors.right: databaseSwitch.left; anchors.rightMargin: 6; anchors.verticalCenter: parent.verticalCenter }
                    }
                    Text { font.family: Theme.fontFamily; anchors.centerIn: parent; visible: pluginList.count === 0; text: I18n.t("暂无已启用的插件"); color: Theme.muted; font.pixelSize: Theme.font(11, visible) }
                }
                Rectangle { Layout.fillWidth: true; height: 1; color: Theme.line }
                ItemDelegate {
                    id: settingsEntry
                    objectName: "desktopPluginSettingsButton"
                    Layout.fillWidth: true; implicitHeight: Theme.control(34); padding: 8
                    HoverHandler { cursorShape: Qt.PointingHandCursor }
                    background: Rectangle { radius: 6; color: settingsEntry.hovered ? Theme.hover : "transparent" }
                    contentItem: RowLayout {
                        spacing: 9
                        Glyph { name: "settings"; width: Theme.icon(16); height: Theme.icon(16) }
                        Text { font.family: Theme.fontFamily; text: I18n.t("设置"); font.pixelSize: Theme.font(12, visible); color: Theme.ink; Layout.fillWidth: true }
                    }
                    onClicked: { menu.close(); root.manageRequested() }
                }
            }
        }
    }
}
