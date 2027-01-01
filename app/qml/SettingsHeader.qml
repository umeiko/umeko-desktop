import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// These links scroll within the loaded page. Forms, keyboard focus and drafts
// stay in one instance, including when a preference is opened from search.
RowLayout {
    id: header
    required property int tab
    required property string title
    signal jump(string target)
    spacing: Theme.space(16)
    readonly property var links: {
        switch (tab) {
        case 10: return [["聊天交互", ""], ["提示音", "generalSound"], ["启动与系统", "generalStartup"], ["预览与浏览器", "generalPreview"], ["数据与存储", "dataDirectorySettings"]]
        case 5: return [["形象与皮肤", ""], ["主题", "appearanceThemes"], ["聊天背景", "chatWallpaperSettings"], ["语言与字号", "appearanceFonts"], ["数据目录", "appearanceDataDirectory"]]
        case 12: return [["全局快捷键", ""], ["字号与视图", "shortcutsFont"], ["窗口与导航", "shortcutsWindow"], ["会话与输入", "shortcutsInput"]]
        case 11: return [["本地能力", ""], ["外部 Pi", "environmentPi"], ["联网工具", "environmentNetwork"], ["命令行", "environmentCli"]]
        case 1: return [["服务设置", ""], ["连接地址", "proxyAddressesCard"], ["API Key 管理", "proxyKeyManagementCard"], ["模型映射", "proxyMappingsSection"]]
        case 14: return [["长期记忆", ""], ["本地能力管理", "quoteMemAssets"], ["记忆提炼与审核", "quoteMemRoutes"], ["向量检索", "quoteMemVectors"]]
        case 16: return [["Umeko CUA", ""], ["控制权限", "computerAccess"], ["浏览器操纵", "browserUseSettings"]]
        case 6: return [["项目信息", ""], ["更新通道", "aboutChannel"], ["客户端更新", "aboutUpdates"]]
        default: return []
        }
    }
    Text {
        id: heading
        objectName: "settingsSectionTitle"
        Layout.maximumWidth: header.width
        text: header.title
        color: Theme.settingsInk
        font.family: Theme.fontFamily
        font.pixelSize: Theme.settingsTitleSize()
        font.weight: Font.DemiBold
        elide: Text.ElideRight
    }
    Item { Layout.fillWidth: true }
    Row {
        id: links
        visible: header.width >= implicitWidth + heading.implicitWidth + 2 * header.spacing
        spacing: 4
        Repeater {
            model: header.links
            AbstractButton {
                id: link
                required property var modelData
                objectName: "settingsJump_" + (modelData[1] || "top")
                text: I18n.t(modelData[0])
                hoverEnabled: true
                padding: 7
                onClicked: header.jump(modelData[1])
                HoverHandler { cursorShape: Qt.PointingHandCursor }
                contentItem: Text {
                    text: link.text
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.settingsMetaSize()
                    color: link.hovered ? Theme.settingsInk : Theme.settingsMuted
                }
                background: Rectangle {
                    radius: 5
                    color: link.hovered ? Theme.settingsSelected : "transparent"
                    border.color: link.visualFocus ? Theme.settingsMark : "transparent"
                }
            }
        }
    }
    ActionButton {
        id: jumpButton
        labelPixelSize: Theme.settingsMetaSize(visible)
        objectName: "openSettingsJumps"
        visible: !links.visible && header.links.length > 0
        text: I18n.t("跳转至")
        glyph: "chevron-down"
        quiet: true
        onClicked: jumpMenu.open()
        Menu {
            id: jumpMenu
            font.pixelSize: Theme.settingsBodySize(visible)
            palette.window: Theme.settingsSurface
            palette.windowText: Theme.settingsInk
            palette.text: Theme.settingsInk
            palette.buttonText: Theme.settingsInk
            palette.highlight: Theme.settingsSelected
            palette.highlightedText: Theme.settingsInk
            palette.dark: Theme.settingsLine
            y: jumpButton.height
            x: jumpButton.width - width
            Instantiator {
                model: header.links
                MenuItem {
                    required property var modelData
                    text: I18n.t(modelData[0])
                    onTriggered: header.jump(modelData[1])
                }
                onObjectAdded: (index, item) => jumpMenu.insertItem(index, item)
                onObjectRemoved: (index, item) => jumpMenu.removeItem(item)
            }
        }
    }
}
