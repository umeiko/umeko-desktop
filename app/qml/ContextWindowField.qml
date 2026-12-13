import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: root
    spacing: 4
    property string modelName: ""
    property string customText: ""
    property bool automatic: true
    property double providerTokens: 0
    readonly property double automaticTokens: providerTokens > 0 ? providerTokens : backend.contextWindowSuggestion(modelName).tokens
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
                font.pixelSize: Theme.font(11)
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
        visible: root.providerTokens > 0
        Layout.fillWidth: true
        wrapMode: Text.Wrap
        text: I18n.t("供应商上限：") + root.providerTokens + " tokens"
        color: Theme.muted
        font.family: Theme.fontFamily
        font.pixelSize: Theme.font(10)
    }
}
