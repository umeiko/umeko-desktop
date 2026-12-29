import QtQuick

// Keep sender metadata out of the bubble's size, selection and copied text.
Loader {
    id: root
    required property var message
    required property int messageIndex
    property var selectionController: null
    readonly property var origin: message.origin || null
    anchors.right: parent.right
    active: message.role === "user" && !message.continuation
        && (!!message.fromPet || !!message.imSource || !!message.scheduledWake || !!origin)
    visible: active

    sourceComponent: Text {
        objectName: (root.message.fromPet ? "desktopChatSource_" : root.message.imSource ? "imWeixinSource_"
            : root.message.scheduledWake ? "scheduledWakeLabel_" : "messageOrigin_") + root.messageIndex
        width: Math.min(Math.ceil(implicitWidth), Math.max(0, root.parent.width * 0.82))
        horizontalAlignment: Text.AlignRight
        textFormat: Text.PlainText
        maximumLineCount: 1
        elide: Text.ElideRight
        color: Theme.accent
        font.family: Theme.fontFamily
        font.pixelSize: Theme.font(11, visible, root.selectionController)
        font.weight: Font.Medium
        text: {
            if (root.message.fromPet) return I18n.t("来自桌面聊天")
            if (root.message.imSource) {
                const source = root.message.imSource
                const channel = source === "IM_weixin" ? I18n.t("微信")
                    : source === "IM_feishu" ? I18n.t("飞书")
                    : source === "IM_qqbot" ? "QQ" : I18n.t("自定义")
                return I18n.t("来自消息接入 %1").arg(channel)
            }
            if (root.message.scheduledWake) return I18n.t("由定时任务唤醒")
            if (!root.origin) return ""
            const kind = root.origin.kind
            const label = kind === "group" ? I18n.t("来自群聊")
                : kind === "agent" ? I18n.t("来自全局智能体") : I18n.t("来自会话")
            const sender = root.origin.name || root.origin.id || ""
            return sender ? label + " · " + sender : label
        }
        HoverHandler { id: senderHover; enabled: !!root.origin || parent.truncated }
        HoverTip {
            active: senderHover.hovered
            heading: root.origin?.id ? root.origin.name || "" : ""
            text: root.origin?.id || (parent.truncated ? parent.text : "")
        }
    }
}
