import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: root
    spacing: 4
    property string modelName: ""
    property string providerId: ""
    property int revision: 0
    readonly property var discovery: backend.contextDiscovery
    readonly property var details: {
        const version = revision
        return providerId && modelName && discovery ? discovery.info(providerId, modelName.trim()) : ({})
    }
    readonly property bool saved: !!details.source
    readonly property string source: details.source === "observed" ? I18n.t("实际限制")
        : details.source === "instance" ? I18n.t("运行中实例")
        : details.source === "default" ? I18n.t("默认估算")
        : details.source === "estimate" ? I18n.t("模型名估算") : I18n.t("供应商上报")
    readonly property bool exceeds: !automatic && details.limit > 0 && parsedTokens(customText) > details.limit
    function parsedTokens(text) {
        const s = text.trim().toUpperCase()
        return Number(s.replace(/[KM]$/, "")) * (s.endsWith("K") ? 1024 : s.endsWith("M") ? 1048576 : 1)
    }
    Connections {
        target: root.discovery
        function onChanged() { root.revision++ }
    }
    property string customText: ""
    property bool automatic: true
    property double providerTokens: 0
    readonly property double automaticTokens: details.automatic || providerTokens || backend.contextWindowSuggestion(modelName).tokens
    signal edited(string value, bool automatic)

    InputField {
        objectName: root.objectName + "_input"
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        implicitHeight: Theme.control(36)
        leftPadding: 10
        rightPadding: suffix.width + 12
        text: root.automatic ? root.automaticTokens.toString() : root.customText
        placeholderText: "256K / 1M"
        Accessible.name: I18n.t("上下文长度")
        onTextEdited: root.edited(text, false)

        Row {
            id: suffix
            anchors.right: parent.right
            anchors.rightMargin: root.automatic ? 11 : 4
            anchors.verticalCenter: parent.verticalCenter
            spacing: 4
            Text {
                anchors.verticalCenter: parent.verticalCenter
                text: "tokens"
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.settingsMetaSize()
            }
            RestoreAutomatic {
                objectName: root.objectName + "_reset"
                visible: !root.automatic
                hint: I18n.t("恢复自动上下文长度（%1 tokens）").arg(root.automaticTokens)
                onClicked: root.edited(root.automaticTokens.toString(), true)
            }
        }
    }
    Text {
        visible: !root.saved && root.providerTokens > 0
        Layout.fillWidth: true
        wrapMode: Text.Wrap
        text: I18n.t("供应商上限：") + root.providerTokens + " tokens"
        color: Theme.muted
        font.family: Theme.fontFamily
        font.pixelSize: Theme.settingsMetaSize()
    }
    RowLayout {
        visible: root.saved
        Layout.fillWidth: true
        spacing: 4
        Text {
            Layout.fillWidth: true
            elide: Text.ElideRight
            text: root.exceeds ? I18n.t("超过探测上限") : root.automatic ? root.source : I18n.t("手动设置")
            color: root.exceeds ? Theme.danger : Theme.muted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.settingsMetaSize()
        }
        ActionButton {
            objectName: root.objectName + "_detect"
            text: root.details.busy ? I18n.t("探测中…") : I18n.t("探测上限")
            textColor: Theme.accent
            quiet: true
            Layout.preferredHeight: Theme.control(24)
            onClicked: { dialog.active = true; dialog.item.open() }
        }
    }
    Loader {
        id: dialog
        active: false
        visible: false
        sourceComponent: ContextProbePopup {
            field: root
            onClosed: dialog.active = false
        }
    }
}
