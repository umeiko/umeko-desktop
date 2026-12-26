import QtQuick

FloatingMenu {
    id: root
    property var item: ({})
    property string itemKey: ""
    property var chatWindow: null
    property var attachmentController: null
    readonly property bool web: item.kind === "web"
    readonly property string url: item.url || item.path || ""
    // Server file of a remote project: menus act on the server path, never on
    // a local file with the same name.
    readonly property var remote: !web && backend.remoteFiles ? backend.remoteFiles.describe(item) : ({})
    readonly property bool remoteItem: !!remote.serverPath
    implicitWidth: Math.ceil((web ? Math.max(openWebAction.implicitWidth, copyUrlAction.implicitWidth, attachWebAction.implicitWidth) : Math.max(attachAction.implicitWidth, copyAction.implicitWidth, pathAction.implicitWidth, revealAction.implicitWidth)) + leftPadding + rightPadding)
    ContextAction { id: openWebAction; visible: root.web; objectName: "openChatboxWeb_" + root.itemKey; text: I18n.t("打开"); glyph: "external-link"; onTriggered: Qt.openUrlExternally(root.url) }
    ContextAction { id: copyUrlAction; visible: root.web; objectName: "copyChatboxUrl_" + root.itemKey; text: I18n.t("复制网址"); glyph: "copy"; onTriggered: backend.copy(root.url) }
    // Inline previews have no file until the user asks for one.
    function withFile(action) {
        if (typeof item.withFile === "function") item.withFile(action)
        else action(item.path)
    }
    function attachItem() {
        if (remoteItem) { backend.remoteFiles.attach(item); if (chatWindow && typeof chatWindow.focusChatInput === "function") chatWindow.focusChatInput(); return }
        if (attachmentController) attachmentController.attachDelivery(web ? url : item.path, web)
        else if (chatWindow && web) chatWindow.attachChatUrl(url)
        else if (chatWindow) withFile(path => chatWindow.attachChatFile(path))
    }
    ContextAction { id: attachWebAction; visible: root.web; objectName: "attachChatboxWeb_" + root.itemKey; text: I18n.t("附加到聊天"); glyph: "plus"; onTriggered: root.attachItem() }
    ContextAction { id: attachAction; visible: !root.web; objectName: "attachChatbox_" + root.itemKey; text: I18n.t("附加到聊天"); glyph: "plus"; onTriggered: root.attachItem() }
    ContextAction { id: copyAction; visible: !root.web && !root.remoteItem; objectName: "copyChatboxFile_" + root.itemKey; text: I18n.t("复制"); glyph: "copy"; onTriggered: root.withFile(path => backend.copyChatboxFile(path)) }
    ContextAction { id: pathAction; visible: !root.web; objectName: "copyChatbox_" + root.itemKey; text: I18n.t("复制路径"); glyph: "file"; onTriggered: root.remoteItem ? backend.remoteFiles.copyPath(root.item) : root.withFile(path => backend.copy(root.item.copyPath || path)) }
    ContextAction { id: revealAction; visible: !root.web; objectName: "revealChatbox_" + root.itemKey; text: root.remoteItem ? I18n.t("在文件树中定位") : I18n.t("在文件管理器中打开"); glyph: "folder"; onTriggered: root.remoteItem ? backend.remoteFiles.reveal(root.item) : root.withFile(path => backend.openChatboxPath(path, true)) }
}
