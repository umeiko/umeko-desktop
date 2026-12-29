import QtQuick

Text {
    required property string status
    objectName: "databaseBadge_" + status
    readonly property bool failed: ["failed", "error"].includes(status)
    readonly property bool cancelled: status === "cancelled"
    text: failed ? I18n.t("失败") : cancelled ? I18n.t("已取消")
        : ["clarify", "clarification"].includes(status) ? I18n.t("待澄清") : I18n.t("成功")
    color: failed ? Theme.danger : cancelled ? Theme.muted : Theme.accent
    font.family: Theme.fontFamily
    font.pixelSize: Theme.font(11)
}
