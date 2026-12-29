import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
Item {
    id: root
    objectName: "desktopPluginLauncher"
    property var manager: backend.desktopPlugins
    readonly property var sessionRows: manager.sessionPlugins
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
        onAboutToShow: {
            focus = true
            root.manager.prepareSessionMenu()
        }
        onAboutToHide: focus = false
        onClosed: if (backend.sideChat.state.open) root.sideChatFocusRequested()
        parent: root; alignRight: true; padding: 6
        fullWidth: Theme.control(240)
        fullHeight: Math.min(Theme.control(330), Math.max(1, root.sessionRows.length) * Theme.control(34) + Theme.control(48) + 12)
        contentItem: Item {
            clip: true; opacity: menu.contentOpacity
            ColumnLayout {
                anchors.fill: parent; spacing: 4
                ListView {
                    id: pluginList
                    objectName: "desktopPluginQuickList"
                    Layout.fillWidth: true; Layout.fillHeight: true
                    clip: true; boundsBehavior: Flickable.StopAtBounds
                    // Worker readiness refreshes sessionPlugins during menu warmup.
                    // Update row bindings without replacing delegates under the pointer.
                    model: root.sessionRows.length
                    ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
                    delegate: Item {
                        id: entry
                        required property int index
                        readonly property var plugin: root.sessionRows[index] || ({})
                        objectName: "openDesktopPlugin_" + plugin.id
                        readonly property string text: I18n.widgetText(plugin, plugin.name)
                        Accessible.name: text
                        Accessible.role: Accessible.MenuItem
                        readonly property bool databaseEntry: plugin.id === "database"
                        readonly property bool pageOpen: plugin.id === "side-chat" ? backend.sideChat.state.open : root.manager.page.id === plugin.id
                        width: pluginList.width; height: Theme.control(34)
                        property bool hovered: false
                        HoverHandler { cursorShape: Qt.PointingHandCursor; onHoveredChanged: entry.hovered = hovered }
                        Rectangle { anchors.fill: parent; radius: 6; color: entry.pageOpen ? Theme.accentBg : entry.hovered ? Theme.hover : "transparent" }
                        RowLayout {
                            id: rowContent
                            objectName: entry.databaseEntry ? "databaseMenuContent" : ""
                            anchors.fill: parent
                            anchors.leftMargin: 8
                            anchors.rightMargin: 8
                            spacing: 9
                            WidgetIcon { plugin:entry.plugin; width: Theme.icon(16); height: Theme.icon(16); color: entry.pageOpen ? Theme.accent : Theme.muted }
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
                            Glyph { name: "check"; visible: !entry.databaseEntry && entry.pageOpen; width: Theme.icon(14); height: Theme.icon(14); color: Theme.accent }
                        }
                        readonly property string databaseSecondary: {
                            if (!entry.databaseEntry || !backend.database) return ""
                            if (!backend.database.sessionEnabled) return I18n.t("已关闭")
                            const count = Number(backend.database.readySourceCount || 0)
                            return count > 0 ? I18n.t("%1 项可用").arg(count) : ""
                        }
                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            property string pressedPluginId: ""
                            onPressed: pressedPluginId = entry.plugin.id || ""
                            onCanceled: pressedPluginId = ""
                            // released precedes clicked. Defer cleanup for releases without a click.
                            onReleased: Qt.callLater(() => { if (!pressed) pressedPluginId = "" })
                            onClicked: {
                                const target = pressedPluginId
                                pressedPluginId = ""
                                if (!target || target !== entry.plugin.id) return
                                menu.close()
                                if (entry.databaseEntry && entry.pageOpen) root.manager.closePage()
                                else root.manager.openPage(target)
                            }
                        }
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
