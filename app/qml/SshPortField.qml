import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

TextField {
    id: field
    required property string hostText
    readonly property var parts: hostText.trim().split(":")
    readonly property string host: parts[0]
    readonly property string inlinePort: parts[1] || ""
    readonly property string portText: text.trim() || inlinePort
    readonly property bool conflict: !!inlinePort && !!text.trim() && Number(inlinePort) !== Number(text.trim())
    readonly property bool valid: !conflict && parts.length <= 2
        && (parts.length === 1 || /^[0-9]{1,5}$/.test(inlinePort))
        && (!portText || (/^[0-9]{1,5}$/.test(portText) && Number(portText) >= 1 && Number(portText) <= 65535))
    readonly property string errorText: valid ? "" : conflict
        ? I18n.t("主机地址与端口栏的端口号不一致") : I18n.t("请输入 1 到 65535 之间的整数端口号")
    // A blank field leaves Port to OpenSSH, including Host and Include rules.
    readonly property string endpoint: !host || !valid ? "" : host + (portText ? ":" + Number(portText) : "")

    Layout.preferredWidth: Math.max(Theme.control(110), leftPadding + metrics.advanceWidth("00000") + rightPadding + 4)
    implicitHeight: Theme.control(36)
    leftPadding: label.width + 19
    rightPadding: 10
    font.family: Theme.fontFamily
    font.pixelSize: Theme.font(13)
    FontMetrics { id: metrics; font: field.font }
    color: Theme.ink
    placeholderTextColor: Theme.muted
    placeholderText: {
        const alias = host.split("@").pop().toLowerCase()
        const config = (backend.sshConfigHosts || []).find(row => String(row.alias).toLowerCase() === alias)
        return (valid && inlinePort) || String((config && config.port) || 22)
    }
    selectByMouse: true
    inputMethodHints: Qt.ImhDigitsOnly
    hoverEnabled: true
    Accessible.name: I18n.t("SSH 端口")
    Accessible.description: valid ? I18n.t("留空时沿用 SSH 配置，未配置时使用 22") : errorText
    ToolTip.visible: hovered && !activeFocus
    ToolTip.delay: 500
    ToolTip.text: Accessible.description
    background: Rectangle {
        radius: 8
        color: Theme.surface
        border.color: !field.valid ? Theme.danger : field.activeFocus ? Theme.accent : Theme.line
        Text {
            id: label
            x: 10
            anchors.verticalCenter: parent.verticalCenter
            text: I18n.t("端口")
            color: Theme.muted
            font: field.font
        }
    }
}
