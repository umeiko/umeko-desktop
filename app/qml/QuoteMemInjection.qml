import QtQuick
import QtQuick.Layouts

Rectangle {
    id: root
    required property string memoryKey
    required property bool forgetReceipt
    required property int messageIndex
    required property var selectionController
    signal toggling()
    readonly property string original: backend.quoteMem.injection(memoryKey)
    readonly property string preview: {
        const recalled = backend.quoteMem.injectionPreview(memoryKey)
        if (!forgetReceipt) return recalled
        const receipts = backend.quoteMem.forgetReceipts(memoryKey)
        const summary = receipts.length ? receipts.map(formatReceipt).join("\n\n")
            : I18n.t("QuoteMem 已向助手发送遗忘提示。可查看注入原文。")
        return recalled ? summary + "\n\n" + I18n.t("本轮注入的记忆") + "\n" + recalled : summary
    }

    function formatReceipt(item) {
        const messages = {
            pending: "正在处理，尚未确认完成。", reading: "正在检查消息中是否有遗忘请求。",
            already: "相关内容此前已遗忘。", nothing: "这次没有找到可遗忘的匹配内容。",
            forgotten: "已处理遗忘请求。", incomplete: "仍可能有内容保留。请再次发送相同的遗忘请求进行核对。",
            choose: "请选择要遗忘的内容，在本对话中回复编号。", declined: "已保留列出的内容。",
            expired: "选项已过期，未执行此次选择。请重新提出请求。", which_one: "有多种可能，请在本对话中说明要遗忘的内容。",
            unsure: "未能确定遗忘范围，请说明要遗忘的内容。", not_done: "未能确定遗忘范围，请说明要遗忘的内容。",
            waiting: "暂时无法检查你的回答，问题仍然有效。", queued: "暂时无法发送，已保留请求，稍后处理。",
            unsaved: "请求未能保存，请检查本机存储后重试。", unread: "服务未能读取请求，请重试。", lost: "服务未能读取请求，请重试。"
        }
        const reasons = {
            refused: "相近的记忆与请求不符，未删除。请换个说法再试。",
            held: "无法单独移除指定内容，未删除。请换个说法再试。",
            undecided: "无法确认相近的记忆是否符合请求，未删除。请说得更具体些。",
            unfinished: "检查未完成，请再次发送请求。",
            delivery_busy: "服务繁忙，无法确认进度。请再次发送请求进行核对。",
            unclear: messages.unsure, declined: messages.declined, expired: messages.expired
        }
        const effects = { part: "只删除指定细节，保留以下内容", whole: "遗忘整条记忆",
                          words: "移除原句中的这些文字", nothing: "不作更改，保留以下内容" }
        const lines = item.earlier ? [I18n.t("先前的请求")] : []
        if (item.memories) lines.push(I18n.t("已遗忘 %1 条记忆。").arg(item.memories))
        if (item.sentences) lines.push(I18n.t("已移除 %1 句原文。").arg(item.sentences))
        if (item.reworded) lines.push(I18n.t("已改写 %1 条相关记忆。").arg(item.reworded))
        if (item.unreadable) lines.push(I18n.t("另有 %1 条记忆已无法读取。").arg(item.unreadable))
        if (item.unchecked) lines.push(I18n.t("另有 %1 处未检查。").arg(item.unchecked))
        if (item.status !== "forgotten" || !(item.memories || item.sentences || item.reworded))
            lines.push(I18n.t(reasons[item.reason] || messages[item.status] || "服务未能确认结果，请再次发送请求进行核对。"))
        for (const row of item.choices || []) {
            const effect = effects[row.takes]
            lines.push(row.n + ". " + (effect ? I18n.t(effect) + " · " : "") + row.statement)
        }
        return lines.join("\n")
    }

    property bool showOriginal: false
    onMemoryKeyChanged: showOriginal = false
    radius: Theme.control(10)
    color: Theme.surface
    border.color: Theme.line
    implicitHeight: memoryText.y + memoryText.implicitHeight + Theme.control(13)

    RowLayout {
        id: header
        x: Theme.control(14)
        y: Theme.control(8)
        width: parent.width - x - Theme.control(8)
        spacing: Theme.control(6)
        Text {
            Layout.fillWidth: true
            font.family: Theme.fontFamily
            font.pixelSize: Theme.font(12, visible, root.selectionController)
            font.weight: Font.DemiBold
            color: Theme.accent
            elide: Text.ElideRight
            text: root.forgetReceipt ? I18n.t("遗忘回执") : I18n.t("本轮注入的记忆")
        }
        ActionButton {
            objectName: "quoteMemOriginal_" + root.messageIndex
            visible: root.preview !== root.original
            selectionController: root.selectionController
            text: !root.showOriginal ? I18n.t("查看注入原文")
                : root.forgetReceipt ? I18n.t("只看回执") : I18n.t("只看记忆")
            textColor: interactionHovered ? Theme.accent : Theme.muted
            Layout.preferredHeight: Theme.control(24)
            quiet: true
            onClicked: root.showOriginal = !root.showOriginal
        }
        ActionButton {
            objectName: "quoteMemCollapse_" + root.messageIndex
            selectionController: root.selectionController
            glyph: "chevron-up"
            Layout.preferredWidth: Theme.control(24)
            Layout.preferredHeight: Theme.control(24)
            quiet: true
            hint: I18n.t("收起本轮记忆")
            Accessible.name: hint
            onClicked: root.toggling()
        }
    }
    // Plain text, independently selectable. Do not register this as chat text.
    TextEdit {
        id: memoryText
        objectName: "quoteMemContext_" + root.messageIndex
        x: header.x
        y: header.y + header.height + Theme.control(6)
        width: parent.width - 2 * x
        font.family: Theme.fontFamily
        font.pixelSize: Theme.font(13, visible, root.selectionController)
        color: Theme.ink
        selectionColor: Theme.selectionBg
        selectedTextColor: Theme.selectionText
        readOnly: true
        selectByMouse: true
        textFormat: TextEdit.PlainText
        wrapMode: TextEdit.Wrap
        text: root.showOriginal ? root.original : root.preview
    }
}
