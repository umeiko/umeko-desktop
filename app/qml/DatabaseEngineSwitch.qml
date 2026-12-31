import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "DatabaseStatus.js" as Status

RowLayout {
    id: root
    required property var manager
    required property bool active
    spacing: 6

    Label {
        objectName: "databaseEngineLabel"
        text: I18n.t("启用Rubik引擎")
        font.family: Theme.fontFamily
        font.pixelSize: Theme.font(12)
        color: root.active && root.manager?.status === "error" ? Theme.danger : Theme.ink
    }
    Switch {
        objectName: "databasePaneSessionSwitch"
        Accessible.name: I18n.t("启用Rubik引擎")
        checked: root.active
        enabled: !!root.manager?.sessionSupported && !UiSettings.agent.safeMode
        onToggled: root.manager.setSessionEnabled(checked)
    }
    HoverHandler { id: hover }
    HoverTip {
        active: hover.hovered && (!!root.manager?.unavailableReason || (root.active && !!root.manager?.installed))
        text: {
            if (root.manager?.unavailableReason) return I18n.t(root.manager.unavailableReason)
            if (root.manager?.status === "error" && root.manager.lastError)
                return I18n.t("启动失败") + "\n" + I18n.t(root.manager.lastError)
            return Status.engineText(root.manager?.status, I18n, true)
        }
    }
}
