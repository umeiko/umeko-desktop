import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

SectionCard {
    id: root
    objectName: "sessionCacheSettings"
    readonly property int storedValue: UiSettings.ui && UiSettings.ui.sessionCacheSize !== undefined
        ? UiSettings.ui.sessionCacheSize : 3
    ColumnLayout {
        width: parent.width; spacing: 14
        Text {
            objectName: "sessionCacheTitle"
            font.family: Theme.fontFamily; text: I18n.t("会话缓存"); color: Theme.ink
            font.pixelSize: Theme.settingsBodySize(visible); font.weight: Font.DemiBold
        }
        RowLayout {
            Layout.fillWidth: true; spacing: 4
            Text {
                objectName: "sessionCacheSizeLabel"
                font.family: Theme.fontFamily; text: I18n.t("空闲会话缓存数"); color: Theme.ink
                font.pixelSize: Theme.settingsBodySize(visible); wrapMode: Text.Wrap; Layout.minimumWidth: 0
            }
            HelpButton {
                objectName: "sessionCacheDescription"
                Accessible.name: I18n.t("空闲会话缓存数")
                help: I18n.t("保留最近使用的空闲会话，加快再次切换；默认 3 个（包括当前会话）。设为 0 时，仅保留当前空闲会话。")
                    + "\n\n" + I18n.t("正在运行、执行工具或等待确认的会话始终保留，不占用此数量。修改立即保存并生效，不会删除聊天记录。")
            }
            Item { Layout.fillWidth: true }
            SpinBox {
                objectName: "sessionCacheSizeValue"
                from: 0; to: 2147483647; editable: true
                value: root.storedValue
                font.pixelSize: Theme.settingsBodySize(visible)
                Accessible.name: I18n.t("空闲会话缓存数")
                onValueModified: {
                    backend.setSessionCacheSize(value)
                    value = Qt.binding(function() { return root.storedValue })
                }
            }
        }
    }
}
