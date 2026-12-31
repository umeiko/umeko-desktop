import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

TextField {
    id: field
    readonly property string problem: text.trim() ? backend.sshAddressError(text.trim()) : ""
    readonly property string address: problem ? "" : text.trim()
    readonly property string errorText: problem && (!activeFocus || !typing.running)
        ? I18n.t(problem).replace("%1", text.trim()) : ""

    // Block submission immediately, but let users finish typing before showing an error.
    Timer { id: typing; interval: 450 }
    onTextEdited: typing.restart()
    onAccepted: typing.stop()

    Layout.fillWidth: true
    implicitHeight: Theme.control(36)
    placeholderText: I18n.t("例如 alice@192.168.1.10")
    placeholderTextColor: Theme.muted
    color: Theme.ink
    font.family: Theme.fontFamily
    font.pixelSize: Theme.font(13)
    selectByMouse: true
    leftPadding: 11
    rightPadding: 11
    Accessible.name: I18n.t("用户名@IP 地址")
    Accessible.description: errorText || placeholderText
    background: Rectangle {
        radius: 8
        color: Theme.surface
        border.color: field.errorText ? Theme.danger : field.activeFocus ? Theme.accent : Theme.line
    }
}
