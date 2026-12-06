import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ActionButton {
    id: root
    objectName: "subagentIndicator"
    readonly property bool popupVisible: menu.visible && (menu.desiredOpen || menu.animating)
    visible: backend.subagents.activeCount > 0
    width: Math.max(Theme.control(70), count.implicitWidth + Theme.icon(45) + Theme.control(16))
    height: Theme.control(34); quiet: true
    hint: I18n.t("正在工作的子代理")
    onClicked: menu.toggle()
    onVisibleChanged: if (!visible) menu.close()
    contentItem: RowLayout {
        spacing: 5
        SubagentAvatar { readonly property var agent: backend.subagents.firstActive?.fields; Layout.preferredWidth: Theme.icon(27); Layout.preferredHeight: Theme.icon(27); slot: agent?.avatarSlot || 0; character: agent?.character || "" }
        Text { font.family: Theme.fontFamily; id: count; text: backend.subagents.activeCount; color: Theme.ink; font.pixelSize: Theme.font(11, visible) }
        Glyph { name: "chevron-down"; Layout.preferredWidth: Theme.icon(10); Layout.preferredHeight: Theme.icon(10) }
    }
    AnchoredPidPopup {
        id: menu; objectName: "subagentActiveMenu"
        openBelow: true; alignRight: true
        fullWidth: Theme.control(340)
        fullHeight: Math.min(Theme.control(520), backend.subagents.activeCount*(Theme.control(74)+4)-4+padding*2)
        padding: 9
        contentItem: Item {
            clip: true
            ListView {
                id: list; objectName: "activeSubagentList"
                width: menu.expandedWidth-menu.padding*2; height: menu.expandedHeight-menu.padding*2
                opacity: menu.contentOpacity; clip: true; spacing: 4
                model: backend.subagents.activeModel; reuseItems: true; cacheBuffer: 100
                ScrollBar.vertical: ScrollBar {}
                delegate: SubagentTile {
                    required property QtObject agentEntry
                    objectName: "activeSubagent_" + (agent?.id || "")
                    width: list.width; height: Theme.control(74)
                    agent: agentEntry ? agentEntry.fields : ({})
                    showStatus: true
                    onActivated: if (agent?.id) { menu.close(); backend.subagents.open(agent.id) }
                }
            }
        }
    }
}
